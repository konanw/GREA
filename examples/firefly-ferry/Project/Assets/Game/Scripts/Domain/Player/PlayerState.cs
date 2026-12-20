using System;
using System.Collections.Generic;

namespace Ferry.Player
{
    // Everything that is saved. Plain public fields, so that the save can be written by Unity's JsonUtility; only Ferry.Gameplay changes it.
    [Serializable]
    public sealed class PlayerState
    {
        // 1: the first release. 2: purchases and advertisements; a game that knows only 1 would lose them, so it must not open the save.
        public const int CurrentVersion = 2;

        public int version = CurrentVersion;
        public long coins, pearls, parts;
        public List<OwnedCrew> crew = new List<OwnedCrew>();
        public List<Tokens> tokens = new List<Tokens>();
        public List<string> lineup = new List<string>();
        public int lamp, hull, deck;
        public List<OwnedGear> gear = new List<OwnedGear>();
        public List<string> worn = new List<string>();
        public List<int> stars = new List<int>();          // Best stars of level 1, 2, ...; as long as the levels that were won.
        public int endlessBest;
        public List<Counter> counters = new List<Counter>();
        public DailyState daily = new DailyState();
        public List<string> achievements = new List<string>();
        public int signinDays; public long signinDay = -1;
        public long idleSince;                              // Unix seconds from which idle income counts.
        public ShopState shop = new ShopState();
        public List<string> seen = new List<string>();      // Tutorial steps, met mists and taken boons: "tip:lane", "mist:wisp", "boon:drop".
        public SettingsState settings = new SettingsState();
        public long battles;
        public List<string> receipts = new List<string>();  // Orders whose goods this save already has.
        public List<string> owned = new List<string>();     // Products that are bought once.

        public int LevelsWon => stars.Count;
        public OwnedCrew Crew(string id) => crew.Find(one => one.id == id);
        public OwnedGear Gear(string id) => gear.Find(one => one.id == id);
        public int TokensOf(string id) => tokens.Find(one => one.id == id)?.count ?? 0;
        public int StarsTotal { get { int sum = 0; foreach (int one in stars) sum += one; return sum; } }
        public long Count(string goal) => counters.Find(one => one.id == goal)?.count ?? 0;
        public bool Seen(string what) => seen.Contains(what);
    }

    [Serializable] public sealed class OwnedCrew { public string id; public int level = 1, star = 1; }
    [Serializable] public sealed class OwnedGear { public string id; public int level = 1; }
    [Serializable] public sealed class Tokens { public string id; public int count; }
    [Serializable] public sealed class Counter { public string id; public long count; }
    [Serializable] public sealed class DailyState { public long day = -1; public List<Counter> counters = new List<Counter>(); public List<string> claimed = new List<string>(); public List<int> chests = new List<int>(); public List<Counter> ads = new List<Counter>(); }
    [Serializable] public sealed class ShopState { public long day = -1; public List<string> goods = new List<string>(); public List<int> bought = new List<int>(); public int refreshes; }
    [Serializable] public sealed class SettingsState { public string language = ""; public float music = .7f, effects = .9f; public bool privacy; public int speed = 1; }
}
