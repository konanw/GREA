using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using Grea.Game.Contracts;
using NUnit.Framework;

namespace Grea.Game.Tests
{
    public sealed class WindowNavigatorTests
    {
        sealed class Node : IWindowNode
        {
            public string Label;
            public object Source => this;
            public bool IsValid { get; set; } = true;
            public bool Active { get; set; } = true;
            public double Opacity { get; set; }
            public object Parent { get; set; }
            public int ZIndex { get; set; }
            public string Name { get; set; }
            public void StopAllActions() { }
            public void FadeOpacity(double target, double seconds, string easing, Action done) { Opacity = target; done(); }
            public void RemoveFromParent(bool cleanup) => Parent = null;
            public void Destroy() => IsValid = false;
        }

        // A view reports its state as a window view does, after the navigator's own step: data ready when shown,
        // closed when hidden.
        sealed class View : IWindowView
        {
            public Host Host; public int Id;
            public readonly Node Root = new Node();
            public object Source => this;
            public IWindowNode Node => Root;
            public bool IsOpen { get; set; }
            public int Shows;
            public Task Show(object parent, object data, bool? withEffect)
            {
                Shows++;
                Root.Parent = parent;
                Root.Active = true;
                IsOpen = true;
                return Host.Later(() => Host.Navigator.ChangeViewStateByInstance(this, Root, Id, WindowState.Dataed));
            }
            public Task Hide(bool dispose, bool withEffect, bool toQueue)
            {
                IsOpen = false;
                Root.Parent = null;
                return Host.Later(() => Host.Navigator.ChangeViewStateByInstance(this, Root, Id, WindowState.Close));
            }
            public void HideFromModal() => Hide(false, true, false);
            public Task SetData(object data) => Task.CompletedTask;
        }

        sealed class Host : IWindowHost
        {
            public WindowNavigator Navigator;
            public readonly object Root = "container";
            public readonly List<View> Views = new List<View>();
            public readonly List<string> Events = new List<string>();
            public readonly HashSet<int> Failing = new HashSet<int>();
            readonly Queue<Action> jobs = new Queue<Action>();
            readonly List<Cancel> timers = new List<Cancel>();
            public sealed class Cancel : IDisposable { public Action Action; public bool Cancelled; public void Dispose() => Cancelled = true; }
            public int Released;
            public string NameOf(int id) => "W" + id;
            public object Container => Root;
            public void AddChild(object parent, IWindowNode node) => node.Parent = parent;
            public IWindowNode CreateModal(double opacity, Action onClick) => new Node { Label = "modal", Active = false };
            public Task<IWindowView> LoadView(WindowDefinition definition)
            {
                if (Failing.Contains(definition.Id)) return Task.FromResult<IWindowView>(null);
                var view = new View { Host = this, Id = definition.Id };
                Views.Add(view);
                return Task.FromResult<IWindowView>(view);
            }
            public Task<IWindowNode> LoadLoadingView(string path) => Task.FromResult<IWindowNode>(new Node());
            public IReadOnlyList<IWindowView> ViewsInContainer() => Views.Where(v => ReferenceEquals(v.Root.Parent, Root)).Cast<IWindowView>().ToList();
            public void LockStage(object key) { }
            public void UnlockStage(object key) { }
            public void EmitWindowEvent(string name, int windowId) => Events.Add(name + " " + windowId);
            public void EmitStageChange(int instanceId, int windowId, WindowState state) { }
            public void Signal(string condition) => Events.Add(condition);
            public void LogPageShow(int id, string name) { }
            public void PlayPageSound(bool show) { }
            public void AfterFrames(int frames, Action action) => timers.Add(new Cancel { Action = action });
            public IDisposable Delay(int milliseconds, Action action) { var timer = new Cancel { Action = action }; timers.Add(timer); return timer; }
            public void ReleaseUnusedAssets() => Released++;
            // Jobs run like promise reactions: after the current synchronous work, when the test pumps them.
            public void Enqueue(Action job) => jobs.Enqueue(job);
            public Task Later(Action step)
            {
                var done = new TaskCompletionSource<bool>();
                jobs.Enqueue(() => { step(); done.SetResult(true); });
                return done.Task;
            }
            public void Pump() { while (jobs.Count > 0) jobs.Dequeue()(); }
            public void Log(string message) { }
            public void Error(string message, object error) => Events.Add("error " + message);
            public object ErrorValue(Exception error) => error.Message;
            public Exception Failure(object errorValue) => new InvalidOperationException((string)errorValue);
            public Exception NewFailure(string message) => new InvalidOperationException(message);
            public object PrefixError(object errorValue, string windowName) =>
                ((string)errorValue).StartsWith("[" + windowName + "] ") ? errorValue : "[" + windowName + "] " + errorValue;
            public long Now => 0;
            // Frames and timers pass: every pending one runs once, in order, then the jobs they queued.
            public void RunTimers()
            {
                while (timers.Count > 0)
                {
                    var next = timers[0];
                    timers.RemoveAt(0);
                    if (!next.Cancelled) next.Action();
                    Pump();
                }
            }
        }

