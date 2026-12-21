# Recovering a package: what comes back and what does not

English | [简体中文](../../专题/还原一个安装包.md)

The hardest part of judging a recovery tool is that there is nothing to compare with. The original project is lost, so whether the result is right remains a feeling.

This topic does it differently. We take our own game, Firefly Ferry, build an Android package, pretend that the project is lost, recover it from the package alone, and then compare it item by item with the real project. Every number comes from an actual run, and you can run every command yourself.

![Two windows of the original game on the left of each pair, and of the recovered project on the right](../../images/topics/recovered-windows.jpg)

The result first: windows, pictures, sounds and tables come back; code does not. In the recovered picture the button says `home.sail` instead of its text, because code fills in that text while the game runs.

## Prepare the package

Make the project as in chapter 1 of the tutorial and build `outputs/ferry-apk` as in [chapter 8](../tutorial/08-build-for-android.md). From here on, the only thing we touch is the file `outputs/ferry-apk/player/game.apk`.

## Step 1: see what is inside

```sh
uv run grea workflow analyze --source outputs/ferry-apk/player/game.apk --output outputs/ferry-analysis
```

In less than ten seconds you get a report for the browser (in Chinese); `product.path` in the result says where. The command only reads files and does not run the game. Compared with the real project:

| Content | Analysis | Actually in the project |
| --- | --- | --- |
| Engine | Unity 6000.7.1f1, IL2CPP | the same |
| Asset loading | YooAsset | the same |
| Window Prefabs | 24 | 24 |
| Sounds | 44 | 44 |
| Pictures | 188 Sprites in 32 textures | 187 pictures, packed into atlases by the build |
| Tables and texts | 13 text assets | 9 tables and 2 text files; the others belong to the engine and plugins |
| Scenes | 1 | 1 |
| Code | 8,300 types, 55,096 methods | includes Unity and third-party libraries; the game's own part is small |

The counts are right, but you have to read them correctly. Textures are not pictures, and most methods were not written for the game. To estimate the work, use the number of windows and pictures, not of methods.

## Step 2: unpack it

```sh
uv run grea source unpack-xapk outputs/ferry-apk/player/game.apk --output outputs/ferry-unpacked
```

An APK is a ZIP file. The command takes out the game's assets and code libraries and records a checksum for every file. The bundles are below `outputs/ferry-unpacked/Analysis/unpacked/source/assets/yoo`. Their names are rows of letters and digits that say nothing about their content.

## Step 3: turn it into a project

```sh
uv run grea source prepare-unity-minigame --source outputs/ferry-unpacked/Analysis/unpacked/source/assets --output outputs/ferry-prepared
uv run grea source convert-unity-minigame --prepared outputs/ferry-prepared --output outputs/ferry-converted
uv run grea project import-unity-minigame --candidate outputs/ferry-converted/batch-01/attempt-1/out/UnityProject --output outputs/ferry-imported --previews 24
uv run grea source report-unity-minigame --prepared outputs/ferry-prepared/prepared.json --conversion outputs/ferry-converted/conversion.json --imported outputs/ferry-imported/import.json --output outputs/ferry-report
```

The names say minigame because these commands were first written for mini-games; they read bundles from an APK just as well. The four steps sort the files, convert them, import them into Unity and photograph every window, and write a report (in Chinese). Together they took about two minutes here.

`outputs/ferry-imported/UnityProject` is a project that Unity opens. The pictures are next to it in `previews`.

## Compare

| Content | Original | Recovered | Difference |
| --- | --- | --- | --- |
| Window Prefabs | 24 | 24 | All load in Unity, and no component lacks its script |
| Pictures | 187 | 187 | Cut out of the atlases again; the names are there, the folders changed |
| Sounds | 44 | 44 | All names are there; short sounds were compressed by the build and are not the original files |
| Tables and texts | 11 | 11 | Exactly the same content |
| Fonts | 2 | 2 | The same |
| Scripts | more than 70 files | 39 classes with fields only | Not a single method body |
| Scenes | 1 | 0 | The scene is not in the bundles |

That the tables are exactly the same is worth a second thought: **players can see every number you put into a package.** Drop rates, prices and enemy health are there for anybody who looks. What nobody should see belongs on a server.

## Why the rest does not come back

- **Code.** This package was built with Unity 6000.7. GREA recovers method bodies only with version 29 metadata, which is Unity 2021.3 and its neighbours. If you follow the steps, it stops when it checks the version and says that it found version 112. Why this is hard, and how far it goes, is in [Recovering C#](code-recovery.md).
- **Content that code fills in.** Texts on buttons, lists of goods and amounts of rewards only exist while the game runs. In the recovered windows a list has just one template cell, and a text shows its key. The texts for those keys are in the recovered text files, so a short script can connect them.
- **The scene.** The analysis counted one, but it is in the main data of the package, not in the bundles, and the steps above do not handle it. The scene of this game is almost empty because every window is a Prefab, so little is lost. A game with its content placed in scenes loses much more.
- **Source art.** Layered files, unused pictures and sounds before compression were never in the package.

## What another game would be like

This is close to the best case, for three reasons: the bundles kept their type information, so every script field could be read; nothing is encrypted; and all assets are in the package instead of on a server. Real games usually lack at least one of these:

- without type information, fields have to come from the metadata, and those that cannot be completed are listed;
- if the assets are on a server, the package alone gives only a small part, and you have to supply the download cache too;
- if it is encrypted, GREA does not try to get around it.

Results with real games are in [Convert a Unity package to a project](../guide.md#convert-a-unity-package-to-a-project) in the user guide.

## The value of knowing the answer

Recovering your own game is more than a demonstration. While this topic was written it uncovered three faults, which are now repaired: short sounds were silent in Unity although the report said that everything was complete; unpacking failed altogether when a package had file names that differ only in upper and lower case; and an ordinary enum value was taken for a networking library.

If you have a Unity project of your own, you can do the same. Recover your own package first and see what these tools bring back for your kind of project. Then decide whether to use them on the old game whose project is gone.

Use this only for games that you own or that their owner has allowed you to use.
