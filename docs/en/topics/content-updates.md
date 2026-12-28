# Updating content without a new package

English | [简体中文](../../专题/不发包更新内容.md)

Your game is out, and you find a typing error or a level that is too hard. Building, review and waiting for players to update takes days. If the package is only a shell, and pictures, texts and tables can be replaced on their own, the correction takes minutes.

The price is a new way to break the game for all players at once. So this topic is less about downloading files than about keeping this way safe: download only what changed, begin with a few players, and let the game step back by itself when the content is broken.

The example is Firefly Ferry, the sample game in this repository. The open-source library YooAsset packs and downloads its assets, but the ideas do not depend on it.

## What can be replaced

| Can be replaced | Cannot |
| --- | --- |
| Pictures, sounds, fonts, effects | Scripts |
| Texts and tables of numbers | A new field that a new table needs, because a script reads it |
| Window Prefabs, as long as their scripts are in the package already | Windows that need a new script |

The column on the right is where most accidents begin. Somebody changes a script and a window in the project and releases the window as content. The old package does not have the new script, so the window opens with a piece missing and no clear error.

So one thing has to be checked before every release of content: **is the code of this project the same as the code in the package the players have?** If not, refuse. People forget this; a tool does not. GREA's publish command compares the two and stops with the name of the file that differs.

## How to split it into bundles

Assets are downloaded as bundles. If anything in a bundle changes, the player downloads the whole bundle again. That makes splitting a trade-off: with large bundles a single word costs dozens of MB, with small ones thousands of requests take a long time.

Firefly Ferry has one rule: **what changes together stays together, and what is used together stays together.**

| Content | How it is split | Bundles | Size |
| --- | --- | --- | --- |
| Tables and texts | All in one | 1 | 0.02 MB |
| Window Prefabs | All in one | 1 | 0.2 MB |
| Small pictures of the interface | One sprite atlas must stay together | 1 | 1.8 MB |
| Backgrounds | One each | 6 | 11.5 MB |
| Portraits of the crew | One each | 16 | 4.5 MB |
| Music | One each | 3 | 1.7 MB |
| Sound effects | All in one | 1 | 1.3 MB |
| Fonts, light, logos, shaders and the index | By use | 6 | 1.1 MB |
| Total |  | 35 | 22.2 MB |

(Measured in the macOS version. Other platforms use other picture formats, so their sizes differ.)

The effect shows when something changes:

| Change | The player downloads |
| --- | --- |
| One word and one number | 1 bundle, 20 KB |
| Another background picture as well | 2 bundles, 1.3 MB |
| One word, if everything were a single bundle | 22.2 MB |

A sprite atlas is the exception. It cannot be split by what changes together: with its pictures in two bundles the atlas is packed twice, which costs download and memory. So changing one small icon means downloading 1.8 MB. Icons that change often, such as those of events, deserve an atlas of their own.

## How to number versions

The stricter the rules, the easier it is to find out what went wrong:

- **The file name is a fingerprint of the content.** Other content has another name, and one name always means the same content. Files can then be cached for as long as you like, and no player ends up with a new list and old files.
- **A released version never changes.** To correct it, release a new number. When somebody says "1.0.1 is broken", there is only one thing they can mean.
- **"Which version to use now" is written in one very small file.** During the whole update this is the only file that changes, and the only one that must not be cached.

The order of uploading follows from this: first the assets, then the list of the version, and the small file last. The other way round, there are a few seconds in which players are told to download something that is not there yet.

## Begin with a few players

No test, however careful, equals the thousands of different phones of real players. So give new content to 5% first, watch for a while, and then give it to everybody.

The question is who decides about the 5%. A server that draws at random may choose a player today and not tomorrow, and the content changes back and forth. Instead, each device works it out for itself:

```mermaid
flowchart LR
    A[Random number made<br/>at installation] --> C[Combine with the version<br/>and compute 0 to 9999]
    B[Version 1.0.1] --> C
    C --> D{Below 500?}
    D -->|Yes| E[Use the new content]
    D -->|No| F[Use the present content]
```

500 of ten thousand is 5%. This has three advantages, which we checked with a hundred thousand numbers:

- At 5%, 5,030 devices were chosen, as expected.
- At 20%, all of these 5,030 were still included. Nobody is updated and then changed back.
- For version 1.0.2, another 5% had only 234 devices in common with the first. It is not always the same people who try new content for the others.

The number stays on the device. It is never sent and identifies nobody. So the server is only a place for files; any server for static files will do, and you do not have to write a program.

## Stepping back

Content can be broken in two ways, and each needs its own protection.

**The content is wrong but the game runs**, for example a wrong price. A person has to notice this and take the version back: the small file names the earlier version again, and players change back at their next start. The old files are usually still on the phone and need no download. A version that was taken back cannot be released again; the corrected one gets a new number.

