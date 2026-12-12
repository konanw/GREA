using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Threading.Tasks;

namespace Grea.Game.Contracts
{
    // Opens, stacks, queues and closes windows. Single windows form a stack: opening one pauses the active queue onto
    // the stack, and closing it restores the stack. Upon windows queue on top up to a limit. A Screen window closes
    // every Single and Upon window. A shared modal sits under the topmost window; windows can ask for their own modal
    // instead. Taken from a Creator client's window manager, with its game content (window ids, names, events,
    // guide conditions) left to the host and its numbers in WindowRules.
    public sealed class WindowNavigator
    {
        readonly IWindowHost host;
        readonly WindowRules rules;
        readonly Dictionary<int, WindowDefinition> views = new Dictionary<int, WindowDefinition>();
        readonly OrderedInstances instances = new OrderedInstances();
        readonly Dictionary<int, int> instanceCounter = new Dictionary<int, int>();
        readonly Dictionary<IWindowNode, object> modalTransitions = new Dictionary<IWindowNode, object>();
        readonly HashSet<int> adding = new HashSet<int>();
        List<WindowInstance> activeQueue = new List<WindowInstance>();
        readonly List<WindowInstance> inactiveStack = new List<WindowInstance>();
        readonly List<KeyValuePair<int, TaskCompletionSource<bool>>> closeWaiters = new List<KeyValuePair<int, TaskCompletionSource<bool>>>();
        IDisposable releaseTimer;
        IWindowNode loadingView;
        bool loadingState;

        public WindowNavigator(IWindowHost host, WindowRules rules = null, string loadingViewPath = null)
        {
            this.host = host ?? throw new ArgumentNullException(nameof(host));
            this.rules = rules ?? new WindowRules();
            InitLoadingView(loadingViewPath);
            ModalBlocker = host.CreateModal(this.rules.SharedModalOpacity, OnModalClick);
            if (ModalBlocker != null) ModalBlocker.Active = false;
        }

        public bool DebugLog { get; set; }
        public WindowRules Rules => rules;
        public IWindowNode ModalBlocker { get; }
        public WindowInstance CurrentScreen { get; private set; }
        public IReadOnlyList<WindowInstance> ActiveQueue => activeQueue;
        public IReadOnlyList<WindowInstance> InactiveStack => inactiveStack;

        public string WindowName(int id) => host.NameOf(id) ?? "Window" + id;

        public static string StateName(WindowState state) => state switch
        {
            WindowState.Error => "ERROR",
            WindowState.Closing => "CLOSING",
            WindowState.Close => "CLOSE",
            WindowState.Loading => "LOADING",
            WindowState.Opening => "OPENING",
            WindowState.Dataed => "DATAED",
            WindowState.Open => "OPEN",
            _ => "UNKNOWN",
        };

        static string TypeName(WindowViewType type) => type switch
        {
            WindowViewType.Upon => "Upon",
            WindowViewType.Single => "Single",
            WindowViewType.Screen => "Screen",
            _ => null,
        };

        void Log(string message)
        {
            if (DebugLog) host.Log(message);
        }

        JobAwaitable Yield(Task task = null) => new JobAwaitable(host.Enqueue, task);
        JobAwaitable<T> Yield<T>(Task<T> task) => new JobAwaitable<T>(host.Enqueue, task);

        // Background work whose failure is only reported.
        void Observe(Task task)
        {
            task.ContinueWith(done => host.Error("Unhandled window task failure", host.ErrorValue(done.Exception.GetBaseException())),
                TaskContinuationOptions.OnlyOnFaulted | TaskContinuationOptions.ExecuteSynchronously);
        }

        async void InitLoadingView(string path)
        {
            if (path == null) return;
            try { loadingView = await Yield(host.LoadLoadingView(path)); }
            catch (Exception error) { host.Error("Loading view failed", host.ErrorValue(error)); }
        }

        bool LoadingState
        {
            get => loadingState;
            set
            {
                loadingState = value;
                if (value)
                {
                    host.Delay(rules.LoadingViewDelayMs, () =>
                    {
                        if (loadingState && loadingView != null && loadingView.Parent == null) host.AddChild(host.Container, loadingView);
                    });
                }
                else if (loadingView != null && loadingView.Parent != null)
                {
                    loadingView.RemoveFromParent(true);
                }
            }
        }

        static void ClearInstanceError(WindowInstance instance) => instance.Definition.Error = null;

        object MarkInstanceError(WindowInstance instance, Exception error)
        {
            object value = host.PrefixError(host.ErrorValue(error), WindowName(instance.Definition.Id));
            instance.Definition.Error = value;
            ChangeInstanceState(instance, WindowState.Error);
            return value;
        }

