using System.IO;
using Ferry.Gameplay;
using Ferry.Player;
using Ferry.Services;
using NUnit.Framework;

namespace Ferry.Tests
{
    public sealed class JournalTests
    {
        MemoryStore saves;
        GameSession Start() => new GameSession(Fixtures.Tables(), saves, new TestClock(), PlayerStore.Copy);
        [SetUp] public void SetUp() => saves = new MemoryStore();

        [Test]
        public void The_gift_is_given_once_also_after_a_restart()
        {
            Start().TakeWelcome();
            var again = Start();
            Assert.AreEqual(300, again.State.coins);
            Assert.IsFalse(again.WelcomeReady);
            Assert.Throws<RefusedException>(again.TakeWelcome);
            Assert.AreEqual(300, again.State.coins);
        }

        [Test]
        public void A_gift_that_cannot_be_saved_is_still_there()
        {
            var session = Start();
            saves.Fails = true;
            Assert.Throws<IOException>(session.TakeWelcome);
            Assert.AreEqual(200, session.State.coins);
            Assert.IsTrue(session.WelcomeReady);
        }

        [Test]
        public void An_old_save_goes_on_and_may_take_the_gift()
        {
            var old = PlayerStore.Parse(File.ReadAllText("Tools/QA/saves/phase-1.json"));
            long coins = old.coins;
            saves.Saved = old;
            var session = Start();
            Assert.AreEqual(PlayerState.CurrentVersion, session.State.version);
            session.TakeWelcome();
            Assert.AreEqual(coins + GameSession.Welcome, session.State.coins);
        }
    }
}
