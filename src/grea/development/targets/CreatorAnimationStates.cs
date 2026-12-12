using System;
using System.Collections.Generic;

namespace Grea
{
    // Source-engine animation playback (cc.Animation / cc.AnimationState) without the engine: named states, wrap
    // modes, repeat counts, delays, play ranges, the 3.x cross fade, and the play / stop / pause / resume /
    // lastframe / finished events. The owner advances it once per frame (Tick) and applies the poses it hands to
    // the sampler. Behaviour follows the source runtime; `Creator3` selects the 3.x component methods.
    public enum CreatorAnimationEvent { Play, Stop, Pause, Resume, LastFrame, Finished }

    public static class CreatorWrapMode
    {
        public const int Default = 0, Normal = 1, Loop = 2, PingPong = 22, Reverse = 36, LoopReverse = 38,
            PingPongReverse = 54;
    }

    public struct CreatorWrappedInfo
    {
        public double Time, Ratio, Iterations;
        public int Direction;
        public bool Stopped;
    }

    // A clip as the playback sees it: name, length, default speed and wrap mode; Native carries the owner's data.
    public sealed class CreatorAnimationClip
    {
        public string Name;
        public double Duration;
        public double Speed = 1;
        public int WrapMode = CreatorWrapMode.Normal;
        public object Native;
    }

    public readonly struct CreatorAnimationPose
    {
        public readonly CreatorAnimationState State;
        public readonly double Time;
        public readonly double Weight;

        public CreatorAnimationPose(CreatorAnimationState state, double time, double weight)
        {
            State = state; Time = time; Weight = weight;
        }
    }

    public sealed class CreatorAnimationState
    {
        readonly CreatorAnimationStates owner;
        int wrapMode;
        double delay;
        bool hasRange;
        double rangeMin, rangeMax;
        internal double delayTime;
        internal bool firstFrame, stepOnce;

        public CreatorAnimationClip Clip { get; }
        public string Name { get; }
        public double Duration { get; }
        public double Speed { get; set; }
        public double Time { get; set; }
        public double Weight { get; set; } = 1;
        public double RepeatCount { get; set; }
        public bool IsPlaying { get; private set; }
        public bool IsPaused { get; private set; }

        internal CreatorAnimationState(CreatorAnimationStates owner, CreatorAnimationClip clip, string name)
        {
            this.owner = owner;
            Clip = clip;
            Name = String.IsNullOrEmpty(name) ? clip.Name : name;
            Duration = clip.Duration;
            Speed = clip.Speed;
            WrapMode = clip.WrapMode != 0 ? clip.WrapMode : CreatorWrapMode.Normal;
            Delay = 0;
        }

        public int WrapMode
        {
            get => wrapMode;
            set { wrapMode = value; Time = 0; RepeatCount = (value & 2) != 0 ? double.PositiveInfinity : 1; }
        }

        public double Delay
        {
            get => delay;
            set { delay = value; delayTime = value; }
        }

        public double Ratio => Wrapped(Time).Ratio;
        public double Current => Wrapped(Time).Time;
        public double Length => Duration;
        public bool IsMotionless => !IsPlaying || IsPaused;
        public double RangeMin => hasRange ? rangeMin : 0;
        public double RangeMax => hasRange ? rangeMax : Duration;

        public void SetPlaybackRange(double min, double max)
        {
            if (max < min) throw new ArgumentOutOfRangeException(nameof(max), "Invalid AnimationState playbackRange");
            rangeMin = Math.Max(0, min);
            rangeMax = Math.Min(Duration, max);
            hasRange = true;
            SetTime(0);
        }

        public CreatorWrappedInfo Wrapped(double time)
        {
            double start = hasRange ? rangeMin : 0;
            double length = hasRange ? rangeMax - start : Duration;
            double offset = time - start;
            double iterations = length != 0 ? Math.Abs(offset) / length : 0;
            bool stopped = length != 0 ? iterations >= RepeatCount : !double.IsInfinity(RepeatCount) && !double.IsNaN(RepeatCount);
            if (stopped && length != 0)
            {
                iterations = RepeatCount;
                double fraction = iterations % 1;
                offset = (fraction != 0 && !double.IsNaN(fraction) ? fraction : 1) * length * (offset > 0 ? 1 : -1);
            }
            double phase = length != 0 ? offset % length : 0;
            if (offset > 0 && phase == 0) phase = length;
            if (phase < 0) phase += length;
            double cycles = Math.Max(0, Math.Ceiling(iterations) - 1);
            bool reverse = ((wrapMode & 32) != 0) != ((wrapMode & 16) != 0 && cycles % 2 == 1);
            if (reverse) phase = length - phase;
            var info = new CreatorWrappedInfo { Time = start + phase };
            info.Ratio = Duration != 0 ? info.Time / Duration : 0;
            info.Direction = (reverse ? -1 : 1) * (Speed < 0 ? -1 : 1);
            info.Stopped = stopped;
            info.Iterations = iterations;
            return info;
        }