        bool ShouldPlayPageSound(int id, bool show)
        {
            var definition = GetViewData(id);
            if (definition == null) return true;
            return show ? definition.Options.PageSoundOnShow : definition.Options.PageSoundOnClose;
        }

        public void RegistView(int id, object content, double? modal, object level, bool modalTouchHide, WindowViewType viewType,
            bool autoDispose, object customParam, WindowOptions options)
        {
            if (HasView(id)) return;
            views[id] = new WindowDefinition(id, content, modal, level, modalTouchHide, viewType, autoDispose, customParam, options);
            instanceCounter[id] = 0;
            Log("Registered " + WindowName(id) + " (" + id + ") type=" + TypeName(viewType) + " autoDispose=" + autoDispose);
        }

        public void UnRegistView(int id)
        {
            if (!HasView(id)) return;
            views.Remove(id);
            instanceCounter.Remove(id);
            var keys = new List<string>();
            foreach (var entry in instances.Entries())
                if (entry.Value.Definition.Id == id) keys.Add(entry.Key);
            foreach (var key in keys)
            {
                RemoveInstanceModal(instances.Get(key), true);
                instances.Delete(key);
            }
            LocateModal();
        }

        static bool Live(WindowInstance instance) => instance.State > WindowState.Close && instance.State != WindowState.Error;

        // The definition, refreshed from the live instance when one is open.
        public WindowDefinition GetViewData(int id)
        {
            if (!HasView(id)) return null;
            var definition = views[id];
            foreach (var instance in instances.Values())
            {
                if (instance.Definition.Id == id && Live(instance))
                {
                    definition.State = instance.State;
                    definition.View = instance.View;
                    definition.Data = instance.Data;
                    return definition;
                }
            }
            return definition;
        }

        public bool HasView(int id) => views.ContainsKey(id);

        public bool IsOpen(int id) => instances.Values().Any(i => i.Definition.Id == id && i.State >= WindowState.Opening && i.State != WindowState.Error);

        public bool IsActive(int id) => instances.Values().Any(i => i.Definition.Id == id && Live(i));

        public bool IsLoading(int id) => instances.Values().Any(i => i.Definition.Id == id && i.State == WindowState.Loading);

        public bool IsQueuing(int id)
        {
            var definition = GetViewData(id);
            if (definition == null) return false;
            if (definition.ViewType == WindowViewType.Upon || definition.ViewType == WindowViewType.Single)
                return activeQueue.Any(i => i.Definition.Id == id);
            return definition.ViewType == WindowViewType.Screen && CurrentScreen != null && CurrentScreen.Definition.Id == id;
        }

        public async Task<IWindowView> LoadView(int id)
        {
            if (!HasView(id)) return null;
            var definition = GetViewData(id);
            var view = await Yield(host.LoadView(definition));
            if (view != null)
            {
                if (definition.View == null) definition.View = view;
            }
            else host.Error("Window view did not load: " + id, null);
            return view;
        }

        // Completes once the window has no live instance (closed, or failed to open); at once when it has none now.
        public Task WaitClose(int id)
        {
            if (!IsActive(id)) return Task.CompletedTask;
            var done = new TaskCompletionSource<bool>();
            closeWaiters.Add(new KeyValuePair<int, TaskCompletionSource<bool>>(id, done));
            return done.Task;
        }

        void ReleaseCloseWaiters(int id)
        {
            if (closeWaiters.Count == 0 || IsActive(id)) return;
            var waiting = closeWaiters.FindAll(w => w.Key == id);
            closeWaiters.RemoveAll(w => w.Key == id);
            foreach (var waiter in waiting) waiter.Value.TrySetResult(true);
        }

        public IWindowView GetView(int id) => instances.Values().FirstOrDefault(i => i.Definition.Id == id && Live(i))?.View;

        public int CurrentView =>
            activeQueue.Count > 0 ? activeQueue[activeQueue.Count - 1].Definition.Id : CurrentScreen != null ? CurrentScreen.Definition.Id : -1;

        public bool HasActiveOrClosingWindow =>
            instances.Values().Any(i => i.State == WindowState.Closing || !i.Paused && Live(i));

