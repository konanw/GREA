using System;
using System.Collections.Generic;
using System.Linq;
using Grea.Game.Battle;
using Grea.Game.Contracts;
using NUnit.Framework;

namespace Grea.Game.Tests
{
    public sealed class BattleTests
    {
        // A dice duel: first to lose all health loses. "guard" halves the next hit taken. flaw adds one to a hit at that tick.
        sealed class Dice : IBattleGame
        {
            public int Flaw = -1, ThrowAt = -1;
            public string Id => "dice";
            public int TicksPerSecond => 10;
            public IBattle Start(BattleSetup setup, BattleRandom random, BattleTrace trace) => new Duel(this, setup, random, trace);
            public IBattlePilot Pilot(BattleSetup setup) => new Careful();
        }

        sealed class Careful : IBattlePilot
        {
            public void Decide(IBattle battle, int tick, Action<string, string> input) { if (((Duel)battle).Health < 20 && tick % 3 == 0) input("guard", ""); }
        }

        sealed class Duel : IBattle
        {
            readonly Dice game; readonly BattleRandom random; readonly BattleTrace trace;
            public int Health, Enemy; bool guard; int guards;
            public Duel(Dice game, BattleSetup setup, BattleRandom random, BattleTrace trace)
            { this.game = game; this.random = random; this.trace = trace; Health = (int)(double)setup.Account["health"]; Enemy = 30 + 2 * int.Parse(setup.Level); }
            public BattleOutcome Outcome => Enemy <= 0 ? BattleOutcome.Win : Health <= 0 ? BattleOutcome.Loss : BattleOutcome.Running;
            public void Step(int tick, IReadOnlyList<BattleInput> inputs)
            {
                if (tick == game.ThrowAt) throw new InvalidOperationException("broken skill");
                foreach (var input in inputs) if (input.Command == "guard") { guard = true; guards++; }
                int hit = random.Stream("attack").Range(1, 7) + (tick == game.Flaw ? 1 : 0);
                Enemy -= hit; trace.Event("hit", hit, Enemy);
                if (Enemy <= 0) return;
                int back = random.Stream("enemy").Range(1, 7); if (guard) back /= 2; guard = false;
                Health -= back; trace.Event("struck", back, Health);
            }
            public void Finish(BattleTotals totals) { if (Outcome == BattleOutcome.Win) totals.Gains["coin"] = 5; totals.Costs["energy"] = 1; totals.Facts["guards"] = guards; }
        }

        static BattleSetup Setup(ulong seed, string level = "3", int health = 40) =>
            new BattleSetup(level, (JsonObject)Json.Parse("{\"health\":" + health + ",\"heroes\":[{\"id\":\"a\\\"b\",\"power\":1.5}]}"), seed);

        static BattleRecord Loss(Dice game) => Enumerable.Range(0, 500).Select(i => BattleRunner.Run(game, Setup((ulong)i), 1000, 100).Record("c1")).First(r => r.Outcome == BattleOutcome.Loss && r.Inputs.Count > 1);

        [Test]
        public void A_record_survives_text_and_gives_the_same_battle()
        {
            var record = Loss(new Dice());
            var copy = BattleRecord.Parse(record.ToJson());
            Assert.AreEqual(record.ToJson(), copy.ToJson());
            Assert.AreEqual("a\"b", ((JsonObject)((List<object>)copy.Setup.Account["heroes"])[0])["id"]);
            var replay = BattleRunner.Replay(new Dice(), copy, "c1");
            Assert.IsTrue(replay.Same, replay.Difference + " " + replay.Expected + " / " + replay.Actual);
            Assert.IsFalse(replay.ConfigChanged);
            Assert.AreEqual(record.ToJson(), replay.Now.ToJson());
        }

        [Test]
        public void A_replay_names_the_first_event_that_differs()
        {
            var record = Loss(new Dice());
            var replay = BattleRunner.Replay(new Dice { Flaw = 4 }, record, "c2");
            Assert.AreEqual("event", replay.Difference);
            Assert.AreEqual(4, replay.Tick);
            Assert.IsTrue(replay.Expected.StartsWith("4 hit ") && replay.Actual.StartsWith("4 hit ") && replay.Expected != replay.Actual);
            Assert.IsTrue(replay.ConfigChanged);
        }

        [Test]
        public void Without_a_log_the_checkpoints_still_find_the_second()
        {
            var record = Enumerable.Range(0, 50).Select(i => BattleRunner.Run(new Dice(), Setup((ulong)i, "30", 400), 1000).Record("")).First(r => r.Ticks > 22);
            Assert.AreEqual(0, record.Log.Count);
            var replay = BattleRunner.Replay(new Dice { Flaw = 14 }, record, "");
            Assert.AreEqual(20, replay.Tick);
        }

