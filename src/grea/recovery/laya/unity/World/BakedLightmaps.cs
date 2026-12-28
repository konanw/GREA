using System;
using UnityEngine;

namespace Game.Presentation
{
    /// <summary>The baked light pictures of the open scene.</summary>
    [ExecuteAlways, DisallowMultipleComponent]
    public sealed class BakedLightmaps : MonoBehaviour
    {
        static BakedLightmaps current;

        [SerializeField] Texture2D[] pictures = Array.Empty<Texture2D>();

        public static event Action Changed;

        public static Texture2D Get(int index) => current && index >= 0 && index < current.pictures.Length ? current.pictures[index] : null;

        public void Set(Texture2D[] lightmaps)
        {
            pictures = lightmaps;
            Changed?.Invoke();
        }

        void OnEnable()
        {
            current = this;
            Changed?.Invoke();
        }

        void OnDisable()
        {
            if (current == this) current = null;
        }
    }
}
