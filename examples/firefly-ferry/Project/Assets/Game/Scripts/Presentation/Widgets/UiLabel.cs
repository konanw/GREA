using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // A text that never changes except with the language. Texts with numbers are set by their window.
    [RequireComponent(typeof(Text))]
    public sealed class UiLabel : MonoBehaviour
    {
        public string key;
        public void Apply(App app) => GetComponent<Text>().text = app.T(key);
    }
}