        static (Host, WindowNavigator) Make(WindowRules rules = null)
        {
            var host = new Host();
            host.Navigator = new WindowNavigator(host, rules);
            return (host, host.Navigator);
        }

        static void Run(Host host, Task task)
        {
            host.Pump();
            task.GetAwaiter().GetResult();
        }

        static void Register(WindowNavigator nav, int id, WindowViewType type, bool autoDispose = true, double? modal = .5, bool ownModal = false) =>
            nav.RegistView(id, null, modal, null, true, type, autoDispose, null, new WindowOptions(ownModal, false, true, true));

        static int[] Ids(IReadOnlyList<WindowInstance> list) => list.Select(i => i.Definition.Id).ToArray();

        [Test]
        public void Single_windows_stack_and_closing_the_top_restores_the_one_below()
        {
            var (host, nav) = Make();
            Register(nav, 1, WindowViewType.Single);
            Register(nav, 2, WindowViewType.Single);
            Run(host, nav.AddView(1));
            Assert.IsTrue(nav.IsOpen(1));
            Assert.AreEqual(WindowState.Open, nav.GetViewData(1).State);
            Run(host, nav.AddView(2));
            CollectionAssert.AreEqual(new[] { 2 }, Ids(nav.ActiveQueue));
            CollectionAssert.AreEqual(new[] { 1 }, Ids(nav.InactiveStack));
            Assert.IsFalse(host.Views[0].Root.Active, "the window below is paused out of the container");
            Run(host, nav.HideView(2));
            CollectionAssert.AreEqual(new[] { 1 }, Ids(nav.ActiveQueue), "closing the top Single restores the stack");
            Assert.AreEqual(0, nav.InactiveStack.Count);
            Assert.IsTrue(host.Views[0].Root.Active);
            Assert.AreEqual(2, host.Views[0].Shows);
            Assert.AreEqual(1, nav.CurrentView);
            Assert.IsTrue(host.Events.Contains("Window_2_Close") && host.Events.Contains(WindowEvents.Open + " 1"));
        }

        [Test]
        public void Upon_windows_queue_up_to_the_limit_and_a_screen_closes_everything()
        {
            var (host, nav) = Make(new WindowRules { MaxUponInstances = 2 });
            Register(nav, 1, WindowViewType.Single);
            foreach (int id in new[] { 10, 11, 12 }) Register(nav, id, WindowViewType.Upon);
            Register(nav, 20, WindowViewType.Screen);
            Run(host, nav.AddView(1));
            Run(host, nav.AddView(10));
            Run(host, nav.AddView(11));
            Run(host, nav.AddView(12));
            CollectionAssert.AreEqual(new[] { 1, 11, 12 }, Ids(nav.ActiveQueue), "the oldest Upon closes for the newest");
            Assert.IsFalse(nav.IsOpen(10));
            Run(host, nav.AddView(20));
            Assert.AreEqual(0, nav.ActiveQueue.Count);
            Assert.AreEqual(20, nav.CurrentScreen.Definition.Id);
            Assert.AreEqual(20, nav.CurrentView);
            Run(host, nav.HideView(20));
            Assert.IsNull(nav.CurrentScreen);
            host.RunTimers();
            Assert.IsTrue(host.Events.Contains(WindowEvents.AllHidden));
            Assert.AreEqual(1, host.Released, "unused assets are released once every window closed");
        }

