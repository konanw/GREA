using UnityEngine;
using UnityEngine.UI;

namespace Game.Presentation
{
    /// <summary>Shows the pictures of this object and everything below it in shades of gray. Texts keep their color.</summary>
    public sealed class GrayEffect : MonoBehaviour
    {
        [SerializeField] Material material;
        [SerializeField] bool gray;

        public bool Gray
        {
            get => gray;
            set
            {
                gray = value;
                Apply();
            }
        }

        public void Apply()
        {
            foreach (var graphic in GetComponentsInChildren<MaskableGraphic>(true))
                if (graphic is Image or ShapeGraphic && (gray || graphic.material == material)) graphic.material = gray ? material : null;
        }
    }
}
