using System;
using System.Collections.Generic;
using System.Globalization;
using System.Runtime.CompilerServices;
using System.Threading.Tasks;

namespace Grea.Game.Contracts
{
    public enum WindowState { Error = -3, Closing = -2, Close = -1, Loading = 0, Opening = 1, Dataed = 2, Open = 3 }

    // Single windows form a stack, Upon windows queue on top of them, a Screen window replaces everything.
    public enum WindowViewType { Upon = 0, Single = 1, Screen = 2 }

    // How a modal ends once it has faded out.
    public enum ModalExit { None = 0, Deactivate = 1, Remove = 2, Destroy = 3 }

    // The rules a game's window manager sets: how many Upon windows stay open, how dark modals are, how long fades
    // and delays last. The defaults are those of the Creator client the navigator was taken from.
    public sealed class WindowRules
    {
        public int MaxUponInstances = 3;
        // Modal values are 0..1; nodes take opacity in 0..OpacityRange (255 for Creator nodes).
        public double OpacityRange = 255;
        public double SharedModalOpacity = .75;
        // A window's own modal over another window's own modal is this much lighter.
        public double InstanceModalOverlayScale = .6;
        public double ModalFadeSeconds = 1 / 6.0;
        public string ModalFadeEasing = "quadOut", ModalFadeToEasing = "sineOut";
        // The loading view shows only for loads that last longer than this.
        public int LoadingViewDelayMs = 800;
        // After every window closed, unused assets are released after this.
        public int ReleaseDelayMs = 1800;
        // A window shown in a custom parent loses its modal (the client set it to -1).
        public bool CustomParentDropsModal = true;
    }

    // Event names the navigator emits through IWindowHost.EmitWindowEvent; the project maps them to its own.
    public static class WindowEvents
    {
        public const string Opening = "OpeningWindow", Open = "OpenWindow", Closing = "ClosingWindow", Hide = "HideWindow",
            ManualHide = "ManualHideWindow", AllHidden = "AllWindowsHide";
    }

    // Flags a window registers with.
    public readonly struct WindowOptions
    {
        public WindowOptions(bool useInstanceModal, bool preserveModal, bool pageSoundOnShow, bool pageSoundOnClose)
        {
            UseInstanceModal = useInstanceModal;
            PreserveModal = preserveModal;
            PageSoundOnShow = pageSoundOnShow;
            PageSoundOnClose = pageSoundOnClose;
        }

        public bool UseInstanceModal { get; }
        public bool PreserveModal { get; }
        public bool PageSoundOnShow { get; }
        public bool PageSoundOnClose { get; }
        public static WindowOptions Default => new WindowOptions(false, false, true, true);
    }

    // A scene node the navigator moves, fades or names: a modal, a loading view or a window's root.
    public interface IWindowNode
    {
        object Source { get; }
        bool IsValid { get; }
        bool Active { get; set; }
        double Opacity { get; set; }
        // The parent as the scene reports it; compared by identity with containers and custom parents.
        object Parent { get; set; }
        int ZIndex { get; set; }
        string Name { get; set; }
        void StopAllActions();
        void FadeOpacity(double target, double seconds, string easing, Action done);
        void RemoveFromParent(bool cleanup);
        void Destroy();
    }

    // A loaded window view.
    public interface IWindowView
    {
        object Source { get; }
        // Null when the view has no node.
        IWindowNode Node { get; }
        bool IsOpen { get; set; }
        // withEffect null shows without the effect arguments.
        Task Show(object parent, object data, bool? withEffect);
        Task Hide(bool dispose, bool withEffect, bool toQueue);
        // The view's own close, as a modal tap triggers it.
        void HideFromModal();
        Task SetData(object data);
    }

    // Everything outside window bookkeeping: names, scene, assets, events, analytics and timing.
    public interface IWindowHost
    {
        // The window's name for node names, errors and logs; null for the default "Window<id>".
        string NameOf(int id);
        object Container { get; }
        void AddChild(object parent, IWindowNode node);
        IWindowNode CreateModal(double opacity, Action onClick);
        Task<IWindowView> LoadView(WindowDefinition definition);
        Task<IWindowNode> LoadLoadingView(string path);
        IReadOnlyList<IWindowView> ViewsInContainer();
        void LockStage(object key);
        void UnlockStage(object key);
        void EmitWindowEvent(string name, int windowId);
        void EmitStageChange(int instanceId, int windowId, WindowState state);
        // A named condition other code waits for ("Window_<id>_Open", "Window_<id>_Close", "AllWindowsHide").
        void Signal(string condition);
        void LogPageShow(int id, string name);
        void PlayPageSound(bool show);
        void AfterFrames(int frames, Action action);
        IDisposable Delay(int milliseconds, Action action);
        void ReleaseUnusedAssets();
        // Runs an action after the current synchronous work. A host bridging a source runtime queues it as a
        // promise reaction, keeping the source's order; a host used directly runs it at once.
        void Enqueue(Action job);
        void Log(string message);
        void Error(string message, object error);
        // Converts a failure into the project's error value and back.
        object ErrorValue(Exception error);
        Exception Failure(object errorValue);
        Exception NewFailure(string message);
        // Prefixes the error message with "[window] " unless it already starts with it.
        object PrefixError(object errorValue, string windowName);
        long Now { get; }
    }

