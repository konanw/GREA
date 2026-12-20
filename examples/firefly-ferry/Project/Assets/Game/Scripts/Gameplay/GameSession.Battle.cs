using System;
using System.Collections.Generic;
using Ferry.Battle;
using Ferry.Config;
using Ferry.Player;
using Grea.Game.Battle;
using Grea.Game.Contracts;

namespace Ferry.Gameplay
{
    // What a finished battle brought.
    public sealed class Settlement
    {
        public bool Won, First; public int Level, Stars, Wave, Defeated; public bool Best, Doubled;
        public long Coins;
        public List<Reward> Rewards = new List<Reward>();
        public List<string> NewCrew = new List<string>();
    }

    public sealed partial class GameSession
    {
        FerryGame game;
        public FerryGame Game => game ??= new FerryGame(Tables);

        public bool IsOpen(int level) => level <= State.LevelsWon + 1 && level <= Tables.LastLevel;
        public bool EndlessOpen => State.LevelsWon >= 5;
        public int NextLevel => Math.Min(Tables.LastLevel, State.LevelsWon + 1);

        // revive: the battle may go on once after the hull is gone; the endless crossing counts for the ranking and never does.
        public JsonObject Account(bool revive = false)
        {
            object Pair(params (string key, object value)[] members)
            {
                var list = new List<KeyValuePair<string, object>>();
                foreach (var (key, value) in members) list.Add(new KeyValuePair<string, object>(key, value));
                return JsonObject.From(list);
            }
            var crew = new List<object>(); var gear = new List<object>();
            foreach (var id in State.lineup) { var one = State.Crew(id); crew.Add(Pair(("id", id), ("level", (double)one.level), ("star", (double)one.star))); }
            foreach (var id in State.worn) gear.Add(Pair(("id", id), ("level", (double)State.Gear(id).level)));
            return (JsonObject)Pair(("crew", crew), ("parts", Pair(("lamp", (double)State.lamp), ("hull", (double)State.hull), ("deck", (double)State.deck))), ("gear", gear), ("revives", revive ? 1d : 0d));
        }

        // level 0 is the endless crossing. The seed follows from the number of battles, so a restarted game does not repeat or reroll one.
        public BattleSession StartBattle(int level, bool revive = false)
        {
            if (level == 0 ? !EndlessOpen : !IsOpen(level)) throw new RefusedException("refused.level");
            Do(() => State.battles++);
            ulong seed = BattleRandom.Mix((ulong)State.battles * 1000003UL + (ulong)State.idleSince);
            return new BattleSession(Game, new BattleSetup(level == 0 ? FerryGame.Endless : level.ToString(), Account(revive && level > 0 && AdsLeft(AdId.revive) > 0), seed));
        }

        public Settlement Settle(BattleSession battle)
        {
            if (battle.Outcome == BattleOutcome.Running) throw new InvalidOperationException("The battle is not over");
            var voyage = (Voyage)battle.Battle;
            var result = new Settlement { Won = battle.Outcome == BattleOutcome.Win, Wave = voyage.Wave, Defeated = voyage.Defeated, Level = voyage.IsEndless ? 0 : int.Parse(battle.Setup.Level), Stars = voyage.StarsEarned };
            Do(() =>
            {
                result.Coins = battle.Totals.Gains.TryGetValue("coins", out long coins) ? coins : 0;
                State.coins += result.Coins;
                Count(GoalKind.defeat, voyage.Defeated);
                Count(GoalKind.boss, battle.Totals.Facts["bosses"]);
                Count(GoalKind.skill, battle.Totals.Facts["skills"]);
                Count(GoalKind.boon, voyage.BoonsTaken);
                foreach (var id in voyage.Boons.Keys) if (!State.Seen("boon:" + id)) State.seen.Add("boon:" + id);
                foreach (var id in voyage.Met) if (!State.Seen("mist:" + id)) State.seen.Add("mist:" + id);
                if (voyage.IsEndless) { result.Best = voyage.Wave > State.endlessBest; State.endlessBest = Math.Max(State.endlessBest, voyage.Wave); }
                if (!result.Won) return;
                Count(GoalKind.win, 1);
                var level = Tables.Level(result.Level);
                result.First = result.Level > State.LevelsWon;
                if (result.First) State.stars.Add(result.Stars); else State.stars[result.Level - 1] = Math.Max(State.stars[result.Level - 1], result.Stars);
                if (result.First) result.Rewards.AddRange(level.First);
                result.Rewards.AddRange(level.Again);
                Grant(result.Rewards);
                if (result.First)
                    foreach (var one in Tables.All.Crew)
                        if (one.Unlock == result.Level && State.Crew(one.Id) == null) { State.crew.Add(new OwnedCrew { id = one.Id }); result.NewCrew.Add(one.Id); }
            });
            return result;
        }
    }
}
