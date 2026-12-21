# 1. Open it and play

English | [简体中文](../../教程/01-打开并玩一局.md)

In this chapter you get a project of your own and win the first level in the editor.

## Make the project

```sh
git clone https://github.com/konanw/GREA.git
cd GREA
uv run python examples/firefly-ferry/create.py --output outputs/my-ferry --online --tests
```

`outputs/my-ferry` is your project. Every later chapter changes it; leave the original in `examples/firefly-ferry` alone. The two options mean:

- `--online`: adds content updates and the connection to a server, which chapters 7 to 9 need. It downloads two libraries, and Unity needs the network when it opens the project for the first time.
- `--tests`: adds the scripts for automatic tests, which chapter 5 needs. They are never part of a release.

Without a network, leave out `--online`. The first six chapters still work.

## Play it in Unity

1. Open `outputs/my-ferry` with Unity 6000.7.1f1. The first time it imports the assets, which takes a minute or two.
2. Open the scene `Assets/Game/Scenes/Main.unity`.
3. Set the Game view to 750×1334 and press Play.
4. Agree to the privacy note, press Set sail, and press Set sail again to enter the first level. The game follows the language of your system; you can change it in the settings.

![The main screen, the map and a battle](../../images/tutorial/play.jpg)

The ship's lamp lights only the lane it is in. Tap another lane to move there. When you have collected enough fireflies, tap a crew member to use their skill. The first level takes about 40 seconds.

Stop playing when you are done. Your progress is saved, and you go on from there next time. The editor keeps its own save, separate from a game installed on this computer.

## Find your way around

You only need to remember these places below `Assets/Game`:

| Folder | What is in it |
| --- | --- |
| `Content/Config` | The numbers of the game: JSON files, one table each |
| `Content/Labels` | The texts, one file for Chinese and one for English |
| `Content/Prefabs/Windows` | One Prefab for each window |
| `Content/Images`, `Content/Audio` | Pictures and sounds |
| `Scripts` | The code, in five layers |

From the inside out, the layers are:

```mermaid
flowchart LR
    D[Domain<br/>rules and the save] --> G[Gameplay<br/>what a player can do]
    G --> S[Services<br/>files, sounds, content]
    S --> P[Presentation<br/>windows and pictures]
    P --> B[Bootstrap<br/>puts them together]
```

A layer may use those on its left. The other way round does not compile. `Domain` and `Gameplay` do not know that Unity exists, and that has a practical benefit: the whole game can be computed without opening Unity. The next chapter uses this.

## What you have now

A project that runs and that you may change. To start again, delete `outputs/my-ferry` and make it anew.

Next: [Change a table](02-change-a-table.md).
