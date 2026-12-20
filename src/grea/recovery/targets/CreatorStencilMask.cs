using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.UI;

namespace Grea
{
    // Creator uses a node-local geometric hit test for children of a mask.
    // Image and custom stencil pixels affect rendering; their input area is the node rectangle.
    public sealed class CreatorStencilMask : Mask
    {
        [SerializeField] int shape;
        [SerializeField] bool inverted;
        [SerializeField] Graphic stencilOnly;
        Material hiddenMaterial;
        public int Shape => shape;
        public bool Inverted => inverted;

        public void SetHitShape(int kind, bool inverse)
        {
            shape = kind;
            inverted = inverse;
        }

        public void SetStencilGraphic(Graphic graphic)
        {
            if (graphic && graphic != this.graphic)
                throw new System.ArgumentException("Expected this mask's graphic", nameof(graphic));
            stencilOnly = graphic;
            UpdateStencilGraphic(enabled);
        }

        /// <summary>Whether this graphic exists only to write the mask's stencil and shows no source picture.</summary>
        public bool IsStencilOnly(Graphic graphic) => graphic && StencilOnlyGraphic() == graphic;

        public void SetClippingEnabled(bool active)
        {
            enabled = active;
            UpdateStencilGraphic(active);
        }

        void UpdateStencilGraphic(bool active)
        {
            if (StencilOnlyGraphic() is Graphic writer && writer) writer.enabled = active;
        }

        Graphic StencilOnlyGraphic()
        {
            if (showMaskGraphic) return null;
            if (stencilOnly) return stencilOnly;
            // Earlier exports saved a frame-less Image for a rectangular mask without an ownership field.
            return shape == 0 && !inverted && graphic is Image image && !image.overrideSprite &&
                !image.GetComponent<CreatorSpriteMesh>() ? image : null;
        }

        protected override void OnEnable()
        {
            UpdateStencilGraphic(true);
            base.OnEnable();
        }

        protected override void OnDisable()
        {
            base.OnDisable();
            if (!enabled) UpdateStencilGraphic(false);
        }

        public override Material GetModifiedMaterial(Material baseMaterial)
        {
            // While the GameObject was inactive, toggling Mask.enabled may have skipped its callbacks.
            // An enabled stencil-only Graphic must still write neither color nor stencil after reactivation.
            var next = !MaskEnabled() && StencilOnlyGraphic()
                ? StencilMaterial.Add(baseMaterial, 0, StencilOp.Keep, CompareFunction.Always, 0, 0, 0)
                : null;
            StencilMaterial.Remove(hiddenMaterial);
            hiddenMaterial = next;
            return next ? next : base.GetModifiedMaterial(baseMaterial);
        }

        protected override void OnDestroy()
        {
            StencilMaterial.Remove(hiddenMaterial);
            base.OnDestroy();
        }

        public override bool IsRaycastLocationValid(Vector2 screenPoint, Camera eventCamera)
        {
            if (!isActiveAndEnabled) return true;
            if (rectTransform.localToWorldMatrix.determinant == 0 ||
                !RectTransformUtility.ScreenPointToLocalPointInRectangle(rectTransform, screenPoint, eventCamera, out var point))
                return false;
            var rect = rectTransform.rect;
            bool inside;
            if (shape == 1) {
                var radius = rect.size * .5f;
                var offset = point - rect.center;
                inside = radius.x > 0 && radius.y > 0 &&
                    offset.x * offset.x / (radius.x * radius.x) + offset.y * offset.y / (radius.y * radius.y) < 1;
            } else {
                inside = point.x >= rect.xMin && point.x <= rect.xMax && point.y >= rect.yMin && point.y <= rect.yMax;
            }
            return inverted ? !inside : inside;
        }
    }
}
