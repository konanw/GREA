using System;
using System.Collections.Generic;
using System.Text;
using Grea.Foundation.Contracts;

namespace Grea.Game.Contracts
{
    // String keys to string values, as a browser or mini-game local storage keeps them, saved as one document in an
    // ISaveStore (FileSaveStore writes it atomically with a checksum). Every change writes the document; a change
    // that leaves the store as it was writes nothing. Insertion order is kept for Key(i).
    // An ISharedSaveStore may be written by another process as well: then every operation takes its lock and reads
    // the document again first, so each one sees, and keeps, what the other process wrote.
    public sealed class KeyValueStore
    {
        readonly ISaveStore store;
        readonly ISharedSaveStore shared;
        readonly List<string> keys = new List<string>();
        readonly Dictionary<string, string> values = new Dictionary<string, string>(StringComparer.Ordinal);

        public KeyValueStore(ISaveStore store)
        {
            this.store = store ?? throw new ArgumentNullException(nameof(store));
            shared = store as ISharedSaveStore;
            if (shared == null) Load();
            else using (shared.Lock()) Load();
        }

        public int Length => Locked(() => keys.Count);

        // The keys in insertion order (a copy).
        public IReadOnlyList<string> Keys => Locked(() => (IReadOnlyList<string>)keys.ToArray());

        // Null when the key is absent, as getItem returns null.
        public string GetItem(string key) => Locked(() => key != null && values.TryGetValue(key, out var value) ? value : null);

        public string Key(int index) => Locked(() => index >= 0 && index < keys.Count ? keys[index] : null);

        public void SetItem(string key, string value)
        {
            if (key == null) throw new ArgumentNullException(nameof(key));
            if (value == null) throw new ArgumentNullException(nameof(value));
            Change(() =>
            {
                if (values.TryGetValue(key, out var old) && old == value) return false;
                if (!values.ContainsKey(key)) keys.Add(key);
                values[key] = value;
                return true;
            });
        }

        public void RemoveItem(string key)
        {
            if (key == null) return;
            Change(() =>
            {
                if (!values.Remove(key)) return false;
                keys.Remove(key);
                return true;
            });
        }

        public void Clear() => Change(() =>
        {
            if (keys.Count == 0) return false;
            keys.Clear();
            values.Clear();
            return true;
        });

        // Moving an earlier store in: the rows go in, in order and in one write, only while this store is empty.
        // Returns false, changing nothing, when the store already holds a key. A repeated key keeps its first position
        // and its last value.
        public bool ImportIfEmpty(IEnumerable<KeyValuePair<string, string>> rows)
        {
            if (rows == null) throw new ArgumentNullException(nameof(rows));
            var list = new List<KeyValuePair<string, string>>(rows);
            foreach (var row in list)
                if (row.Key == null || row.Value == null) throw new ArgumentException("An imported row needs a key and a value");
            bool imported = false;
            Change(() =>
            {
                if (keys.Count > 0) return false;
                imported = true;
                foreach (var row in list)
                {
                    if (!values.ContainsKey(row.Key)) keys.Add(row.Key);
                    values[row.Key] = row.Value;
                }
                return keys.Count > 0;
            });
            return imported;
        }

        void Load()
        {
            keys.Clear();
            values.Clear();
            var text = store.Read();
            if (!string.IsNullOrEmpty(text)) Decode(text);
        }

        T Locked<T>(Func<T> read)
        {
            if (shared == null) return read();
            using (shared.Lock()) { Load(); return read(); }
        }

        void Change(Func<bool> change)
        {
            if (shared == null) { if (change()) Save(); return; }
            using (shared.Lock())
            {
                Load();
                if (change()) Save();
            }
        }

        void Save() => store.Write(Encode());

        // A JSON object of strings, in insertion order.
        string Encode()
        {
            var text = new StringBuilder("{");
            for (int i = 0; i < keys.Count; i++)
            {
                if (i > 0) text.Append(',');
                Quote(text, keys[i]);
                text.Append(':');
                Quote(text, values[keys[i]]);
            }
            return text.Append('}').ToString();
        }

        // A surrogate without its pair (JavaScript strings may hold one) is written as \uXXXX, so the document stays
        // valid UTF-8 and reads back the same UTF-16 code units.
        static void Quote(StringBuilder text, string value)
        {
            text.Append('"');
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (char.IsHighSurrogate(c) && i + 1 < value.Length && char.IsLowSurrogate(value[i + 1]))
                {
                    text.Append(c).Append(value[++i]);
                    continue;
                }
                if (char.IsSurrogate(c))
                {
                    text.Append("\\u").Append(((int)c).ToString("x4"));
                    continue;
                }
                switch (c)
                {
                    case '"': text.Append("\\\""); break;
                    case '\\': text.Append("\\\\"); break;
                    case '\n': text.Append("\\n"); break;
                    case '\r': text.Append("\\r"); break;
                    case '\t': text.Append("\\t"); break;
                    default:
                        if (c < 0x20) text.Append("\\u").Append(((int)c).ToString("x4"));
                        else text.Append(c);
                        break;
                }
            }
            text.Append('"');
        }

        // Reads what Encode writes; anything else is refused rather than guessed.
        void Decode(string text)
        {
            int at = 0;
            Skip(text, ref at);
            Expect(text, ref at, '{');
            Skip(text, ref at);
            if (Peek(text, at) == '}') { at++; End(text, at); return; }
            while (true)
            {
                Skip(text, ref at);
                string key = ReadString(text, ref at);
                Skip(text, ref at);
                Expect(text, ref at, ':');
                Skip(text, ref at);
                string value = ReadString(text, ref at);
                if (!values.ContainsKey(key)) keys.Add(key);
                values[key] = value;
                Skip(text, ref at);
                char next = Peek(text, at++);
                if (next == '}') break;
                if (next != ',') throw new FormatException("Key-value document: expected ',' or '}' at " + (at - 1));
            }
            End(text, at);
        }

        static char Peek(string text, int at) => at < text.Length ? text[at] : '\0';
        static void Skip(string text, ref int at) { while (at < text.Length && char.IsWhiteSpace(text[at])) at++; }
        static void End(string text, int at) { Skip(text, ref at); if (at != text.Length) throw new FormatException("Key-value document: trailing data at " + at); }

        static void Expect(string text, ref int at, char c)
        {
            if (Peek(text, at) != c) throw new FormatException("Key-value document: expected '" + c + "' at " + at);
            at++;
        }

        static string ReadString(string text, ref int at)
        {
            Expect(text, ref at, '"');
            var value = new StringBuilder();
            while (true)
            {
                if (at >= text.Length) throw new FormatException("Key-value document: unterminated string");
                char c = text[at++];
                if (c == '"') return value.ToString();
                if (c != '\\') { value.Append(c); continue; }
                char e = Peek(text, at++);
                switch (e)
                {
                    case '"': value.Append('"'); break;
                    case '\\': value.Append('\\'); break;
                    case '/': value.Append('/'); break;
                    case 'n': value.Append('\n'); break;
                    case 'r': value.Append('\r'); break;
                    case 't': value.Append('\t'); break;
                    case 'b': value.Append('\b'); break;
                    case 'f': value.Append('\f'); break;
                    case 'u':
                        if (at + 4 > text.Length) throw new FormatException("Key-value document: short \\u escape");
                        value.Append((char)Convert.ToInt32(text.Substring(at, 4), 16));
                        at += 4;
                        break;
                    default: throw new FormatException("Key-value document: bad escape at " + (at - 1));
                }
            }
        }
    }
}
