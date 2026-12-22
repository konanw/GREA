using System.Collections.Generic;
using System.Text;
using UnityEngine;
using UnityEngine.UI;

namespace Grea
{
    /// <summary>Creator's line height and line breaks on Unity's Text, whose own ones depend on the font and split numbers.</summary>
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
            var settings = text.GetGenerationSettings(new Vector2(width, 0));
            var shown = (text as CreatorText)?.Broken(ref settings) ?? text.text;
            return generator.Populate(shown, settings) ? generator.lineCount : 0;
        }

        // Creator's label_symbolRex: these never start a line.
        const string Closing = "!,.:;'}]%?>、‘“》？。，！";
        static readonly TextGenerator ruler = new TextGenerator();

        // Characters a line may break beside: CJK, kana, Hangul, full-width forms and emoji.
        static bool IsHan(char c) => c >= '\u2E80' && c <= '\uDFFF' || c >= '\uF900' && c <= '\uFAFF' ||
            c >= '\uFE30' && c <= '\uFE4F' || c >= '\uFF00' && c <= '\uFFEF';

        public static bool HasHan(string text)
        {
            foreach (char c in text ?? "") if (IsHan(c)) return true;
            return false;
        }

        /// <summary>The text broken into lines that fit the width; null when it needs no break. With best fit, at the largest size
        /// whose lines also fit the height. The settings then draw the result without further wrapping.</summary>
        internal static string Break(string text, ref TextGenerationSettings settings)
        {
            var plain = settings;
            plain.horizontalOverflow = HorizontalWrapMode.Overflow;
            bool shrinks = settings.resizeTextForBestFit;
            plain.resizeTextForBestFit = false;
            int size = shrinks ? settings.resizeTextMaxSize : settings.fontSize;
            var result = BreakAt(text, ref plain, size);
            float height = settings.generationExtents.y * settings.scaleFactor;
            if (shrinks && height > 0 && ruler.GetPreferredHeight(result ?? text, plain) > height) {
                int low = Mathf.Max(1, settings.resizeTextMinSize), high = size - 1;
                while (low < high) {
                    int middle = (low + high + 1) / 2;
                    var tried = BreakAt(text, ref plain, middle);
                    if (ruler.GetPreferredHeight(tried ?? text, plain) <= height) low = middle; else high = middle - 1;
                }
                result = BreakAt(text, ref plain, low) ?? text;
            }
            if (result != null) settings = plain;
            return result;
        }

        static string BreakAt(string text, ref TextGenerationSettings plain, int size)
        {
            plain.fontSize = size;
            var measured = plain;
            measured.generationExtents = Vector2.zero;
            measured.verticalOverflow = VerticalWrapMode.Overflow;
            if (!ruler.Populate(text, measured) || ruler.characterCount < text.Length) return null;
            return Break(text, ruler.characters, plain.generationExtents.x * plain.scaleFactor);
        }

        static string Break(string text, IList<UICharInfo> characters, float limit)
        {
            if (limit <= 0) return null;
            var lines = new StringBuilder(text.Length + 8);
            int start = 0; // Of the word that is being read; everything before it is in lines.
            float line = 0, word = 0;
            char previous = '\n';
            bool broken = false;
            for (int i = 0; i < text.Length; i++) {
                char c = text[i];
                if (c == '\n') {
                    lines.Append(text, start, i + 1 - start);
                    start = i + 1; line = word = 0; previous = c;
                    continue;
                }
                float width = characters[i].charWidth;
                if (width <= 0) continue; // Markup stays where it is.
                if (MayBreak(previous, c)) {
                    lines.Append(text, start, i - start);
                    start = i; line += word; word = 0;
                }
                if (!char.IsWhiteSpace(c) && line + word + width > limit + .01f) {
                    if (line > 0) { lines.Append('\n'); line = 0; broken = true; }
                    if (word > 0 && word + width > limit + .01f) { // A word longer than the line.
                        lines.Append(text, start, i - start).Append('\n');
                        start = i; word = 0; broken = true;
                    }
                }
                word += width; previous = c;
            }
            return broken ? lines.Append(text, start, text.Length - start).ToString() : null;
        }

        static bool MayBreak(char previous, char next)
        {
            if (previous == '\n' || char.IsWhiteSpace(next) || char.IsLowSurrogate(next)) return false;
            return char.IsWhiteSpace(previous) || Closing.IndexOf(next) < 0 && (IsHan(previous) || IsHan(next));
        }
    }
}
