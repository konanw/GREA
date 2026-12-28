# 4. Save progress

English | [简体中文](../../教程/04-保存进度.md)

Whoever opens the journal for the first time gets 100 coins. That sounds like one line of code. Three things have to be true, though: it is given only once; the game remembers it after a restart; and if saving fails, nothing is given away and nothing is lost.

## 1. Put it in the save

The save is the class in `Assets/Game/Scripts/Domain/Player/PlayerState.cs`. Add a field after the line with `owned`:

```csharp
public List<string> owned = new List<string>();     // Products that are bought once.
public bool welcomed;                               // The gift of the journal was taken.
```

Old saves do not have this field, so it reads as `false`: "not taken yet". That is exactly right, and nothing else has to be done.

When does `CurrentVersion` have to go up? Only when an old version of the game would do harm by opening the new save. An old game drops the fields it does not know when it saves. If that loses something the player bought, raise the number, so that the old game refuses the save. If it loses a welcome gift, you need not.

## 2. Write the rule

Create `Assets/Game/Scripts/Gameplay/GameSession.Journal.cs`:

```csharp
namespace Ferry.Gameplay
{
    public sealed partial class GameSession
    {
        public const int Welcome = 100;
        public bool WelcomeReady => !State.welcomed;

        public void TakeWelcome()
        {
            if (!WelcomeReady) throw new RefusedException("refused.owned");
            Do(() => { State.welcomed = true; State.coins += Welcome; });
        }
    }
}
```

The important part is `Do`. It copies the whole save, makes your changes, and writes them to disk. Only when writing succeeded are the windows told. If it failed, the copy comes back as if nothing had happened. So "taken" and "more coins" either both happen or neither does.

Write every action that changes the account this way, and never change `State` from a window.

`RefusedException` is how a rule says no. The window turns it into a message; `"refused.owned"` is the key of the text "You have it already".

## 3. Connect the window

Replace `JournalWindow.cs` with:

```csharp
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // How far the player has come, and a gift for whoever opens it the first time.
    public sealed class JournalWindow : FerryWindow
    {
        public Text text; public Button ok;

        protected override void Build() => Bind(ok, Press);

        void Press()
        {
            if (!App.Session.WelcomeReady) Close();
            else if (App.Try(App.Session.TakeWelcome)) App.Sounds.Play("coins");
        }

        protected override void Refresh()
        {
            var state = App.Session.State;
            text.text = App.T("journal.text", state.battles, state.LevelsWon, state.StarsTotal);
            ok.GetComponentInChildren<Text>().text = App.T(App.Session.WelcomeReady ? "journal.take" : "common.close");
        }
    }
}
```

The window does not remember whether the gift was taken; it asks the rule every time. Nor does it have to change the button after the press: the account changed, so `Refresh` runs again.

## 4. Write three tests

The rule has no Unity in it, so tests are fast. Create `Assets/Game/Tests/EditMode/JournalTests.cs`:

```csharp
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
```

The three tests are the three things from the beginning. The second makes the disk fail. You will hardly ever see that by hand, but on real phones it happens every day: the storage is full.

The third uses `phase-1.json`, a save left by the first release of the game. The repository keeps it to check that old players can go on.

In Unity open **Window > General > Test Runner**, choose EditMode and run `Ferry.Tests`. Here all 76 tests passed in 14 seconds.

## See it

Press Play and open the journal. The button says "Take the gift". Press it: 100 more coins, and the button says "Close". Stop, play again, and it cannot be taken a second time.

## What happens on the disk

`Do` makes sure that memory never holds half a change. Writing the file is the work of the framework's `FileSaveStore`. It writes a new file beside the old one, checks it, and only then replaces the old one. If the power fails halfway, the old save is still there; at the next start `FerryBootstrap` first calls `Recover()`, which clears away the half-written file, and then saving goes on. The file starts with a checksum, and a file that does not match it is not used.

Next: [Let it test itself](05-let-it-test-itself.md).
