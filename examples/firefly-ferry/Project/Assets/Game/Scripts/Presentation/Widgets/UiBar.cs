using UnityEngine;

namespace Ferry.Presentation
{
    // A bar that grows from the left; its fill keeps round ends because the rectangle changes, not the picture.
    public sealed class UiBar : MonoBehaviour
    {
        public RectTransform fill;
        float shown = -1;

        public void Set(float share, bool smooth = false)
        {
            share = Mathf.Clamp01(share);
            shown = smooth && shown >= 0 ? Mathf.MoveTowards(shown, share, Time.unscaledDeltaTime * 1.6f) : share;
            fill.anchorMin = Vector2.zero; fill.anchorMax = new Vector2(shown, 1); fill.offsetMin = fill.offsetMax = Vector2.zero;
            fill.gameObject.SetActive(shown > .005f);
        }
    }
}
