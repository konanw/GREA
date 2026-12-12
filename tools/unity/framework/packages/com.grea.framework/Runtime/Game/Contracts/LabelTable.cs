using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Grea.Game.Contracts
{
    // One language's label file: a flat JSON object from label key to text.
    public sealed class LabelTable
    {
        public static readonly LabelTable Empty = new LabelTable(new List<KeyValuePair<string, string>>());

        readonly Dictionary<string, string> byKey;
        // Lookup by text walks keys in JavaScript property order: array-index keys
        // ascending, then the remaining keys in file order.
        readonly List<KeyValuePair<string, string>> ordered;

        LabelTable(List<KeyValuePair<string, string>> entries)
        {
            byKey = new Dictionary<string, string>(entries.Count, StringComparer.Ordinal);
            foreach (var entry in entries) byKey[entry.Key] = entry.Value;
            var indices = new List<KeyValuePair<string, string>>();
            var names = new List<KeyValuePair<string, string>>();
            // A repeated key keeps its first position and its last value, as in a JSON object.
            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (var entry in entries)
            {
                if (!seen.Add(entry.Key)) continue;
                var item = new KeyValuePair<string, string>(entry.Key, byKey[entry.Key]);
                (IsArrayIndex(entry.Key) ? indices : names).Add(item);
            }
            indices.Sort((a, b) => uint.Parse(a.Key, CultureInfo.InvariantCulture).CompareTo(uint.Parse(b.Key, CultureInfo.InvariantCulture)));
            indices.AddRange(names);
            ordered = indices;
        }

        public int Count => byKey.Count;

        public bool TryGet(string key, out string text) => byKey.TryGetValue(key ?? string.Empty, out text);

        public string KeyOf(string text)
        {
            foreach (var entry in ordered)
                if (entry.Value == text) return entry.Key;
            return null;
        }

        static bool IsArrayIndex(string key)
        {
            if (key.Length == 0 || key.Length > 10 || (key.Length > 1 && key[0] == '0')) return false;
            foreach (char c in key) if (c < '0' || c > '9') return false;
            return ulong.Parse(key, CultureInfo.InvariantCulture) < uint.MaxValue;
        }

        // A table from entries already read, in their source order (a JavaScript object's own string-valued
        // properties, say); a repeated key keeps its first position and its last value, as Parse does.
        public static LabelTable From(IEnumerable<KeyValuePair<string, string>> entries)
        {
            if (entries == null) throw new ArgumentNullException(nameof(entries));
            var list = new List<KeyValuePair<string, string>>();
            foreach (var entry in entries)
            {
                if (entry.Key == null || entry.Value == null) throw new ArgumentException("A label needs a key and a text");
                list.Add(entry);
            }
            return new LabelTable(list);
        }

        public static LabelTable Parse(string json)
        {
            if (json == null) throw new ArgumentNullException(nameof(json));
            var reader = new Reader(json);
            var entries = reader.ReadObject();
            reader.End();
            return new LabelTable(entries);
        }

        sealed class Reader
        {
            readonly string text;
            int at;

            internal Reader(string text)
            {
                this.text = text;
                if (text.Length > 0 && text[0] == '﻿') at = 1;
            }

            internal List<KeyValuePair<string, string>> ReadObject()
            {
                var entries = new List<KeyValuePair<string, string>>();
                Expect('{');
                Skip();
                if (Peek() == '}') { at++; return entries; }
                while (true)
                {
                    Skip();
                    string key = ReadString();
                    Expect(':');
                    Skip();
                    entries.Add(new KeyValuePair<string, string>(key, ReadString()));
                    Skip();
                    char next = Next();
                    if (next == '}') return entries;
                    if (next != ',') throw Error("expected ',' or '}'");
                }
            }

            internal void End()
            {
                Skip();
                if (at != text.Length) throw Error("unexpected trailing text");
            }

            string ReadString()
            {
                Skip();
                if (Next() != '"') throw Error("label values must be strings");
                var output = new StringBuilder();
                while (true)
                {
                    char c = Next();
                    if (c == '"') return output.ToString();
                    if (c < ' ') throw Error("control character in string");
                    if (c != '\\') { output.Append(c); continue; }
                    char escaped = Next();
                    switch (escaped)
                    {
                        case '"': case '\\': case '/': output.Append(escaped); break;
                        case 'b': output.Append('\b'); break;
                        case 'f': output.Append('\f'); break;
                        case 'n': output.Append('\n'); break;
                        case 'r': output.Append('\r'); break;
                        case 't': output.Append('\t'); break;
                        case 'u':
                            if (at + 4 > text.Length) throw Error("short unicode escape");
                            output.Append((char)int.Parse(text.Substring(at, 4), NumberStyles.HexNumber, CultureInfo.InvariantCulture));
                            at += 4;
                            break;
                        default: throw Error("unknown escape");
                    }
                }
            }

            void Skip()
            {
                while (at < text.Length && (text[at] == ' ' || text[at] == '\t' || text[at] == '\n' || text[at] == '\r')) at++;
            }

            void Expect(char c)
            {
                Skip();
                if (Next() != c) throw Error("expected '" + c + "'");
            }

            char Peek() => at < text.Length ? text[at] : '\0';

            char Next()
            {
                if (at >= text.Length) throw Error("unexpected end");
                return text[at++];
            }

            FormatException Error(string message) => new FormatException("Label JSON " + message + " at " + at);
        }
    }
}