        public async Task<WindowDefinition> AddView(int id, object data = null, object parent = null)
        {
            var definition = GetViewData(id);
            if (definition == null) return null;
            if (definition.ViewType == WindowViewType.Single)
            {
                // A Single window being added already is not added twice.
                if (adding.Contains(id)) return definition;
                adding.Add(id);
            }
            WindowInstance instance = null;
            if (definition.ViewType != WindowViewType.Upon)
            {
                bool reuse = true;
                if (definition.ViewType == WindowViewType.Single &&
                    (inactiveStack.Any(i => i.Definition.Id == id) || activeQueue.Any(i => i.Definition.Id == id)))
                    reuse = false;
                if (reuse)
                {
                    foreach (var candidate in instances.Values())
                    {
                        if (candidate.Definition.Id != id || candidate.Definition.AutoDispose ||
                            (candidate.State != WindowState.Close && candidate.State != WindowState.Closing)) continue;
                        instance = candidate;
                        instance.Data = data;
                        instance.Parent = parent;
                        instance.State = WindowState.Close;
                        int stacked = inactiveStack.IndexOf(instance);
                        if (stacked >= 0) inactiveStack.RemoveAt(stacked);
                        break;
                    }
                }
            }
            if (instance == null)
            {
                int instanceId = GetInstanceId(id);
                instance = new WindowInstance(instanceId, definition, data, parent, host.Now, WindowName(id));
                instances.Set(id + "_" + instanceId, instance);
            }
            Log("AddView " + WindowName(id) + " instance " + instance.InstanceId + " type=" + TypeName(definition.ViewType));

            if (definition.ViewType == WindowViewType.Screen)
            {
                Observe(HideAllSingleAndUpon());
                CurrentScreen = instance;
                await Yield(ShowView(instance));
            }
            else if (definition.ViewType == WindowViewType.Single)
            {
                int stacked = inactiveStack.FindIndex(i => i.Definition.Id == id);
                if (stacked >= 0)
                {
                    var restored = inactiveStack[stacked];
                    inactiveStack.RemoveAt(stacked);
                    restored.Data = data;
                    restored.Parent = parent;
                    try
                    {
                        PushActiveQueueToStack();
                        await Yield();
                        activeQueue.Add(restored);
                        await Yield(ShowView(restored));
                    }
                    finally { adding.Remove(id); }
                }
                else
                {
                    int queued = activeQueue.FindIndex(i => i.Definition.Id == id);
                    if (queued >= 0)
                    {
                        // The window is already open: Upon windows above it are paused onto the stack and it refreshes.
                        var current = activeQueue[queued];
                        var paused = new List<WindowInstance>();
                        for (int p = activeQueue.Count - 1; p >= 0; p--)
                        {
                            if (p == queued || activeQueue[p].Definition.ViewType != WindowViewType.Upon) continue;
                            var upon = activeQueue[p];
                            activeQueue.RemoveAt(p);
                            PauseInstance(upon);
                            paused.Add(upon);
                        }
                        for (int p = paused.Count - 1; p >= 0; p--) inactiveStack.Add(paused[p]);
                        current.Data = data;
                        current.Parent = parent;
                        try
                        {
                            if (current.View?.Node != null)
                            {
                                ClearInstanceError(current);
                                await Yield(current.View.Show(current.Parent ?? host.Container, current.Data, null));
                                ChangeInstanceState(current, WindowState.Open);
                                LocateModal();
                            }
                            else
                            {
                                await Yield(ShowView(current));
                                LocateModal();
                            }
                        }
                        finally { adding.Remove(id); }
                    }
                    else
                    {
                        try
                        {
                            PushActiveQueueToStack();
                            await Yield();
                            activeQueue.Add(instance);
                            await Yield(ShowView(instance));
                        }
                        finally { adding.Remove(id); }
                    }
                }
            }
            else if (definition.ViewType == WindowViewType.Upon)
            {
                int upons = activeQueue.Count(i => i.Definition.ViewType == WindowViewType.Upon);
                if (upons >= rules.MaxUponInstances)
                {
                    int oldest = activeQueue.FindIndex(i => i.Definition.ViewType == WindowViewType.Upon);
                    if (oldest >= 0)
                    {
                        var closing = activeQueue[oldest];
                        activeQueue.RemoveAt(oldest);
                        Log("Upon limit reached, closing the oldest: " + WindowName(closing.Definition.Id) + " instance " + closing.InstanceId);
                        Observe(HideInstance(closing));
                    }
                }
                activeQueue.Add(instance);
                await Yield(ShowView(instance));
            }
            return definition;
        }

        int GetInstanceId(int id)
        {
            instanceCounter.TryGetValue(id, out int next);
            instanceCounter[id] = next + 1;
            return next;
        }

        void PushActiveQueueToStack()
        {
            if (activeQueue.Count == 0) return;
            foreach (var instance in activeQueue)
            {
                PauseInstance(instance);
                inactiveStack.Add(instance);
            }
            activeQueue = new List<WindowInstance>();
            Log("Active windows pushed onto the stack: " + string.Join(",", inactiveStack.Select(i => WindowName(i.Definition.Id))));
        }