        public void SetTime(double time) { firstFrame = true; Time = time; }

        public CreatorWrappedInfo Sample()
        {
            owner.Pose(new List<CreatorAnimationState> { this });
            return Wrapped(Time);
        }

        public void Play()
        {
            if (IsPlaying) { if (IsPaused) Resume(); return; }
            SetTime(hasRange ? rangeMin : 0);
            delayTime = delay;
            IsPlaying = true;
            IsPaused = false;
            owner.Notify(this, CreatorAnimationEvent.Play);
        }

        public void Stop()
        {
            if (!IsPlaying) return;
            IsPlaying = false;
            IsPaused = false;
            owner.Notify(this, CreatorAnimationEvent.Stop);
        }

        public void Pause()
        {
            if (IsPlaying && !IsPaused) { IsPaused = true; owner.Notify(this, CreatorAnimationEvent.Pause); }
        }

        public void Resume()
        {
            if (IsPlaying && IsPaused) { IsPaused = false; owner.Notify(this, CreatorAnimationEvent.Resume); }
        }

        public void Step() { Play(); Pause(); stepOnce = true; }

        internal bool Advance(double dt)
        {
            if (delayTime > 0) { delayTime -= dt; if (delayTime > 0) return false; }
            var before = Wrapped(Time);
            if (!firstFrame || stepOnce) Time += dt * Speed;
            firstFrame = false;
            stepOnce = false;
            var after = Wrapped(Time);
            if (RepeatCount > 1 && Math.Floor(before.Iterations) != Math.Floor(after.Iterations))
                owner.Notify(this, CreatorAnimationEvent.LastFrame);
            return true;
        }

        internal void Finish()
        {
            if (!Wrapped(Time).Stopped) return;
            Stop();
            owner.Notify(this, CreatorAnimationEvent.Finished);
        }
    }

    public sealed class CreatorAnimationStates
    {
        readonly List<CreatorAnimationState> order = new List<CreatorAnimationState>();
        readonly Dictionary<string, CreatorAnimationState> byName = new Dictionary<string, CreatorAnimationState>();
        readonly List<KeyValuePair<CreatorAnimationEvent, CreatorAnimationState>> pending =
            new List<KeyValuePair<CreatorAnimationEvent, CreatorAnimationState>>();
        readonly List<CreatorAnimationClip> clips;
        readonly Action<IReadOnlyList<CreatorAnimationPose>> sampler;
        readonly Action<bool> setEnabled;
        readonly Func<bool> canPrime;
        CreatorAnimationClip defaultClip;
        bool didInit, hasBeenPlayed, fadePaused;
        Action<double> advanceFade;

        public bool Creator3 { get; }
        public CreatorAnimationClip CurrentClip { get; set; }
        public event Action<CreatorAnimationEvent, CreatorAnimationState> Events;

        // sampler applies the poses; setEnabled is the owner's enabled flag (2.x play/pause/resume switch it).
        public CreatorAnimationStates(bool creator3, IEnumerable<CreatorAnimationClip> clips,
                                      CreatorAnimationClip defaultClip,
                                      Action<IReadOnlyList<CreatorAnimationPose>> sampler, Action<bool> setEnabled = null,
                                      Func<bool> canPrime = null)
        {
            Creator3 = creator3;
            this.clips = new List<CreatorAnimationClip>(clips ?? Array.Empty<CreatorAnimationClip>());
            this.defaultClip = defaultClip;
            this.sampler = sampler;
            this.setEnabled = setEnabled;
            this.canPrime = canPrime;
        }

        public IReadOnlyList<CreatorAnimationClip> Clips => clips;
        public IReadOnlyList<CreatorAnimationState> States { get { Init(); return order; } }
        public IReadOnlyList<CreatorAnimationState> Registered => order;
        public bool IsPlaying => Playing().Count > 0;

        public CreatorAnimationClip DefaultClip
        {
            get => defaultClip;
            set
            {
                // 2.x keeps the default clip read-only; 3.x adds a new default clip as a state.
                if (!Creator3) return;
                defaultClip = value;
                if (value != null && !clips.Contains(value)) AddClip(value);
            }
        }

