using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // A picture that covers its parent whatever the shape of the screen is.
    [RequireComponent(typeof(Image))]
    public sealed class CoverImage : MonoBehaviour
    {
        void OnEnable() => Fit();
        void OnRectTransformDimensionsChange() => Fit();

        void Fit()
        {
            var image = GetComponent<Image>(); var parent = transform.parent as RectTransform;
            if (!image.sprite || !parent) return;
            var size = image.sprite.rect.size; var space = parent.rect.size;
            float scale = Mathf.Max(space.x / size.x, space.y / size.y);
            var rect = (RectTransform)transform;
            if (scale <= 0 || rect.sizeDelta == size * scale) return;
            rect.anchorMin = rect.anchorMax = rect.pivot = new Vector2(.5f, .5f);
            rect.anchoredPosition = Vector2.zero; rect.sizeDelta = size * scale;
        }
    }
}
