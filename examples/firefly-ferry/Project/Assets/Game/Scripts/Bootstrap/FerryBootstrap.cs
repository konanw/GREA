using System;
using System.IO;
using System.Linq;
using Ferry.Gameplay;
using Ferry.Presentation;
using Ferry.Services;
using Grea.Foundation.Runtime;
using Grea.Game.Contracts;
using Grea.Game.Platform;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry
{
    // Puts the game together: content, texts, save, platform, sounds and windows. The only place that knows every layer.
    public sealed class FerryBootstrap : MonoBehaviour
    {
        public ContentIndex content; public RectTransform windowLayer; public Toast toast; public Guide guide; public Text failure;
        public App App { get; private set; }
        float nextCheck;

        void Start()
        {
            Application.targetFrameRate = 60;
            try { App = Compose(); }
            catch (Exception error)
            {
                // Nothing was written: the player keeps the file as it is.
                Debug.LogException(error);
                failure.gameObject.SetActive(true);
                return;
            }
            App.Open(WindowName.Home);
        }

        App Compose()
        {
            IContent source = content;
            var tables = new GameTables(GameTables.Names.ToDictionary(name => name, name => source.Text("Config/" + name)));
            var simulated = new SimulatedPlatform();
            PlatformSimulation.Use(simulated);
            // A channel's own IPlatform takes this place in a release. Until then a release has no payments and no advertisements, and shows neither.
            IPlatform platform = new PrivacyGate(simulated);
            TestChannel test = null;
#if UNITY_EDITOR || DEVELOPMENT_BUILD || FERRY_QA
            platform = test = new TestChannel(simulated, platform);
#endif
            var folder = Path.Combine(Application.persistentDataPath, "save");
            var save = new FileSaveStore(folder, "player", "qa", Application.isEditor);
            var app = new App { Content = source, Platform = platform, Sounds = new Sounds(source), Toast = toast, Guide = guide, Version = Application.version };
            app.Session = new GameSession(tables, new PlayerStore(save), new SystemClock(), PlayerStore.Copy);
            var orders = new KeyValueStore(new FileSaveStore(folder, "orders", "orders-editor", Application.isEditor));
            var store = new Store(app.Session, platform, orders, test != null);
            store.Use(new LocalOrders(simulated, orders, tables.All.Store));
            app.Offers = new Offers(app, store);
            if (test != null) test.Ask = ChannelWindow.Asking(app);
            app.Labels = new Localization(new[] { "zh", "en" }, language => source.Text("Labels/" + language));
            bool chinese = Application.systemLanguage == SystemLanguage.Chinese || Application.systemLanguage == SystemLanguage.ChineseSimplified || Application.systemLanguage == SystemLanguage.ChineseTraditional;
            app.Labels.SetLanguage(app.Labels.ResolveStartLanguage(app.Session.State.settings.language, -1, chinese ? "zh" : "en"));
            app.Labels.Reload();
            app.Sounds.SetVolumes(app.Session.State.settings.music, app.Session.State.settings.effects);
            FerryWindows.Register(app, source, windowLayer);
            return app;
        }

        void Update()
        {
            if (App == null) return;
            App.Sounds.Advance();
            // A payment may be confirmed long after it was made. Never during a battle, where a window would cover the river.
            if (Time.unscaledTime < nextCheck || App.IsOpen(WindowName.Battle)) return;
            nextCheck = Time.unscaledTime + 30;
            if (App.Session.State.settings.privacy) App.Watch(App.Offers.Check());
        }

        void OnApplicationPause(bool paused) { App?.Sounds.Pause(paused); if (!paused) nextCheck = 0; }
        void OnDestroy() => App?.Sounds.Dispose();
    }
}
