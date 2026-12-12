using System;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.CompilerServices;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.LowLevel;
using UnityEngine.Playables;
using UnityEngine.UI;

namespace Grea
{
    // The exported source Animation component, driven by Unity alone. Same class and serialized fields as the
    // exported one, so prefabs keep their data; playback follows the source engine (CreatorAnimationStates) and
    // samples the recovered Unity clips: directly for 2.x, through a PlayableGraph mixer for 3.x cross fades.
    [DisallowMultipleComponent]
    public sealed class CreatorAnimationPlayback : MonoBehaviour
    {
        [Serializable] public sealed class NodeActivationTrack
        {
            public string path;
            public float[] times;
            public bool[] values;

            internal void Sample(Transform root, float time)
            {
                var target = String.IsNullOrEmpty(path) ? root : root.Find(path);
                if (!target || times == null || times.Length == 0) return;
                int key = Array.BinarySearch(times, time);
                bool enabled = values[key >= 0 ? key : Math.Max(0, ~key - 1)];
                if (target.gameObject.activeSelf != enabled) target.gameObject.SetActive(enabled);
            }
        }

        [Serializable] public sealed class ClipSlot
        {
            public string sourceId;
            public string name;
            public AnimationClip clip;
            public float duration;
            public float speed;
            public bool speedKnown;
            public NodeActivationTrack[] activationTracks;
            public string[] eulerPaths;
        }

        public ClipSlot[] slots = Array.Empty<ClipSlot>();
        public ClipSlot defaultSlot;
        public bool playOnLoad;

        // Source engine family of the export: 3.x components cross-fade through a mixer; 2.x sample directly.
        public static bool Creator3;
        // Writers for animated component properties the built-in ones do not cover: (target, component,
        // property, value) -> handled.
        public static Func<Transform, string, string, double, bool> ComponentProperty;
        // Assign the manual Creator 2.x action/tween updater here when it needs the same frame phase as clips.
        public static Action<float> AdvanceActions { get; set; }

        sealed class LegacyAnimationPhase {}
        static readonly List<CreatorAnimationPlayback> legacyPlayers = new List<CreatorAnimationPlayback>();
        static readonly List<CreatorAnimationPlayback> framePlayers = new List<CreatorAnimationPlayback>();

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        static void ResetFrame()
        {
            AdvanceActions = null;
            legacyPlayers.Clear();
            framePlayers.Clear();
        }

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void InstallLegacyPhase()
        {
            if (Creator3) return;
            var loop = PlayerLoop.GetCurrentPlayerLoop();
            int phase = Array.FindIndex(loop.subSystemList, item => item.type == typeof(UnityEngine.PlayerLoop.Update));
            if (phase < 0) throw new InvalidOperationException("Unity Update phase unavailable for Creator animation");
            var update = loop.subSystemList[phase];
            var systems = new List<PlayerLoopSystem>(update.subSystemList);
            systems.RemoveAll(item => item.type == typeof(LegacyAnimationPhase));
            int scripts = systems.FindIndex(item => item.type == typeof(UnityEngine.PlayerLoop.Update.ScriptRunBehaviourUpdate));
            if (scripts < 0) throw new InvalidOperationException("Unity script update unavailable for Creator animation");
            // Creator 2.4 Director: component update, action manager, animation manager, component lateUpdate.
            systems.Insert(scripts + 1, new PlayerLoopSystem { type = typeof(LegacyAnimationPhase), updateDelegate = TickLegacyFrame });
            update.subSystemList = systems.ToArray();
            loop.subSystemList[phase] = update;
            PlayerLoop.SetPlayerLoop(loop);
        }

        static void TickLegacyFrame()
        {
            if (Creator3) return;
            float delta = Time.deltaTime;
            AdvanceActions?.Invoke(delta);
            framePlayers.AddRange(legacyPlayers);
            try
            {
                foreach (var player in framePlayers)
                    if (player && player.isActiveAndEnabled) player.states?.Tick(delta);
            }
            finally { framePlayers.Clear(); }
        }

        sealed class NativeClip
        {
            internal AnimationClip clip;
            internal NodeActivationTrack[] activationTracks;
            internal string[] eulerPaths;
            internal string sourceId;
            internal ComponentCurve[] componentCurves;
        }

