using UnityEngine;

namespace Game.Presentation
{
    /// <summary>Shows the baked light of its renderer. The pictures belong to the scene, see <see cref="BakedLightmaps"/>.</summary>
    [ExecuteAlways, DisallowMultipleComponent, RequireComponent(typeof(Renderer))]
    public sealed class BakedLight : MonoBehaviour
    {
        static readonly int Map = Shader.PropertyToID("_BakedLight"), Place = Shader.PropertyToID("_BakedLight_ST"), On = Shader.PropertyToID("_HasBakedLight");
        static MaterialPropertyBlock block;

        [SerializeField] int index;
        [SerializeField] Vector4 place = new(1, 1, 0, 0);

        public void Set(int lightmap, Vector4 scaleOffset)
        {
            index = lightmap;
            place = scaleOffset;
            Show();
        }

        void OnEnable()
        {
            BakedLightmaps.Changed += Show;
            Show();
        }

        void OnDisable() => BakedLightmaps.Changed -= Show;

        void Show()
        {
            var picture = BakedLightmaps.Get(index);
            var shown = GetComponent<Renderer>();
            block ??= new MaterialPropertyBlock();
            shown.GetPropertyBlock(block);
            if (picture) block.SetTexture(Map, picture);
            block.SetVector(Place, place);
            block.SetFloat(On, picture ? 1 : 0);
            shown.SetPropertyBlock(block);
        }
    }
}