        async Task HideAllSingleAndUpon()
        {
            while (activeQueue.Count > 0)
            {
                var instance = activeQueue[0];
                activeQueue.RemoveAt(0);
                await Yield(HideInstance(instance));
            }
            while (inactiveStack.Count > 0)
            {
                var instance = inactiveStack[inactiveStack.Count - 1];
                inactiveStack.RemoveAt(inactiveStack.Count - 1);
                await Yield(HideInstance(instance));
            }
        }

        static bool IsInvalidState(WindowInstance instance) =>
            instance != null && (instance.State == WindowState.Close || instance.State == WindowState.Closing || instance.State == WindowState.Error);

        void PauseInstance(WindowInstance instance)
        {
            if (instance == null) return;
            instance.Paused = true;
            HideInstanceModal(instance);
            var node = instance.View?.Node;
            if (node == null) return;
            instance.View.IsOpen = false;
            node.Active = false;
            if (node.Parent != null) node.RemoveFromParent(false);
        }

        public async Task ShowView(WindowInstance instance, bool withEffect = true)
        {
            var definition = instance.Definition;
            string name = WindowName(definition.Id);
            if (instance.State <= WindowState.Close || instance.State == WindowState.Error)
            {
                ClearInstanceError(instance);
                ChangeInstanceState(instance, WindowState.Loading);
                host.LockStage("window");
                try
                {
                    IWindowView view = null;
                    if (instance.View?.Node != null && !definition.AutoDispose)
                    {
                        // A kept view is shown again unless its node was destroyed meanwhile.
                        if (instance.View.Node.IsValid) view = instance.View;
                        else instance.View = null;
                    }
                    if (view == null)
                    {
                        view = await Yield(LoadView(definition.Id));
                        if (view == null) throw host.NewFailure("ShowView failed: " + name + " view did not load");
                    }
                    instance.View = view;
                    instance.UpdateNodeName();
                    object parent;
                    if (instance.Parent != null)
                    {
                        parent = instance.Parent;
                        if (rules.CustomParentDropsModal) definition.Modal = -1;
                    }
                    else parent = host.Container;
                    PrepareModalForShow(instance, parent);
                    var showing = view.Show(parent, instance.Data, withEffect);
                    ChangeInstanceState(instance, WindowState.Opening);
                    await Yield(showing);
                    instance.UpdateNodeName();
                    if (instance.State == WindowState.Dataed)
                    {
                        ChangeInstanceState(instance, WindowState.Open);
                        instance.UpdateNodeName();
                    }
                }
                catch (Exception error)
                {
                    object marked = MarkInstanceError(instance, error);
                    host.Error("ShowView failed: " + name + " instance " + instance.InstanceId, marked);
                    throw host.Failure(marked);
                }
                finally { host.UnlockStage("window"); }
            }
            else if (instance.State >= WindowState.Opening)
            {
                if (instance.Paused && instance.View?.Node != null)
                {
                    // A paused window comes back into its parent and shows again.
                    instance.Paused = false;
                    var node = instance.View.Node;
                    node.Active = true;
                    instance.View.IsOpen = false;
                    object parent = instance.Parent ?? host.Container;
                    if (node.Parent == null || !ReferenceEquals(node.Parent, parent)) host.AddChild(parent, node);
                    PrepareModalForShow(instance, parent);
                    ClearInstanceError(instance);
                    var showing = instance.View.Show(parent, instance.Data, withEffect);
                    ChangeInstanceState(instance, WindowState.Opening);
                    await Yield(showing);
                    if (instance.State == WindowState.Dataed) ChangeInstanceState(instance, WindowState.Open);
                    else if (instance.State == WindowState.Opening)
                    {
                        ChangeInstanceState(instance, WindowState.Open);
                        LoadingState = false;
                    }
                }
                else
                {
                    // An open window only takes the new data.
                    var view = instance.View;
                    if (view != null)
                    {
                        ClearInstanceError(instance);
                        await Yield(view.SetData(instance.Data));
                    }
                }
            }
            LocateModal();
        }

        public async Task HideView(int id, bool withEffect = true, bool toQueue = false)
        {
            var live = instances.Values().Where(i => i.Definition.Id == id && Live(i)).ToList();
            foreach (var instance in live) await Yield(HideInstance(instance, withEffect));
        }

        async Task HideInstance(WindowInstance instance, bool withEffect = true)
        {
            if (!Live(instance)) return;
            var view = instance.View;
            if (view != null && view.IsOpen)
            {
                host.LockStage(view.Node);
                await Yield(view.Hide(instance.Definition.AutoDispose, withEffect, false));
                host.UnlockStage(view.Node);
            }
            else ChangeInstanceState(instance, WindowState.Close);
        }

