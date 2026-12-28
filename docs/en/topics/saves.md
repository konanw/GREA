# Saves that are not lost, can be upgraded and can be synchronised

English | [简体中文](../../专题/存档不丢能升级能同步.md)

Saving looks like the simplest part of a game: turn the data into text and write it to a file. It is also where a fault hurts most, because what the player loses is dozens of hours.

Trouble comes from three directions: the game ends in the middle of writing, a new version meets an old save, and two devices each have their own progress. The solutions have nothing to do with each other, so this topic takes them one by one. The examples come from Firefly Ferry, the sample game in this repository. You can do the same without GREA.

## 1. The game ends while it writes

### Overwriting will break a save sooner or later

The usual code is one line:

```csharp
File.WriteAllText(path, json);
```

It empties the old file first and then writes the new content. Between these two steps there is no complete save on the disk. A phone that runs out of power, a system that closes the game to free memory, a player who swipes it away: each can hit exactly this moment.

How likely is it? We wrote a small program that saves about 3 KB again and again, and killed it at a random moment, 300 times for each way of writing:

| Way of writing | Save intact afterwards | Damaged |
| --- | --- | --- |
| Overwrite the file | 203 | 97 |
| Write beside it, then replace | 300 | 0 |

A real game does not save without a pause, so its share is much smaller. With enough players even a small share happens every day. You can run it yourself; it needs .NET 8 and about a minute:

```sh
uv run python tests/repository/test_topic_saves.py --kills 300
```

### Write beside it, then replace

The framework's `FileSaveStore` saves like this:

```mermaid
flowchart LR
    A[Write save.v1.pending<br/>beside the save] --> B[Make the system put<br/>it on the disk]
    B --> C[Read it back and<br/>compare the checksum]
    C --> D[Replace save.v1; the old<br/>one becomes the backup]
```

Wherever this breaks off, there is always a complete save on the disk, and `save.v1` is never half of one. It can be missing for a moment, though: some systems, such as Windows, replace a file in two steps. The old one is renamed to the backup, then the new one takes its place. If the game ends exactly between them, only the two files beside it are left, and both are complete. Every file begins with a checksum, and a file that does not match it is not used.

The step in the middle, making the system really write to the disk, is easily forgotten. When the function that writes a file returns, the data is often still in memory and the system writes it a little later. Without this step the replacement can reach the disk before the content does, and after a power cut you find a file with the right name and nothing in it.

### Clean up after the last time

When the safe way is interrupted, an unused `.pending` file stays behind. That happened in 267 of the 300 cases above. The save can usually be read, but **the next attempt to save fails**, because `FileSaveStore` refuses to overwrite a file whose origin it does not know. If the game ended in the middle of the replacement, reading fails too, until the step below is done.

So a game has to call this once at every start, before it reads the save:

```csharp
store.Recover();
```

It checks which files are complete and then decides:

| What is on the disk | What it does |
| --- | --- |
| The file beside the save is complete | It is newer, so it replaces the save |
| The file beside it is incomplete, the save is intact | Renames and keeps the broken one, uses the save |
| The save is broken or missing, the backup is intact | Uses the backup; the player loses the last action |
| None is complete | Reports an error and does not start a new save |

After this call all 300 could be read and could go on saving.

One case of "none is complete" is harmless: a player opens the game for the first time, and the very first save is interrupted. Only half of a new save is on the disk. There is no progress yet, so treat it as a new player.

While writing this topic we found that Firefly Ferry 2.5.0 itself had forgotten this step. Put a half-written `.pending` beside its save, and the game stops at "The game could not start", however often you open it again, although the save is perfectly intact. This is corrected now, and the automatic tests check it. The lesson: **no data lost does not mean that the player can still play.** A test of saving is only finished when the game was opened again and could save once more.

### A save that cannot be read is not a new player

When reading fails, the easiest code catches the error and starts a new account. That turns "cannot be read right now" into "lost forever", because the first save of the new account replaces the old one.

Separate the two. Only a file that really does not exist means a new player. If it exists and cannot be read, stop, tell the player and keep the file. It may still be rescued later.

### Half a change must be taken back as a whole

There is one more place that can be left half written: memory. Raising the lamp costs 100 coins. The code takes the coins, raises the level, and saving fails in between. The player sees coins that are gone and a lamp that is no brighter.

In Firefly Ferry every action goes through the same function:

```csharp
void Do(Action change)
{
    var before = copy(State);
    try { change(); store.Save(State); }
    catch { State = before; throw; }
    Changed?.Invoke();
}
```

Copy, change, save; if that fails, put the copy back. Because it exists once, new features cannot forget it. The price is that every action writes the whole save. The save of this game has a few KB, so that is fine. With several MB you would have to split the save or write less often.

## 2. Old saves

### A new field needs nothing

A new version has one more field. Old saves do not contain it, so it is read as the default value. As long as the default means "not yet", as `welcomed = false` means that the welcome gift was not taken, no upgrade code is needed.

