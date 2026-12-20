using System;
using System.Collections;
using UnityEngine;

namespace Game.Presentation
{
    /// <summary>The animations of a view by name. The clips themselves are ordinary AnimationClips on the Animation component.</summary>
    [RequireComponent(typeof(Animation))]
    public sealed class ViewMotion : MonoBehaviour
    {
        [Serializable]
        public sealed class Motion
        {
            public string name;
            public AnimationClip clip;
            public bool playOnEnable;
            [Tooltip("How often it plays; -1 for endless.")]
            public int times = 1;
            public float delay;
            [NonSerialized] public Coroutine running;
        }

        [SerializeField] Motion[] motions = Array.Empty<Motion>();

        void OnEnable()
        {
            foreach (var motion in motions)
                if (motion.playOnEnable) Play(motion.name, motion.times, motion.delay);
        }

        void OnDisable()
        {
            foreach (var motion in motions) motion.running = null;
        }

        public void Play(string name) => Play(name, 1);

        /// <summary>Plays an animation from its beginning and calls <paramref name="finished"/> at its end.</summary>
        public void Play(string name, int times, float delay = 0, Action finished = null)
        {
            var motion = Find(name);
            if (motion == null || !motion.clip || !isActiveAndEnabled) return;
            Stop(name);
            motion.running = StartCoroutine(Run(motion, times, delay, finished));
        }

        /// <summary>Stops an animation where it is.</summary>
        public void Stop(string name)
        {
            var motion = Find(name);
            if (motion?.running == null) return;
            StopCoroutine(motion.running);
            motion.running = null;
            GetComponent<Animation>().Stop(motion.clip.name);
        }

        Motion Find(string name) => Array.Find(motions, entry => entry.name == name);

        IEnumerator Run(Motion motion, int times, float delay, Action finished)
        {
            if (delay > 0) yield return new WaitForSeconds(delay);
            var player = GetComponent<Animation>();
            var state = player[motion.clip.name];
            // Every animation has a layer of its own, so that several can play at once.
            state.layer = Array.IndexOf(motions, motion);
            state.wrapMode = times == 1 ? WrapMode.ClampForever : WrapMode.Loop;
            state.time = 0;
            player.Play(motion.clip.name);
            while (times < 0 || state.enabled && state.time < motion.clip.length * Mathf.Max(1, times)) yield return null;
            // The last frame can fall short of the end; show the end itself before letting go.
            state.wrapMode = WrapMode.ClampForever;
            state.time = motion.clip.length;
            player.Sample();
            player.Stop(motion.clip.name);
            motion.running = null;
            finished?.Invoke();
        }

        // Called by animation events.
        void PlaySound(AnimationEvent data)
        {
            if (data.objectReferenceParameter is AudioClip clip) ButtonStates.PlaySound?.Invoke(clip, data.floatParameter);
        }

        void PlayOther(AnimationEvent data)
        {
            var place = string.IsNullOrEmpty(data.stringParameter) ? Array.Empty<string>() : data.stringParameter.Split('\n');
            var target = place.Length == 2 && place[0].Length > 0 ? transform.Find(place[0]) : transform;
            if (target && target.TryGetComponent(out ViewMotion other)) other.Play(place[^1], Mathf.RoundToInt(data.floatParameter));
        }
    }
}
