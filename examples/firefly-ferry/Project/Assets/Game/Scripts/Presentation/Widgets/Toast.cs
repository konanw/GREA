using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // Short messages over everything.
    public sealed class Toast : MonoBehaviour
    {
        public RectTransform box; public CanvasGroup group; public Text text;

        void Awake() { group.alpha = 0; group.blocksRaycasts = false; }

        public void Show(string message)
        {
            text.text = message;
            Motion.Run(box, 1.9f, t => { group.alpha = Mathf.Clamp01(Mathf.Min(t * 12, (1 - t) * 5)); box.anchoredPosition = new Vector2(0, Mathf.Lerp(-30, 0, Motion.Out(Mathf.Clamp01(t * 8)))); });
        }
    }
}
