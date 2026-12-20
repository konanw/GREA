using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Ferry.Battle;
using Ferry.Config;
using Ferry.Gameplay;
using Ferry.Services;
using Grea.Foundation.Contracts;
using Grea.Game.Battle;
using Grea.Game.Contracts;
using Grea.Game.Platform;
using NUnit.Framework;

namespace Ferry.Tests
{
    // Purchases, advertisements and the second chance in a battle. The scenarios purchases, ads and revive go through the same with real taps.
    public sealed class StoreTests
    {
        sealed class Memory : ISaveStore { string text; public string Read() => text; public void Write(string value) => text = value; }

        readonly GameTables tables = Fixtures.Tables(); MemoryStore saves; TestClock clock; KeyValueStore orders; SimulatedPlatform platform; GameSession session;
        [SetUp] public void SetUp() { saves = new MemoryStore(); clock = new TestClock(); orders = new KeyValueStore(new Memory()); Start(); }
        Store store;

        // A start of the game: everything but the two saves is new.
        void Start()
        {
            platform = new SimulatedPlatform(); session = new GameSession(tables, saves, clock, PlayerStore.Copy);
            store = new Store(session, platform, orders, true); store.Use(new LocalOrders(platform, orders, tables.All.Store));
        }
        static void Refused(string code, TestDelegate command) => Assert.AreEqual(code, Assert.Throws<RefusedException>(command).Code);

        [Test]
        public void An_order_is_delivered_once_and_a_second_crate_gives_something_else()
        {
            var rewards = session.Deliver("a", "pack.starter"); Assert.AreEqual(3, rewards.Count); Assert.AreEqual((1400L, 100L, 21L), (session.State.coins, session.State.pearls, session.State.parts));
            Assert.IsNull(session.Deliver("a", "pack.starter")); Assert.AreEqual(1400, session.State.coins); Assert.IsFalse(session.CanBuy("pack.starter"));
            session.Deliver("b", "pack.starter"); Assert.AreEqual((1400L, 200L), (session.State.coins, session.State.pearls)); CollectionAssert.AreEqual(new[] { "pack.starter" }, session.State.owned);
        }

        [Test]
        public void Goods_that_cannot_be_saved_are_not_marked_as_delivered()
        {
            saves.Fails = true; Assert.Throws<IOException>(() => session.Deliver("a", "pearls.60")); saves.Fails = false; Assert.AreEqual(20, session.State.pearls); Assert.IsNotNull(session.Deliver("a", "pearls.60"));
        }

        [Test]
        public async Task A_purchase_is_paid_cancelled_or_unavailable()
        {
            platform.Script("payment.pay", SimulatedOutcome.Canceled(), SimulatedOutcome.Ok());
            Assert.AreEqual(PurchaseState.Canceled, (await store.Buy("pearls.60")).State); Assert.AreEqual(PurchaseState.Granted, (await store.Buy("pearls.60")).State); Assert.AreEqual(80, session.State.pearls);
            Assert.AreEqual(PlatformError.NotSupported, (await store.Buy("pearls.60")).Error); Assert.AreEqual(80, session.State.pearls); Assert.AreEqual(0, store.Waiting); Assert.IsEmpty(await store.Check());
        }

        [Test]
        public async Task A_payment_that_was_cut_off_arrives_after_a_restart_and_once()
        {
            platform.Script("payment.pay", SimulatedOutcome.Ok().ThenNetwork(false)); Assert.AreEqual(PurchaseState.Pending, (await store.Buy("pearls.330")).State); Assert.AreEqual((20L, 1), (session.State.pearls, store.Waiting));
            Start(); var found = await store.Check(); Assert.AreEqual(330, found.Single().Rewards.Single().Count); Assert.AreEqual((350L, 0), (session.State.pearls, store.Waiting)); Start(); Assert.IsEmpty(await store.Check()); Assert.AreEqual(350, session.State.pearls);
        }

        [Test]
        public async Task A_grant_that_was_never_saved_is_found_again()
        {
            platform.Script("payment.pay", SimulatedOutcome.Ok()); var before = saves.Saved; await store.Buy("pearls.60"); saves.Saved = before;     // As if the game had ended before the goods were saved.
            Start(); Assert.AreEqual(20, session.State.pearls); Assert.AreEqual(1, (await store.Check()).Count); Assert.AreEqual(80, session.State.pearls);
        }

        [Test]
        public async Task A_payment_without_an_answer_is_closed_at_the_next_start()
        {
            platform.Script("payment.pay", SimulatedOutcome.TimeOut()); Assert.AreEqual(PurchaseState.Pending, (await store.Buy("pearls.60")).State); Start(); var found = await store.Check(); Assert.AreEqual(PlatformError.TimedOut, found.Single().Error); Assert.AreEqual(0, store.Waiting);
        }

        [Test]
        public void Advertisements_double_a_number_of_times_a_day()
        {
            for (int i = 0; i < tables.AdsADay(AdId.settle); i++) { var result = new Settlement { Coins = 10 }; session.DoubleCoins(result); Refused("refused.ads", () => session.DoubleCoins(result)); }
            Assert.AreEqual(250, session.State.coins); Refused("refused.ads", () => session.DoubleCoins(new Settlement { Coins = 10 })); Assert.AreEqual(250, session.State.coins);
            clock.Seconds += 86400; session.Refresh(); Assert.AreEqual(5, session.AdsLeft(AdId.settle)); Assert.AreEqual((480L, 16L), session.TakeIdle(true)); Assert.AreEqual(2, session.AdsLeft(AdId.idle));
        }

        [Test]
        public void The_ferry_goes_on_once_and_then_earns_one_star()
        {
            string account = Fixtures.Beginner.Replace("\"gear\":[]", "\"gear\":[],\"revives\":1"); var battle = Fixtures.Battle(tables, "10", account); var voyage = (Voyage)battle.Battle;
            void Drift() { while (battle.Outcome == BattleOutcome.Running && !voyage.Down) { if (voyage.Offer != null) battle.Input("boon", "0"); battle.Step(); } }
            Drift(); Assert.IsTrue(voyage.Down); int tick = voyage.Seconds; battle.Step(); Assert.AreEqual(tick, voyage.Seconds, "the battle stands still"); battle.Input("revive", "1"); battle.Step(); Assert.IsFalse(voyage.Down); Assert.AreEqual(voyage.HullFull / 2, voyage.Hull);
            Drift(); Assert.AreEqual(BattleOutcome.Loss, battle.Outcome, "only once"); Assert.IsTrue(BattleRunner.Replay(new FerryGame(tables), BattleRecord.Parse(battle.Record("v").ToJson()), "v").Same);
            battle = Fixtures.Battle(tables, "10", account); voyage = (Voyage)battle.Battle; Drift(); battle.Input("revive", "0"); battle.Step(); Assert.AreEqual(BattleOutcome.Loss, battle.Outcome);
        }

        [Test]
        public void A_second_chance_is_for_levels_only_and_counts()
        {
            var battle = session.StartBattle(1, true); Assert.AreEqual(1d, battle.Setup.Account["revives"]); session.Revive(battle); Assert.AreEqual(2, session.AdsLeft(AdId.revive)); Assert.AreEqual(0d, session.StartBattle(1).Setup.Account["revives"]);
            session.State.stars.AddRange(new[] { 1, 1, 1, 1, 1 }); Assert.AreEqual(0d, session.StartBattle(0, true).Setup.Account["revives"]);
        }
    }
}
