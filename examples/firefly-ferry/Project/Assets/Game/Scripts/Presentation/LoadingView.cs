using System.Linq;
using Ferry.Services;
using Grea.Game.Contracts;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // The screen while content is looked for and loaded. It belongs to the scene and brings its own copy of the texts, for the game's content is not there yet.
    public sealed class LoadingView : MonoBehaviour, ILoadingScreen
    {
        public Text text; public UiBar bar; public Button skip; public Text skipText; public TextAsset[] labels;
        JsonObject table; float since;

        public bool Skipped { get; private set; }

        public void Begin(string language)
        {
            table = (JsonObject)Json.Parse(labels.First(one => one.name == language).text);
            skipText.text = (string)table["update.skip"]; skip.onClick.AddListener(() => Skipped = true); Progress(-1); gameObject.SetActive(true);
        }

        public void Say(string key, params string[] values) => text.text = string.Format((string)table[key], values);

        public void Progress(float share)
        {
            bool shown = share >= 0; if (shown && !bar.gameObject.activeSelf) since = Time.unscaledTime;
            bar.gameObject.SetActive(shown); if (shown) bar.Set(share);
            skip.gameObject.SetActive(shown && Time.unscaledTime - since > 1);      // Not for a download that is over at once.
        }
    }
}
