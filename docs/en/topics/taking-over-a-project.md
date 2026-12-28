# Taking over an old project without documents

English | [简体中文](../../专题/接手旧项目.md)

Somebody hands you an archive, or only an installation package, and says: "This game used to make good money. Can we go on with it?" The people who wrote it have left. There are no documents, and nobody can say which features are still in use.

Two things are dangerous now: starting to change code at once, and saying "let's rewrite it" at once. This topic is about spending a few days first to find out what you have taken over, how much work it is, and when rewriting is really cheaper.

Only do this with games you own or have the rights holder's permission for.

## Day one: does it run?

Nothing else matters yet. Answer three questions:

1. **Can you build a version that can be played?** Which version of the engine, and which plugins, keys and accounts are missing? Write down every step.
2. **Is what you built the same as what is released?** Many projects compile but are several versions behind. Compare windows and numbers of both.
3. **Which living things does it depend on?** Who has the servers, and do the accounts for the domain, payments and statistics still work?

As soon as it runs, keep a copy and compare every later change with it. If it does not run, or if there is no project at all and only a package, that is another kind of work. Begin with [Recovering a package](recover-a-package.md).

## Day two: how big is it?

With a package you get statistics in a few seconds, without reading code:

```sh
uv run grea workflow analyze --source GAME.apk --output outputs/analysis
```

These are the results for two sample games of ours (for [Tide Toys](https://github.com/konanw/GREA/tree/v2.9.0/examples/tide-toys), the release web version of its third phase; its source is kept in version 2.9.0):

| | Firefly Ferry | Tide Toys |
| --- | --- | --- |
| Engine | Unity 6000.7.1f1 | Cocos Creator 3.8.8 |
| Windows and parts | 23 Prefabs | 43 Prefabs |
| Pictures | 188 | 177 |
| Sounds | 44 | 45 |
| Configuration | 13 | 14 |
| Code | 8,300 types | 51 classes, 220 KB |
| Time taken | 8 s | 7 s |

You estimate the work with these numbers, but you have to read them correctly.

**The amount of code misleads most.** Of the 8,300 types of Firefly Ferry almost all belong to the engine and plugins; the game itself has some seventy files. Look at the number of windows, pictures and levels instead. The work grows with them.

**Features that were recognised automatically are only hints.** The report says that Firefly Ferry has guilds, mail, friends and an arena. It has none of them. The tool guesses from words in code and texts, and plugins happen to contain these words. So a feature only goes on your list after you have seen it in the game.

## Day three: play it and take notes

Play for two hours from a new account and record the screen. It is not for fun. You want a list:

| Feature | Where | Still in use | Needs a server | State |
| --- | --- | --- | --- | --- |
| Main levels | Main screen | Yes | No | Works |
| Limited event | Right side of the main screen | The entrance is there | Yes | Does not open |
| Old draw | No entrance found | No | — | The code is still there |

(The table shows how to write it.)

The column in the middle is the most valuable. Old projects are full of things nobody uses any more: the entrance is closed, and code and pictures are still there. **Every feature you confirm as dead is work you do not have to do.** Ask those who ran the game and players who have been there for long; the code will not tell you.

## Read the code along one line

Do not read from beginning to end. Pick one action that is used all the time, such as "finish a level and get the reward", and follow it from the button to the save:

1. Who receives the press?
2. Where do the numbers come from, a table or the middle of the code?
3. Who decides about victory and reward, the client or the server?
4. Where is it written in the end?

After one line you know half of the project's habits, and you can judge its state:

| Good signs | Bad signs |
| --- | --- |
| Numbers are in tables | Numbers are scattered over scripts |
| The save has a version number | Nobody knows whether old saves can be read |
| One thing is done in one place | The same settlement is written three times, with different results |
| Rules can be looked at on their own | Damage is computed inside the callback of an animation |

## Estimate: do one, then multiply

With the list in hand, do not say "about three months" from experience. Divide the work into kinds, **really do one of each**, write down how long it took, and multiply:

- an ordinary window, from the first change to a passed test;
- a window with logic of its own;
- a character with its animations;
- a feature that talks to the server.

While doing the samples you meet what the list does not show: a picture format that cannot be opened, a plugin without a new version, an interface whose description expired long ago. These are where estimates go wrong most.

When you report it, give a range and say what it depends on. "Six to ten weeks, depending on whether the payment channel can be kept" is far more useful than "eight weeks".

## Repair or rewrite

Rewriting is tempting, because one's own code is always readable. But the old code is full of strange conditions, and each may be what an accident after release left behind. A rewrite throws them all away and steps into the same holes again.

Decide feature by feature, not once for the whole project:

| Situation | Suggestion |
| --- | --- |
| It runs, and you only change numbers, pictures or events | Repair |
| The engine is too old to be installed on new systems | Upgrade the engine first and leave the rules alone |
| One part breaks whenever it is touched | Rewrite only that part |
| Another engine | Convert windows and pictures; rewrite the rules after the original's behaviour and compare step by step |
| No source code, only a package | Use what is recovered as a reference and rewrite the game code |
| The core of the game changes | Rewrite, with the old game as a reference |

There is a simple test: **if you cannot say why the old code is written as it is, you are not ready to rewrite it.** Write tests first that fix what it does now, even where that looks wrong. Run the same tests after the rewrite. Every difference is either a corrected fault or a new one, and you can tell which.

## What not to do in the first two weeks

- **Do not unify the code style.** Nobody finds the one real change among thousands of lines.
- **Do not upgrade all plugins at once.** One at a time, and the game can be played after each.
- **Do not delete "unused" pictures.** Many are loaded by name, and the full name appears nowhere in the code.
- **Do not change the format of the save** before you have several old saves of real players. See [Saves](saves.md#keep-the-old-saves).

## Leave something for the next person

Three months from now, the person who takes it over is you. You do not need complete documents. Four things are enough:

1. The steps to build the game from nothing, which work when followed.
2. The list of features, with what is still in use.
3. The traps you know, one sentence each.
4. A test that goes through the main path by itself. See [Testing a game without touching your mouse](background-testing.md).

## Limits

- The statistics come from two small games of our own. Real old projects are much larger and much messier.
- The table of suggestions comes from experience, without data behind it. What your team knows well often matters more than its conditions.
- The automatic analysis only reads files and does not run the game. Content on servers and the server's code are not counted.
- Law and licences are not covered here. Before you take over a game, make sure which rights you received, including pictures, music, fonts and third-party plugins.

## Read on

- Everything in the analysis report: [Analyse the technology and scale of a package](../guide.md#analyse-the-technology-and-scale-of-a-package)
- When only the package is left: [Recovering a package](recover-a-package.md)
- Bringing order into messy code step by step: [Layers for a large project](layers.md#when-it-is-already-a-mess)
- How to judge scope and cost: [analysis and cost](../../../plugin/skills/grea-analyze/references/分析流程与成本判断.md) (Chinese)
