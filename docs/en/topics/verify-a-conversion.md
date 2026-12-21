# How to know that a conversion is right

English | [简体中文](../../专题/确认转换结果.md)

You convert an old game into a Unity project. The tool says "complete", the project opens, and the console shows not a single red line. The easiest conclusion is that everything went well.

Unfortunately this only shows that the files are complete. The faults that cost the most time in a conversion are the ones that report nothing: a button opens another window, a panel is stretched, the damage is off by one now and then. Nobody tells you until a player notices.

This topic is about where such faults hide, and the order in which looking for them costs the least.

## An experiment: five deliberate faults

The best way to find out what a check is worth is to try it on a project whose answer is known. We copied Firefly Ferry and damaged it in five places, in ways that are typical of conversions:

1. The icon of the crew button on the main screen refers to a file that does not exist.
2. The panel of the sign-in window is stretched as a whole instead of keeping its borders.
3. The titles in the task list have size 40 instead of 28 and no longer shrink to fit.
4. The connections of the dock button and the crew button are swapped.
5. The attack of the crew is rounded to the nearest number instead of cutting off the fraction.

The damaged project still builds and starts, and nothing reports an error while it runs. Then we looked for the faults in four ways:

| Fault | Static check | Pressing automatically | Comparing pictures | Replaying a battle |
| --- | --- | --- | --- | --- |
| 1. Broken reference of an icon | **Found** | Missed | **Found** | Missed |
| 2. Stretched panel | Missed | Missed | **Found** | Missed |
| 3. Titles too large | Missed | Missed | **Found** | Missed |
| 4. Two buttons swapped | Missed | **Found** | Missed | Missed |
| 5. Rounding of the attack | Missed | Missed | Missed | **Found** |

![Three windows, correct on the left of each pair and damaged on the right: the crew icon is a white block, the border of the sign-in panel is stretched, the task titles are too large](../../images/topics/planted-faults.jpg)

No way finds them all, and each finds something that the others miss. So the right question is not which check to use, but in which order.

## Check in this order

Cheap checks first, expensive ones later. If an earlier step fails, the result of a later one means nothing: with broken references there is no point in judging the picture. The times in the diagram are rough and depend on the size of the project.

```mermaid
flowchart LR
    A[Count<br/>minutes] --> B[Static check<br/>seconds] --> C[Press everything<br/>minutes] --> D[Compare pictures<br/>hours] --> E[Compare numbers<br/>days]
```

### 1. Count first

The first question is not "is it right" but "is it all there". How many windows, pictures and sounds are in the original package, and how many after the conversion? If the numbers differ, there is no need to go on.

Compare with the **source**, not with the converter's own report. "41 sounds converted, 41 succeeded" only says that the tool handled what it saw.

### 2. Look for faults that report nothing

Some faults raise no error but leave a certain trace, and a program can look for it:

| What you see | Why |
| --- | --- |
| A picture is a white block or missing entirely | Its reference points into a package that was not converted |
| An animation does not play | Animations find their target by the path of names, and a node was renamed |
| An effect stays at its first frame | Only a number is left of a material property, and it matches no name |
| An icon is squashed | The transparent border that the atlas cut off was not restored |
| A skeleton animation has coloured edges | The import filled the transparent edges with colour again |
| Text is completely invisible | An old text shader reads its data from the wrong place |
| Trails or collisions behave differently | Fields that are new in this engine version were filled with 0 instead of their default |

What they have in common: **the engine thinks that everything is fine.** There is no picture, so it draws a white block. The path is not found, so nothing moves. One GREA command looks for these:

```sh
uv run grea asset check-conversion --project PROJECT --output outputs/check
```

`PROJECT` is the converted project. In the experiment above it found the first fault in a few seconds.

More important than what it found is what it did not check. Each item in the result has one of three states: clean, found, or **not checked**. Without animations in the project, the item for animations was not checked. Without the original package, neither was the one for atlases. Reading "not checked" as "clean" is the most common way to fool yourself in an acceptance.

### 3. Press everything

A button with the right icon is not necessarily connected to the right window. Every entrance has to be pressed once, to see that it opens what it should.

You can do this by hand, but you will have to do it again after every change. It is better to write it as an automatic test, see [Testing a game without touching your mouse](background-testing.md). This is how the fourth fault was found:

```text
assertion step=1 label=船坞 observation root absent: DockWindow
```

The dock button (船坞) was pressed and the dock window did not appear, because the crew window opened instead.

