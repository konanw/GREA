using System;
using System.Collections.Generic;

namespace Grea.Game.Contracts
{
    // What a keyed table does when two records share a key. The record list always keeps both.
    public enum DuplicateKeys
    {
        // The table data is wrong: loading fails and names the key.
        Throw,
        // The first record keeps the key (a lookup that stops at the first match).
        KeepFirst,
        // The last record takes the key (a map filled by assigning each record in turn).
        KeepLast,
    }

    // Records in file order with a lookup by key: `table.Get(id)`, as a source `getById`.
    public sealed class KeyedTable<TKey, TRecord> where TRecord : class
    {
        readonly List<TRecord> records = new List<TRecord>();
        readonly Dictionary<TKey, TRecord> byKey;
        readonly Func<TRecord, TKey> keyOf;
        readonly DuplicateKeys duplicates;

        public KeyedTable(string name, Func<TRecord, TKey> keyOf, DuplicateKeys duplicates = DuplicateKeys.Throw,
                          IEqualityComparer<TKey> comparer = null)
        {
            Name = name ?? throw new ArgumentNullException(nameof(name));
            this.keyOf = keyOf ?? throw new ArgumentNullException(nameof(keyOf));
            this.duplicates = duplicates;
            byKey = new Dictionary<TKey, TRecord>(comparer ?? EqualityComparer<TKey>.Default);
        }

        public string Name { get; }
        public IReadOnlyList<TRecord> Records => records;
        public int Count => records.Count;

        // Null for a missing key, as the source lookup returns nothing.
        public TRecord Get(TKey key) => key != null && byKey.TryGetValue(key, out var record) ? record : null;
        public bool TryGet(TKey key, out TRecord record)
        {
            record = Get(key);
            return record != null;
        }

        // The key a record is filed under.
        public TKey KeyOf(TRecord record) => keyOf(record ?? throw new ArgumentNullException(nameof(record)));

        public void Add(TRecord record)
        {
            if (record == null) throw new ArgumentNullException(nameof(record));
            var key = keyOf(record);
            if (key == null) throw new FormatException("Table " + Name + " has a record without a key");
            if (byKey.ContainsKey(key))
            {
                if (duplicates == DuplicateKeys.Throw) throw new FormatException("Table " + Name + " repeats key " + key);
                if (duplicates == DuplicateKeys.KeepLast) byKey[key] = record;
            }
            else byKey.Add(key, record);
            records.Add(record);
        }

        public void Clear()
        {
            records.Clear();
            byKey.Clear();
        }
    }

    // Records of a keyed table grouped by the sheet each came from, for documents that are an object of sheets.
    // A record belongs to the first sheet that brought its key; a later sheet with the same key updates it in place.
    public sealed class SheetGroups<TKey, TRecord> where TRecord : class
    {
        readonly List<string> order = new List<string>();
        readonly Dictionary<string, KeyedTable<TKey, TRecord>> sheets = new Dictionary<string, KeyedTable<TKey, TRecord>>(StringComparer.Ordinal);

        public IReadOnlyList<string> Sheets => order;
        // Null for a sheet no document named.
        public IReadOnlyList<TRecord> RecordsOf(string sheet) => sheet != null && sheets.TryGetValue(sheet, out var table) ? table.Records : null;
        public TRecord Get(string sheet, TKey key) => sheet != null && sheets.TryGetValue(sheet, out var table) ? table.Get(key) : null;

        internal KeyedTable<TKey, TRecord> Open(string sheet, Func<TRecord, TKey> keyOf)
        {
            if (!sheets.TryGetValue(sheet, out var table))
            {
                sheets.Add(sheet, table = new KeyedTable<TKey, TRecord>(sheet, keyOf, DuplicateKeys.KeepLast));
                order.Add(sheet);
            }
            return table;
        }

        public void Clear()
        {
            order.Clear();
            sheets.Clear();
        }
    }

    // The project's tables by name, loaded together from one source of documents. Each table registers how to
    // read its document; a table without a document is reported, not guessed.
    public sealed class ConfigTables
    {
        readonly List<Entry> entries = new List<Entry>();
        readonly HashSet<string> names = new HashSet<string>(StringComparer.Ordinal);

        sealed class Entry
        {
            public string Name;
            public Action Clear;
            // The document, and whether it adds to the records already loaded instead of replacing them.
            public Action<object, bool> Load;
        }

        // Raised after a Load in which every table loaded.
        public event Action Loaded;
        // Raised after each LoadDocuments: the tables that had a document, and whether the load merged.
        public event Action<IReadOnlyList<string>, bool> DocumentsLoaded;

        public IReadOnlyCollection<string> Names => names;

        // A table whose document is an array of records (or an object of records, read in JavaScript order).
        public KeyedTable<TKey, TRecord> Keyed<TKey, TRecord>(string name, Func<TRecord, TKey> keyOf, Func<JsonObject, TRecord> decode,
                                                             DuplicateKeys duplicates = DuplicateKeys.Throw) where TRecord : class
        {
            if (decode == null) throw new ArgumentNullException(nameof(decode));
            var table = new KeyedTable<TKey, TRecord>(name, keyOf, duplicates);
            Register(name, table.Clear, (document, merge) =>
            {
                if (!merge) table.Clear();
                foreach (var item in Items(name, document)) table.Add(decode(Record(name, item)));
            });
            return table;
        }