        sealed class ComponentCurve
        {
            internal string[] path;
            internal CreatorCurveTrack track;
        }

        static readonly ConditionalWeakTable<AnimationClip, CreatorAnimationClip> views =
            new ConditionalWeakTable<AnimationClip, CreatorAnimationClip>();
        static readonly Dictionary<(Type, string), MemberInfo> members = new Dictionary<(Type, string), MemberInfo>();

        CreatorAnimationStates states;
        Animator animator;
        PlayableGraph graph;
        AnimationMixerPlayable mixer;
        readonly List<AnimationClip> inputs = new List<AnimationClip>();
        readonly List<AnimationClipPlayable> channels = new List<AnimationClipPlayable>();
        readonly Dictionary<NativeEulerAnimation, Quaternion> eulerApplied = new Dictionary<NativeEulerAnimation, Quaternion>();

        // ---------------------------------------------------------------- clips

        // The playback view of a Unity clip (one per clip, shared by every component that plays it).
        public static CreatorAnimationClip Clip(AnimationClip clip, float duration = 0, string name = null, float speed = 1,
                                                NodeActivationTrack[] activationTracks = null, string sourceId = null,
                                                string[] eulerPaths = null)
        {
            if (!clip) return null;
            var view = views.GetValue(clip, key => new CreatorAnimationClip {
                Name = String.IsNullOrEmpty(name) ? key.name : name,
                Duration = duration > 0 ? duration : key.length,
                Speed = speed,
                WrapMode = key.isLooping ? CreatorWrapMode.Loop : CreatorWrapMode.Normal,
                Native = new NativeClip { clip = key } });
            var native = (NativeClip)view.Native;
            if (activationTracks?.Length > 0) native.activationTracks = activationTracks;
            if (eulerPaths?.Length > 0) native.eulerPaths = eulerPaths;
            native.sourceId ??= sourceId;
            return view;
        }

        static CreatorAnimationClip Resolve(ClipSlot slot)
        {
            if (slot == null || String.IsNullOrEmpty(slot.sourceId)) return null;
            int split = slot.sourceId.IndexOf(':');
            var clip = slot.clip;
            CreatorLoadEntry entry = null;
            if (!clip && split >= 0)
            {
                entry = CreatorAssetIndex.Find(slot.sourceId.Substring(0, split), slot.sourceId.Substring(split + 1));
                if (entry != null) clip = CreatorAssetIndex.Imported(entry) as AnimationClip;
            }
            float speed = slot.speedKnown ? slot.speed : entry != null && entry.clipSpeedKnown ? entry.clipSpeed : 1;
            var paths = slot.eulerPaths?.Length > 0 ? slot.eulerPaths : entry?.eulerPaths;
            return clip ? Clip(clip, slot.duration, slot.name, speed, slot.activationTracks, slot.sourceId, paths) : null;
        }

        // ---------------------------------------------------------------- component methods

        public CreatorAnimationStates States
        {
            get
            {
                if (states != null) return states;
                var clips = new List<CreatorAnimationClip>();
                foreach (var slot in slots ?? Array.Empty<ClipSlot>()) clips.Add(Resolve(slot));
                states = new CreatorAnimationStates(Creator3, clips, Resolve(defaultSlot), Sample,
                    value => enabled = value, () => isActiveAndEnabled);
                return states;
            }
        }

        public event Action<CreatorAnimationEvent, CreatorAnimationState> Events
        {
            add => States.Events += value;
            remove => States.Events -= value;
        }

        public bool IsPlaying => states != null && states.IsPlaying;
        public CreatorAnimationClip DefaultClip { get => States.DefaultClip; set => States.DefaultClip = value; }
        public CreatorAnimationClip CurrentClip => States.CurrentClip;
        public IReadOnlyList<CreatorAnimationClip> Clips => States.Clips;
        public CreatorAnimationState Play(string name = null, double? time = null) => States.Play(name, time);
        public CreatorAnimationState PlayAdditive(string name = null, double? time = null) => States.PlayAdditive(name, time);
        public void CrossFade(string name, double? duration = null) => States.CrossFade(name, duration);
        public void Stop(string name = null) => States.Stop(name);
        public void Pause(string name = null) => States.Pause(name);
        public void Resume(string name = null) => States.Resume(name);
        public void SetCurrentTime(double time, string name = null) => States.SetCurrentTime(time, name);
        public void Sample(string name = null) => States.Sample(name);
        public CreatorAnimationState GetAnimationState(string name) => States.GetAnimationState(name);
        public bool HasAnimationState(string name) => States.HasAnimationState(name);
        public CreatorAnimationState AddClip(AnimationClip clip, string name = null) => States.AddClip(Clip(clip), name);
        public void RemoveClip(AnimationClip clip, bool force = false) => States.RemoveClip(clip ? Clip(clip) : null, force);

