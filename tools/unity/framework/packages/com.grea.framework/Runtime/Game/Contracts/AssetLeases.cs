using System;
using System.Collections.Generic;

namespace Grea.Game.Contracts
{
    // A loaded asset as a content source returns it: the object, whether the engine still has it, and how to let it go.
    public interface IContentHandle
    {
        object Asset { get; }
        bool Alive { get; }
        void Release();
    }

    // Where assets come from: a key (an address or path) and the type wanted; null when there is no such asset.
    public interface IContentSource
    {
        IContentHandle Load(string key, Type type);
    }

    public enum AssetRetention
    {
        // An asset nobody holds stays loaded for the session and is only counted as releasable.
        KeepForSession,
        // An asset nobody holds is released on the next Advance, unless it was taken again before that.
        ReleaseAtZero,
    }

    // Loaded assets and who holds them. Load caches per key; Acquire and Return count holders. When an asset's count
    // falls to zero it waits for the next Advance, so a holder that takes it again in the same frame keeps it loaded.
    // Then, under ReleaseAtZero and unless the key is pinned, its handle is released and it leaves the cache; under
    // KeepForSession it stays and is listed as idle. An asset acquired with dependencies holds them while it is held.
    public sealed class AssetLeases
    {
        sealed class Entry
        {
            public IContentHandle Handle;
            public int Count;
            public bool Pending, Idle, HoldingDependencies;
            public string[] Dependencies = Array.Empty<string>();
        }

        readonly IContentSource source;
        readonly Dictionary<string, Entry> entries = new Dictionary<string, Entry>(StringComparer.Ordinal);
        readonly HashSet<string> pinned = new HashSet<string>(StringComparer.Ordinal);
        readonly List<string> pending = new List<string>();

        public AssetLeases(IContentSource source, AssetRetention retention = AssetRetention.KeepForSession)
        {
            this.source = source ?? throw new ArgumentNullException(nameof(source));
            Retention = retention;
        }

        public AssetRetention Retention { get; set; }

        // Counters for reports: releases done, holds returned more often than taken, and uses of an asset while it
        // was idle (its holders had all returned it).
        public int Released { get; private set; }
        public int ExtraReturns { get; private set; }
        public int IdleUses { get; private set; }

        public int Loaded => entries.Count;
        public int Count(string key) => key != null && entries.TryGetValue(key, out var entry) ? entry.Count : 0;
        public bool IsLoaded(string key) => key != null && entries.ContainsKey(key);

        // Keys loaded, nobody holds them, and kept for the session: what ReleaseAtZero would release.
        public IReadOnlyList<string> Idle()
        {
            var idle = new List<string>();
            foreach (var pair in entries) if (pair.Value.Idle) idle.Add(pair.Key);
            idle.Sort(StringComparer.Ordinal);
            return idle;
        }

        // The cached asset for key, loading it when it is not loaded or the engine no longer has it.
        public object Load(string key, Type type)
        {
            if (string.IsNullOrEmpty(key)) return null;
            if (entries.TryGetValue(key, out var entry))
            {
                if (entry.Handle.Alive) return entry.Handle.Asset;
                entries.Remove(key);
            }
            var handle = source.Load(key, type);
            if (handle == null) return null;
            if (!handle.Alive) { handle.Release(); return null; }
            entries[key] = new Entry { Handle = handle };
            return handle.Asset;
        }

        // Keys that are never released (shared textures, shaders, configuration, what startup needs).
        public void Pin(string key)
        {
            if (!string.IsNullOrEmpty(key)) pinned.Add(key);
        }

        // Dependencies an asset holds while it is held; set before it is first acquired.
        public void SetDependencies(string key, IEnumerable<string> dependencies)
        {
            if (!entries.TryGetValue(key ?? string.Empty, out var entry)) throw new KeyNotFoundException("Asset " + key + " is not loaded");
            var list = new List<string>();
            foreach (var dependency in dependencies ?? Array.Empty<string>())
                if (!string.IsNullOrEmpty(dependency) && dependency != key) list.Add(dependency);
            entry.Dependencies = list.ToArray();
        }

        public void Acquire(string key)
        {
            if (!entries.TryGetValue(key ?? string.Empty, out var entry)) throw new KeyNotFoundException("Asset " + key + " is not loaded");
            entry.Count++;
            entry.Pending = false;
            entry.Idle = false;
            if (!entry.HoldingDependencies)
            {
                entry.HoldingDependencies = true;
                foreach (var dependency in entry.Dependencies)
                    if (entries.ContainsKey(dependency)) Acquire(dependency);
            }
        }

        public void Return(string key)
        {
            if (key == null || !entries.TryGetValue(key, out var entry) || entry.Count == 0) { ExtraReturns++; return; }
            if (--entry.Count > 0) return;
            entry.Pending = true;
            pending.Add(key);
        }

        // A use of the asset behind key: counted when nobody holds it any more.
        public void NoteUse(string key)
        {
            if (key != null && entries.TryGetValue(key, out var entry) && (entry.Idle || entry.Pending)) IdleUses++;
        }

        // Each frame: assets whose count stayed at zero return their dependencies (which may fall to zero in turn),
        // then are released or listed as idle.
        public void Advance()
        {
            while (pending.Count > 0)
            {
                var keys = pending.ToArray();
                pending.Clear();
                foreach (var key in keys)
                {
                    if (!entries.TryGetValue(key, out var entry) || !entry.Pending || entry.Count > 0) continue;
                    entry.Pending = false;
                    if (entry.HoldingDependencies)
                    {
                        entry.HoldingDependencies = false;
                        foreach (var dependency in entry.Dependencies) if (entries.ContainsKey(dependency)) Return(dependency);
                    }
                    if (Retention == AssetRetention.ReleaseAtZero && !pinned.Contains(key))
                    {
                        entries.Remove(key);
                        entry.Handle.Release();
                        Released++;
                    }
                    else entry.Idle = true;
                }
            }
        }

        // Releases everything, held or not (the end of a session).
        public void Clear()
        {
            foreach (var entry in entries.Values) entry.Handle.Release();
            entries.Clear();
            pending.Clear();
        }
    }
}