        void Init()
        {
            if (didInit) return;
            didInit = true;
            order.Clear();
            byName.Clear();
            foreach (var clip in clips) if (clip != null) Register(clip, null);
            if (defaultClip != null && !byName.ContainsKey(defaultClip.Name)) Register(defaultClip, null);
        }

        CreatorAnimationState Register(CreatorAnimationClip clip, string name)
        {
            name = String.IsNullOrEmpty(name) ? clip.Name : name;
            var state = new CreatorAnimationState(this, clip, name);
            if (byName.TryGetValue(name, out var previous))
            {
                previous.Stop();
                order[order.IndexOf(previous)] = state;
            }
            else order.Add(state);
            byName[name] = state;
            return state;
        }

        void Forget(CreatorAnimationState state)
        {
            byName.Remove(state.Name);
            order.Remove(state);
        }

        internal void Notify(CreatorAnimationState state, CreatorAnimationEvent type)
        {
            pending.Add(new KeyValuePair<CreatorAnimationEvent, CreatorAnimationState>(type, state));
        }

        internal void Pose(List<CreatorAnimationState> states)
        {
            if (states.Count == 0 || sampler == null) return;
            var poses = new List<CreatorAnimationPose>(states.Count);
            foreach (var s in states) poses.Add(new CreatorAnimationPose(s, s.Wrapped(s.Time).Time, s.Weight));
            sampler(poses);
        }

        public List<CreatorAnimationState> Playing()
        {
            var result = new List<CreatorAnimationState>();
            if (!didInit) return result;
            foreach (var s in order) if (s.IsPlaying) result.Add(s);
            return result;
        }

        public CreatorAnimationState GetAnimationState(string name)
        {
            Init();
            return name != null && byName.TryGetValue(name, out var state) ? state : null;
        }

        public bool HasAnimationState(string name) => GetAnimationState(name) != null;

        // ---------------------------------------------------------------- per frame

        // Advance every playing state by dt seconds, apply the poses, then raise the queued events.
        public void Tick(double dt)
        {
            if (Playing().Count > 0)
            {
                advanceFade?.Invoke(dt);
                var sampling = new List<CreatorAnimationState>();
                var advanced = new List<CreatorAnimationState>();
                foreach (var s in Playing())
                {
                    if (s.IsPaused && !s.stepOnce) { if (!(s.delayTime > 0)) sampling.Add(s); continue; }
                    if (s.Advance(dt)) { sampling.Add(s); advanced.Add(s); }
                }
                Pose(sampling);
                foreach (var s in advanced) s.Finish();
            }
            Flush();
        }

        public void Flush()
        {
            if (pending.Count == 0) return;
            var events = pending.ToArray();
            pending.Clear();
            foreach (var e in events) Events?.Invoke(e.Key, e.Value);
        }

        // The component's start: play the default clip when it plays on load.
        public void Start(bool playOnLoad)
        {
            if (!playOnLoad || defaultClip == null) return;
            if (Creator3 ? !hasBeenPlayed : !(didInit && IsPlaying)) Play();
        }

        // The component was disabled (paused) or enabled again.
        public void Suspend(bool paused)
        {
            if (Creator3) { if (paused) Pause(); else Resume(); return; }
            if (!didInit) return;
            foreach (var s in Playing()) { if (paused) s.Pause(); else s.Resume(); }
        }

        public void Destroy()
        {
            if (didInit) Stop();
            pending.Clear();
        }

        // ---------------------------------------------------------------- component methods

        CreatorAnimationState BeginAdditive(string name, double? time)
        {
            Init();
            var state = GetAnimationState(name ?? defaultClip?.Name);
            if (state == null) return null;
            setEnabled?.Invoke(true);
            if (state.IsPaused) state.Resume();
            else
            {
                if (state.IsPlaying) state.Stop();
                state.Play();
                if (time.HasValue) state.SetTime(time.Value);
            }
            CurrentClip = state.Clip;
            return state;
        }

        CreatorAnimationState Prime(CreatorAnimationState state)
        {
            // The 2.x animation manager still samples at this time on the first tick.
            // Preview the pose now without advancing time, dispatching events or consuming that tick.
            if (!Creator3 && state != null && state.firstFrame && state.delayTime <= 0 && canPrime?.Invoke() == true)
                state.Sample();
            return state;
        }

        public CreatorAnimationState PlayAdditive(string name = null, double? time = null)
            => Prime(BeginAdditive(name, time));

        public CreatorAnimationState Play(string name = null, double? time = null)
        {
            if (Creator3)
            {
                hasBeenPlayed = true;
                if (name != null || defaultClip != null) CrossFade(name ?? defaultClip.Name, 0);
                return GetAnimationState(name ?? defaultClip?.Name);
            }
            var state = BeginAdditive(name, time);
            foreach (var s in Playing()) if (s != state) s.Stop();
            return Prime(state);
        }

