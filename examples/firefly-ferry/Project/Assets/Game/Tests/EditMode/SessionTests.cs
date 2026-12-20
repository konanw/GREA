using System;
using System.IO;
using System.Linq;
using Ferry.Battle;
using Ferry.Config;
using Ferry.Gameplay;
using Ferry.Player;
using Ferry.Services;
using Grea.Foundation.Runtime;
using Grea.Game.Battle;
using NUnit.Framework;

namespace Ferry.Tests
{
    public sealed class SessionTests
    {
        readonly GameTables tables = Fixtures.Tables(); MemoryStore store; TestClock clock;
        GameSession Open() => new GameSession(tables, store, clock, PlayerStore.Copy);
        [SetUp] public void SetUp() { store = new MemoryStore(); clock = new TestClock(); }
        static void Refused(string code, Action command) => Assert.AreEqual(code, Assert.Throws<RefusedException>(() => command()).Code);

        // Wins or loses a level at once by playing with a strong crew, or with nobody at the helm.
        Settlement Sail(GameSession session, int level, bool win = true)
        {
            var battle = session.StartBattle(level);
            if (win) { var strong = Fixtures.Battle(tables, level.ToString(), Fixtures.Strong, 5); Fixtures.Play(strong); Assert.AreEqual(BattleOutcome.Win, strong.Outcome); return session.Settle(strong); }
            while (battle.Step()) if (((Voyage)battle.Battle).Offer != null) battle.Input("boon", "0");
            Assert.AreEqual(BattleOutcome.Loss, battle.Outcome); return session.Settle(battle);
        }

        [Test]
        public void A_new_player_starts_with_the_crew_of_the_table_and_is_saved()
        {
            var session = Open(); CollectionAssert.AreEqual(tables.All.Growth.Start.Crew, session.State.lineup); Assert.AreEqual(1, store.Writes); Assert.AreEqual(200, Open().State.coins);
        }

        [Test]
        public void A_win_opens_the_next_level_pays_once_for_the_first_time_and_survives_a_restart()
        {
            var session = Open(); Refused("refused.level", () => session.StartBattle(2)); long coins = session.State.coins;
            var first = Sail(session, 1); Assert.IsTrue(first.Won && first.First); Assert.AreEqual(coins + first.Coins + 200, session.State.coins);
            var second = Sail(session, 1); Assert.IsFalse(second.First); Assert.Less(second.Rewards.Count, first.Rewards.Count);
            var again = Open(); Assert.AreEqual(1, again.State.LevelsWon); Assert.AreEqual(session.State.coins, again.State.coins); Assert.IsTrue(again.IsOpen(2)); Assert.IsFalse(again.IsOpen(3));
        }

        [Test]
        public void Crew_join_at_their_level_and_gear_is_worn_when_the_slot_is_empty()
        {
            var session = Open(); Sail(session, 1); var result = Sail(session, 2); CollectionAssert.AreEqual(new[] { "herbalist" }, result.NewCrew); Assert.AreEqual("shade-1", session.Worn(GearSlot.shade));
            session.Wear("shade-1"); Assert.IsNull(session.Worn(GearSlot.shade)); session.Assign(1, "herbalist"); CollectionAssert.AreEqual(new[] { "lampkeeper", "herbalist", "archer" }, session.State.lineup);
            session.Assign(0, "archer"); CollectionAssert.AreEqual(new[] { "archer", "herbalist", "lampkeeper" }, session.State.lineup, "they change places"); Refused("refused.crew", () => session.Assign(0, "whisperer"));
        }

        [Test]
        public void Upgrades_cost_what_the_table_says_and_stop_at_the_top()
        {
            var session = Open(); var cost = session.PartCost(PartId.lamp); session.RaisePart(PartId.lamp); Assert.AreEqual(200 - cost.Coins, session.State.coins); Assert.AreEqual(6 - cost.Parts, session.State.parts); Assert.AreEqual(1, session.State.lamp);
            session.RaiseCrew("archer"); Assert.AreEqual(2, session.State.Crew("archer").level); Refused("refused.tokens", () => session.RaiseStar("archer")); Refused("refused.gear", () => session.RaiseGear("sail-3"));
            store.Saved = PlayerStore.Copy(session.State); store.Saved.coins = store.Saved.parts = 1000000; session = Open(); for (int i = session.State.lamp; i < session.PartMostLevel(PartId.lamp); i++) session.RaisePart(PartId.lamp); Refused("refused.most", () => session.RaisePart(PartId.lamp));
            store.Saved.coins = 0; Refused("refused.coins", () => Open().RaiseCrew("archer"));
        }

        [Test]
        public void A_save_that_fails_takes_the_command_back()
        {
            var session = Open(); int told = 0; session.Changed += () => told++; store.Fails = true;
            Assert.Throws<IOException>(() => session.RaisePart(PartId.hull)); Assert.AreEqual(0, session.State.hull); Assert.AreEqual(200, session.State.coins); Assert.AreEqual(0, told);
        }

        [Test]
        public void Idle_income_grows_to_its_cap_and_starts_again()
        {
            var session = Open(); Refused("refused.idle", () => session.TakeIdle()); clock.Seconds += 2 * 3600; Assert.AreEqual(60, session.IdleCoins);
            clock.Seconds += 100 * 3600; Assert.IsTrue(session.IdleFull); Assert.AreEqual((240L, 8L), session.TakeIdle()); Assert.AreEqual(0, session.IdleCoins);
            clock.Seconds -= 5000; Assert.AreEqual(0, session.IdleCoins, "a clock set back gives nothing");
        }

