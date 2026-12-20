using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // Points at something the player has not used yet. It never blocks input.
    public sealed class Guide : MonoBehaviour
    {
        public RectTransform hand, box; public Text text;
        RectTransform target;

        void Awake() => Hide();
        public bool Showing => box.gameObject.activeSelf;
        public void Hide() { target = null; hand.gameObject.SetActive(false); box.gameObject.SetActive(false); }

        // height: where the text stands, from 0 at the bottom of the screen to 1.
        public void Show(string message, RectTransform at, float height = .7f)
        {
            text.text = message; target = at;
            box.gameObject.SetActive(true); hand.gameObject.SetActive(at);
            box.anchorMin = box.anchorMax = new Vector2(.5f, height);
            Motion.Pop(box);
        }

        void LateUpdate()
        {
            if (!target) { if (hand.gameObject.activeSelf) Hide(); return; }
            if (!target.gameObject.activeInHierarchy) { Hide(); return; }
            var corners = new Vector3[4]; target.GetWorldCorners(corners);
            float nod = Mathf.Abs(Mathf.Sin(Time.unscaledTime * 4)) * 14;
            hand.position = (corners[0] + corners[2]) / 2;
            hand.anchoredPosition += new Vector2(26, -46 - nod);
        }
    }
}
