using System.Collections.Generic;
using System.Linq;
using Ferry.Battle;
using Ferry.Config;
using Grea.Game.Battle;
using NUnit.Framework;

namespace Ferry.Tests
{
    public sealed class BattleTests
    {
        readonly GameTables tables = Fixtures.Tables();

        static void Steps(BattleSession battle, int count) { for (int i = 0; i < count && battle.Outcome == BattleOutcome.Running; i++) { if (((Voyage)battle.Battle).Offer != null) battle.Input("boon", "0"); battle.Step(); } }

        [Test]
        public void A_battle_is_the_same_for_the_same_seed_and_replays_from_its_record()
        {
            var battle = Fixtures.Battle(tables, "5", Fixtures.Beginner, 77); Fixtures.Play(battle);
            var record = BattleRecord.Parse(battle.Record("v").ToJson());
            Assert.IsTrue(BattleRunner.Replay(new FerryGame(tables), record, "v").Same);
            var other = Fixtures.Battle(tables, "5", Fixtures.Beginner, 78); Fixtures.Play(other);
            Assert.AreNotEqual(battle.Record("v").ToJson(), other.Record("v").ToJson());
        }

        [Test]
        public void The_first_level_is_won_and_a_battle_without_a_player_is_lost_later([Values(1, 10)] int level)
        {
            var battle = Fixtures.Battle(tables, level.ToString(), Fixtures.Beginner);
            if (level == 1) Fixtures.Play(battle); else Steps(battle, 8000);
            Assert.AreEqual(level == 1 ? BattleOutcome.Win : BattleOutcome.Loss, battle.Outcome);
            Assert.AreEqual(level == 1, ((Voyage)battle.Battle).StarsEarned > 0);
            Assert.Greater(battle.Totals.Gains["coins"], 0, "a lost crossing pays too");
        }

        [Test]
        public void The_lamp_lights_only_the_lane_of_the_ferry()
        {
            // Level 1 sends its first mist down the middle lane.
            var battle = Fixtures.Battle(tables, "1", Fixtures.Beginner); battle.Input("lane", "0"); Steps(battle, 50);
            var voyage = (Voyage)battle.Battle; Assert.AreEqual(0, voyage.Lane);
            Steps(battle, 20); var first = voyage.Mists.First(); Assert.AreEqual(1, first.Lane);
            Assert.IsFalse(voyage.Now.Any(one => one.Kind == Sight.Shot && one.Source == -1), "no light beside the lane");
            battle.Input("lane", "1"); bool lit = false; for (int i = 0; i < 40; i++) { Steps(battle, 1); lit |= voyage.Now.Any(one => one.Kind == Sight.Shot && one.Source == -1); }
            Assert.IsTrue(lit);
        }

        [Test]
        public void A_skill_costs_light_and_does_nothing_without_it()
        {
            var battle = Fixtures.Battle(tables, "1", Fixtures.Beginner); var voyage = (Voyage)battle.Battle; Assert.AreEqual(3, voyage.Light);
            battle.Input("skill", "0"); Steps(battle, 1); Assert.AreEqual(3, voyage.Light, "four are needed");
            Steps(battle, 200); int before = voyage.Light; Assert.GreaterOrEqual(before, 4);
            battle.Input("skill", "0"); Steps(battle, 1); Assert.AreEqual(before - 4, voyage.Light);
        }

        [Test]
        public void The_battle_stands_still_while_a_boon_is_offered_and_the_choice_counts()
        {
            var battle = Fixtures.Battle(tables, "1", Fixtures.Beginner); var voyage = (Voyage)battle.Battle;
            for (int i = 0; i < 2000 && voyage.Offer == null; i++) battle.Step();
            Assert.AreEqual(3, voyage.Offer.Select(one => one.Id).Distinct().Count());
            var places = voyage.Mists.Select(one => one.Distance).ToArray(); for (int i = 0; i < 100; i++) battle.Step();
            CollectionAssert.AreEqual(places, voyage.Mists.Select(one => one.Distance).ToArray());
            var chosen = voyage.Offer[1]; battle.Input("boon", "1"); battle.Step();
            Assert.AreEqual(1, voyage.Boons[chosen.Id]); Assert.AreEqual(1, voyage.BoonsTaken);
            foreach (var effect in chosen.Effects) Assert.GreaterOrEqual(voyage.Stats[effect.Stat], effect.Amount);
        }

