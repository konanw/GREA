# Tuning difficulty by simulation instead of feel

English | [简体中文](../../专题/用模拟调难度.md)

Level ten is too hard, so lower the health of its enemies a little. How much? Most teams change the number, play it twice, and commit when it feels right. But designers know their own game by heart, and two games say nothing about probability. By the time players report back, weeks have passed.

If the rules of a battle can run without the picture, a computer needs about a millisecond for a battle of a hundred seconds. Change a number, and a few seconds later you know what it did to the win rate. This topic explains how, and how far to trust the result. The examples are Firefly Ferry, the sample game in this repository, and [Tide Toys](https://github.com/konanw/GREA/tree/v2.9.0/examples/tide-toys), whose source is kept in version 2.9.0.

## The condition: rules that do not know the picture

Simulation is fast because it draws nothing, plays no sound and waits for no animation. That requires rules without anything from the engine:

- **The rules only say what happened**, for example "enemy 3 took 26 damage". The picture acts it out.
- **Time moves in fixed steps**, here 0.05 seconds, and never looks at the real clock.
- **Random numbers come from a seed.** The same seed and the same input always give the same result.
- **What the player does is input.** Moving, using a skill and choosing a boon are recorded as commands.

The last point has a pleasant effect: the input may come from a person or from a program. In Firefly Ferry the program is called `FerryPilot`. It goes to the lane in danger and uses a skill when there is enough light.

If rules and picture are already mixed, separate them first. Do not write a second set of "roughly the same" rules for the simulation. Its win rate would belong to another game.

## Change one number and watch the curve

Take the health of the enemies in level 10, 10% and 20% up and down, with the account a simulated player has on arriving there, and 2,000 battles each:

| Health of the enemies | Win rate | Average stars | Average length |
| --- | --- | --- | --- |
| -20% | 95% | 2.5 | 105 s |
| -10% | 84% | 2.0 | 106 s |
| As it is | 65% | 1.4 | 100 s |
| +10% | 43% | 0.9 | 88 s |
| +20% | 25% | 0.5 | 75 s |

Ten thousand battles, four seconds in all.

The remarkable thing is how steep this is. A difference of 10% in health moves the win rate by 20 points. That is hard to believe by feel, because when you play yourself, 10% more health is barely noticeable. Every level where winning and losing are only a breath apart is this steep.

## How many battles are enough

The same level and the same numbers, only with a different number of battles:

| Battles | Measured win rate | The true value is probably |
| --- | --- | --- |
| 20 | 75% | 53% to 89% |
| 100 | 60% | 50% to 69% |
| 500 | 64% | 60% to 68% |
| 2,000 | 65% | 63% to 67% |

Play twenty battles yourself, and your "75%" may be 53% or 89%. To tell a difference of 5 points you need one or two thousand. If the ranges of two results overlap, you cannot claim that the change had an effect.

## Look at the whole road, not at one level

How hard a level is depends on what the player brings. Level 7 can have a win rate of 0 or of 99%:

```sh
uv run grea qa battle-simulate --project examples/firefly-ferry/Project --spec Tools/Battle/battle.json --output outputs/battle
```

This plays 10 levels with 5 accounts, 500 battles each: 25,000 battles in about 4 seconds here. Each row is an account, the numbers are win rates:

| Account | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Never upgrades | 100 | 100 | 100 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Arrives at level 3 | 100 | 100 | 100 | 50 | 13 | 14 | 2 | 8 | 0 | 1 |
| Arrives at level 5 | 100 | 100 | 100 | 99 | 86 | 82 | 64 | 49 | 20 | 14 |
| Arrives at level 7 | 100 | 100 | 100 | 100 | 95 | 97 | 92 | 74 | 41 | 28 |
| Arrives at level 10 | 100 | 100 | 100 | 100 | 95 | 100 | 99 | 93 | 59 | 64 |

Read across for the difficulty curve and down for the value of upgrades. The first row says that the first three levels need no upgrade and the fourth does; that is intended. The case to worry about is a column that hardly changes: players spend money and time on upgrades and do not feel stronger.

## Let a simulated player go from start to end

Where do these accounts come from? Not from a guess. A simulated player begins with an empty account, upgrades with the coins it earns, tries again after a defeat, and we note what it has on reaching each level:

```sh
uv run python examples/firefly-ferry/campaign.py
```

This also answers the question designers really have: how different is the game for different people? With 400 players of each kind, this is the share that wins at the first try:

| Player | Level 5 | Level 9 | Level 10 | Finished everything |
| --- | --- | --- | --- | --- |
| Ordinary player | 83% | 80% | 78% | 400 |
| Watches every advertisement | 99% | 100% | 97% | 400 |
| Bought the starter crate | 97% | 84% | 81% | 400 |
| Never upgrades | 3% | 0% | Nobody got there | 0 |

Three things are plain. The game can be finished without paying. Upgrades are necessary. The crate makes the beginning much easier and hardly matters at the end. Whether the last one is good is a decision of design, but now you know it.

## Games without battles

Tide Toys is about merging and running a shop. Nobody loses, so the worry is pace: does a player go for a long time without completing an order? Run this in the source of version 2.9.0:

```sh
node examples/tide-toys/campaign.mjs
```

This lets 1,000 players go through the game until all three areas are repaired (its third phase), with the game's own rules, in two to three minutes. They finish on day 11 after about 4 hours of play. Nobody gets stuck. The longest wait between two orders has a median of 1.5 minutes, and nobody waits more than 3.

The measure here is not a win rate but **how long the worst stretch is**. Averages mislead. An order every 20 seconds on average sounds fine, but if there was one wait of 15 minutes, that is when the player left.

## How far to trust it

The simulated player is not a person. It never loses attention or slips, and it never finds a way to play that you did not think of. So:

- **Do not use it to predict the real win rate.** 65% in the simulation may be 45% or 80% with people.
- **Use it to compare before and after.** With the same way of playing, the direction of a change is usually right.
- **Use it to find jumps.** If the curve is smooth and one level suddenly drops, a number is probably wrong.

After release, compare once with real data. If people are about 20 points below the simulation in every level, you can read later simulations with that distance in mind.

One more warning: the better the simulated player plays, the more you will tune for experts without noticing. Let it make mistakes, for example by reacting only every few steps, and it comes closer to ordinary people.

## Limits

- The win rates here belong to the way `FerryPilot` plays, not to people. There is no data of real players for either sample.
- It only knows what is in the rules. Enemies that are hard to see, buttons that are too small, or effects that cover the view do not show up.
- The speed comes from light rules. With path finding or physics it is much slower.
- Times were measured on an Apple M5 Pro and need .NET 8. The script of Tide Toys needs Node.js 22.18 or newer.

## Read on

- Use it in your own project: [Simulate many battles](../guide.md#simulate-many-battles)
- Change a table and see the difficulty at once: [Change a table](../tutorial/02-change-a-table.md)
- How to separate rules from the picture: [Layers for a large project](layers.md)
- Random numbers, fixed steps and battle records: [simulating and replaying battles](../../../plugin/skills/grea-test/references/战斗批量模拟与重放.md) (Chinese)
