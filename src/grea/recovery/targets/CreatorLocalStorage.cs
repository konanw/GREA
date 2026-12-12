using System;
using System.Collections.Generic;
using System.IO;
using Grea.Foundation.Runtime;
using Grea.Game.Contracts;
using UnityEngine;
using Profile = @@NAMESPACE@@.@@PROFILE@@;

namespace Grea
{
    // The source local storage kept in the standard framework: KeyValueStore over a FileSaveStore under the storage
    // directory (local-storage/save.v1). The file store is shared, so each operation holds its lock and reads the
    // save again, as the earlier store did. Opening recovers an interrupted write, then moves an earlier
    // single-file store in once.
    public static class CreatorLocalStorage
    {
        // A mini-game platform allows a local storage of several megabytes; the earlier store had no bound.
        public const int MaxBytes = 64 * 1024 * 1024;
        public const string Namespace = "local-storage", QaNamespace = "local-storage-qa";

        public static Profile.IMiniGameStore Open(string directory)
        {
            if (string.IsNullOrEmpty(directory) || !Path.IsPathRooted(directory))
                throw new ArgumentException("An absolute per-application storage directory is required");
            var files = new FileSaveStore(directory, Namespace, QaNamespace, false, MaxBytes);
            // The application's explicit recovery: a checksum-valid interrupted write is committed, a damaged save is
            // set aside for its backup. A save with no valid copy throws rather than starting empty.
            string recovered;
            using (files.Lock()) recovered = files.Recover();
            if (recovered != "empty" && recovered != "main-preserved")
                Debug.LogWarning("GREA local storage recovered: " + recovered);
            var store = new KeyValueStore(files);
            Migrate(directory, store);
            return new Store(store);
        }

        // The earlier store's rows go in, in order and in one write, while the new store is empty; the earlier file
        // is then renamed, never deleted. When the new store already holds keys the earlier file is left as it is.
        static void Migrate(string directory, KeyValueStore store)
        {
            var legacy = Path.Combine(directory, Profile.MiniGameStorageFile);
            if (!File.Exists(legacy)) return;
            var rows = Profile.ReadMiniGameStorage(directory) ?? new List<KeyValuePair<string, string>>();
            if (!store.ImportIfEmpty(rows))
            {
                Debug.LogWarning("GREA local storage: an earlier store remains beside a non-empty save and was not imported: " + legacy);
                return;
            }
            var moved = legacy + ".migrated";
            if (File.Exists(moved)) moved += "-" + DateTime.UtcNow.ToString("yyyyMMddHHmmss");
            File.Move(legacy, moved);
            Debug.Log("GREA local storage: moved " + rows.Count + " entries from the earlier store; it is kept as " + moved);
        }

        sealed class Store : Profile.IMiniGameStore
        {
            readonly KeyValueStore store;
            public Store(KeyValueStore store) { this.store = store; }
            public string GetItem(string key) => store.GetItem(key);
            public void SetItem(string key, string value) => store.SetItem(key, value);
            public void RemoveItem(string key) => store.RemoveItem(key);
            public void Clear() => store.Clear();
            public IReadOnlyList<string> Keys => store.Keys;
        }
    }
}
