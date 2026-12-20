using System;
using System.Collections.Generic;
using Grea.Game.Battle;
using Grea.Game.Contracts;

namespace BattleFixture
{
    // The rules of a small team battle: heroes and monsters hit each other at their own pace, hits can be critical, every hero has a
    // skill that the player starts, and monsters drop coins. Whole numbers only, so every device computes the same battle.
    public sealed class TeamGame : IBattleGame
    {
        internal readonly Dictionary<string, JsonObject> Heroes = new Dictionary<string, JsonObject>(), Levels = new Dictionary<string, JsonObject>();

        public TeamGame(IReadOnlyDictionary<string, string> texts)
        {
            foreach (JsonObject hero in (List<object>)Json.Parse(texts["heroes"])) Heroes[(string)hero["id"]] = hero;
            foreach (JsonObject level in (List<object>)Json.Parse(texts["levels"])) Levels[Number(level["id"]).ToString()] = level;
        }

        public string Id => "grea-team-battle";
        public int TicksPerSecond => 20;
        public IBattle Start(BattleSetup setup, BattleRandom random, BattleTrace trace) => new TeamBattle(this, setup, random, trace);
        public IBattlePilot Pilot(BattleSetup setup) => new SkillPilot();
        internal static int Number(object value) => (int)(double)value;
    }

    public sealed class Fighter
    {
        public string Name;
        public int Health, Full, Attack, Pace, Wait, Skill, Ready;  // Pace, Wait and Ready in ticks; Skill: 0 none, else percent of Attack.
        public bool Alive => Health > 0;
    }

    public sealed class TeamBattle : IBattle
    {
        const int CriticalPercent = 15, SkillTicks = 160;
        readonly BattleRandom random; readonly BattleTrace trace; readonly JsonObject level;
        int coins, skills;

        public readonly List<Fighter> Team = new List<Fighter>(), Monsters = new List<Fighter>();
        public BattleOutcome Outcome { get; private set; } = BattleOutcome.Running;

        public TeamBattle(TeamGame game, BattleSetup setup, BattleRandom random, BattleTrace trace)
        {
            this.random = random; this.trace = trace; level = game.Levels[setup.Level];
            foreach (JsonObject owned in (List<object>)setup.Account["team"])
            {
                var hero = game.Heroes[(string)owned["hero"]]; int rank = TeamGame.Number(owned["level"]);
                Team.Add(Make((string)hero["id"], TeamGame.Number(hero["health"]) * (100 + 8 * rank) / 100, TeamGame.Number(hero["attack"]) * (100 + 6 * rank) / 100,
                              TeamGame.Number(hero["pace"]), TeamGame.Number(hero["skill"])));
            }
            foreach (JsonObject monster in (List<object>)level["monsters"])
                Monsters.Add(Make((string)monster["name"], TeamGame.Number(monster["health"]), TeamGame.Number(monster["attack"]), TeamGame.Number(monster["pace"]), 0));
        }

        static Fighter Make(string name, int health, int attack, int pace, int skill) =>
            new Fighter { Name = name, Health = health, Full = health, Attack = attack, Pace = pace, Wait = pace, Skill = skill, Ready = SkillTicks / 2 };

        public void Step(int tick, IReadOnlyList<BattleInput> inputs)
        {
            foreach (var input in inputs)
                if (input.Command == "skill" && int.TryParse(input.Argument, out int index) && index >= 0 && index < Team.Count) UseSkill(index);
            for (int i = 0; i < Team.Count; i++) Act(Team[i], i, Monsters, 0);
            for (int i = 0; i < Monsters.Count; i++) Act(Monsters[i], i, Team, 100);
            if (!Monsters.Exists(m => m.Alive)) { Drop(); Outcome = BattleOutcome.Win; }
            else if (!Team.Exists(h => h.Alive)) Outcome = BattleOutcome.Loss;
        }

        void Act(Fighter one, int index, List<Fighter> others, int side)
        {
            if (!one.Alive) return;
            if (one.Ready > 0) one.Ready--;
            if (--one.Wait > 0) return;
            one.Wait = one.Pace;
            int target = others.FindIndex(o => o.Alive);
            if (target >= 0) Hit(side + index, one.Attack, others, target, side == 0);
        }

        void UseSkill(int index)
        {
            var hero = Team[index];
            if (!hero.Alive || hero.Ready > 0 || hero.Skill == 0) return;
            hero.Ready = SkillTicks; skills++;
            trace.Event("skill", index);
            for (int i = 0; i < Monsters.Count; i++) if (Monsters[i].Alive) Hit(index, hero.Attack * hero.Skill / 100, Monsters, i, true);
        }

        void Hit(int from, int attack, List<Fighter> others, int target, bool byTeam)
        {
            // 90% to 110% of the attack, doubled when critical.
            int damage = Math.Max(1, attack * random.Stream(byTeam ? "team" : "monsters").Range(90, 111) / 100);
            bool critical = random.Stream("critical").Chance(CriticalPercent, 100);
            if (critical) damage *= 2;
            var other = others[target];
            other.Health = Math.Max(0, other.Health - damage);
            trace.Event(critical ? "critical" : "hit", from, byTeam ? 100 + target : target, damage, other.Health);
            if (!other.Alive) trace.Event("down", byTeam ? 100 + target : target);
        }

        void Drop()
        {
            int most = TeamGame.Number(level["coins"]);
            coins = random.Stream("drop").Range(most / 2, most + 1);
            trace.Event("drop", coins);
        }

        public void Finish(BattleTotals totals)
        {
            if (Outcome == BattleOutcome.Win) totals.Gains["coins"] = coins;
            totals.Costs["energy"] = 6;
            int left = 0, full = 0;
            foreach (var hero in Team) { left += hero.Health; full += hero.Full; }
            totals.Facts["healthPercent"] = full == 0 ? 0 : 100 * left / full;
            totals.Facts["skills"] = skills;
        }
    }

    // Uses every skill as soon as it is ready and at least two monsters, or the last one, still stand.
    public sealed class SkillPilot : IBattlePilot
    {
        public void Decide(IBattle battle, int tick, Action<string, string> input)
        {
            var state = (TeamBattle)battle;
            int standing = state.Monsters.FindAll(m => m.Alive).Count;
            if (standing != 1 && standing < 2) return;
            for (int i = 0; i < state.Team.Count; i++)
                if (state.Team[i].Alive && state.Team[i].Ready <= 1 && state.Team[i].Skill > 0) input("skill", i.ToString());
        }
    }
}
