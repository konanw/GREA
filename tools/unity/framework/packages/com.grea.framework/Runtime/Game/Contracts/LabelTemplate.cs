using System;
using System.Collections.Generic;
using System.Text;

namespace Grea.Game.Contracts
{
    // Label text uses numbered placeholders such as "获得{0}{1}". Every occurrence of a
    // placeholder is replaced, one argument after another, so an argument that itself
    // contains "{1}" is replaced again by the next argument (texts rely on the
    // order). Replacement text follows the JavaScript String.replace rules
    // source clients use: "$$", "$&", "$`" and "$'" are special, other "$" stay.
    public static class LabelTemplate
    {
        public static string Format(string template, IReadOnlyList<string> arguments)
        {
            if (string.IsNullOrEmpty(template)) return string.Empty;
            if (arguments == null) return template;
            for (int i = 0; i < arguments.Count; i++)
                template = ReplaceAll(template, "{" + i + "}", arguments[i] ?? "null");
            return template;
        }

        static string ReplaceAll(string input, string placeholder, string replacement)
        {
            int at = input.IndexOf(placeholder, StringComparison.Ordinal);
            if (at < 0) return input;
            var output = new StringBuilder(input.Length + replacement.Length);
            int copied = 0;
            while (at >= 0)
            {
                output.Append(input, copied, at - copied);
                AppendExpanded(output, replacement, input, at, placeholder.Length);
                copied = at + placeholder.Length;
                at = input.IndexOf(placeholder, copied, StringComparison.Ordinal);
            }
            output.Append(input, copied, input.Length - copied);
            return output.ToString();
        }

        static void AppendExpanded(StringBuilder output, string replacement, string input, int at, int length)
        {
            for (int i = 0; i < replacement.Length; i++)
            {
                char c = replacement[i];
                if (c != '$' || i + 1 >= replacement.Length) { output.Append(c); continue; }
                switch (replacement[i + 1])
                {
                    case '$': output.Append('$'); i++; break;
                    case '&': output.Append(input, at, length); i++; break;
                    case '`': output.Append(input, 0, at); i++; break;
                    case '\'': output.Append(input, at + length, input.Length - at - length); i++; break;
                    default: output.Append(c); break;
                }
            }
        }
    }
}
