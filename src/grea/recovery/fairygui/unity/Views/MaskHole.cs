using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.UI;

namespace Game.Presentation
{
    /// <summary>Cuts the shape of its graphic out of the mask above it, so that the objects drawn after it show around the shape only.
    /// uGUI's own Mask can only show what lies inside a shape.</summary>
    [RequireComponent(typeof(Graphic))]
    public sealed class MaskHole : MonoBehaviour, IMaterialModifier
    {
        Material cut;

        void OnEnable() => GetComponent<Graphic>().SetMaterialDirty();

        void OnDisable()
        {
            StencilMaterial.Remove(cut);
            cut = null;
            GetComponent<Graphic>().SetMaterialDirty();
        }

        public Material GetModifiedMaterial(Material material)
        {
            var depth = isActiveAndEnabled ? MaskUtilities.GetStencilDepth(transform, MaskUtilities.FindRootSortOverrideCanvas(transform)) : 0;
            if (depth == 0) return material;
            // The mask directly above owns the highest bit in use; taking it away hides what is drawn there later.
            var bit = 1 << (depth - 1);
            var changed = StencilMaterial.Add(material, 0, StencilOp.Replace, CompareFunction.Always, 0, 255, bit);
            StencilMaterial.Remove(cut);
            return cut = changed;
        }
    }
}