        // A table that already exists, filled as a decode that assigns each item onto the record its key finds:
        // fill(item, null) makes a new record, fill(item, record) updates the record of an item's key in place, which
        // keeps its position. An item without the key field always makes a new record. With sheets, the document is
        // an object of sheets, each an array or object of records, and the records are grouped by sheet as well.
        public KeyedTable<TKey, TRecord> Keyed<TKey, TRecord>(string name, KeyedTable<TKey, TRecord> table, string keyField,
                                                             Func<JsonObject, TRecord, TRecord> fill,
                                                             SheetGroups<TKey, TRecord> sheets = null) where TRecord : class
        {
            if (table == null) throw new ArgumentNullException(nameof(table));
            if (string.IsNullOrEmpty(keyField)) throw new ArgumentException("A keyed table needs its key field", nameof(keyField));
            if (fill == null) throw new ArgumentNullException(nameof(fill));
            void Put(object item, KeyedTable<TKey, TRecord> sheet)
            {
                var record = Record(name, item);
                var existing = record.TryGet(keyField, out var key) && key is TKey found ? table.Get(found) : null;
                if (existing != null) { fill(record, existing); return; }
                var created = fill(record, null) ?? throw new InvalidOperationException("Table " + name + " made no record");
                table.Add(created);
                sheet?.Add(created);
            }
            Register(name, () => { table.Clear(); sheets?.Clear(); }, (document, merge) =>
            {
                if (!merge) { table.Clear(); sheets?.Clear(); }
                if (sheets == null)
                {
                    foreach (var item in Items(name, document)) Put(item, null);
                    return;
                }
                var groups = document as JsonObject ?? throw new FormatException("Table " + name + " is not an object of sheets");
                foreach (var sheet in groups.Keys)
                {
                    var group = sheets.Open(sheet, table.KeyOf);
                    foreach (var item in Items(name + "/" + sheet, groups[sheet])) Put(item, group);
                }
            });
            return table;
        }

        // A table whose document is one record; the holder receives it on each load.
        public void Single(string name, Action<JsonObject> load)
        {
            if (load == null) throw new ArgumentNullException(nameof(load));
            Register(name, () => { }, (document, merge) => load(document as JsonObject ?? throw new FormatException("Table " + name + " is not an object")));
        }

        // A one-record table filled by fill(document, record): a new record, or with a merging load the current one.
        public void Single<TRecord>(string name, Func<TRecord> current, Action<TRecord> set, Func<JsonObject, TRecord, TRecord> fill)
            where TRecord : class
        {
            if (current == null) throw new ArgumentNullException(nameof(current));
            if (set == null) throw new ArgumentNullException(nameof(set));
            if (fill == null) throw new ArgumentNullException(nameof(fill));
            Register(name, () => set(null), (document, merge) =>
                set(fill(document as JsonObject ?? throw new FormatException("Table " + name + " is not an object"), merge ? current() : null)));
        }

        // Clears and reloads every table from read(name) (JSON text, or null when the table has no document).
        // Returns the tables that had no document; a malformed document throws, naming the table.
        public IReadOnlyList<string> Load(Func<string, string> read)
        {
            if (read == null) throw new ArgumentNullException(nameof(read));
            var missing = new List<string>();
            foreach (var entry in entries)
            {
                entry.Clear();
                string text = read(entry.Name);
                if (text == null) { missing.Add(entry.Name); continue; }
                object document;
                try { document = Json.Parse(text); }
                catch (FormatException error) { throw new FormatException("Table " + entry.Name + ": " + error.Message, error); }
                entry.Load(document, false);
            }
            if (missing.Count == 0) Loaded?.Invoke();
            return missing;
        }

        // Loads the tables document(name) gives, already decoded into the form Json.Parse returns (JsonObject,
        // List<object>, double, string, bool, null): for a project format other than JSON text. A table without a
        // document keeps its records, as a dispatch that never reaches it; with merge, records are added to and
        // updated in place instead of replaced. Returns the tables that had no document.
        public IReadOnlyList<string> LoadDocuments(Func<string, object> document, bool merge = false)
        {
            if (document == null) throw new ArgumentNullException(nameof(document));
            var missing = new List<string>();
            var loaded = new List<string>();
            foreach (var entry in entries)
            {
                var value = document(entry.Name);
                if (value == null) { missing.Add(entry.Name); continue; }
                entry.Load(value, merge);
                loaded.Add(entry.Name);
            }
            DocumentsLoaded?.Invoke(loaded, merge);
            return missing;
        }

        void Register(string name, Action clear, Action<object, bool> load)
        {
            if (string.IsNullOrEmpty(name)) throw new ArgumentException("A table needs a name", nameof(name));
            if (!names.Add(name)) throw new InvalidOperationException("Table " + name + " is registered twice");
            entries.Add(new Entry { Name = name, Clear = clear, Load = load });
        }

        static JsonObject Record(string name, object item) =>
            item as JsonObject ?? throw new FormatException("Table " + name + " has a record that is not an object");

        static IEnumerable<object> Items(string name, object document)
        {
            if (document is List<object> list) return list;
            if (document is JsonObject map)
            {
                var items = new List<object>(map.Count);
                foreach (var key in map.Keys) items.Add(map[key]);
                return items;
            }
            throw new FormatException("Table " + name + " is neither an array nor an object of records");
        }
    }
}
