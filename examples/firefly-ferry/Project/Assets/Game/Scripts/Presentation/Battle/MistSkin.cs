using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // Hands Ferry/Mist what it needs with the vertices, so that all mists share one material and are drawn together.
    public sealed class MistSkin : BaseMeshEffect
    {
        float flash, gone;

        public void Set(float white, float dissolved)
        {
            if (Mathf.Approximately(white, flash) && Mathf.Approximately(dissolved, gone)) return;
            flash = white; gone = dissolved; graphic.SetVerticesDirty();
        }

        public override void ModifyMesh(VertexHelper mesh)
        {
            var point = new UIVertex();
            for (int i = 0; i < mesh.currentVertCount; i++) { mesh.PopulateUIVertex(ref point, i); point.uv1 = new Vector4(flash, gone); mesh.SetUIVertex(point, i); }
        }
    }
}