        [Test]
        public void Every_boon_and_every_pair_of_the_crew_can_be_played([Values("herbalist", "drummer", "mason", "swarmer", "whisperer")] string member)
        {
            var account = Fixtures.Strong.Replace("\"drummer\"", "\"" + member + "\"");
            var seen = new HashSet<string>(); bool skilled = false;
            for (ulong seed = 1; seed <= 6; seed++)
            {
                var battle = Fixtures.Battle(tables, "8", account, seed); var pilot = battle.Game.Pilot(battle.Setup); var voyage = (Voyage)battle.Battle;
                do { if (voyage.Offer != null) battle.Input("boon", (seed % (ulong)voyage.Offer.Count).ToString()); else { pilot.Decide(voyage, battle.Tick + 1, battle.Input); if (battle.Tick % 100 == 0) battle.Input("skill", "1"); } skilled |= voyage.Now.Any(one => one.Kind == Sight.Skill && one.Name == member); } while (battle.Step());
                foreach (var id in voyage.Boons.Keys) seen.Add(id);
                Assert.AreNotEqual(BattleOutcome.Error, battle.Outcome);
            }
            Assert.IsTrue(skilled); Assert.Greater(seen.Count, 8);
        }

        [Test]
        public void A_boss_battle_ends_even_when_nobody_fights_it()
        {
            // With a hull that blows cannot break, the boss loses patience and comes for the ferry.
            var texts = Fixtures.Texts(); texts["rules"] = texts["rules"].Replace("\"hull\": 340", "\"hull\": 400000").Replace("\"lampAttack\": 22", "\"lampAttack\": 1");
            var battle = Fixtures.Battle(new GameTables(texts), "5", Fixtures.Beginner); Steps(battle, 8000);
            Assert.AreEqual(BattleOutcome.Loss, battle.Outcome);
        }

        [Test]
        public void Endless_waves_grow_until_the_ferry_is_lost()
        {
            var battle = Fixtures.Battle(tables, FerryGame.Endless, Fixtures.Strong); var pilot = battle.Game.Pilot(battle.Setup);
            do pilot.Decide(battle.Battle, battle.Tick + 1, battle.Input); while (battle.Step() && battle.Tick < 60000);
            Assert.AreEqual(BattleOutcome.Loss, battle.Outcome); Assert.Greater(((Voyage)battle.Battle).Wave, 10); Assert.AreEqual(battle.Totals.Facts["wave"], ((Voyage)battle.Battle).Wave);
        }

        [Test]
        public void Growth_makes_the_ferry_stronger()
        {
            var weak = (Voyage)Fixtures.Battle(tables, "1", Fixtures.Beginner).Battle; var strong = (Voyage)Fixtures.Battle(tables, "1", Fixtures.Strong).Battle;
            Assert.Greater(strong.HullFull, weak.HullFull); Assert.Greater(strong.Crew[0].Attack, weak.Crew[0].Attack * 3); Assert.AreEqual(140, strong.Stats[Stat.lampDamage]);
        }

        [Test]
        public void Numbers_of_one_place_stand_beside_each_other()
        {
            var taken = new List<UnityEngine.Rect>(); var size = new UnityEngine.Vector2(80, 120);
            for (int i = 0; i < 8; i++) { var room = Ferry.Presentation.TextRoom.Find(new UnityEngine.Vector2(100, 400), size, 375, taken, out bool free); Assert.IsTrue(free, i.ToString()); Assert.IsFalse(taken.Any(one => one.Overlaps(room))); taken.Add(room); }
            Ferry.Presentation.TextRoom.Find(new UnityEngine.Vector2(100, 400), size, 375, taken, out bool ninth); Assert.IsFalse(ninth);
            taken.Clear(); for (int i = 0; i < 4; i++) { var edge = Ferry.Presentation.TextRoom.Find(new UnityEngine.Vector2(390, 400), size, 375, taken, out bool free); Assert.IsTrue(free); Assert.LessOrEqual(edge.xMax, 375.5f); taken.Add(edge); }
        }
    }
}
