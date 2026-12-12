"""Source-facing mini-game Storage methods and a per-application persistent store."""

STORAGE_ROOTS = ('cc.sys.localStorage', 'localStorage', 'window.localStorage', 'GameGlobal.localStorage')
STORAGE_MEMBERS = ('getItem', 'setItem', 'removeItem', 'clear', 'key', 'length')
PATHS = tuple(path for root in STORAGE_ROOTS for path in (root, *(root + '.' + name for name in STORAGE_MEMBERS)))

TEMPLATE = r'''
    // Where the source local storage keeps its strings: JS string keys to JSON text values, in insertion order.
    // The exported project supplies the framework's key-value store (CreatorLocalStorage); a directory opens the
    // earlier single-file store this host still reads for migration.
    public interface IMiniGameStore {
        string GetItem(string key);
        void SetItem(string key, string value);
        void RemoveItem(string key);
        void Clear();
        System.Collections.Generic.IReadOnlyList<string> Keys { get; }
    }
    // Supply the mini-game platform's missing-key value explicitly. Keys are JS strings;
    // file paths are owned by the Unity host and never constructed from storage keys.
    public void OpenMiniGameStorage(string directory, object missingValue) {
        OpenMiniGameStorage(new MiniGameStorage(directory), missingValue);
    }
    // The rows of the earlier single-file store in a directory, in order; null when there is none.
    public static System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string,string>> ReadMiniGameStorage(string directory) {
        var store = new MiniGameStorage(directory);
        return store.Exists ? store.Read(rows => rows) : null;
    }
    public const string MiniGameStorageFile = "mini-game-storage.bin";
    public void OpenMiniGameStorage(IMiniGameStore store, object missingValue) {
        if (store == null) throw new System.ArgumentNullException(nameof(store));
        var json = CLASSNAME.GlobalValue("JSON");
        var storage = new CLASSNAMEObject();
        storage.DefineHidden("getItem", Fn(1, (r, a) => {
            string value = store.GetItem(CLASSNAME.ToStringValue(Arg(a, 0)));
            return value == null ? missingValue : (object)CLASSNAME.InvokeMember(json, "parse", new object[]{value});
        }));
        storage.DefineHidden("setItem", Fn(2, (r, a) => {
            string key = CLASSNAME.ToStringValue(Arg(a, 0));
            var encoded = (object)CLASSNAME.InvokeMember(json, "stringify", new object[]{Arg(a, 1)});
            if (!(encoded is string)) throw CLASSNAME.ThrowError("TypeError", "Storage value is not JSON serializable");
            store.SetItem(key, (string)encoded);
            return CLASSNAME.Undefined;
        }));
        storage.DefineHidden("removeItem", Fn(1, (r, a) => {
            store.RemoveItem(CLASSNAME.ToStringValue(Arg(a, 0)));
            return CLASSNAME.Undefined;
        }));
        storage.DefineHidden("clear", Fn(0, (r, a) => { store.Clear(); return CLASSNAME.Undefined; }));
        storage.DefineHidden("key", Fn(1, (r, a) => {
            var keys = new System.Collections.Generic.List<object>();
            foreach (var key in store.Keys) keys.Add(key);
            return CLASSNAME.Index(keys, Arg(a, 0));
        }));
        storage.DefineAccessor("length", Fn(0, (r, a) => (object)store.Keys.Count));
        CLASSNAME.BindHostPath("cc.sys.localStorage", storage);
        // window is an alias of the source global object. The mini-game adapter
        // exposes the same storage on GameGlobal and the Creator system object.
        CLASSNAME.BindHostPath("localStorage", storage);
        CLASSNAME.BindHostPath("GameGlobal.localStorage", storage);
        localStorageBound = true;
    }

    private bool localStorageBound;
    private sealed class MiniGameStorage : IMiniGameStore {
        private const int Format = 1;
        private readonly string dataPath, lockPath;
        internal MiniGameStorage(string directory) {
            if (string.IsNullOrEmpty(directory) || !System.IO.Path.IsPathRooted(directory))
                throw new System.ArgumentException("An absolute per-application storage directory is required");
            System.IO.Directory.CreateDirectory(directory);
            dataPath = System.IO.Path.Combine(directory, MiniGameStorageFile);
            lockPath = dataPath + ".lock";
        }
        internal bool Exists => System.IO.File.Exists(dataPath);
        public string GetItem(string key) => Read(rows => rows.Find(row => row.Key == key).Value);
        public void SetItem(string key, string value) => Change(rows => {
            var pair = new System.Collections.Generic.KeyValuePair<string,string>(key, value);
            int index = rows.FindIndex(row => row.Key == key);
            if (index < 0) rows.Add(pair); else rows[index] = pair;
        });
        public void RemoveItem(string key) => Change(rows => rows.RemoveAll(row => row.Key == key));
        public void Clear() => Change(rows => rows.Clear());
        public System.Collections.Generic.IReadOnlyList<string> Keys => Read(rows => rows.ConvertAll(row => row.Key));
        private System.IO.FileStream Acquire() {
            var timer = System.Diagnostics.Stopwatch.StartNew();
            while (true) {
                try { return new System.IO.FileStream(lockPath, System.IO.FileMode.OpenOrCreate,
                    System.IO.FileAccess.ReadWrite, System.IO.FileShare.None); }
                catch (System.IO.IOException) {
                    if (timer.ElapsedMilliseconds >= 2000) throw;
                    System.Threading.Thread.Sleep(10);
                }
            }
        }
        private System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string,string>> Load() {
            var rows = new System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string,string>>();
            if (!System.IO.File.Exists(dataPath)) return rows;
            using (var reader = new System.IO.BinaryReader(System.IO.File.OpenRead(dataPath))) {
                if (reader.ReadInt32() != Format) throw new System.IO.InvalidDataException("Unknown local storage format");
                while (reader.BaseStream.Position < reader.BaseStream.Length)
                    rows.Add(new System.Collections.Generic.KeyValuePair<string,string>(ReadText(reader), ReadText(reader)));
            }
            return rows;
        }
        // Preserve UTF-16 code units, including isolated surrogates in JS strings.
        private static string ReadText(System.IO.BinaryReader reader) {
            int count = reader.ReadInt32();
            if (count < 0 || count > (reader.BaseStream.Length - reader.BaseStream.Position) / 2)
                throw new System.IO.InvalidDataException("Truncated local storage string");
            var chars = new char[count];
            for (int i = 0; i < count; i++) chars[i] = (char)reader.ReadUInt16();
            return new string(chars);
        }
        private static void WriteText(System.IO.BinaryWriter writer, string text) {
            writer.Write(text.Length);
            foreach (char c in text) writer.Write((ushort)c);
        }
        internal T Read<T>(System.Func<System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string,string>>,T> read) {
            using (Acquire()) return read(Load());
        }
        internal void Change(System.Action<System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string,string>>> change) {
            using (Acquire()) {
                var rows = Load();
                change(rows);
                var temp = dataPath + "." + System.Guid.NewGuid().ToString("N") + ".tmp";
                try {
                    using (var file = new System.IO.FileStream(temp, System.IO.FileMode.CreateNew, System.IO.FileAccess.Write, System.IO.FileShare.None))
                    using (var writer = new System.IO.BinaryWriter(file)) {
                        writer.Write(Format);
                        foreach (var row in rows) { WriteText(writer, row.Key); WriteText(writer, row.Value); }
                        writer.Flush(); file.Flush(true);
                    }
                    if (System.IO.File.Exists(dataPath)) System.IO.File.Replace(temp, dataPath, null);
                    else System.IO.File.Move(temp, dataPath);
                } finally { if (System.IO.File.Exists(temp)) System.IO.File.Delete(temp); }
            }
        }
    }
'''
