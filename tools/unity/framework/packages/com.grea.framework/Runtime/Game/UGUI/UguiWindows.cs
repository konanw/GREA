using System;
using System.Collections;
using System.Collections.Generic;
using System.Threading.Tasks;
using Grea.Game.Contracts;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace Grea.Game.UGUI
{
    // A uGUI object as the WindowNavigator moves it: active state, a CanvasGroup's alpha (opacity in 0..range), the
    // parent Transform, and an order the container's layer sorts siblings by. Fades run on the object itself.
    public sealed class UguiWindowNode : IWindowNode
    {
        readonly GameObject target;
        readonly CanvasGroup group;
        readonly double range;
        int zIndex;

        public UguiWindowNode(GameObject target, double opacityRange = 1)
        {
            this.target = target ? target : throw new ArgumentNullException(nameof(target));
            range = opacityRange > 0 ? opacityRange : 1;
            // Not `??`: a missing component is a Unity fake null, which `??` does not treat as null.
            if (!target.TryGetComponent(out group)) group = target.AddComponent<CanvasGroup>();
        }

        public GameObject GameObject => target;
        public object Source => target;
        public bool IsValid => target;
        public bool Active { get => target && target.activeSelf; set { if (target) target.SetActive(value); } }

        public double Opacity
        {
            get => group ? group.alpha * range : 0;
            set { if (group) group.alpha = Mathf.Clamp01((float)(value / range)); }
        }

        // The parent Transform (compared by identity with the window container).
        public object Parent
        {
            get => target && target.transform.parent ? target.transform.parent : null;
            set
            {
                if (!target) return;
                var parent = value as Transform ?? (value as Component)?.transform ?? (value as GameObject)?.transform;
                if (target.transform.parent != parent)
                {
                    // A node that joins a container goes above what is there: the navigator counts its children from the bottom.
                    zIndex = UguiWindowLayer.Above(parent);
                    target.transform.SetParent(parent, false);
                }
                UguiWindowLayer.Sort(parent);
            }
        }

        public int ZIndex
        {
            get => zIndex;
            set
            {
                zIndex = value;
                if (target) UguiWindowLayer.Sort(target.transform.parent);
            }
        }

        public string Name { get => target ? target.name : null; set { if (target) target.name = value; } }

        public void StopAllActions()
        {
            if (target && target.TryGetComponent<UguiFade>(out var fade)) fade.Stop();
        }

        public void FadeOpacity(double opacity, double seconds, string easing, Action done)
        {
            if (!target) { done?.Invoke(); return; }
            if (!target.TryGetComponent<UguiFade>(out var fade)) fade = target.AddComponent<UguiFade>();
            fade.Run(group, Mathf.Clamp01((float)(opacity / range)), (float)seconds, easing, done);
        }

        public void RemoveFromParent(bool cleanup)
        {
            if (target) target.transform.SetParent(null, false);
        }

        public void Destroy()
        {
            if (target) UnityEngine.Object.Destroy(target);
        }

        internal static int OrderOf(Transform child) => UguiWindowLayer.Nodes.TryGetValue(child, out var node) ? node.zIndex : 0;
        internal void Register() { if (target) UguiWindowLayer.Nodes[target.transform] = this; }
    }

    // Orders a container's children by their window nodes' ZIndex (stable for equal values), as the navigator
    // stacks windows and modals.
    public static class UguiWindowLayer
    {
        internal static readonly Dictionary<Transform, UguiWindowNode> Nodes = new Dictionary<Transform, UguiWindowNode>();

        public static UguiWindowNode Node(GameObject target, double opacityRange = 1)
        {
            if (target && Nodes.TryGetValue(target.transform, out var existing) && existing.IsValid) return existing;
            var node = new UguiWindowNode(target, opacityRange);
            node.Register();
            return node;
        }

        internal static int Above(Transform parent)
        {
            int highest = -1;
            if (parent) foreach (Transform child in parent) highest = Math.Max(highest, UguiWindowNode.OrderOf(child));
            return highest + 1;
        }

        public static void Sort(Transform parent)
        {
            if (!parent) return;
            var children = new List<Transform>();
            foreach (Transform child in parent) children.Add(child);
            var ordered = new List<KeyValuePair<int, Transform>>();
            for (int i = 0; i < children.Count; i++) ordered.Add(new KeyValuePair<int, Transform>(i, children[i]));
            ordered.Sort((a, b) =>
            {
                int byZ = UguiWindowNode.OrderOf(a.Value).CompareTo(UguiWindowNode.OrderOf(b.Value));
                return byZ != 0 ? byZ : a.Key.CompareTo(b.Key);
            });
            for (int i = 0; i < ordered.Count; i++) ordered[i].Value.SetSiblingIndex(i);
        }
    }

    // A fade of a CanvasGroup's alpha in unscaled time; a new fade or Stop replaces the running one.
    public sealed class UguiFade : MonoBehaviour
    {
        Coroutine running;

        public void Run(CanvasGroup group, float target, float seconds, string easing, Action done)
        {
            Stop();
            if (!isActiveAndEnabled || seconds <= 0)
            {
                if (group) group.alpha = target;
                done?.Invoke();
                return;
            }
            running = StartCoroutine(Fade(group, target, seconds, easing, done));
        }

        public void Stop()
        {
            if (running != null) StopCoroutine(running);
            running = null;
        }

        IEnumerator Fade(CanvasGroup group, float target, float seconds, string easing, Action done)
        {
            float from = group ? group.alpha : target, time = 0;
            while (time < seconds && group)
            {
                time += Time.unscaledDeltaTime;
                float t = Mathf.Clamp01(time / seconds);
                group.alpha = Mathf.LerpUnclamped(from, target, Ease(easing, t));
                yield return null;
            }
            if (group) group.alpha = target;
            running = null;
            done?.Invoke();
        }

        static float Ease(string easing, float t) => easing switch
        {
            "quadOut" => 1 - (1 - t) * (1 - t),
            "sineOut" => Mathf.Sin(t * Mathf.PI / 2),
            _ => t,
        };
    }

    // A window view on a uGUI object. Showing puts it under the parent and reports its data ready on the next frame,
    // after the navigator's own step; hiding reports it closed the same way and, when disposed, destroys it.
    // Subclasses fill OnShow, OnData and OnHide.
    public class UguiWindowView : MonoBehaviour, IWindowView
    {
        public WindowNavigator Navigator { get; set; }
        public int WindowId { get; set; }
        public object Data { get; private set; }

        UguiWindowNode node;
        UguiWindowNode RootNode => node ??= UguiWindowLayer.Node(gameObject);

        public object Source => this;
        public IWindowNode Node => RootNode;
        public bool IsOpen { get; set; }

        public Task Show(object parent, object data, bool? withEffect)
        {
            RootNode.Parent = parent;
            gameObject.SetActive(true);
            IsOpen = true;
            Data = data;
            OnShow(data);
            return Later(() => Navigator?.ChangeViewStateByInstance(this, RootNode.Source, WindowId, WindowState.Dataed));
        }

        public Task Hide(bool dispose, bool withEffect, bool toQueue)
        {
            IsOpen = false;
            OnHide();
            gameObject.SetActive(false);
            return Later(() =>
            {
                Navigator?.ChangeViewStateByInstance(this, RootNode.Source, WindowId, WindowState.Close);
                if (dispose && this) Destroy(gameObject);
            });
        }

        public void HideFromModal() => _ = Navigator?.HideView(WindowId);

        public Task SetData(object data)
        {
            Data = data;
            OnData(data);
            return Task.CompletedTask;
        }

        protected virtual void OnShow(object data) { }
        protected virtual void OnData(object data) { }
        protected virtual void OnHide() { }

        // Runs a step on the next frame, on the frame runner (a view may deactivate itself meanwhile).
        static Task Later(Action step)
        {
            var done = new TaskCompletionSource<bool>();
            UguiFrames.Next(() => { step(); done.TrySetResult(true); });
            return done.Task;
        }
    }

    // Runs actions on later frames and after delays, from one hidden object that lives across scenes.
    public sealed class UguiFrames : MonoBehaviour
    {
        static UguiFrames instance;
        readonly List<KeyValuePair<int, Action>> frames = new List<KeyValuePair<int, Action>>();
        readonly List<Timer> timers = new List<Timer>();

        sealed class Timer : IDisposable
        {
            public float At; public Action Action; public bool Cancelled;
            public void Dispose() => Cancelled = true;
        }

        static UguiFrames Instance
        {
            get
            {
                if (instance) return instance;
                var host = new GameObject("Grea window frames") { hideFlags = HideFlags.HideAndDontSave };
                if (Application.isPlaying) DontDestroyOnLoad(host);
                return instance = host.AddComponent<UguiFrames>();
            }
        }

        public static void Next(Action action) => After(1, action);

        public static void After(int frameCount, Action action) => Instance.frames.Add(new KeyValuePair<int, Action>(Time.frameCount + Math.Max(1, frameCount), action));

        public static IDisposable Delay(int milliseconds, Action action)
        {
            var timer = new Timer { At = Time.unscaledTime + milliseconds / 1000f, Action = action };
            Instance.timers.Add(timer);
            return timer;
        }

        void Update()
        {
            int now = Time.frameCount;
            var due = frames.FindAll(f => f.Key <= now);
            frames.RemoveAll(f => f.Key <= now);
            foreach (var entry in due) Run(entry.Value);
            float time = Time.unscaledTime;
            var ready = timers.FindAll(t => t.At <= time);
            timers.RemoveAll(t => t.At <= time);
            foreach (var timer in ready) if (!timer.Cancelled) Run(timer.Action);
        }

        static void Run(Action action)
        {
            try { action(); }
            catch (Exception error) { Debug.LogException(error); }
        }
    }

    // The scene side of IWindowHost on uGUI: the container, full-screen modals that report taps, frames and timers,
    // logging and error values. The project supplies window names, views and its events by overriding.
    public abstract class UguiWindowHost : IWindowHost
    {
        readonly RectTransform container;

        protected UguiWindowHost(RectTransform container)
        {
            this.container = container ? container : throw new ArgumentNullException(nameof(container));
        }

        public object Container => container;
        public long Now => (long)(Time.realtimeSinceStartupAsDouble * 1000);

        public virtual string NameOf(int id) => null;
        public abstract Task<IWindowView> LoadView(WindowDefinition definition);
        public virtual Task<IWindowNode> LoadLoadingView(string path) => Task.FromResult<IWindowNode>(null);

        public void AddChild(object parent, IWindowNode node) => node.Parent = parent;

        // A full-screen black image under the window that blocks input and reports taps.
        public IWindowNode CreateModal(double opacity, Action onClick)
        {
            var modal = new GameObject("Modal", typeof(RectTransform), typeof(Image), typeof(Button));
            var rect = (RectTransform)modal.transform;
            rect.SetParent(container, false);
            rect.anchorMin = Vector2.zero;
            rect.anchorMax = Vector2.one;
            rect.offsetMin = rect.offsetMax = Vector2.zero;
            var image = modal.GetComponent<Image>();
            image.color = Color.black;
            var button = modal.GetComponent<Button>();
            button.transition = Selectable.Transition.None;
            if (onClick != null) button.onClick.AddListener(() => onClick());
            return UguiWindowLayer.Node(modal, OpacityRange);
        }

        // The range the navigator's opacities use (WindowRules.OpacityRange).
        protected virtual double OpacityRange => 255;

        public IReadOnlyList<IWindowView> ViewsInContainer()
        {
            var views = new List<IWindowView>();
            foreach (Transform child in container)
                if (child.TryGetComponent<UguiWindowView>(out var view)) views.Add(view);
            return views;
        }

        public virtual void LockStage(object key) { }
        public virtual void UnlockStage(object key) { }
        public virtual void EmitWindowEvent(string name, int windowId) { }
        public virtual void EmitStageChange(int instanceId, int windowId, WindowState state) { }
        public virtual void Signal(string condition) { }
        public virtual void LogPageShow(int id, string name) { }
        public virtual void PlayPageSound(bool show) { }
        public virtual void ReleaseUnusedAssets() => Resources.UnloadUnusedAssets();

        public void AfterFrames(int frames, Action action) => UguiFrames.After(frames, action);
        public IDisposable Delay(int milliseconds, Action action) => UguiFrames.Delay(milliseconds, action);
        // Used directly (not bridging a source runtime): the job runs at once.
        public virtual void Enqueue(Action job) => job();

        public virtual void Log(string message) => Debug.Log(message);
        public virtual void Error(string message, object error) => Debug.LogError(message + (error == null ? "" : ": " + error));
        public object ErrorValue(Exception error) => error.Message;
        public Exception Failure(object errorValue) => new InvalidOperationException(errorValue?.ToString());
        public Exception NewFailure(string message) => new InvalidOperationException(message);
        public object PrefixError(object errorValue, string windowName)
        {
            string text = errorValue?.ToString() ?? "";
            string prefix = "[" + windowName + "] ";
            return text.StartsWith(prefix, StringComparison.Ordinal) ? text : prefix + text;
        }
    }
}