        public void CrossFade(string name, double? duration = null)
        {
            hasBeenPlayed = true;
            var to = GetAnimationState(name);
            if (to == null) return;
            var current = Playing();
            double length = current.Count > 0 ? (duration.HasValue ? Math.Max(0, duration.Value) : 0.3) : 0;
            if (!to.IsPlaying || length == 0) { if (to.IsPlaying) to.Stop(); to.Play(); }
            if (length == 0)
            {
                foreach (var s in current) if (s != to) s.Stop();
                to.Weight = 1;
                advanceFade = null;
                return;
            }
            if (!current.Contains(to)) { to.Weight = 0; current.Add(to); }
            var weights = current.ConvertAll(s => s.Weight);
            double elapsed = 0;
            advanceFade = dt =>
            {
                if (fadePaused) return;
                elapsed += dt;
                double ratio = Math.Min(1, elapsed / length);
                for (int i = 0; i < current.Count; i++)
                {
                    var s = current[i];
                    s.Weight = weights[i] * (1 - ratio) + (s == to ? ratio : 0);
                    if (ratio == 1 && s != to) s.Stop();
                }
                if (ratio == 1) advanceFade = null;
            };
        }

        public void Stop(string name = null)
        {
            if (Creator3 && name == null)
            {
                advanceFade = null;
                fadePaused = false;
                foreach (var s in Playing()) s.Stop();
                return;
            }
            if (!didInit) return;
            if (name != null) GetAnimationState(name)?.Stop();
            else foreach (var s in Playing()) s.Stop();
        }

        public void Pause(string name = null)
        {
            if (Creator3 && name == null) { fadePaused = true; foreach (var s in Playing()) s.Pause(); return; }
            if (!didInit) return;
            if (name != null) { GetAnimationState(name)?.Pause(); return; }
            setEnabled?.Invoke(false);
            foreach (var s in Playing()) s.Pause();
        }

        public void Resume(string name = null)
        {
            if (Creator3 && name == null) { fadePaused = false; foreach (var s in Playing()) s.Resume(); return; }
            if (!didInit) return;
            if (name != null) { GetAnimationState(name)?.Resume(); return; }
            setEnabled?.Invoke(true);
            foreach (var s in Playing()) s.Resume();
        }

        public void SetCurrentTime(double time, string name = null)
        {
            Init();
            if (name != null)
            {
                var state = GetAnimationState(name);
                if (state != null) { state.SetTime(time); state.Sample(); }
                return;
            }
            foreach (var s in Playing()) { s.SetTime(time); s.Sample(); }
        }

        public void Sample(string name = null)
        {
            Init();
            if (name != null) { GetAnimationState(name)?.Sample(); return; }
            Pose(Playing());
        }

        public CreatorAnimationState CreateState(CreatorAnimationClip clip, string name = null)
        {
            Init();
            return Register(clip, name);
        }

        public void RemoveState(string name)
        {
            Init();
            var state = GetAnimationState(name);
            if (state == null) return;
            state.Stop();
            Forget(state);
        }

        public CreatorAnimationState AddClip(CreatorAnimationClip clip, string name = null)
        {
            if (clip == null) return null;
            Init();
            if (!clips.Contains(clip)) clips.Add(clip);
            if (Creator3) return Register(clip, name);
            if (byName.TryGetValue(String.IsNullOrEmpty(name) ? clip.Name : name, out var old))
            {
                if (old.Clip == clip) return old;
                clips.Remove(old.Clip);
            }
            return Register(clip, name);
        }

        public void RemoveClip(CreatorAnimationClip clip, bool force = false)
        {
            Init();
            if (clip == null) return;
            if (defaultClip == clip) { if (!force) return; defaultClip = null; }
            foreach (var s in order)
            {
                if (s.Clip != clip) continue;
                if (s.IsPlaying && !force) return;
                s.Stop();
                Forget(s);
                break;
            }
            clips.RemoveAll(c => c == clip);
        }

        // 3.x `clips` setter: replaces every state.
        public void SetClips(IEnumerable<CreatorAnimationClip> value)
        {
            Init();
            Stop();
            order.Clear();
            byName.Clear();
            clips.Clear();
            clips.AddRange(value ?? Array.Empty<CreatorAnimationClip>());
            foreach (var clip in clips) if (clip != null) Register(clip, null);
            if (!clips.Contains(defaultClip)) defaultClip = null;
        }
    }
}
