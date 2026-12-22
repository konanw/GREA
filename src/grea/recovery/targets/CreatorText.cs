using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;

namespace Grea
{
    /// <summary>
    /// Unity's Text with Creator's line breaks. Unity breaks Chinese text between any two characters, also inside a number;
    /// Creator keeps a word or number whole and closing punctuation behind the character before it. The text itself is unchanged.
    /// </summary>
    public class CreatorText : Text
    {
        readonly UIVertex[] quad = new UIVertex[4];
        string lastText, lastBroken;
        TextGenerationSettings lastAsked, lastSettings;

        /// The text with its line breaks and the settings to draw it with, or null where Unity's own result is right.
        internal string Broken(ref TextGenerationSettings settings)
        {
            if (settings.horizontalOverflow != HorizontalWrapMode.Wrap || !CreatorTextLayout.HasHan(text)) return null;
            if (lastText != text || !lastAsked.Equals(settings)) {
                lastText = text;
                lastAsked = lastSettings = settings;
                lastBroken = CreatorTextLayout.Break(text, ref lastSettings);
            }
            if (lastBroken == null) return null;
            // An input field finds its caret by the index of a character, so its text keeps every character in place.
            var field = GetComponentInParent<InputField>(true);
            if (field && field.textComponent == this) return null;
            settings = lastSettings;
            return lastBroken;
        }

        public override float preferredHeight
        {
            get {
                var settings = GetGenerationSettings(new Vector2(GetPixelAdjustedRect().size.x, 0));
                var broken = font ? Broken(ref settings) : null;
                return broken == null ? base.preferredHeight : cachedTextGeneratorForLayout.GetPreferredHeight(broken, settings) / pixelsPerUnit;
            }
        }

        protected override void OnPopulateMesh(VertexHelper toFill)
        {
            if (!font) return;
            // Measuring can rebuild the font's texture, which would ask for this mesh again.
            m_DisableFontTextureRebuiltCallback = true;
            var settings = GetGenerationSettings(rectTransform.rect.size);
            var broken = Broken(ref settings);
            if (broken == null) {
                base.OnPopulateMesh(toFill);
                m_DisableFontTextureRebuiltCallback = false;
                return;
            }
            cachedTextGenerator.PopulateWithErrors(broken, settings, gameObject);
            Draw(cachedTextGenerator.verts, toFill);
            m_DisableFontTextureRebuiltCallback = false;
        }

        void Draw(IList<UIVertex> vertices, VertexHelper mesh)
        {
            mesh.Clear();
            if (vertices.Count == 0) return;
            float unit = 1f / pixelsPerUnit;
            var first = (Vector2)vertices[0].position * unit;
            Vector3 toPixel = PixelAdjustPoint(first) - first;
            for (int i = 0; i + 3 < vertices.Count; i += 4) {
                for (int corner = 0; corner < 4; corner++) {
                    quad[corner] = vertices[i + corner];
                    quad[corner].position = quad[corner].position * unit + toPixel;
                }
                mesh.AddUIVertexQuad(quad);
            }
        }
    }
}
