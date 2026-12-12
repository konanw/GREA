using UnityEngine;
using UnityEngine.UI;

namespace Grea
{
    // CCSprite._validateRender in Creator 2.4 requires a frame. uGUI's empty Image draws a quad.
    [AddComponentMenu("")]
    [DisallowMultipleComponent]
    [RequireComponent(typeof(Image))]
    public sealed class CreatorSpriteMesh : BaseMeshEffect
    {
        public override void ModifyMesh(VertexHelper vertices)
        {
            if (!IsActive() || !(graphic is Image image) || image.overrideSprite) return;
            if (TryGetComponent<Mask>(out var mask) && mask.MaskEnabled() && mask.graphic == image) return;
            vertices.Clear();
        }
    }
}
