using UnityEngine;
using UnityEngine.UI;

namespace Grea
{
    // SkeletonGraphic draws uGUI's plain quad first and its own mesh over it. Without skeleton data only the quad is left,
    // a white box where Creator draws nothing.
    [AddComponentMenu("")]
    [DisallowMultipleComponent]
    public sealed class CreatorSkeletonMesh : BaseMeshEffect
    {
        public override void ModifyMesh(VertexHelper vertices) => vertices.Clear();
    }
}