Three things must not be done: rename a field, change its meaning, or use the name of a removed field again. Old saves can still be read; they just mean something else, and nothing reports it.

### When to raise the version number

The save contains a version number. Not every change has to raise it. There is one question: **does an old game do damage when it opens the new save?**

An old game ignores the fields it does not know, and when it saves, they are gone. The second version of Firefly Ferry added the record of purchases. Opened once by the old game, everything the player had bought would disappear. So the number went from 1 to 2, and the old game refuses to open a save with a 2. If only "this hint was seen" were lost, it would not be worth it.

How does an old game get to see a new save? The player installs an old package on a new phone, or updates only one of two devices. Together with a cloud save this is not rare.

### Keep the old saves

After each release, put a save that was really played with that version into the repository and let the tests open it every time. Firefly Ferry keeps [`phase-1.json`](../../../examples/firefly-ferry/Project/Tools/QA/saves/phase-1.json) from its first version. The tests start the game with it and check that levels, coins and crew are all still there.

Take this file on the day of the release. An "old save" that is made up after something went wrong only contains what you believe it contained.

## 3. Two devices

### Time does not tell which one is newer

"Compare the times and take the later save" has two problems. The clock of a phone can be set to anything, and may simply be wrong. More importantly, later does not mean further: an empty account opened a minute ago on a new phone was saved later than a month of play on the old one.

The question is not which save is later, but **which side has moved since both agreed**. Two notes are enough to answer it:

- the server numbers every upload;
- the device remembers the number on which both last agreed, and a fingerprint of the save it had then.

With these, every case can be told apart:

| This device | Cloud | What to do |
| --- | --- | --- |
| Not moved | Not moved | Nothing |
| Moved | Not moved | Upload |
| Not moved | Moved | Download |
| Moved | Moved | Let the player choose |

When a device uploads, it says which number it started from, and the server refuses if that is no longer the current one. Without this, two devices that upload at the same time silently overwrite each other.

### In a real conflict, ask the player

![The cloud window of Firefly Ferry, the choice between two saves, and the ranking](../../images/tutorial/online.jpg)

When both sides have moved, no algorithm can decide for the player. Show levels, stars and time of both, let the player choose, and keep the other save on the device as a backup.

Merging automatically sounds smarter but has holes. Add up the coins of both, and players will print money with two phones. Take the larger value of each, and coins that were spent come back while the goods stay. Only things that never decrease are safe to merge, such as the enemies a player has met.

One thing is not part of the choice: goods bought with real money. The server's orders decide about them, and whatever is missing is delivered, whichever save was chosen. See [Payments](payment.md).

### The answer to an upload is lost

The upload succeeded, but the answer got lost on the way. At the next synchronisation the number in the cloud has changed, which looks as if another device had moved. The player is asked to choose between two saves, and both are their own.

To avoid this, write down "this is what I am about to upload" before sending it, together with a number for the operation. Without an answer, send exactly the same thing with the same number again. The server recognises it and gives the same result.

## How to check it

This command lets one player use two devices with the real server and goes through synchronising, conflicts, a lost network, a payment made twice and a restart. It needs macOS, Unity and Go. Together with the checks of content updates it took about five minutes here:

```sh
uv run python examples/firefly-ferry/acceptance.py --output outputs/ferry-acceptance --only content online
```

For your own game, test at least these six:

1. Kill the game while it saves, open it again, and save once more.
2. The storage is full.
3. The save is damaged and the backup is intact.
4. Start with a save of the first version you released.
5. A save whose version number is newer than the game.
6. Two devices with new progress, and an upload whose answer is lost.

## Trade-offs

- **Saving after every action** loses one action at most. **Saving every few minutes** writes less, but the player loses those minutes, and they may be the ones with the lucky draw. Choose the first while the save is small.
- **One backup** protects against a broken write. It does not protect against a save whose content was wrong to begin with. For that, keep another copy from time to time, or rely on the history on the server.
- **A cloud save needs a server**, and with it accounts, a privacy notice and operation. A single-player game can do without at first, but its save needs a version number from the first day.

## Limits

- The 300 cases above are killed processes, not power cuts. The system was still alive and finished writing what it had been given. A real power cut was not tested.
- A checksum finds damage; it does not stop cheating. Whoever can edit a save can also compute the checksum again. Against cheating the rules must run on the server.
- The save of a web build is in the browser's database. The browser writes it a little later, and there is no way to force it onto the disk. When the player clears the site data, the save is gone.
- The server of the sample does not judge whether a save makes sense; it only checks format and ranges.

## Read on

- Build a feature that saves, step by step: [Save progress](../tutorial/04-save-progress.md)
- Turn on the cloud save: [Go online](../tutorial/07-go-online.md)
- How a server recognises a repeated request: [server commands, transactions and receipts](../../../plugin/skills/grea-develop/references/服务器命令事务与回执.md) (Chinese)
- Options and limits of `FileSaveStore`: [the framework](../../../tools/unity/framework/packages/com.grea.framework/README.md) (Chinese)