**The content is so broken that the game does not start**, for example a bracket missing in a table. Now the player cannot wait for you, and the game has to help itself:

```mermaid
flowchart LR
    A[Start] --> B[Count one<br/>attempt]
    B --> C{Did it get<br/>in?}
    C -->|Yes| D[Confirm the version,<br/>reset the count]
    C -->|No| E{Three attempts<br/>already?}
    E -->|No| A
    E -->|Yes| F[Back to the last<br/>version that worked]
```

What matters is where the version is confirmed. Too early, for example right after the download, and there is no protection. Forget it, and good versions are given up after three starts too. The right place is the moment when the player can really do something. In Firefly Ferry that is after the main screen has appeared.

Why three times and not once? Because a failed start is not always the fault of the content. Perhaps the player became impatient and closed the game while it was loading.

![Left: first start without a network, with the content of the package. Middle: a broken table, the game does not start. Right: after three failures the fourth start steps back by itself and tells the player](../../images/topics/content-fallback.jpg)

## The download must not hold up the player

The content server will be slow, will break off, and will sometimes not exist. Treat each of these as normal when the game starts:

- Ask for a new version and wait 3 seconds at most. Without an answer, use what is there.
- Show size and progress during the download, and offer a button to play first.
- If the download breaks off, keep the finished files and go on from there next time.
- **Change to the new version only when everything has been downloaded and checked.** The game never uses content that is half new and half old.

The package must always contain a complete set of content. Otherwise a player who opens the game for the first time without a network sees nothing at all.

## Run it yourself

This command builds a real game, sets up a content server that misbehaves on purpose, and plays through the cases above: first start offline, a normal update, offline after the update, a share of the players, a download that breaks off, going on after that, broken content three times in a row, and stepping back at the fourth start. It needs macOS and Unity, and the network for the first run:

```sh
uv run python examples/firefly-ferry/acceptance.py --output outputs/ferry-content-test --only content
```

All ten cases passed. After the build each took between 4 and 10 seconds.

For a real release use these commands. In this order they publish, show how much the players will download, give it to 5%, and take it back:

```sh
uv run grea build content-publish --store outputs/ferry-content --build outputs/ferry-apk --source outputs/my-ferry/Bundles/Android/Ferry/1.0.1 --project outputs/my-ferry --version 1.0.1
uv run grea build content-diff --store outputs/ferry-content --platform android --from 1.0.0 --to 1.0.1
uv run grea build content-rollout --store outputs/ferry-content --platform android --channel stable --version 1.0.1 --percent 5
uv run grea build content-rollback --store outputs/ferry-content --platform android --channel stable --reason "typo on the main screen"
```

We went through them with the Android version. The whole content has 20.7 MB. Version 1.0.1 changed one word on the main screen, and the second command found that players download 3 files, 23 KB in total. After taking it back, releasing 1.0.1 again was refused. Publishing content after changing a script was refused too, with the name of the script.

Before these commands you need a package, with its own content published as the first version. All the steps are in the tutorial: [Update without a new package](../tutorial/09-update-content.md).

## Trade-offs

- **All content in the package, or download while playing.** All of it is more reliable but makes a larger package. Firefly Ferry has little more than 20 MB and brings everything. A game of several hundred MB can only bring its first levels, and you have to design how far a player gets without a network.
- **Check at the start, or while playing.** Checking at the start makes players wait a few seconds, but everybody enters the game with consistent content. Downloading later is smoother, but then content can change in the middle of a game.
- **Package first or content first.** When new content needs new code, the package must come first, and the content must be limited to that package. Players with the old one keep the content they have. Do not force the new one on them.

## Limits

- The commands for publishing and sharing only support Android and iOS packages. iOS has not been verified on a device.
- Code is not updated. Updating C# with HybridCLR or something similar is another subject, and platforms have different rules about it.
- Mini-game platforms have their own caches and rules; this method does not fit them.
- The small file that names the version is not signed. Only HTTPS makes sure that nobody changed it on the way, so the content server must use HTTPS.
- 5% counts devices, not players. Installing the game again makes a new number and may give another result.
- GREA collects no data from released games. To see whether anything went wrong you need your own crash reports and what players tell you.

## Read on

- Update and step back on a phone, step by step: [Update without a new package](../tutorial/09-update-content.md)
- All commands and options: [Update the assets of a released game](../guide.md#update-the-assets-of-a-released-game)
- How the game decides which version to use: [the framework](../../../tools/unity/framework/packages/com.grea.framework/README.md) (Chinese)
- How the bundles are really split: `Collect` in [`FerryContentBuild.cs`](../../../examples/firefly-ferry/Project/Assets/Game/Editor/Updates/FerryContentBuild.cs)