        [Test]
        public void A_kept_window_is_reused_and_a_view_that_fails_to_load_marks_the_window_in_error()
        {
            var (host, nav) = Make();
            Register(nav, 3, WindowViewType.Single, autoDispose: false);
            Run(host, nav.AddView(3));
            int first = nav.ActiveQueue[0].InstanceId;
            Run(host, nav.HideView(3));
            Run(host, nav.AddView(3));
            Assert.AreEqual(first, nav.ActiveQueue[0].InstanceId, "a closed instance that is not disposed opens again");
            Assert.AreEqual(1, host.Views.Count, "and keeps its view");
            Register(nav, 4, WindowViewType.Single);
            host.Failing.Add(4);
            var error = Assert.Throws<InvalidOperationException>(() => Run(host, nav.AddView(4)));
            StringAssert.StartsWith("[W4] ", error.Message);
            Assert.AreEqual(WindowState.Error, nav.GetViewData(4).State);
            Assert.IsFalse(nav.IsActive(4));
        }

        [Test]
        public void The_shared_modal_sits_under_the_top_window_and_a_window_can_have_its_own()
        {
            var (host, nav) = Make();
            Register(nav, 1, WindowViewType.Single, modal: .5);
            Register(nav, 10, WindowViewType.Upon, modal: .4, ownModal: true);
            Run(host, nav.AddView(1));
            Assert.IsTrue(nav.ModalBlocker.Active);
            Assert.AreEqual(255 * .5, nav.ModalBlocker.Opacity, 1e-9);
            Assert.AreEqual(-1, nav.ModalBlocker.ZIndex, "under the first view in the container");
            Run(host, nav.AddView(10));
            var own = nav.ActiveQueue[1].InstanceModal;
            Assert.IsNotNull(own);
            Assert.IsTrue(own.Active);
            Assert.AreEqual(255 * .4, own.Opacity, 1e-9);
            Assert.IsFalse(nav.ModalBlocker.Active, "the top window's own modal replaces the shared one");
            Run(host, nav.HideView(10));
            Assert.IsTrue(nav.ModalBlocker.Active);
            Assert.IsFalse(own.IsValid, "a disposed window's own modal is destroyed");
        }
    
        sealed class Tasks : ITaskQueueHost
        {
            readonly Host host;
            public Tasks(Host host) { this.host = host; }
            public long Now => 0;
            public void Enqueue(Action job) => host.Enqueue(job);
            public void Unhandled(Exception error) => throw error;
            public void Blocked(IQueuedTask current, long runningMs, IQueuedTask topWaiting) { }
        }

        [Test]
        public void Popups_wait_for_free_screens_open_by_priority_and_one_at_a_time()
        {
            var (host, nav) = Make();
            foreach (int id in new[] { 1, 30, 31 }) Register(nav, id, WindowViewType.Single);
            var queue = new TaskQueue(new Tasks(host));
            bool guide = false;
            var popups = new PopupQueue(queue, nav, () => guide);
            Run(host, nav.AddView(1));
            var closed = new List<string>();
            Assert.IsNotNull(popups.AddWindow(30, null, 1, new PopupOptions { OnClose = () => { closed.Add("30"); return Task.CompletedTask; } }));
            Assert.IsNotNull(popups.AddWindow(31, null, 2));
            Assert.IsNull(popups.AddWindow(31, null, 5), "a popup already queued is not added twice");
            host.Pump();
            Assert.IsFalse(nav.IsActive(30) || nav.IsActive(31), "no popup while another window is open");
            Run(host, nav.HideView(1));
            guide = true;
            queue.Execute();
            host.Pump();
            Assert.IsFalse(nav.IsActive(31), "nor while the project blocks popups");
            guide = false;
            queue.Execute();
            host.Pump();
            Assert.IsTrue(nav.IsOpen(31), "the higher priority first");
            Assert.IsFalse(nav.IsActive(30));
            Run(host, nav.HideView(31));
            host.Pump();
            Assert.IsTrue(nav.IsOpen(30), "the next popup opens when the first one closes");
            Run(host, nav.HideView(30));
            host.Pump();
            CollectionAssert.AreEqual(new[] { "30" }, closed);
            Assert.IsFalse(queue.IsRunning);
            bool shown = false;
            popups.AddTask("reward", 1, () => true, () => { shown = true; return Task.CompletedTask; });
            host.Pump();
            Assert.IsTrue(shown, "a presentation runs when nothing else needs the player");
        }
    }
}