        [Test]
        public void Exceptions_and_endless_battles_are_outcomes_that_replay()
        {
            var broken = BattleRunner.Run(new Dice { ThrowAt = 5 }, Setup(1), 1000).Record("");
            Assert.AreEqual(BattleOutcome.Error, broken.Outcome);
            Assert.AreEqual("InvalidOperationException: broken skill", broken.Error);
            Assert.IsTrue(BattleRunner.Replay(new Dice { ThrowAt = 5 }, broken, "").Same);
            Assert.AreEqual(5, BattleRunner.Replay(new Dice { ThrowAt = 6 }, broken, "").Tick, "goes on where the recorded battle broke");
            var slow = BattleRunner.Run(new Dice(), Setup(1), 3).Record("");
            Assert.AreEqual(BattleOutcome.Timeout, slow.Outcome);
            Assert.IsTrue(BattleRunner.Replay(new Dice(), BattleRecord.Parse(slow.ToJson()), "").Same);
        }

        [Test]
        public void A_game_played_in_real_time_records_the_same_battle()
        {
            var session = new BattleSession(new Dice(), Setup(7));
            var pilot = new Careful();
            do pilot.Decide(session.Battle, session.Tick + 1, session.Input); while (session.Step());
            Assert.IsFalse(session.Step());
            Assert.AreEqual(BattleRunner.Run(new Dice(), Setup(7), 1000, BattleSession.LogEvents).Record("").ToJson(), session.Record("").ToJson());
            var unfinished = new BattleSession(new Dice(), Setup(7));
            for (int i = 0; i < 2; i++) unfinished.Step();
            Assert.AreEqual(BattleOutcome.Running, unfinished.Record("").Outcome);
        }

        [Test]
        public void Streams_do_not_disturb_each_other_and_are_even()
        {
            var a = new BattleRandom(42); var b = new BattleRandom(42);
            for (int i = 0; i < 10; i++) b.Stream("new").Next();
            for (int i = 0; i < 100; i++) Assert.AreEqual(a.Stream("crit").Next(), b.Stream("crit").Next());
            var counts = new int[6]; var weighted = new int[3]; double sum = 0; int crits = 0;
            for (int i = 0; i < 60000; i++)
            {
                counts[a.Stream("dice").Range(0, 6)]++; weighted[a.Stream("drop").Weighted(new[] { 1, 0, 3 })]++; sum += a.Stream("value").Value();
                if (a.Stream("chance").Chance(15, 100)) crits++;
            }
            Assert.IsTrue(counts.All(c => c > 9600 && c < 10400), string.Join(" ", counts));
            Assert.IsTrue(weighted[1] == 0 && weighted[0] > 14400 && weighted[0] < 15600, string.Join(" ", weighted));
            Assert.IsTrue(sum / 60000 > .49 && sum / 60000 < .51 && crits > 8600 && crits < 9400);
        }

        [Test]
        public void The_numbers_of_a_seed_never_change()
        {
            // Records of released games depend on these values.
            var stream = new BattleRandom(1).Stream("crit");
            CollectionAssert.AreEqual(new[] { 3478134623u, 3873426074u, 3984576853u }, new[] { stream.Next(), stream.Next(), stream.Next() });
            Assert.AreEqual(50, stream.Range(-5, 100));
        }

        [Test]
        public void The_configuration_version_depends_on_names_and_texts_only()
        {
            KeyValuePair<string, string> Text(string name, string text) => new KeyValuePair<string, string>(name, text);
            string one = BattleConfig.Version(new[] { Text("heroes", "{}"), Text("levels", "[1]") });
            Assert.AreEqual(one, BattleConfig.Version(new[] { Text("levels", "[1]"), Text("heroes", "{}") }));
            Assert.AreNotEqual(one, BattleConfig.Version(new[] { Text("heroes", "{}"), Text("levels", "[2]") }));
            Assert.AreEqual(64, one.Length);
        }

        [Test]
        public void Incomplete_records_are_refused()
        {
            foreach (var text in new[] { "{}", "[]", "{\"contract\":\"grea-battle-record/1\"}", Loss(new Dice()).ToJson().Replace("\"seed\":\"", "\"seed\":\"x") })
                Assert.Throws<FormatException>(() => BattleRecord.Parse(text));
        }
    }
}
