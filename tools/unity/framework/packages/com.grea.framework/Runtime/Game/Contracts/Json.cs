using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Grea.Game.Contracts
{
    // A JSON object as JavaScript reads one: members in the order JavaScript enumerates them (array-index keys
    // ascending first, then the others in file order), a repeated key keeping its first position and last value.
    public sealed class JsonObject
    {
        readonly List<string> order = new List<string>();
        readonly Dictionary<string, object> values = new Dictionary<string, object>(StringComparer.Ordinal);

        public int Count => order.Count;
        public IReadOnlyList<string> Keys => order;
        public object this[string key] => values.TryGetValue(key, out var value) ? value : null;
        public bool Has(string key) => values.ContainsKey(key);
        public bool TryGet(string key, out object value) => values.TryGetValue(key, out value);

        // An object built from members in source order, enumerated as JavaScript would (array-index keys first).
        // For values a project decodes from its own formats into this form.
        public static JsonObject From(IEnumerable<KeyValuePair<string, object>> members)
        {
            if (members == null) throw new ArgumentNullException(nameof(members));
            var value = new JsonObject();
            foreach (var member in members)
                value.Set(member.Key ?? throw new ArgumentException("A member needs a key", nameof(members)), member.Value);
            value.Settle();
            return value;
        }

        internal void Set(string key, object value)
        {
            if (!values.ContainsKey(key)) order.Add(key);
            values[key] = value;
        }

        internal void Settle()
        {
            var indices = new List<string>();
            var names = new List<string>();
            foreach (var key in order) (Json.IsArrayIndex(key) ? indices : names).Add(key);
            if (indices.Count == 0) return;
            indices.Sort((a, b) => ulong.Parse(a, CultureInfo.InvariantCulture).CompareTo(ulong.Parse(b, CultureInfo.InvariantCulture)));
            order.Clear();
            order.AddRange(indices);
            order.AddRange(names);
        }
    }

    // A strict JSON reader: objects are JsonObject, arrays List<object>, numbers double, then string, bool and
    // null. Anything that is not JSON throws FormatException with the offset.
    public static class Json
    {
        public static object Parse(string text)
        {
            if (text == null) throw new ArgumentNullException(nameof(text));
            int at = 0;
            var value = Value(text, ref at, 0);
            Space(text, ref at);
            if (at != text.Length) throw Error(text, at, "trailing text");
            return value;
        }

        // A key JavaScript treats as an array index: a canonical decimal below 2^32 - 1.
        public static bool IsArrayIndex(string key)
        {
            if (key.Length == 0 || key.Length > 10 || (key.Length > 1 && key[0] == '0')) return false;
            foreach (var c in key) if (c < '0' || c > '9') return false;
            return ulong.Parse(key, CultureInfo.InvariantCulture) < uint.MaxValue;
        }

        const int MaxDepth = 256;

        static FormatException Error(string text, int at, string what) => new FormatException("JSON " + what + " at offset " + at);

        static void Space(string text, ref int at)
        {
            while (at < text.Length && (text[at] == ' ' || text[at] == '\t' || text[at] == '\n' || text[at] == '\r')) at++;
        }

        static object Value(string text, ref int at, int depth)
        {
            if (depth > MaxDepth) throw Error(text, at, "nesting too deep");
            Space(text, ref at);
            if (at >= text.Length) throw Error(text, at, "value missing");
            char c = text[at];
            if (c == '{') return Object(text, ref at, depth);
            if (c == '[') return Array(text, ref at, depth);
            if (c == '"') return String(text, ref at);
            if (c == '-' || (c >= '0' && c <= '9')) return Number(text, ref at);
            if (Word(text, ref at, "true")) return true;
            if (Word(text, ref at, "false")) return false;
            if (Word(text, ref at, "null")) return null;
            throw Error(text, at, "unexpected character");
        }

        static bool Word(string text, ref int at, string word)
        {
            if (string.CompareOrdinal(text, at, word, 0, word.Length) != 0) return false;
            at += word.Length;
            return true;
        }

        static JsonObject Object(string text, ref int at, int depth)
        {
            var result = new JsonObject();
            at++;
            Space(text, ref at);
            if (at < text.Length && text[at] == '}') { at++; return result; }
            for (;;)
            {
                Space(text, ref at);
                if (at >= text.Length || text[at] != '"') throw Error(text, at, "member name missing");
                string key = String(text, ref at);
                Space(text, ref at);
                if (at >= text.Length || text[at] != ':') throw Error(text, at, "':' missing");
                at++;
                result.Set(key, Value(text, ref at, depth + 1));
                Space(text, ref at);
                if (at < text.Length && text[at] == ',') { at++; continue; }
                if (at < text.Length && text[at] == '}') { at++; result.Settle(); return result; }
                throw Error(text, at, "',' or '}' missing");
            }
        }

        static List<object> Array(string text, ref int at, int depth)
        {
            var result = new List<object>();
            at++;
            Space(text, ref at);
            if (at < text.Length && text[at] == ']') { at++; return result; }
            for (;;)
            {
                result.Add(Value(text, ref at, depth + 1));
                Space(text, ref at);
                if (at < text.Length && text[at] == ',') { at++; continue; }
                if (at < text.Length && text[at] == ']') { at++; return result; }
                throw Error(text, at, "',' or ']' missing");
            }
        }

        static double Number(string text, ref int at)
        {
            int start = at;
            if (text[at] == '-') at++;
            if (at < text.Length && text[at] == '0') at++;
            else if (at < text.Length && text[at] >= '1' && text[at] <= '9') while (at < text.Length && char.IsDigit(text[at])) at++;
            else throw Error(text, at, "digit missing");
            if (at < text.Length && text[at] == '.')
            {
                at++;
                if (at >= text.Length || !char.IsDigit(text[at])) throw Error(text, at, "fraction digit missing");
                while (at < text.Length && char.IsDigit(text[at])) at++;
            }
            if (at < text.Length && (text[at] == 'e' || text[at] == 'E'))
            {
                at++;
                if (at < text.Length && (text[at] == '+' || text[at] == '-')) at++;
                if (at >= text.Length || !char.IsDigit(text[at])) throw Error(text, at, "exponent digit missing");
                while (at < text.Length && char.IsDigit(text[at])) at++;
            }
            // Round to the nearest double, as JavaScript does; out of range is an infinity, as JSON.parse gives.
            string number = text.Substring(start, at - start);
            // .NET Core returns infinity for an out-of-range number; the Mono runtime Unity runs on throws instead.
            // JSON.parse gives infinity, so both do here.
            try { return double.Parse(number, NumberStyles.Float, CultureInfo.InvariantCulture); }
            catch (OverflowException) { return number.StartsWith("-", StringComparison.Ordinal) ? double.NegativeInfinity : double.PositiveInfinity; }
        }

        static string String(string text, ref int at)
        {
            var output = new StringBuilder();
            at++;
            while (at < text.Length)
            {
                char c = text[at++];
                if (c == '"') return output.ToString();
                if (c < ' ') throw Error(text, at - 1, "control character in string");
                if (c != '\\') { output.Append(c); continue; }
                if (at >= text.Length) break;
                char e = text[at++];
                switch (e)
                {
                    case '"': output.Append('"'); break;
                    case '\\': output.Append('\\'); break;
                    case '/': output.Append('/'); break;
                    case 'b': output.Append('\b'); break;
                    case 'f': output.Append('\f'); break;
                    case 'n': output.Append('\n'); break;
                    case 'r': output.Append('\r'); break;
                    case 't': output.Append('\t'); break;
                    case 'u':
                        if (at + 4 > text.Length || !int.TryParse(text.Substring(at, 4), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out int code))
                            throw Error(text, at, "bad \\u escape");
                        output.Append((char)code);
                        at += 4;
                        break;
                    default: throw Error(text, at - 1, "bad escape");
                }
            }
            throw Error(text, at, "string not closed");
        }
    }
}