        public async Task<IWindowView> Preload(int id) => await Yield(LoadView(id));

        public void ToggleView(int id)
        {
            if (!HasView(id)) return;
            if (IsOpen(id)) Observe(HideView(id));
            else Observe(AddView(id));
        }

        public bool IsModaling =>
            ModalBlocker != null && ModalBlocker.Active || activeQueue.Any(i => i.InstanceModal != null && i.InstanceModal.Active);

        public async Task FadeModalTo(double opacity, double seconds)
        {
            if (ModalBlocker == null || !ModalBlocker.Active) return;
            StopModalTransition(ModalBlocker);
            if (seconds <= 0)
            {
                ModalBlocker.Opacity = opacity;
                return;
            }
            var done = new TaskCompletionSource<bool>();
            ModalBlocker.FadeOpacity(opacity, seconds, rules.ModalFadeToEasing, () => done.TrySetResult(true));
            await Yield(done.Task);
        }

        public async Task HideAllView(IReadOnlyCollection<int> except = null)
        {
            except ??= Array.Empty<int>();
            host.UnlockStage("window");
            var queued = activeQueue.Where(i => !except.Contains(i.Definition.Id)).ToList();
            var stacked = inactiveStack.Where(i => !except.Contains(i.Definition.Id)).ToList();
            foreach (var instance in queued) await Yield(HideInstance(instance));
            foreach (var instance in stacked) await Yield(HideInstance(instance));
            if (CurrentScreen != null && !except.Contains(CurrentScreen.Definition.Id)) await Yield(HideInstance(CurrentScreen));
        }

        void OnModalClick()
        {
            int current = CurrentView;
            if (current < 0) return;
            var top = activeQueue.Count > 0 ? activeQueue[activeQueue.Count - 1] : CurrentScreen;
            if (top == null || !top.Definition.ModalTouchHide || top.State != WindowState.Open) return;
            host.EmitWindowEvent(WindowEvents.ManualHide, current);
            top.View.HideFromModal();
        }

        void OnInstanceModalClick(WindowInstance instance)
        {
            var top = activeQueue.Count > 0 ? activeQueue[activeQueue.Count - 1] : null;
            if (top != instance || instance.State != WindowState.Open || !instance.Definition.ModalTouchHide) return;
            host.EmitWindowEvent(WindowEvents.ManualHide, instance.Definition.Id);
            instance.View.HideFromModal();
        }

        static bool ShouldUseInstanceModal(WindowInstance instance) => instance != null && instance.Definition.Options.UseInstanceModal;

        static bool ShouldPreserveModal(WindowInstance instance) => instance != null && instance.Definition.Options.PreserveModal;

        void StopModalTransition(IWindowNode modal)
        {
            if (modal == null) return;
            modal.StopAllActions();
            modalTransitions.Remove(modal);
        }

        static void CompleteModalTransition(IWindowNode modal, ModalExit exit)
        {
            if (!modal.IsValid || exit == ModalExit.None) return;
            modal.Active = false;
            if (exit >= ModalExit.Remove && modal.Parent != null) modal.RemoveFromParent(false);
            if (exit == ModalExit.Destroy) modal.Destroy();
        }

        sealed class Transition { internal double Opacity; }

        void AnimateModalTo(IWindowNode modal, double opacity, ModalExit exit = ModalExit.None)
        {
            if (modal == null || !modal.IsValid) return;
            if (exit != ModalExit.None)
            {
                StopModalTransition(modal);
                modal.Opacity = 0;
                CompleteModalTransition(modal, exit);
                return;
            }
            modalTransitions.TryGetValue(modal, out var running);
            if (running is Transition current && current.Opacity == opacity) return;
            if (!modal.Active)
            {
                modal.Opacity = 0;
                modal.Active = true;
            }
            StopModalTransition(modal);
            if (modal.Opacity == opacity) return;
            var transition = new Transition { Opacity = opacity };
            modalTransitions[modal] = transition;
            modal.FadeOpacity(opacity, rules.ModalFadeSeconds, rules.ModalFadeEasing, () =>
            {
                if (modalTransitions.TryGetValue(modal, out var latest) && latest == transition) modalTransitions.Remove(modal);
            });
        }

        void UpdateModalOpacity(IWindowNode modal, double opacity, bool animate)
        {
            if (animate) AnimateModalTo(modal, opacity);
            else
            {
                StopModalTransition(modal);
                modal.Opacity = opacity;
                modal.Active = true;
            }
        }

