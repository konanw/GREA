using UnityEngine;
using UnityEngine.UI;

namespace Game.Presentation
{
    /// <summary>Takes touches over its whole rectangle without drawing anything.</summary>
    [RequireComponent(typeof(CanvasRenderer))]
    public sealed class HitArea : Graphic
    {
        protected override void OnPopulateMesh(VertexHelper vertices) => vertices.Clear();
    }
}
