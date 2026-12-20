using UnityEngine;
using UnityEngine.UI;

namespace Grea
{
    /// <summary>Creator's line height on Unity's Text, whose own line advance depends on the font.</summary>
    public static class CreatorTextLayout
    {
        // textUtils.BASELINE_RATIO, Creator 2.4 and 3.x: a label is its lines plus this part of one line high.
        public const float BaselineRatio = .26f;

        public static void SetLineHeight(Text text, float lineHeight)
        {
            if (!text || text.fontSize <= 0 || lineHeight <= 0) return;
            // Font.lineHeight is measured at Font.fontSize; a font that reports neither advances by its own size.
            float natural = text.font && text.font.fontSize > 0 && text.font.lineHeight > 0
                ? (float)text.font.lineHeight / text.font.fontSize : 1f;
            text.lineSpacing = lineHeight / (text.fontSize * natural);
        }

        public static float Height(int lines, float lineHeight) => (Mathf.Max(lines, 1) + BaselineRatio) * lineHeight;

        public static int Lines(Text text, float width)
        {
            var generator = text.cachedTextGeneratorForLayout;
            return generator.Populate(text.text, text.GetGenerationSettings(new Vector2(width, 0))) ? generator.lineCount : 0;
        }
    }
}
