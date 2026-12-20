using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class SettingsWindow : FerryWindow
    {
        public Button close, chinese, english, privacy, cloud; public Slider music, effects; public Text version;

        protected override void Build()
        {
            Bind(close, Close); Bind(chinese, () => Language("zh")); Bind(english, () => Language("en")); Bind(cloud, () => App.Open(WindowName.Cloud)); Bind(privacy, () => App.Toast.Show(App.T("privacy.text")));
            music.onValueChanged.AddListener(value => App.Sounds.SetVolumes(value, effects.value)); effects.onValueChanged.AddListener(value => App.Sounds.SetVolumes(music.value, value));
        }

        void Language(string language) { if (App.Try(() => App.Session.Set(settings => settings.language = language)) && App.Labels.SetLanguage(language)) App.Labels.Reload(); }
        // Volumes are heard at once and saved when the window closes.
        protected override void Closed() { if (App.Session.State.settings.music != music.value || App.Session.State.settings.effects != effects.value) App.Try(() => App.Session.Set(settings => { settings.music = music.value; settings.effects = effects.value; })); }
        protected override void Opened() { music.SetValueWithoutNotify(App.Session.State.settings.music); effects.SetValueWithoutNotify(App.Session.State.settings.effects); }

        protected override void Refresh()
        {
            cloud.gameObject.SetActive(App.Cloud != null);
            version.text = App.T("settings.version", App.Version) + (App.ContentVersion.Length > 0 ? "   " + App.T("settings.content", App.ContentVersion) : "");
            chinese.image.color = App.Labels.Language == "zh" ? Color.white : new Color(.62f, .6f, .72f); english.image.color = App.Labels.Language == "en" ? Color.white : new Color(.62f, .6f, .72f);
        }
    }
}