        // ---------------------------------------------------------------- Unity messages

        void Start() => States.Start(playOnLoad);
        void OnEnable()
        {
            states?.Suspend(false);
            if (!Creator3) legacyPlayers.Add(this);
        }

        void OnDisable()
        {
            legacyPlayers.Remove(this);
            if (states == null) return;
            states.Suspend(true);
            states.Flush();
        }

        void Update()
        {
            if (Creator3) states?.Tick(Time.deltaTime);
        }

        void OnDestroy()
        {
            states?.Destroy();
            if (graph.IsValid()) graph.Destroy();
        }

        // ---------------------------------------------------------------- sampling

        void Sample(IReadOnlyList<CreatorAnimationPose> poses)
        {
            var eulerTargets = new HashSet<NativeEulerAnimation>();
            if (!animator)
            {
                animator = GetComponent<Animator>();
                if (!animator) animator = gameObject.AddComponent<Animator>();
                animator.enabled = true;
                animator.applyRootMotion = false;
                animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            }
            if (Creator3 && !graph.IsValid())
            {
                graph = PlayableGraph.Create("Creator Animation " + name);
                graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
                mixer = AnimationMixerPlayable.Create(graph, 0);
                AnimationPlayableOutput.Create(graph, "Animation", animator).SetSourcePlayable(mixer);
                graph.Play();
            }
            for (int i = 0; i < poses.Count; i++)
            {
                var pose = poses[i];
                var native = pose.State.Clip.Native as NativeClip;
                var clip = native?.clip;
                if (!clip) continue;
                foreach (var path in native.eulerPaths ?? Array.Empty<string>())
                {
                    var target = String.IsNullOrEmpty(path) ? transform : transform.Find(path);
                    if (!target) continue;
                    var euler = target.GetComponent<NativeEulerAnimation>();
                    if (!euler) { euler = target.gameObject.AddComponent<NativeEulerAnimation>(); animator.Rebind(); }
                    // Keep the unwrapped angles while the rotation is the one the clip applied last.
                    if (!eulerApplied.TryGetValue(euler, out var applied) || applied != target.localRotation)
                        euler.Prepare(target.localEulerAngles);
                    eulerTargets.Add(euler);
                }
                if (!Creator3)
                {
                    clip.SampleAnimation(gameObject, (float)pose.Time);
                    // A Unity Player may sample the transform curves without applying GameObject activation.
                    if (native.activationTracks != null)
                        foreach (var track in native.activationTracks) track?.Sample(transform, (float)pose.Time);
                    continue;
                }
                if (i == inputs.Count) { inputs.Add(null); channels.Add(default); mixer.SetInputCount(i + 1); }
                if (inputs[i] != clip)
                {
                    if (channels[i].IsValid()) { graph.Disconnect(mixer, i); graph.DestroyPlayable(channels[i]); }
                    channels[i] = AnimationClipPlayable.Create(graph, clip);
                    channels[i].SetSpeed(0);
                    graph.Connect(channels[i], 0, mixer, i);
                    inputs[i] = clip;
                }
                channels[i].SetTime(pose.Time);
                mixer.SetInputWeight(i, (float)pose.Weight);
            }
            if (Creator3)
            {
                for (int i = poses.Count; i < inputs.Count; i++) mixer.SetInputWeight(i, 0);
                graph.Evaluate(0);
            }
            foreach (var euler in eulerTargets)
            {
                if (!euler) continue;
                euler.ApplyNow();
                eulerApplied[euler] = euler.transform.localRotation;
            }
            SampleComponentCurves(poses);
        }

