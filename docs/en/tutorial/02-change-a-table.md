# 2. Change a table

English | [简体中文](../../教程/02-改一张表.md)

Somebody wants the crew member Candle (`lampkeeper`) to be stronger. Changing the number takes a second. Knowing what it does to the game is the hard part. In this chapter you compute the effect first and look at the game afterwards.

## The difficulty now

```sh
uv run python examples/firefly-ferry/campaign.py --project outputs/my-ferry
```

This uses the game's own code. It lets 400 computer players go from an empty account to level ten, and takes a few seconds:

```text
400 of 400 players finished the last level
level  first try  tries  seconds  crew  star  lamp  hull  deck
    1       100%      1       41     2     1     1     1     0
    2       100%      1       51   2.7     1     1     1     1
    3       100%      1       55     3     1     2     2   1.9
    4        94%   1.06       81     3     1     2     2     2
    5      82.5%   1.19      123     4     1     2     2     2
    6      91.5%    1.1       69   4.7     1     2     2     2
    7      89.8%   1.11       77     5     1     2     2     2
    8      84.5%   1.17       73   5.8     1     2     2     2
    9      79.8%   1.25       89   6.3     1     2     3     2
   10      77.5%   1.32      102   4.7     1     3   3.1   2.2
```

`first try` is the share of players who win at the first attempt, `seconds` is the length of the battle, and the other columns are the upgrades they had by then. Nobody loses the first three levels. Levels five and ten have bosses and are clearly harder. That is a sensible curve.

## Change the number

Open `outputs/my-ferry/Assets/Game/Content/Config/crew.json`. The first row is Candle:

```json
{"id": "lampkeeper", "tag": "light", "rarity": 1, "unlock": 0, "attack": 26, "pace": 30, "pattern": "beam", "cost": 4, "power": 650, "seconds": 0}
```

Change `attack` from 26 to 60 and compute again:

```text
level  first try  tries  seconds  crew  star  lamp  hull  deck
    4       100%      1       72     3     1     2     2     2
    5       100%      1       90     4     1     2     2     2
   10      99.5%      1      102   4.7     1     3     3     2
```

At levels five and ten, about one player in five used to lose the first time. Now almost nobody does. An attack of 60 is not "a little stronger"; it makes all later upgrades pointless. Finding that here is much cheaper than hearing it from players.

Try a few values until you like one, or go back to 26.

## What a mistake looks like

Misspell `attack` as `atack` on purpose and check:

```sh
uv run python examples/firefly-ferry/config.py --project outputs/my-ferry
```

```text
/crew/0/attack REQUIRED_MISSING Required property is missing
/crew/0/atack UNKNOWN_FIELD Unknown property is not allowed
```

It names the table, the row and the field. Which fields exist, how large a value may be and which ids can be referred to is written in `Tools/Config/game.schema.json`. The C# code that reads the tables is generated from the same file, so tables and code cannot disagree. Correct the word and run it again; you should see `tables are correct`.

Run this after every change of a table. It costs nothing, and without it the error only shows up inside the game.

## See it in the game

Go back to Unity and press Play. The new value is in use; there is nothing else to do.

## Why this works

The battle rules are in `Scripts/Domain/Battle/Voyage.cs`, without a single line of Unity code. The picture asks the rules every frame how things stand; the rules do not know that there is a picture. The same rules can therefore run on a phone, or hundreds of battles a second on the command line.

The curve shows how well the computer plays. It makes no slips and has no bright ideas. Use it to compare before and after, not as the win rate of real people.

Next: [Add a window](03-add-a-window.md). To go deeper, see [Manage configuration tables](../guide.md#manage-configuration-tables) and [Simulate many battles](../guide.md#simulate-many-battles) in the user guide.