        IWindowNode EnsureInstanceModal(WindowInstance instance, object parent)
        {
            if (!ShouldUseInstanceModal(instance)) return null;
            string name = WindowName(instance.Definition.Id);
            if (!ReferenceEquals(parent, host.Container)) throw host.NewFailure(name + " uses its own modal but is not shown in the window container");
            var definition = instance.Definition;
            if (definition.ModalMissing || definition.ModalNegative) throw host.NewFailure(name + " uses its own modal but its modal is not valid: " + definition.ModalText);
            if (instance.InstanceModal == null || !instance.InstanceModal.IsValid)
            {
                instance.InstanceModal = host.CreateModal(definition.Modal.Value, () => OnInstanceModalClick(instance));
                if (instance.InstanceModal == null) throw host.NewFailure(name + " could not create its own modal");
                instance.InstanceModal.Name = instance.NodeName + "_InstanceModal";
                instance.InstanceModal.Opacity = 0;
                instance.InstanceModal.Active = false;
            }
            return instance.InstanceModal;
        }

        void HideInstanceModal(WindowInstance instance)
        {
            if (instance?.InstanceModal != null) AnimateModalTo(instance.InstanceModal, 0, ModalExit.Remove);
        }

        void RemoveInstanceModal(WindowInstance instance, bool destroy)
        {
            if (instance?.InstanceModal == null) return;
            if (!destroy) { HideInstanceModal(instance); return; }
            var modal = instance.InstanceModal;
            instance.InstanceModal = null;
            if (modal.IsValid) AnimateModalTo(modal, 0, ModalExit.Destroy);
        }

        bool HasActiveInstanceModalBelow(WindowInstance instance)
        {
            int at = instance == null ? -1 : activeQueue.IndexOf(instance);
            int end = at >= 0 ? at : activeQueue.Count;
            for (int i = 0; i < end; i++)
            {
                var below = activeQueue[i];
                if (ShouldUseInstanceModal(below) && below.State >= WindowState.Opening &&
                    below.View?.Node != null && ReferenceEquals(below.View.Node.Parent, host.Container)) return true;
            }
            return false;
        }

        double InstanceModalOpacity(WindowInstance instance, bool overlay)
        {
            double opacity = instance.Definition.ModalOpacity(rules);
            return overlay ? opacity * rules.InstanceModalOverlayScale : opacity;
        }

        void PrepareModalForShow(WindowInstance instance, object parent)
        {
            if (ShouldUseInstanceModal(instance))
            {
                var modal = EnsureInstanceModal(instance, parent);
                modal.Parent = parent;
                AnimateModalTo(modal, InstanceModalOpacity(instance, false));
                return;
            }
            if (ModalBlocker == null || instance == null || !ReferenceEquals(parent, host.Container) || ShouldPreserveModal(instance)) return;
            var definition = instance.Definition;
            if (definition.ModalMissing || definition.ModalNegative) return;
            ModalBlocker.Parent = parent;
            AnimateModalTo(ModalBlocker, definition.ModalOpacity(rules));
        }

        // Puts the shared modal under the topmost window that wants it and orders the windows' own modals.
        public void LocateModal(bool animate = true)
        {
            if (ModalBlocker == null) return;
            var top = activeQueue.Count > 0 ? activeQueue[activeQueue.Count - 1] : null;
            if (top != null && top.Definition.ViewType == WindowViewType.Single && top.State == WindowState.Loading && top.Parent == null &&
                top.Definition.ModalAtLeastZero && !ShouldPreserveModal(top) && !ShouldUseInstanceModal(top)) return;

            WindowInstance target = null, opened = null;
            for (int i = activeQueue.Count - 1; i >= 0; i--)
                if (activeQueue[i].State >= WindowState.Opening) { opened = activeQueue[i]; break; }
            for (int i = activeQueue.Count - 1; i >= 0; i--)
                if (activeQueue[i].State >= WindowState.Opening && !ShouldPreserveModal(activeQueue[i])) { target = activeQueue[i]; break; }
            if (target == null && CurrentScreen != null && CurrentScreen.State >= WindowState.Opening) target = CurrentScreen;

            var views = host.ViewsInContainer();
            for (int i = 0; i < views.Count; i++) views[i].Node.ZIndex = 10 * i;
            bool ownModal = ShouldUseInstanceModal(opened);
            bool overlay = target != null && !ownModal && HasActiveInstanceModalBelow(opened);
            var placed = new HashSet<IWindowNode>();
            foreach (var instance in activeQueue.ToList())
            {
                if (!ShouldUseInstanceModal(instance) || instance.State < WindowState.Opening || instance.View?.Node == null) continue;
                var modal = EnsureInstanceModal(instance, host.Container);
                if (!ReferenceEquals(instance.View.Node.Parent, host.Container)) continue;
                modal.Parent = host.Container;
                UpdateModalOpacity(modal, InstanceModalOpacity(instance, overlay), animate);
                modal.ZIndex = instance.View.Node.ZIndex - 1;
                placed.Add(modal);
            }
            foreach (var instance in instances.Values())
                if (instance.InstanceModal != null && !placed.Contains(instance.InstanceModal)) HideInstanceModal(instance);

            if (target != null && !ownModal)
            {
                bool isOpen = target.State >= WindowState.Loading;
                bool isOnly = host.ViewsInContainer().Count == 1;
                double full = GetViewData(target.Definition.Id).ModalOpacity(rules);
                double opacity = isOpen ? full : isOnly ? 0 : full;
                if (!ReferenceEquals(ModalBlocker.Parent, host.Container)) ModalBlocker.Parent = host.Container;
                UpdateModalOpacity(ModalBlocker, opacity, animate);
                for (int i = 0; i < views.Count; i++)
                    if (ReferenceEquals(views[i].Source, target.View.Source)) ModalBlocker.ZIndex = 10 * i - 1;
            }
            else AnimateModalTo(ModalBlocker, 0, ModalExit.Deactivate);
        }

