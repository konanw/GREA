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
        public ContentIndex content; public ContentSettings updates = new ContentSettings(); public RectTransform windowLayer, overLayer; public LoadingView loading; public Text failure;
        public App App { get; private set; }
        float nextCheck; string folder; PlayerStore saves;

        // Where this device keeps the game's files. A test that starts the game twice names the folder, to find it again.
        public static string Home
        {
            get
            {
#if FERRY_QA
                if (Environment.GetEnvironmentVariable("FERRY_HOME") is string home && home.Length > 0) return home;
#endif
                return Application.persistentDataPath;
            }
        }

        async void Start()
        {
            Application.targetFrameRate = 60;
            folder = Path.Combine(Home, "save");
            saves = new PlayerStore(new FileSaveStore(folder, "player", "qa", Application.isEditor));
            IContent source = content; string version = "", news = null; Action confirm = null;
            try
            {
#if FERRY_UPDATES
                if (!content)
                {
                    loading.Begin(StartLanguage());
                    var found = await Updates.ContentUpdates.Load(Settings(), new KeyValueStore(new FileSaveStore(folder, "content", "qa", false)), loading);
                    source = found.Index; version = found.Version; confirm = found.Confirm;
                    news = found.What == Updates.ContentUpdates.News.Later ? "update.later" : found.What == Updates.ContentUpdates.News.Broken ? "update.broken" : null;
                }
#else
                await System.Threading.Tasks.Task.CompletedTask;
#endif
                App = Compose(source);
            }
            catch (Exception error)
            {
                // Nothing was written: the player keeps the save as it is, and broken content is given up after a few starts.
                Debug.LogException(error);
                loading.gameObject.SetActive(false); failure.gameObject.SetActive(true);
                return;
            }
            App.ContentVersion = version;
            App.Open(WindowName.Home);
            loading.gameObject.SetActive(false);
            confirm?.Invoke();
            if (news != null) App.Toast.Show(App.T(news));
        }

#if FERRY_UPDATES
        ContentSettings Settings()
        {
#if FERRY_QA
            if (Environment.GetEnvironmentVariable("FERRY_CONTENT_SERVER") is string server && server.Length > 0) updates.server = server;
#endif
            return updates;
        }

        // Before there is an account: the language of the save when it can be read, else that of the device.
        string StartLanguage()
        {
            string saved = null;
            try { saved = saves.Load()?.settings.language; } catch (Exception) { }
            return string.IsNullOrEmpty(saved) ? DeviceLanguage : saved;
        }
#endif

        static string DeviceLanguage => Application.systemLanguage == SystemLanguage.Chinese || Application.systemLanguage == SystemLanguage.ChineseSimplified || Application.systemLanguage == SystemLanguage.ChineseTraditional ? "zh" : "en";

        App Compose(IContent source)
        {
            var tables = new GameTables(GameTables.Names.ToDictionary(name => name, name => source.Text("Config/" + name)));
            var simulated = new SimulatedPlatform();
            PlatformSimulation.Use(simulated);
            // A channel's own IPlatform takes this place in a release. Until then a release has no payments and no advertisements, and shows neither.
            IPlatform platform = new PrivacyGate(simulated);
            TestChannel test = null;
#if UNITY_EDITOR || DEVELOPMENT_BUILD || FERRY_QA
            platform = test = new TestChannel(simulated, platform);
#endif
            var overlay = Instantiate(source.Window("Overlay"), overLayer).GetComponent<Overlay>();
            var app = new App { Content = source, Platform = platform, Sounds = new Sounds(source), Toast = overlay.toast, Guide = overlay.guide, Version = Application.version };
            app.Session = new GameSession(tables, saves, new SystemClock(), PlayerStore.Copy);
            var orders = new KeyValueStore(new FileSaveStore(folder, "orders", "orders-editor", Application.isEditor));
            var store = new Store(app.Session, platform, orders, test != null);
            var local = new LocalOrders(simulated, orders, tables.All.Store);
            store.Use(local);
            app.Offers = new Offers(app, store);
            if (test != null) test.Ask = ChannelWindow.Asking(app);
            app.Labels = new Localization(new[] { "zh", "en" }, language => source.Text("Labels/" + language));
            app.Labels.SetLanguage(app.Labels.ResolveStartLanguage(app.Session.State.settings.language, -1, DeviceLanguage));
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