Give special attention to what conversions easily get wrong: pressing and sliding off, pressing quickly several times, scrolling a list to its end, leaving the game and coming back.

### 4. Compare the pictures

Faults 2 and 3 are hard for a program to judge. A stretched panel is still a valid picture, and larger text is still text. Next to the original, a person sees it at once.

For a useful comparison both sides need the same conditions: the same state of the account, the same screen ratio, animations stopped at the same moment. Otherwise differences are everywhere and the real fault disappears among them.

Do not ask "does it look the same". Go through these in order:

- the four corners and the border of each panel: are they stretched?
- the longest text: does it wrap, overflow or lose its end?
- the text on buttons: is it centred vertically?
- half-transparent covers: are they equally dark?
- a longer and a shorter screen: are the buttons at the edge still in place?

With a recording of the original, compare animations in the same way: start, end and total length. Do not demand that every frame is identical.

After a correction you need not look at every picture again. A tool can pair the pictures of two runs and sort them by how much they changed:

```sh
uv run grea qa captures-compare --old OLD --new NEW --output outputs/pictures
```

`OLD` and `NEW` are the result folders of two automatic test runs.

### 5. Compare the numbers

The fifth fault hides best. When an attack is off by one, no picture, button or window looks any different.

Playing some battles and watching the win rate does not find it. We simulated 400 battles of each version with the same account:

| Level | Correct version | Damaged version |
| --- | --- | --- |
| 5 | 342 won | 341 won |
| 6 | 326 won | 333 won |

The difference drowns in chance. Another question gives a clear answer: take one recorded battle and compute it again with the same random seed and the same input. Every step should be the same.

```sh
uv run grea qa battle-replay --project PROJECT --spec Tools/Battle/battle.json --record RECORD
```

The correct version agrees from beginning to end. The damaged one stops at 9.95 seconds and names the first difference: enemy 3 should have fallen at step 209 and now falls at step 199. From there it is a short way back to the line that computes the attack.

The general rule: **do not compare endings, look for the first difference.** Equal endings may be a coincidence, and different endings do not say why. The first difference points at the place.

To compare a converted game like this, the original code has to run as well and record each step. That takes the most work of all, so do it only for the rules that really matter: damage, drops, the cost of upgrades, the odds of a draw.

## Without an original to compare with

Sometimes the original no longer starts and only the package is left. Then there is no complete answer sheet, but a few things still help:

- **The tables in the package.** They are taken out unchanged and contain the health of enemies and the size of rewards, which you can compare with what the game shows.
- **Old recordings and pictures.** Advertisements and players' videos show layout and rhythm even when they are blurred.
- **A package of your own.** Pack a project of yours, recover it, and compare it with the real one, to learn where the tool goes wrong. See [Recovering a package](recover-a-package.md).

Write down what is still uncertain instead of guessing. A note such as "no evidence for this, done by eye" saves the next person many detours.

## Writing the conclusion

What most often goes wrong in a conclusion is its wording. The writer of "verified" means that it opens; the reader believes that somebody played it. Give each layer a line of its own:

| Layer | Conclusion |
| --- | --- |
| The project opens, references are complete | Passed |
| The main windows open and close | Passed; 24 of 27 windows were tried |
| Pictures compared with the original | Only the main screen and the shop |
| Battle numbers agree with the original | Not done |

The last line does not look good, but it is the most useful one in the table. (The table shows how to write it; it is not a real result.)

## Limits

- The experiment damaged a working project in a few places. It was not a real conversion. In a real one, faults hide each other, and there are kinds beyond these five.
- `asset check-conversion` only knows kinds of faults that were confirmed in real projects. Finding nothing does not mean that there is nothing.
- `qa battle-replay` needs a project whose rules are separate from the picture. Where they are mixed, separate them first.
- GREA pairs the pictures of two runs, but it does not judge how close they are to the original. That takes a person.

## Read on

- Check and repair step by step: [Check and repair a converted project](../guide.md#check-and-repair-a-converted-project)
- Where conversions easily go wrong: [How Cocos maps to Unity](cocos-to-unity.md)
- The cause of each fault and the rules for repairing it: [recovering Unity content](../../../plugin/skills/grea-recover/references/Unity载荷恢复与资源接回.md) (Chinese)
- Battle records and replays: [simulating and replaying battles](../../../plugin/skills/grea-test/references/战斗批量模拟与重放.md) (Chinese)
