using System.Collections.Generic;
using System.Text;
using System.Text.RegularExpressions;

namespace Grea
{
    // cc.RichText markup as Unity's rich text. Creator closes the last open tag with any closing tag, </c> above all, and
    // closes what is still open at the end; Unity shows a tag that is not closed by its own name as plain text.
    public static class CreatorRichMarkup
    {
        static readonly Regex tag = new Regex(@"<\s*(/?)\s*([A-Za-z]*)\s*(?:=\s*([^\s<>/]+))?([^<>]*?)(/?)\s*>", RegexOptions.CultureInvariant);

        public static string ToUnity(string source)
        {
            if (string.IsNullOrEmpty(source)) return source ?? "";
            var result = new StringBuilder();
            var open = new Stack<string>();
            int from = 0;
            foreach (Match match in tag.Matches(source)) {
                result.Append(Characters(source.Substring(from, match.Index - from)));
                from = match.Index + match.Length;
                if (match.Groups[1].Value == "/") {
                    if (open.Count > 0) Close(result, open.Pop());
                    continue;
                }
                string name = match.Groups[2].Value.ToLowerInvariant(), value = match.Groups[3].Value.Trim('"', '\'');
                if (name == "br") { result.Append('\n'); continue; }
                // An image stands alone. Outlines, links and underlines have no counterpart; their text stays.
                if (name == "img") continue;
                string kept = null;
                if ((name == "color" || name == "size") && value.Length > 0) { kept = name; result.Append('<').Append(name).Append('=').Append(value).Append('>'); }
                else if (name == "b" || name == "i") { kept = name; result.Append('<').Append(name).Append('>'); }
                if (match.Groups[5].Value != "/") open.Push(kept);
                else Close(result, kept);
            }
            result.Append(Characters(source.Substring(from)));
            while (open.Count > 0) Close(result, open.Pop());
            return result.ToString();
        }

        /// The outline around the whole text: the tag that stands before the first character. Creator can also outline a part.
        public static bool Outline(string source, out string color, out float width)
        {
            color = "#ffffff"; width = 1;
            int from = 0;
            foreach (Match match in tag.Matches(source ?? "")) {
                if (match.Index > from || match.Groups[1].Value == "/" ) return false;
                from = match.Index + match.Length;
                if (match.Groups[2].Value.ToLowerInvariant() != "outline") continue;
                foreach (Match pair in Regex.Matches(match.Value, @"(color|width)\s*=\s*([^\s<>/]+)", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)) {
                    var value = pair.Groups[2].Value.Trim('"', '\'');
                    if (pair.Groups[1].Value.ToLowerInvariant() == "color") color = value;
                    else if (float.TryParse(value, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var number)) width = number;
                }
                return width > 0;
            }
            return false;
        }

        static void Close(StringBuilder result, string name)
        {
            if (name != null) result.Append("</").Append(name).Append('>');
        }

        static string Characters(string text) => text.IndexOf('&') < 0 ? text
            : text.Replace("&lt;", "<").Replace("&gt;", ">").Replace("&quot;", "\"").Replace("&apos;", "'").Replace("&amp;", "&");
    }
}
