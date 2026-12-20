using System;
using System.Collections;
using UnityEngine;

namespace Ferry.Presentation
{
    // Small movements of the interface, in unscaled time. They run on their target and end with it.
    public sealed class Motion : MonoBehaviour
    {
        Coroutine running;

        public static void Run(Component target, float seconds, Action<float> step, Action done = null)
        {
            if (!target.gameObject.activeInHierarchy) { step(1); done?.Invoke(); return; }
            if (!target.TryGetComponent<Motion>(out var motion)) motion = target.gameObject.AddComponent<Motion>();
            if (motion.running != null) motion.StopCoroutine(motion.running);
            motion.running = motion.StartCoroutine(motion.Play(seconds, step, done));
        }

        IEnumerator Play(float seconds, Action<float> step, Action done)
        {
            for (float time = 0; time < seconds; time += Time.unscaledDeltaTime) { step(time / seconds); yield return null; }
            step(1);
            running = null;
            done?.Invoke();
        }

        void OnDisable() => running = null;

        public static void Pop(RectTransform target, float from = .86f, float seconds = .24f) => Run(target, seconds, t => target.localScale = Vector3.one * Mathf.LerpUnclamped(from, 1, Back(t)));
        public static void Bump(RectTransform target, float size = 1.14f) => Run(target, .22f, t => target.localScale = Vector3.one * Mathf.Lerp(size, 1, Out(t)));

        public static float Out(float t) => 1 - (1 - t) * (1 - t) * (1 - t);
        public static float Back(float t) { t -= 1; return 1 + t * t * (2.4f * t + 1.4f); }
    }
}