        // Numeric component properties are applied after the Unity pose, in playback order.
        void SampleComponentCurves(IReadOnlyList<CreatorAnimationPose> poses)
        {
            foreach (var pose in poses)
            {
                if (!(pose.State.Clip.Native is NativeClip native)) continue;
                native.componentCurves ??= FindComponentCurves(native.sourceId, pose.State.Duration);
                foreach (var curve in native.componentCurves)
                {
                    Transform target = transform;
                    foreach (var name in curve.path)
                    {
                        target = target ? target.Find(name) : null;
                        if (!target) break;
                    }
                    if (!target) continue;
                    WriteProperty(target, curve.track.component, curve.track.property, SampleNumber(curve.track.keyframes, pose.Time));
                }
            }
        }

        static void WriteProperty(Transform target, string component, string property, double value)
        {
            if (ComponentProperty != null && ComponentProperty(target, component, property, value)) return;
            if (component == "cc.Sprite" && property == "fillRange")
            {
                var image = target.GetComponent<Image>();
                if (image && image.fillAmount != (float)Math.Abs(value)) image.fillAmount = (float)Math.Abs(value);
                return;
            }
            string typeName = component.StartsWith("cc.") ? component.Substring(3) : component;
            foreach (var behaviour in target.GetComponents<MonoBehaviour>())
            {
                if (!behaviour || behaviour.GetType().Name != typeName) continue;
                var member = Member(behaviour.GetType(), property);
                if (member is FieldInfo field) Assign(field.FieldType, field.GetValue(behaviour), v => field.SetValue(behaviour, v), value);
                else if (member is PropertyInfo prop) Assign(prop.PropertyType, prop.GetValue(behaviour), v => prop.SetValue(behaviour, v), value);
                return;
            }
        }

        static MemberInfo Member(Type type, string property)
        {
            if (members.TryGetValue((type, property), out var found)) return found;
            const BindingFlags flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.IgnoreCase;
            found = (MemberInfo)type.GetProperty(property, flags) ?? type.GetField(property, flags);
            if (found is PropertyInfo p && !(p.CanRead && p.CanWrite)) found = null;
            members[(type, property)] = found;
            return found;
        }

        static void Assign(Type type, object current, Action<object> set, double value)
        {
            object next = type == typeof(float) ? (object)(float)value : type == typeof(double) ? value
                : type == typeof(int) ? (object)(int)value : null;
            if (next != null && !next.Equals(current)) set(next);
        }

        static ComponentCurve[] FindComponentCurves(string sourceId, double duration)
        {
            var curves = new List<ComponentCurve>();
            var clip = CreatorAnimationCurves.Find(sourceId);
            foreach (var track in clip?.tracks ?? Array.Empty<CreatorCurveTrack>())
            {
                if (track == null || String.IsNullOrEmpty(track.component) || String.IsNullOrEmpty(track.property) ||
                    track.property.Contains(".") || !(track.keyframes?.Length > 0))
                    continue;
                var path = String.IsNullOrEmpty(track.path) ? Array.Empty<string>() : track.path.Split('/');
                if (Array.Exists(path, name => name == "" || name == "." || name == "..")) continue;
                if (IsLinearNumericCurve(track.keyframes, duration))
                    curves.Add(new ComponentCurve { path = path, track = track });
            }
            return curves.ToArray();
        }

        static bool IsLinearNumericCurve(CreatorCurveKeyframe[] keys, double duration)
        {
            double previousFrame = double.NegativeInfinity;
            foreach (var key in keys)
            {
                if (key == null || key.kind != "number" || key.numbers?.Length != 1 || double.IsNaN(key.numbers[0]) ||
                    double.IsInfinity(key.numbers[0]) || double.IsNaN(key.frame) || double.IsInfinity(key.frame) ||
                    key.frame < 0 || !(key.frame <= duration + 0.000001) || key.frame <= previousFrame ||
                    (key.hasCurve && key.easing != "linear"))
                    return false;
                previousFrame = key.frame;
            }
            return true;
        }

        static double SampleNumber(CreatorCurveKeyframe[] keys, double time)
        {
            if (time <= keys[0].frame) return keys[0].numbers[0];
            for (int i = 1; i < keys.Length; i++)
            {
                var right = keys[i];
                if (time < right.frame)
                {
                    var left = keys[i - 1];
                    return left.numbers[0] + (right.numbers[0] - left.numbers[0]) * (time - left.frame) / (right.frame - left.frame);
                }
            }
            return keys[keys.Length - 1].numbers[0];
        }
    }
}