        [Test]
        public void Daily_tasks_chests_and_goods_begin_anew_each_day()
        {
            var session = Open(); var login = tables.All.Goals.Daily.Find(one => one.Goal == GoalKind.login); Assert.IsTrue(session.DailyReady(login)); session.TakeDaily(login.Id); Assert.AreEqual(login.Points, session.DailyPoints); Refused("refused.goal", () => session.TakeDaily(login.Id)); Refused("refused.goal", () => session.TakeChest(0));
            session.State.daily.claimed.AddRange(tables.All.Goals.Daily.Select(one => one.Id).Where(id => id != login.Id)); Assert.AreEqual(100, session.DailyPoints); Assert.IsNotEmpty(session.TakeChest(2)); Refused("refused.goal", () => session.TakeChest(2));
            var goods = session.Goods().First(one => one.goods.Coins > 0 && one.goods.Coins <= session.State.coins).goods; session.Buy(goods.Id); Assert.AreEqual(goods.Daily - 1, session.Goods().First(one => one.goods == goods).left);
            clock.Seconds += 86400; session.Refresh(); Assert.AreEqual(0, session.DailyPoints); Assert.IsTrue(session.DailyReady(login)); Assert.IsTrue(session.Goods().All(one => one.left == one.goods.Daily));
        }

        [Test]
        public void Goods_run_out_and_a_refresh_costs_pearls()
        {
            store.Saved = PlayerStore.Copy(Open().State); store.Saved.coins = store.Saved.pearls = 100000; var session = Open(); var one = session.Goods().First().goods; for (int i = 0; i < one.Daily; i++) session.Buy(one.Id); Refused("refused.soldout", () => session.Buy(one.Id)); Refused("refused.goods", () => session.Buy("nothing"));
            long pearls = session.State.pearls; session.RefreshShop(); Assert.AreEqual(pearls - tables.All.Shop.RefreshPearls, session.State.pearls); Assert.AreEqual(tables.All.Shop.Shown, session.Goods().Count());
        }

        [Test]
        public void Signing_in_works_once_a_day_and_starts_over_after_a_week()
        {
            var session = Open(); for (int day = 0; day < 8; day++) { Assert.AreEqual(day % 7, session.SigninStep); session.Signin(); Refused("refused.signin", () => session.Signin()); clock.Seconds += 86400 * (day == 3 ? 5 : 1); } Assert.AreEqual(8, session.State.signinDays); Assert.AreEqual(10, session.State.TokensOf("archer"));
        }

        [Test]
        public void Achievements_are_paid_once()
        {
            var session = Open(); Refused("refused.goal", () => session.TakeAchievement("first-crossing")); Sail(session, 1); long pearls = session.State.pearls; session.TakeAchievement("first-crossing"); Assert.AreEqual(pearls + 10, session.State.pearls); Refused("refused.goal", () => session.TakeAchievement("first-crossing"));
        }

        [Test]
        public void The_long_night_opens_after_level_five()
        {
            var session = Open(); Refused("refused.level", () => session.StartBattle(0)); for (int level = 1; level <= 5; level++) Sail(session, level); var battle = session.StartBattle(0); while (battle.Step()) if (((Voyage)battle.Battle).Offer != null) battle.Input("boon", "0");
            var result = session.Settle(battle); Assert.IsTrue(result.Best); Assert.AreEqual(result.Wave, session.State.endlessBest); Assert.AreEqual(5, session.State.LevelsWon);
        }

        [Test]
        public void A_save_of_the_first_release_goes_on()
        {
            store.Saved = UnityEngine.JsonUtility.FromJson<PlayerState>(File.ReadAllText("Tools/QA/saves/phase-1.json")); Assert.AreEqual(1, store.Saved.version);
            var session = Open(); Assert.AreEqual(2, store.Saved.version); Assert.AreEqual((6, 870L, 145L, 6), (session.State.LevelsWon, session.State.coins, session.State.pearls, session.State.crew.Count)); Assert.IsEmpty(session.State.receipts); Assert.AreEqual(5, session.AdsLeft(AdId.settle));
            store.Saved.version = PlayerState.CurrentVersion + 1; Assert.Throws<InvalidOperationException>(() => Open());
        }

        [Test]
        public void Another_save_replaces_this_one_but_not_the_settings_of_the_device()
        {
            var session = Open(); session.Set(settings => { settings.language = "en"; settings.music = .2f; }); var other = PlayerStore.Copy(session.State); other.pearls = 777; other.settings.language = "zh"; other.daily.day = 0;
            session.Replace(other); Assert.AreEqual(777, Open().State.pearls); Assert.AreEqual(("en", .2f), (session.State.settings.language, session.State.settings.music)); Assert.AreEqual(clock.Today, session.State.daily.day);
            store.Fails = true; Assert.Throws<IOException>(() => session.Replace(new PlayerState())); Assert.AreEqual(777, session.State.pearls);
        }

        [Test]
        public void The_save_file_reads_back_and_a_broken_one_is_left_alone()
        {
            var root = Path.Combine(Path.GetTempPath(), "ferry-" + Guid.NewGuid().ToString("N"));
            try
            {
                var files = new PlayerStore(new FileSaveStore(root, "player", "qa", true)); Assert.IsNull(files.Load()); var session = new GameSession(tables, files, clock, PlayerStore.Copy); session.RaisePart(PartId.deck);
                Assert.AreEqual(1, new PlayerStore(new FileSaveStore(root, "player", "qa", true)).Load().deck);
                var file = Directory.GetFiles(root, "*", SearchOption.AllDirectories).First(path => !path.EndsWith(".backup") && !path.EndsWith(".lock")); File.WriteAllText(file, "broken"); Assert.Catch(() => files.Load()); Assert.AreEqual("broken", File.ReadAllText(file));
            }
            finally { if (Directory.Exists(root)) Directory.Delete(root, true); }
        }
    }
}
