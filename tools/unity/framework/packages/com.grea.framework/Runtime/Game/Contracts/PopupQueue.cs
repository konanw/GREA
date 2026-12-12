using System;
using System.Threading.Tasks;

namespace Grea.Game.Contracts
{
    // Optional hooks for a popup window: whether it may still open when its turn comes, and what runs after it opens
    // and after it closes. A popup that may open over other windows sets AllowOverlap.
    public sealed class PopupOptions
    {
        public Func<bool> Check;
        public Func<Task> OnOpen, OnClose;
        public string Name = "";
        public bool AllowOverlap;
    }

    // Popups and presentations (rewards, notices) queue as tasks and run one at a time, by priority, only while
    // nothing else needs the player: no window is open or closing (unless the popup allows overlap) and the project's
    // own Blocked check (a guide step, a reconnect, a scene change) does not hold. A name already queued or running
    // is not added twice. A popup window's task ends when the window closes.
    public sealed class PopupQueue
    {
        readonly TaskQueue queue;
        readonly WindowNavigator windows;

        public PopupQueue(TaskQueue queue, WindowNavigator windows, Func<bool> blocked = null)
        {
            this.queue = queue ?? throw new ArgumentNullException(nameof(queue));
            this.windows = windows ?? throw new ArgumentNullException(nameof(windows));
            Blocked = blocked;
        }

        public Func<bool> Blocked { get; set; }

        public bool CanShow(bool allowOverlap = false) => (allowOverlap || !windows.HasActiveOrClosingWindow) && !(Blocked?.Invoke() ?? false);

        // A window as a popup; null when a popup of the same name is already queued.
        public IQueuedTask AddWindow(int windowId, object data, double priority, PopupOptions options = null)
        {
            options ??= new PopupOptions();
            string name = "popup_" + windowId + (string.IsNullOrEmpty(options.Name) ? "" : "_" + options.Name);
            if (queue.Has(name)) return null;
            var task = new PopupTask(name, priority, () => CanShow(options.AllowOverlap), () => ShowAndWait(windowId, data, options));
            queue.Add(task);
            return task;
        }

        // Any presentation as a popup: show runs when its turn comes, if condition (when given) and CanShow hold
        // then and still hold when it starts.
        public IQueuedTask AddTask(string name, double priority, Func<bool> condition, Func<Task> show)
        {
            if (string.IsNullOrEmpty(name)) throw new ArgumentException("A popup task needs a name", nameof(name));
            if (queue.Has(name)) return null;
            var task = new PopupTask(name, priority, () => CanShow() && (condition == null || condition()), async () =>
            {
                if (condition != null && !condition()) return;
                if (!CanShow()) return;
                if (show != null) await show();
            });
            queue.Add(task);
            return task;
        }

        async Task ShowAndWait(int windowId, object data, PopupOptions options)
        {
            if (options.Check != null && !options.Check()) return;
            var shown = await windows.AddView(windowId, data);
            if (options.OnOpen != null) await options.OnOpen();
            if (shown == null) throw new InvalidOperationException("Popup window " + windowId + " is not registered");
            await windows.WaitClose(windowId);
            if (options.OnClose != null) await options.OnClose();
        }

        sealed class PopupTask : IQueuedTask
        {
            readonly Func<bool> check;
            readonly Func<Task> run;
            public PopupTask(string name, double priority, Func<bool> check, Func<Task> run) { Name = name; Priority = priority; this.check = check; this.run = run; }
            public string Name { get; }
            public double Priority { get; }
            public bool IsAborted { get; set; }
            public bool Check() => check();
            public void OnUpdate() { }
            public Task Execute() => run();
        }
    }
}
