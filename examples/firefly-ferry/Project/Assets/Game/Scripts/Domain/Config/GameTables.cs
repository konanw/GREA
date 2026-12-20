using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Ferry.Config;

namespace Ferry
{
    // The game's tables with lookups by id. Each table is a file of its own; joined they are the one document game.schema.json describes.
    public sealed class GameTables
    {
        public static readonly IReadOnlyList<string> Names = new[] { "rules", "crew", "mists", "boons", "levels", "growth", "goals", "shop", "store" };

        public GameConfig All { get; }
        public IReadOnlyDictionary<string, string> Texts { get; }
        readonly Dictionary<string, CrewRecord> crew;
        readonly Dictionary<string, MistRecord> mists;
        readonly Dictionary<string, BoonRecord> boons;
        readonly Dictionary<string, GearRecord> gear;
        readonly Dictionary<int, LevelRecord> levels;

        public GameTables(IReadOnlyDictionary<string, string> texts)
        {
            Texts = texts ?? throw new ArgumentNullException(nameof(texts));
            var document = new StringBuilder("{");
            foreach (var name in Names)
                document.Append(document.Length > 1 ? "," : "").Append('"').Append(name).Append("\":")
                        .Append(texts.TryGetValue(name, out var text) ? text : throw new FormatException("Table " + name + " is missing"));
            All = GameConfig.Parse(document.Append('}').ToString());
            crew = All.Crew.ToDictionary(one => one.Id);
            mists = All.Mists.ToDictionary(one => one.Id);
            boons = All.Boons.ToDictionary(one => one.Id);
            gear = All.Growth.Gear.ToDictionary(one => one.Id);
            levels = All.Levels.ToDictionary(one => one.Id);
        }

        public CrewRecord Crew(string id) => Find(crew, id, "crew");
        public MistRecord Mist(string id) => Find(mists, id, "mists");
        public BoonRecord Boon(string id) => Find(boons, id, "boons");
        public GearRecord Gear(string id) => Find(gear, id, "gear");
        public LevelRecord Level(int id) => Find(levels, id, "levels");
        public PartRecord Part(PartId id) => All.Growth.Parts.Find(one => one.Id == id) ?? throw new KeyNotFoundException("Part " + id);
        public ProductRecord Product(string id) => All.Store.Products.Find(one => one.Id == id) ?? throw new KeyNotFoundException("Product " + id);
        public int AdsADay(AdId id) => All.Store.Ads.Find(one => one.Id == id)?.Daily ?? 0;
        public int LastLevel => All.Levels.Count;

        static T Find<TKey, T>(Dictionary<TKey, T> table, TKey id, string name) =>
            table.TryGetValue(id, out var found) ? found : throw new KeyNotFoundException("Table " + name + " has no " + id);
    }
}
