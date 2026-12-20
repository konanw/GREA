using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using Grea.Game.Contracts;
using Grea.Game.UGUI;
using Ferry.Services;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public enum WindowName { Home = 1, Battle, Map, Prepare, Crew, Dock, Tasks, Signin, Codex, Shop, Settings, Boon, Pause, Settle, Reward, Idle, Privacy, Revive, Channel, Cloud, Conflict, Rank }

    // A window of the game: a prefab with this component on its root, named after its WindowName. Subclasses fill Build (once), Refresh (on opening,
    // after every change of the account and after a change of language) and Closed.
    public abstract class FerryWindow : UguiWindowView
    {
        public RectTransform body;      // The part that pops up; empty for full-screen windows.
        public string openSound = "window";
        bool built;

        public App App { get; private set; }
        public WindowName Id => (WindowName)WindowId;

        internal void Attach(App app) => App = app;

        protected virtual void Build() { }
        protected virtual void Refresh() { }
        protected virtual void Opened() { }
        protected virtual void Closed() { }

        protected sealed override void OnShow(object data)
        {
            var rect = (RectTransform)transform;
            rect.anchorMin = Vector2.zero; rect.anchorMax = Vector2.one; rect.offsetMin = rect.offsetMax = Vector2.zero; rect.localScale = Vector3.one;
            if (!built) { built = true; Build(); }
            if (Id != WindowName.Home) App.Guide.Hide();     // It points at something behind this window.
            App.Session.Changed += Again;
            App.Labels.Reloaded += Again;
            Again();
            if (openSound.Length > 0) App.Sounds.Play(openSound);
            if (body) Motion.Pop(body);
            Opened();
        }

        protected sealed override void OnHide() { App.Session.Changed -= Again; App.Labels.Reloaded -= Again; Closed(); }
        void OnDestroy() { if (App != null) { App.Session.Changed -= Again; App.Labels.Reloaded -= Again; } }

        void Again()
        {
            foreach (var text in GetComponentsInChildren<UiLabel>(true)) text.Apply(App);
            Refresh();
        }

        protected void Close() => App.Close(Id);

        protected void Bind(Button button, Action action, string sound = "tap")
        {
            button.onClick.RemoveAllListeners();
            button.onClick.AddListener(() => { if (sound.Length > 0) App.Sounds.Play(sound); action(); });
        }

        // A button for a command of the player; done runs only when the rules accepted it.
        protected void Command(Button button, Action command, Action done = null, string sound = "upgrade") =>
            Bind(button, () => { if (App.Try(command)) { if (sound.Length > 0) App.Sounds.Play(sound); done?.Invoke(); } }, "");
    }

    // Makes the windows for the framework's WindowNavigator.
    public sealed class FerryWindows : UguiWindowHost
    {
        readonly App app; readonly IContent content;
        public FerryWindows(App app, IContent content, RectTransform layer) : base(layer) { this.app = app; this.content = content; }

        public override string NameOf(int id) => ((WindowName)id) + "Window";

        public override Task<IWindowView> LoadView(WindowDefinition definition)
        {
            var made = UnityEngine.Object.Instantiate(content.Window(NameOf(definition.Id)));
            var view = made.GetComponent<FerryWindow>();
            view.Attach(app); view.Navigator = app.Windows; view.WindowId = definition.Id;
            return Task.FromResult<IWindowView>(view);
        }

        public override void Log(string message) { }

        public static WindowNavigator Register(App app, IContent content, RectTransform layer)
        {
            var windows = app.Windows = new WindowNavigator(new FerryWindows(app, content, layer), new WindowRules { ReleaseDelayMs = 60000 });
            void Add(WindowName id, WindowViewType type, double shade, bool touchCloses = false, bool release = true) =>
                windows.RegistView((int)id, null, shade, null, touchCloses, type, release, null, new WindowOptions(type == WindowViewType.Upon, false, false, false));
            Add(WindowName.Home, WindowViewType.Screen, -1, release: false);
            Add(WindowName.Battle, WindowViewType.Screen, -1);
            foreach (var id in new[] { WindowName.Map, WindowName.Crew, WindowName.Dock }) Add(id, WindowViewType.Single, -1);
            foreach (var id in new[] { WindowName.Prepare, WindowName.Tasks, WindowName.Signin, WindowName.Codex, WindowName.Shop, WindowName.Settings }) Add(id, WindowViewType.Single, .72, true);
            foreach (var id in new[] { WindowName.Boon, WindowName.Pause, WindowName.Settle, WindowName.Privacy, WindowName.Revive, WindowName.Channel, WindowName.Conflict }) Add(id, WindowViewType.Upon, .72);
            foreach (var id in new[] { WindowName.Reward, WindowName.Idle, WindowName.Cloud, WindowName.Rank }) Add(id, WindowViewType.Upon, .78, true);
            return windows;
        }
    }
}