        public WindowDefinition ChangeViewState(int id, WindowState state)
        {
            WindowInstance found = null;
            foreach (var instance in instances.Values())
            {
                if (instance.Definition.Id != id) continue;
                if (Live(instance)) { found = instance; break; }
                found ??= instance;
            }
            return found != null ? ChangeInstanceState(found, state) : null;
        }

        // A view reports its own state; it is matched by view or by node, else by its window id.
        public WindowDefinition ChangeViewStateByInstance(object viewSource, object nodeSource, int? fallbackId, WindowState state)
        {
            if (viewSource == null || nodeSource == null) return null;
            var found = instances.Values().FirstOrDefault(i =>
                i.View != null && (ReferenceEquals(i.View.Source, viewSource) || ReferenceEquals(i.View.Node?.Source, nodeSource)));
            if (found != null) return ChangeInstanceState(found, state);
            return fallbackId.HasValue ? ChangeViewState(fallbackId.Value, state) : null;
        }

        public WindowDefinition ChangeInstanceState(WindowInstance instance, WindowState state)
        {
            if (instance != null && instance.State != state)
            {
                Log(WindowName(instance.Definition.Id) + " instance " + instance.InstanceId + ": " + StateName(instance.State) + " -> " + StateName(state));
                instance.State = state;
                instance.UpdateNodeName();
                instance.Definition.State = state;
                if (state == WindowState.Close || state == WindowState.Error)
                {
                    RemoveInstanceFromQueue(instance);
                    if (instance.Definition.ViewType == WindowViewType.Single && state == WindowState.Close) Observe(ShowNextSingleFromStack());
                }
                if (state == WindowState.Loading || state == WindowState.Opening) LoadingState = true;
                else if (state == WindowState.Dataed || state == WindowState.Error || state == WindowState.Close) LoadingState = false;
                OnStateChanged(instance.InstanceId, instance.Definition.Id, state);
                if (state == WindowState.Close || state == WindowState.Error) ReleaseCloseWaiters(instance.Definition.Id);
                bool animate = instance.Definition.ViewType != WindowViewType.Upon || state != WindowState.Closing && state != WindowState.Close;
                LocateModal(animate);
            }
            return instance?.Definition;
        }

        void RemoveInstanceFromQueue(WindowInstance instance)
        {
            var definition = instance.Definition;
            if (definition.ViewType == WindowViewType.Single || definition.ViewType == WindowViewType.Upon)
            {
                int queued = activeQueue.IndexOf(instance);
                if (queued >= 0) activeQueue.RemoveAt(queued);
                int stacked = inactiveStack.IndexOf(instance);
                if (stacked >= 0) inactiveStack.RemoveAt(stacked);
            }
            else if (definition.ViewType == WindowViewType.Screen && CurrentScreen == instance) CurrentScreen = null;
            if (definition.AutoDispose)
            {
                RemoveInstanceModal(instance, true);
                instances.Delete(instance.Key);
                if (!instances.Values().Any(i => i.Definition.Id == definition.Id)) definition.View = null;
            }
            else HideInstanceModal(instance);
        }

        async Task ShowNextSingleFromStack()
        {
            if (inactiveStack.Count == 0) return;
            int single = inactiveStack.FindLastIndex(i => i.Definition.ViewType == WindowViewType.Single);
            await Yield(RestoreWindowsFromStack(single == -1 ? inactiveStack.Count - 1 : single));
        }

