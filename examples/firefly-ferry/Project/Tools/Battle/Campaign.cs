using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Ferry;
using Ferry.Battle;
using Ferry.Config;
using Ferry.Gameplay;
using Ferry.Player;
using Grea.Game.Battle;

// Plays the whole game from an empty account many times, with the same code as the game: battles by FerryPilot, money spent by a simple plan.
// It shows with what strength players reach each level and how often they win there; "ads" watches every advertisement, "pack" buys the starter crate. Not part of the Unity project; campaign.py compiles it.
static class Campaign
{
    sealed class Memory : IPlayerStore { public PlayerState Load() => null; public void Save(PlayerState state) { } }
    sealed class Clock : IClock { public long Seconds; public long Now => Seconds; public long Today => Seconds / 86400; }
    static readonly JsonSerializerOptions Fields = new JsonSerializerOptions { IncludeFields = true };
    static PlayerState Copy(PlayerState state) => JsonSerializer.Deserialize<PlayerState>(JsonSerializer.Serialize(state, Fields), Fields);

    sealed class Sums { public int Tries, FirstWins, Reached, Wins; public long Seconds; public List<string> Accounts = new List<string>(); public long Crew, Lamp, Hull, Deck, Stars; }

    static void Main(string[] args)
    {
        string folder = args[0]; int players = int.Parse(args[1]); bool spend = args[2] != "save", ads = args[2].Contains("ads"), pack = args[2].Contains("pack");
        var tables = new GameTables(GameTables.Names.ToDictionary(name => name, name => File.ReadAllText(Path.Combine(folder, name + ".json"))));
        var sums = Enumerable.Range(0, tables.LastLevel).Select(_ => new Sums()).ToArray();
        var gate = new object(); int done = 0;
        System.Threading.Tasks.Parallel.For(0, players, player =>
        {
            var clock = new Clock { Seconds = 1700000000 + player * 7919L };
            var session = new GameSession(tables, new Memory(), clock, Copy);
            session.Signin();
            if (pack) session.Deliver("order-1", "pack.starter");
            for (int level = 1, tries = 0; level <= tables.LastLevel && tries < 60;)
            {
                if (spend) Spend(session);
                Lineup(session, level);
                if (tries == 0) lock (gate)
                {
                    var sum = sums[level - 1]; var state = session.State;
                    sum.Reached++; sum.Crew += state.lineup.Sum(id => state.Crew(id).level); sum.Stars += state.lineup.Sum(id => state.Crew(id).star); sum.Lamp += state.lamp; sum.Hull += state.hull; sum.Deck += state.deck;
                    if (sum.Accounts.Count < 5) sum.Accounts.Add(JsonSerializer.Serialize(new { crew = state.lineup.Select(id => new { id, level = state.Crew(id).level, star = state.Crew(id).star }),
                        parts = new { state.lamp, state.hull, state.deck }, gear = state.worn.Select(id => new { id, level = state.Gear(id).level }) }));
                }
                var battle = session.StartBattle(level, ads);
                var pilot = session.Game.Pilot(battle.Setup);
                do { if (((Voyage)battle.Battle).Down) session.Revive(battle); else pilot.Decide(battle.Battle, battle.Tick + 1, battle.Input); } while (battle.Step() && battle.Tick < 6000);
                if (battle.Outcome == BattleOutcome.Running) throw new InvalidOperationException("Level " + level + " does not end");
                var result = session.Settle(battle);
                if (ads && result.Coins > 0 && session.AdsLeft(AdId.settle) > 0) session.DoubleCoins(result);
                clock.Seconds += battle.Tick / 20 + 45;
                Collect(session, ads);
                lock (gate) { var sum = sums[level - 1]; sum.Tries++; sum.Seconds += battle.Tick / 20; if (result.Won) { sum.Wins++; if (tries == 0) sum.FirstWins++; } }
                if (result.Won) { if (level == tables.LastLevel) lock (gate) done++; level++; tries = 0; } else tries++;
            }
        });
        Console.WriteLine(JsonSerializer.Serialize(new { players, finished = done, levels = sums.Select((sum, i) => new { level = i + 1, reached = sum.Reached, firstTry = Share(sum.FirstWins, sum.Reached), tries = sum.Reached == 0 ? 0 : Math.Round((double)sum.Tries / sum.Reached, 2),
            seconds = sum.Tries == 0 ? 0 : sum.Seconds / sum.Tries, crew = Mean(sum.Crew, sum.Reached * 3), star = Mean(sum.Stars, sum.Reached * 3), lamp = Mean(sum.Lamp, sum.Reached), hull = Mean(sum.Hull, sum.Reached), deck = Mean(sum.Deck, sum.Reached), account = JsonDocument.Parse(sum.Accounts.FirstOrDefault() ?? "null").RootElement }) }));
    }

    static double Share(int part, int all) => all == 0 ? 0 : Math.Round(100.0 * part / all, 1);
    static double Mean(long sum, int count) => count == 0 ? 0 : Math.Round((double)sum / count, 1);

    static void Lineup(GameSession session, int level)
    {
        // A healer joins for the first boss, the strongest new hands later.
        var plan = level >= 10 ? new[] { "lampkeeper", "whisperer", "archer" } : level >= 4 ? new[] { "lampkeeper", "drummer", "archer" } : new[] { "lampkeeper", "netter", "archer" };
        for (int place = 0; place < 3; place++) if (session.State.Crew(plan[place]) != null && session.State.lineup[place] != plan[place]) session.Assign(place, plan[place]);
    }

    static void Collect(GameSession session, bool ads)
    {
        foreach (var task in session.Tables.All.Goals.Daily) if (session.DailyReady(task)) session.TakeDaily(task.Id);
        for (int i = 0; i < session.Tables.All.Goals.Chests.Count; i++) if (session.ChestReady(i)) session.TakeChest(i);
        foreach (var goal in session.Tables.All.Goals.Achievements) if (session.GoalReady(goal)) session.TakeAchievement(goal.Id);
        if (session.IdleCoins >= 20) session.TakeIdle(ads && session.AdsLeft(AdId.idle) > 0);
    }

    // Always the cheapest useful step.
    static void Spend(GameSession session)
    {
        for (;;)
        {
            foreach (var id in session.State.lineup) if (session.CanRaiseStar(id)) session.RaiseStar(id);
            foreach (var piece in session.State.gear.ToList())
            {
                var slot = session.Tables.Gear(piece.id).Slot; var worn = session.Worn(slot);
                if (worn != piece.id && (worn == null || session.Tables.Gear(piece.id).Rarity > session.Tables.Gear(worn).Rarity)) session.Wear(piece.id);
            }
            var steps = new List<(long cost, Action step)>();
            foreach (var id in session.State.lineup) if (session.CrewCost(id) is int coins) steps.Add((coins, () => session.RaiseCrew(id)));
            foreach (PartId id in Enum.GetValues(typeof(PartId))) if (session.CanPay(session.PartCost(id))) steps.Add((session.PartCost(id).Coins, () => session.RaisePart(id)));
            foreach (var id in session.State.worn) if (session.CanPay(session.GearCost(id))) steps.Add((session.GearCost(id).Coins, () => session.RaiseGear(id)));
            var best = steps.OrderBy(one => one.cost).FirstOrDefault();
            if (best.step == null || best.cost > session.State.coins) return;
            best.step();
        }
    }
}
