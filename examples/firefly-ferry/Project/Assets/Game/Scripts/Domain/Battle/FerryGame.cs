using System;
using System.Collections.Generic;
using Ferry.Config;
using Grea.Game.Battle;
using Grea.Game.Contracts;

namespace Ferry.Battle
{
    // The battle rules of the game, used by the battle screen and by `grea qa battle-simulate`. Whole numbers only, so a battle is the same on
    // every device. Shares are percent, distances go from Voyage.Far (the mist appears) to 0 (it reaches the ferry).
    public sealed class FerryGame : IBattleGame
    {
        public const string Endless = "endless";
        public GameTables Tables { get; }

        public FerryGame(IReadOnlyDictionary<string, string> texts) : this(new GameTables(texts)) { }
        public FerryGame(GameTables tables) { Tables = tables; }

        public string Id => "firefly-ferry";
        public int TicksPerSecond => 20;
        public IBattle Start(BattleSetup setup, BattleRandom random, BattleTrace trace) => new Voyage(Tables, setup, random, trace);
        public IBattlePilot Pilot(BattleSetup setup) => new FerryPilot();
    }

    // The strength of the ferry in one battle: what the player brought plus the boons taken on the way.
    public sealed class BattleStats
    {
        readonly int[] values = new int[Enum.GetValues(typeof(Stat)).Length];
        public int this[Stat stat] => values[(int)stat];
        public void Add(Stat stat, int amount) => values[(int)stat] += amount;
        public void Add(IEnumerable<BoonEffect> effects) { foreach (var effect in effects) Add(effect.Stat, effect.Amount); }

        // A share on top of a base value, e.g. 100 with 25 percent is 125.
        public int On(int value, Stat stat) => Math.Max(0, value * (100 + values[(int)stat]) / 100);
        // Haste shortens a pause: 100 percent halves it.
        public int Pause(int ticks, Stat haste) => Math.Max(2, ticks * 100 / (100 + Math.Max(0, values[(int)haste])));
    }

    // What an account brings into a battle: {"crew": [{"id", "level", "star"}], "parts": {"lamp": 3}, "gear": [{"id", "level"}]}.
    public static class Loadout
    {
        public static int Number(object value) => value is double number ? (int)number : 0;

        public static BattleStats Stats(GameTables tables, JsonObject account)
        {
            var stats = new BattleStats();
            if (account["parts"] is JsonObject parts)
                foreach (var part in tables.All.Growth.Parts) stats.Add(part.Stat, part.Amount * Number(parts[part.Id.ToString()]));
            if (account["gear"] is List<object> gear)
                foreach (JsonObject worn in gear)
                {
                    var record = tables.Gear((string)worn["id"]);
                    stats.Add(record.Stat, GearAmount(record, Number(worn["level"])));
                }
            return stats;
        }

        public static int GearAmount(GearRecord record, int level) => record.Base + record.Gain * Math.Max(0, level - 1);

        public static int CrewAttack(GameTables tables, CrewRecord record, int level, int star) =>
            record.Attack * (100 + tables.All.Growth.CrewGain * Math.Max(0, level - 1)) / 100 * (100 + tables.All.Growth.StarGain * Math.Max(0, star - 1)) / 100;
    }
}
