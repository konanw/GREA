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
            var platform = new SimulatedPlatform();         // A channel's own IPlatform takes this place in a release.
            PlatformSimulation.Use(platform);
            var save = new FileSaveStore(Path.Combine(Application.persistentDataPath, "save"), "player", "qa", Application.isEditor);
            var app = new App { Content = source, Platform = platform, Sounds = new Sounds(source), Toast = toast, Guide = guide, Version = Application.version };
            app.Session = new GameSession(tables, new PlayerStore(save), new SystemClock(), PlayerStore.Copy);
            app.Labels = new Localization(new[] { "zh", "en" }, language => source.Text("Labels/" + language));
            bool chinese = Application.systemLanguage == SystemLanguage.Chinese || Application.systemLanguage == SystemLanguage.ChineseSimplified || Application.systemLanguage == SystemLanguage.ChineseTraditional;
            app.Labels.SetLanguage(app.Labels.ResolveStartLanguage(app.Session.State.settings.language, -1, chinese ? "zh" : "en"));
            app.Labels.Reload();
            app.Sounds.SetVolumes(app.Session.State.settings.music, app.Session.State.settings.effects);
            FerryWindows.Register(app, source, windowLayer);
            return app;
        }

        void Update() => App?.Sounds.Advance();
        void OnApplicationPause(bool paused) => App?.Sounds.Pause(paused);
        void OnDestroy() => App?.Sounds.Dispose();
    }
}