        async Task RestoreWindowsFromStack(int from)
        {
            var restored = new List<WindowInstance>();
            for (int n = inactiveStack.Count - 1; n >= from; n--) restored.Add(inactiveStack[n]);
            inactiveStack.RemoveRange(from, restored.Count);
            int insertAt = activeQueue.FindIndex(i => i.Definition.ViewType == WindowViewType.Upon);
            for (int n = restored.Count - 1; n >= 0; n--)
            {
                var instance = restored[n];
                if (instance == null || IsInvalidState(instance)) continue;
                if (insertAt >= 0) activeQueue.Insert(insertAt++, instance);
                else activeQueue.Add(instance);
                await Yield(ShowView(instance, n == 0));
            }
            LocateModal();
        }

        public sealed class InstanceStats
        {
            public int Total, ActiveQueue, InactiveStack;
            public int? CurrentScreen;
            public readonly List<KeyValuePair<int, int>> ByWindowType = new List<KeyValuePair<int, int>>();
            public readonly List<KeyValuePair<WindowViewType, int>> ByViewType = new List<KeyValuePair<WindowViewType, int>>();
            public readonly List<KeyValuePair<WindowState, int>> ByState = new List<KeyValuePair<WindowState, int>>();
        }

        public InstanceStats GetInstanceStats()
        {
            var stats = new InstanceStats
            {
                Total = instances.Count,
                ActiveQueue = activeQueue.Count,
                InactiveStack = inactiveStack.Count,
                CurrentScreen = CurrentScreen?.Definition.Id,
            };
            void Count<T>(List<KeyValuePair<T, int>> list, T key)
            {
                int at = list.FindIndex(p => EqualityComparer<T>.Default.Equals(p.Key, key));
                if (at < 0) list.Add(new KeyValuePair<T, int>(key, 1));
                else list[at] = new KeyValuePair<T, int>(key, list[at].Value + 1);
            }
            foreach (var instance in instances.Values())
            {
                Count(stats.ByWindowType, instance.Definition.Id);
                Count(stats.ByViewType, instance.Definition.ViewType);
                Count(stats.ByState, instance.State);
            }
            return stats;
        }

        public string DescribeInstances()
        {
            var stats = GetInstanceStats();
            var text = new StringBuilder("Window instances: ").Append(stats.Total).Append(", active ").Append(stats.ActiveQueue)
                .Append(", stacked ").Append(stats.InactiveStack).Append(", screen ")
                .Append(stats.CurrentScreen.HasValue ? WindowName(stats.CurrentScreen.Value) : "none").Append('\n');
            foreach (var entry in instances.Entries())
            {
                var i = entry.Value;
                text.Append("  ").Append(entry.Key).Append(' ').Append(WindowName(i.Definition.Id)).Append(" type=").Append(TypeName(i.Definition.ViewType))
                    .Append(" state=").Append(StateName(i.State)).Append(" autoDispose=").Append(i.Definition.AutoDispose ? "true" : "false")
                    .Append(" view=").Append(i.View != null ? "yes" : "no").Append(" paused=").Append(i.Paused ? "yes" : "no").Append('\n');
            }
            return text.ToString();
        }

        void OnStateChanged(int instanceId, int id, WindowState state)
        {
            host.EmitStageChange(instanceId, id, state);
            switch (state)
            {
                case WindowState.Open:
                    host.Signal("Window_" + id + "_Open");
                    host.EmitWindowEvent(WindowEvents.Open, id);
                    try { host.LogPageShow(id, WindowName(id)); }
                    catch (Exception error) { host.Error("page_show", host.ErrorValue(error)); }
                    break;
                case WindowState.Opening:
                    host.EmitWindowEvent(WindowEvents.Opening, id);
                    break;
                case WindowState.Closing:
                    host.EmitWindowEvent(WindowEvents.Closing, id);
                    break;
                case WindowState.Dataed:
                    if (ShouldPlayPageSound(id, true)) host.PlayPageSound(true);
                    break;
                case WindowState.Close:
                    if (ShouldPlayPageSound(id, false)) host.PlayPageSound(false);
                    host.Signal("Window_" + id + "_Close");
                    host.EmitWindowEvent(WindowEvents.Hide, id);
                    host.AfterFrames(1, () =>
                    {
                        if (activeQueue.Count > 0 || inactiveStack.Count > 0 || CurrentScreen != null) return;
                        host.Signal(WindowEvents.AllHidden);
                        releaseTimer?.Dispose();
                        releaseTimer = host.Delay(rules.ReleaseDelayMs, () =>
                        {
                            releaseTimer = null;
                            if (activeQueue.Count != 0 || inactiveStack.Count != 0 || CurrentScreen != null) return;
                            host.ReleaseUnusedAssets();
                        });
                    });
                    break;
            }
        }
    }
}
