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
        float nextCheck, nextSync; string folder; PlayerStore saves;

        // Where this device keeps the game's files. A test names a folder of its own.
        public static string Home
        {
            get
            {
#if FERRY_QA || UNITY_EDITOR
                if (Environment.GetEnvironmentVariable("FERRY_HOME") is string home && home.Length > 0) return home;
#endif
                return Application.persistentDataPath;
            }
        }

        // A file of its own for everything that is kept; the Editor has another set than the game that is installed on this machine.
        // If the game ended while it was saving, that is finished or put aside first; otherwise nothing could be saved again.
        FileSaveStore Saved(string name)
        {
            var store = new FileSaveStore(folder, name, name + "-editor", Application.isEditor);
            // No whole copy to go back to. Whoever reads the save decides: a damaged one stops the start, a first one that was never finished is a new save.
            try { store.Recover(); } catch (InvalidDataException) { }
            return store;
        }

        async void Start()
        {
            Application.targetFrameRate = 60;
            folder = Path.Combine(Home, "save");
            IContent source = content; string version = "", news = null; Action confirm = null;
            try
            {
                saves = new PlayerStore(Saved("player"));
#if FERRY_UPDATES
                if (!content)
                {
                    loading.Begin(StartLanguage());
                    var found = await Updates.ContentUpdates.Load(Settings(), new KeyValueStore(Saved("content")), loading);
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
            var app = new App { Content = source, Platform = platform, Sounds = new Sounds(source), Toast = overlay.toast, Guide = overlay.guide, Shine = overlay.shine, Version = Application.version };
            overlay.shine.Begin(source);
            app.Session = new GameSession(tables, saves, new SystemClock(), PlayerStore.Copy);
            var orders = new KeyValueStore(Saved("orders"));
            var store = new Store(app.Session, platform, orders, test != null);
            var local = new LocalOrders(simulated, orders, tables.All.Store);
            store.Use(local);
            app.Offers = new Offers(app, store);
#if FERRY_CLOUD
            if (Server() is LocalServer server)
            {
                simulated.LoginProvider = "companion"; simulated.LoginCode = server.credential; simulated.LoginAccount = server.account.Length > 0 ? server.account : "ferryman";
                // The channel tells the server about a payment, whatever becomes of the game meanwhile.
                simulated.Paid += (request, receipt) => Tell(server.channel, request);
                var account = new Cloud.CloudAccount(server.url, app.Session, platform, simulated, new SystemClock(), new KeyValueStore(Saved("cloud")), Saved("player-backup"));
                app.Cloud = account; bool? used = null; var seen = CloudState.Off;
                void Follow()
                {
                    if (used != account.Enabled) { used = account.Enabled; store.Use(account.Enabled ? account.Orders : local); }
                    if (account.State == CloudState.Choice) nextSync = 0;                                                   // Ask the player now.
                    if (account.State == CloudState.Synced && seen != CloudState.Synced) nextCheck = 0;                     // The server may have goods that were paid for.
                    if (account.State != CloudState.Syncing) seen = account.State;
                }
                account.Changed += Follow; Follow();
                app.Session.Changed += () => nextSync = Time.unscaledTime + 5;
            }
#endif
            if (test != null) test.Ask = ChannelWindow.Asking(app);
            app.Labels = new Localization(new[] { "zh", "en" }, language => source.Text("Labels/" + language));
            app.Labels.SetLanguage(app.Labels.ResolveStartLanguage(app.Session.State.settings.language, -1, DeviceLanguage));
            app.Labels.Reload();
            app.Sounds.SetVolumes(app.Session.State.settings.music, app.Session.State.settings.effects);
            FerryWindows.Register(app, source, windowLayer);
            return app;
        }

#if FERRY_CLOUD
        // The server of serve.py on this machine; a game that is released names its own server here. Only an address of this machine is believed, because the
        // note could have been put there by anybody. In a project the note lies beside Assets, on a device in the game's data folder.
        static LocalServer Server()
        {
            string text = null, path = Path.Combine(Application.isEditor ? Path.GetDirectoryName(Application.dataPath) : Home, "LocalServer.json");
#if FERRY_QA
            text = Environment.GetEnvironmentVariable("GREA_SERVER_READY_JSON");
#endif
            if (string.IsNullOrEmpty(text) && File.Exists(path)) text = File.ReadAllText(path);
            var server = string.IsNullOrEmpty(text) ? null : JsonUtility.FromJson<LocalServer>(text);
            return server != null && Uri.TryCreate(server.url, UriKind.Absolute, out var address) && address.IsLoopback ? server : null;
        }

        static readonly System.Net.Http.HttpClient Channel = new System.Net.Http.HttpClient();

        static async void Tell(string channel, PaymentRequest paid)
        {
            try { (await Channel.PostAsync(channel + "/pay", new System.Net.Http.StringContent("{\"orderId\":\"" + paid.OrderId + "\",\"amountMinor\":" + paid.AmountMinor + ",\"currency\":\"" + paid.Currency + "\"}"))).Dispose(); }
            catch (Exception error) { Debug.LogWarning("The test channel did not answer: " + error.Message); }
        }
#endif

        void Update()
        {
            if (App == null) return;
            App.Sounds.Advance(); Sync();
            // A payment may be confirmed long after it was made. Never during a battle, where a window would cover the river.
            if (Time.unscaledTime < nextCheck || App.IsOpen(WindowName.Battle)) return;
            nextCheck = Time.unscaledTime + 30;
            if (App.Session.State.settings.privacy) App.Watch(App.Offers.Check());
        }

        // Some seconds after the last change, every half minute while the server was not reached, and every minute for what another device did. Not during a battle, which ends with a change of its own.
        void Sync()
        {
            if (App?.Cloud == null || !App.Cloud.Enabled || App.IsOpen(WindowName.Battle) || Time.unscaledTime < nextSync) return;
            nextSync = Time.unscaledTime + (App.Cloud.State == CloudState.Synced ? 60 : 30);
            if (App.Cloud.State == CloudState.Choice) { if (!App.IsOpen(WindowName.Conflict)) App.Open(WindowName.Conflict); }
            else App.Watch(App.Cloud.Sync());
        }

        void OnApplicationPause(bool paused) { App?.Sounds.Pause(paused); nextSync = nextCheck = 0; if (paused) Sync(); }
        void OnDestroy() => App?.Sounds.Dispose();
    }
}