    // A registered window: its content, modal, type and current state.
    public sealed class WindowDefinition
    {
        internal WindowDefinition(int id, object content, double? modal, object level, bool modalTouchHide,
            WindowViewType viewType, bool autoDispose, object customParam, WindowOptions options)
        {
            Id = id;
            Content = content;
            Modal = modal;
            Level = level;
            ModalTouchHide = modalTouchHide;
            ViewType = viewType;
            AutoDispose = autoDispose;
            CustomParam = customParam;
            Options = options;
            State = WindowState.Close;
        }

        public int Id { get; set; }
        public object Content { get; set; }
        // Null for an explicit null; NaN when the modal was left undefined; negative for no modal.
        public double? Modal { get; set; }
        public object Level { get; set; }
        public bool ModalTouchHide { get; set; }
        public WindowViewType ViewType { get; set; }
        public bool AutoDispose { get; set; }
        public object CustomParam { get; set; }
        public WindowOptions Options { get; set; }
        public WindowState State { get; set; }
        public IWindowView View { get; set; }
        public object Data { get; set; }
        public object Error { get; set; }
        // A custom parent given when a screen was shown.
        public object Parent { get; set; }

        internal bool ModalMissing => Modal == null || double.IsNaN(Modal.Value);
        internal bool ModalNegative => (Modal ?? 0) < 0;
        internal bool ModalAtLeastZero => (Modal ?? 0) >= 0;
        internal double ModalOpacity(WindowRules rules) => rules.OpacityRange * (Modal ?? 0);
        internal string ModalText => Modal == null ? "null" : double.IsNaN(Modal.Value) ? "undefined" : Modal.Value.ToString("R", CultureInfo.InvariantCulture);
    }

    // One opened (or reusable) instance of a window.
    public sealed class WindowInstance
    {
        internal WindowInstance(int instanceId, WindowDefinition definition, object data, object parent, long createdAt, string name)
        {
            InstanceId = instanceId;
            Definition = definition;
            Data = data;
            Parent = parent;
            CreatedAt = createdAt;
            State = WindowState.Close;
            this.name = name;
        }

        readonly string name;
        public int InstanceId { get; }
        public WindowDefinition Definition { get; }
        public object Data { get; set; }
        public object Parent { get; set; }
        public WindowState State { get; set; }
        public bool Paused { get; set; }
        public IWindowNode InstanceModal { get; set; }
        public IWindowView View { get; set; }
        public long CreatedAt { get; }
        internal string Key => Definition.Id + "_" + InstanceId;

        public string NodeName => name + "_" + InstanceId + "_" + WindowNavigator.StateName(State);

        internal void UpdateNodeName()
        {
            if (View?.Node != null) View.Node.Name = NodeName;
        }
    }

    // Awaiting through the host's job queue keeps a bridged source's order: work after an await runs after the
    // caller's synchronous code, even when the awaited work already finished.
    internal readonly struct JobAwaitable : INotifyCompletion
    {
        readonly Task task;
        readonly Action<Action> enqueue;

        internal JobAwaitable(Action<Action> enqueue, Task task)
        {
            this.enqueue = enqueue;
            this.task = task;
        }

        public JobAwaitable GetAwaiter() => this;
        public bool IsCompleted => false;
        public void GetResult() => task?.GetAwaiter().GetResult();

        public void OnCompleted(Action continuation)
        {
            var queue = enqueue;
            if (task == null) { queue(continuation); return; }
            task.ContinueWith(_ => queue(continuation), TaskContinuationOptions.ExecuteSynchronously);
        }
    }

    internal readonly struct JobAwaitable<T> : INotifyCompletion
    {
        readonly Task<T> task;
        readonly Action<Action> enqueue;

        internal JobAwaitable(Action<Action> enqueue, Task<T> task)
        {
            this.enqueue = enqueue;
            this.task = task;
        }

        public JobAwaitable<T> GetAwaiter() => this;
        public bool IsCompleted => false;
        public T GetResult() => task.GetAwaiter().GetResult();

        public void OnCompleted(Action continuation)
        {
            var queue = enqueue;
            task.ContinueWith(_ => queue(continuation), TaskContinuationOptions.ExecuteSynchronously);
        }
    }

    // Insertion-ordered map with JavaScript Map deletion semantics.
    internal sealed class OrderedInstances
    {
        readonly Dictionary<string, WindowInstance> byKey = new Dictionary<string, WindowInstance>(StringComparer.Ordinal);
        readonly List<string> order = new List<string>();

        internal int Count => byKey.Count;

        internal void Set(string key, WindowInstance value)
        {
            if (!byKey.ContainsKey(key)) order.Add(key);
            byKey[key] = value;
        }

        internal bool Delete(string key)
        {
            if (!byKey.Remove(key)) return false;
            order.Remove(key);
            return true;
        }

        internal WindowInstance Get(string key) => byKey.TryGetValue(key, out var value) ? value : null;

        internal List<KeyValuePair<string, WindowInstance>> Entries()
        {
            var entries = new List<KeyValuePair<string, WindowInstance>>(order.Count);
            foreach (var key in order) entries.Add(new KeyValuePair<string, WindowInstance>(key, byKey[key]));
            return entries;
        }

        internal List<WindowInstance> Values()
        {
            var values = new List<WindowInstance>(order.Count);
            foreach (var key in order) values.Add(byKey[key]);
            return values;
        }
    }
}
