using System;
using System.Collections.Generic;

namespace Grea.Game.Contracts
{
    // One asset of a content group: its id in the group, the address code loads it by (with the type asked for),
    // where the engine finds it (Location), what it depends on, and, for an entry that only points elsewhere, the
    // group that holds the asset.
    public sealed class ContentItem
    {
        public string Id, Address, Type, Location, RedirectGroup;
        public string[] Dependencies = Array.Empty<string>();
        public string Group { get; internal set; }
    }

    public sealed class ContentGroup
    {
        public string Name;
        public string[] Dependencies = Array.Empty<string>();
        public ContentItem[] Items = Array.Empty<ContentItem>();
    }

    // The project's content by group, as a resource package lists it. Find follows redirects to the group that holds
    // an asset; an id that only one group holds can be found without naming the group. The data comes from the
    // project; the catalog holds no game content of its own.
    public sealed class ContentCatalog
    {
        readonly Dictionary<string, ContentGroup> groups = new Dictionary<string, ContentGroup>(StringComparer.Ordinal);
        readonly Dictionary<string, ContentItem> byId = new Dictionary<string, ContentItem>(StringComparer.Ordinal);
        readonly Dictionary<string, ContentItem> unique = new Dictionary<string, ContentItem>(StringComparer.Ordinal);
        readonly Dictionary<string, ContentItem> byAddress = new Dictionary<string, ContentItem>(StringComparer.Ordinal);

        public ContentCatalog(IEnumerable<ContentGroup> content)
        {
            if (content == null) throw new ArgumentNullException(nameof(content));
            foreach (var group in content)
            {
                if (group == null || string.IsNullOrEmpty(group.Name)) throw new ArgumentException("A content group needs a name");
                if (groups.ContainsKey(group.Name)) throw new ArgumentException("Content group " + group.Name + " is listed twice");
                groups.Add(group.Name, group);
                foreach (var item in group.Items ?? Array.Empty<ContentItem>())
                {
                    if (item == null || string.IsNullOrEmpty(item.Id)) throw new ArgumentException("An item of group " + group.Name + " has no id");
                    item.Group = group.Name;
                    if (byId.ContainsKey(group.Name + ":" + item.Id)) throw new ArgumentException("Group " + group.Name + " repeats id " + item.Id);
                    byId.Add(group.Name + ":" + item.Id, item);
                    if (!string.IsNullOrEmpty(item.Address))
                    {
                        string address = group.Name + ":" + item.Type + ":" + item.Address;
                        if (!byAddress.ContainsKey(address)) byAddress.Add(address, item);
                    }
                    if (string.IsNullOrEmpty(item.RedirectGroup))
                        unique[item.Id] = unique.ContainsKey(item.Id) ? null : item;
                }
            }
        }

        public IReadOnlyCollection<string> Groups => groups.Keys;

        public ContentGroup Group(string name) => name != null && groups.TryGetValue(name, out var group) ? group : null;

        // The item that holds the asset: redirects are followed (at most once per group, so a loop ends), and with
        // allowUnique an id no group named here holds is found in the one group that has it.
        public ContentItem Find(string group, string id, bool allowUnique = false)
        {
            if (id == null) return null;
            var seen = new HashSet<string>(StringComparer.Ordinal);
            while (group != null && seen.Add(group) && byId.TryGetValue(group + ":" + id, out var item))
            {
                if (string.IsNullOrEmpty(item.RedirectGroup)) return item;
                group = item.RedirectGroup;
            }
            return allowUnique && unique.TryGetValue(id, out var only) ? only : null;
        }

        // The asset code loads by address and type within a group, e.g. ("zh", "Config/label", "json").
        public ContentItem FindAddress(string group, string address, string type) =>
            group != null && address != null && byAddress.TryGetValue(group + ":" + type + ":" + address, out var item) ? Find(group, item.Id) : null;
    }
}
