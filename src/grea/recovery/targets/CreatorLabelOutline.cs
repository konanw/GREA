using TMPro;
using UnityEngine;
using UnityEngine.UI;

namespace Grea
{
    [ExecuteAlways, DisallowMultipleComponent]
    public sealed class CreatorLabelOutline : MonoBehaviour
    {
        [SerializeField] Graphic target;
        [SerializeField] CreatorOutlineText textEffect;
        [SerializeField] NativeStaticTextOutline distanceField;
        [SerializeField] Color32 color = UnityEngine.Color.white;
        [SerializeField, Min(0)] float width = 1;
        bool refreshOnEnable;

        internal Color32 Color
        {
            get => color;
            set { color = value; Refresh(); }
        }

        public float Width
        {
            get => width;
            internal set { width = value; Refresh(); }
        }

        public Graphic Target => target;
        public Color32 Ink => color;

        /// <summary>Draw this outline around a label outside the compatibility code.</summary>
        public void Configure(Graphic label, float size, Color32 ink)
        {
            width = size;
            color = ink;
            Bind(label);
        }

        internal void Adopt(Component imported)
        {
            if (target) return;
            if (imported is Outline old) {
                old.enabled = false;
                target = old.GetComponent<Graphic>();
            } else if (imported is NativeStaticTextOutline outline) {
                distanceField = outline;
                target = outline.Target;
            } else if (imported is TMP_Text text) {
                target = text;
                distanceField = text.GetComponent<NativeStaticTextOutline>();
            }
        }

        internal void Bind(Graphic label)
        {
            if (target != label) ReleaseEffects();
            target = label;
            Refresh();
        }

        void OnEnable() => refreshOnEnable = true;
        void OnDisable()
        {
            if (textEffect) textEffect.Configure(0,color);
            if (distanceField) distanceField.enabled = false;
        }
        void OnDestroy() => ReleaseEffects();

        void LateUpdate()
        {
            if (!refreshOnEnable) return;
            refreshOnEnable = false;
            Refresh();
        }

        void ReleaseEffects()
        {
            if (textEffect) textEffect.enabled = false;
            if (distanceField) distanceField.enabled = false;
            textEffect = null;
            distanceField = null;
        }

        void Refresh()
        {
            if (!target) return;
            float radius = enabled && width > 0 && !float.IsInfinity(width) && color.a > 0 ? width : 0;
            if (target is Text text) {
                if (!textEffect) textEffect = text.GetComponent<CreatorOutlineText>() ?? text.gameObject.AddComponent<CreatorOutlineText>();
                textEffect.Configure(radius,color);
            } else if (target is TMP_Text tmp && tmp.font && tmp.font.material && tmp.font.material.HasProperty("_GradientScale")) {
                if (!distanceField) distanceField = tmp.GetComponent<NativeStaticTextOutline>() ?? tmp.gameObject.AddComponent<NativeStaticTextOutline>();
                if (!distanceField.UsesPairedRendering || distanceField.Target != tmp || distanceField.SourceOutlineWidth != radius ||
                    !((Color32)distanceField.SourceOutlineColor).Equals(color))
                    distanceField.ConfigurePaired(tmp,radius,color,null);
                distanceField.enabled = radius > 0;
            } else ReleaseEffects(); // Creator bitmap fonts retain their authored atlas pixels.
        }
    }
}
