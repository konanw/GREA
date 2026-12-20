using UnityEngine;
using UnityEngine.UI;

namespace Game.Presentation
{
    /// <summary>A place for an exchangeable picture, which fills the place, keeps its own size or is fitted into it.</summary>
    [RequireComponent(typeof(Image))]
    public sealed class IconSlot : MonoBehaviour
    {
        public enum Fit { Fill, OwnSize, Inside, Cover, MatchWidth, MatchHeight }

        [SerializeField] Fit fit;
        [SerializeField] bool shrinkOnly;

        /// <summary>Shows a picture, or nothing for null.</summary>
        public void Show(Sprite sprite)
        {
            var image = GetComponent<Image>();
            image.sprite = sprite;
            image.enabled = sprite;
            if (sprite && TryGetComponent(out AspectRatioFitter fitter))
            {
                fitter.aspectRatio = sprite.rect.width / sprite.rect.height;
                return;
            }
            // Image keeps the proportions itself when the picture may also grow.
            if (!sprite || fit == Fit.Fill || fit == Fit.Inside && !shrinkOnly) return;
            var size = sprite.rect.size;
            if (fit != Fit.OwnSize && transform.parent is RectTransform place && size.x > 0 && size.y > 0)
            {
                float across = place.rect.width / size.x, down = place.rect.height / size.y;
                var scale = fit switch { Fit.MatchWidth => across, Fit.MatchHeight => down, Fit.Cover => Mathf.Max(across, down), _ => Mathf.Min(across, down) };
                size *= shrinkOnly ? Mathf.Min(1, scale) : scale;
            }
            var rect = (RectTransform)transform;
            rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal, size.x);
            rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Vertical, size.y);
        }
    }
}
