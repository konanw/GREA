# First download and loading of a mini-game

English | [简体中文](../../专题/小游戏首包和加载.md)

A mini-game is not installed. Players tap it and want to play. That also means they can leave at any moment. With ten more seconds of progress bar, some of them never see your game.

This topic is about three things: what has to be downloaded first, what can come later, and how to measure the real waiting time. The examples are two sample games of ours: [Tide Toys](https://github.com/konanw/GREA/tree/v2.9.0/examples/tide-toys), made with Cocos (its third phase; the source is kept in version 2.9.0), and Firefly Ferry, made with Unity.

## Know the limits first

Take WeChat mini-games. The official documentation says that the main package may have at most 4M, and the main package together with all subpackages at most 30M (looked up on 2026-12-18; the platform's current text decides). Everything beyond that has to be on your own server and is downloaded while the game runs.

So the content falls into three layers:

| Layer | What belongs there | How to decide |
| --- | --- | --- |
| Main package | The engine, the first picture, the loading code | Without it the screen is black |
| Subpackages | Windows, pictures and code needed to begin | Without it you cannot play |
| Server | Later levels, music, events | You can play for now without it |

Knowing the three layers is easy. Judging honestly where each thing belongs is not. Everybody thinks that their own feature belongs in the first one.

## Measure what players wait for

Do not guess; measure. We built Tide Toys for the web, opened it in a browser with a limited connection, and noted two moments: when the first picture appears, and when the game can be played.

| Connection | First picture | Ready to play |
| --- | --- | --- |
| 100 Mbps | 2.2 s | 3.9 s |
| 10 Mbps | 5.4 s | 13.7 s |
| 3 Mbps | 11.7 s | 36.7 s |

![Left: the first picture a player sees. Right: ready to play](../../images/topics/toys-loading.jpg)

Developers sit in the first row, players on the underground in the last. **If you only test in your own office, loading will never feel slow.**

And this is what was downloaded in that time:

| Moment | Downloaded | Content |
| --- | --- | --- |
| First picture | 2.9 MB | Engine and scripts 1.8, first scene 0.9, built-in assets 0.2 |
| Ready to play | 10.7 MB | Plus shared assets 7.3 and the workshop 0.5 |
| The whole game | 17.0 MB | The other 6.3 come when they are needed |

Two of these numbers matter most. 2.9 MB decide how long the screen is black, and 10.7 MB how long players wait. The total of 17.0 MB is less important, because nobody waits for the remaining 6.3.

## Where to begin

Sorted by how much time they save, usually:

**1. Get a picture on the screen.** At 3 Mbps there are 25 seconds between the first picture and playing. Looking at a nice picture and a moving bar feels completely different from looking at black. So the first picture has to be light, and it has to come first.

**2. Find the big things that are not needed to begin.** Of the 7.3 MB of shared assets in this example, 3.4 MB are sound, and four pieces of music alone take 3.1 MB. You can begin without music: enter the game, and let it start when it has arrived. How much does that save? We replaced the four pieces in the finished build with a very short sound and measured again: 28.7 instead of 36.7 seconds at 3 Mbps, and 11.2 instead of 13.7 at 10 Mbps.

**3. Split by place, not by type.** Each of the three areas is a bundle of its own, and the coconut market is downloaded when the player goes there. "All pictures" and "all prefabs" cannot do this, because every place needs some of each.

**4. Compress pictures last.** It helps, but it costs quality, and the first three are often enough.

## Download while playing, without being noticed

Downloading later only moves the wait. If the download starts when the player stands at the entrance of the new area, the player still waits.

- **Be one step ahead.** While the player finishes the old pier, download the coconut market in the background.
- **Make failures repeatable.** The train enters a tunnel and the download fails. Offer to try again; do not freeze, and never make the player start over.
- **Do not download anything twice.** With a fingerprint of the content in the file name, the same content keeps its name and can be cached for a long time.
- **Do not compete with the game.** Download one or two files at a time in the background.

## Unity is different

In a Unity mini-game the code is the big part. In the web version of Firefly Ferry the compiled code alone, before any picture or sound, has 6.0 MB after compression. That is more than the 4M of a main package, so it has to be split into subpackages or put on a server. The first download has 26.6 MB in total.

```sh
uv run python examples/firefly-ferry/create.py --output outputs/ferry-single
uv run grea build release-build --project outputs/ferry-single --platform web --output outputs/web-1
uv run grea build release-size --build outputs/web-1
uv run grea build release-smoke --build outputs/web-1
```

The third command lists the size of each part, the distance to the platform's limits and the largest files. The last one opens the game in a browser in the background to make sure that it really starts. A package of the right size that does not open is worth nothing.

| | Engine and code | Downloaded before playing |
| --- | --- | --- |
| Tide Toys, Cocos 3.8.8 | 1.8 MB | 10.7 MB |
| Firefly Ferry, Unity 6000.7 | 6.0 MB | 26.6 MB |

This is not a fair comparison of two engines. The games are different, the first splits its areas and this version of the second does not, and the first is counted uncompressed and the second compressed. But it shows a cost to consider when choosing an engine: a Unity game has used up the main package before it contains a single picture.

## The first screen is more than a download

After the download there are three more stretches that nobody sees:

- **Compiling and starting the code.** Phones are much slower than computers. On a cheap one this can take longer than the download.
- **Unpacking pictures.** A picture of 1024×1024 has a few dozen KB as a file and 4 MB in memory. Unpack a hundred at once, and the game stutters or is closed by the system.
- **Showing it for the first time.** The frame in which everything appears is often the slowest. Placing things over several frames looks faster.

So size alone is not enough. Measure at least once on a real, cheap phone.

## Set a target and keep it

Size grows bit by bit, and no single change looks excessive. Tide Toys itself is an example. Its third phase mainly added two more pieces of music to take turns, and at 3 Mbps the wait went from 32.8 to 36.7 seconds. At 100 Mbps it is only half a second more, and nobody notices without measuring.

So write down a limit and compare it in every build:

```json
"budget": {"main": "3.5MiB", "package": "20MiB", "startup": "10MiB"}
```

The target should be stricter than the platform's limit to leave room for later. If you only begin to remove things when you hit 30M, it is too late to choose calmly.

## Limits

- The times were measured in Chrome in the background of a computer, with the connection limited by the browser and a server that does not compress. Each of the three connections was measured twice, with at most 0.1 seconds between the two. The build without music was measured once, and the sample itself was not changed that way. A real phone has a slower processor and takes longer; a real server with compression delivers the scripts faster.
- Nothing was measured in the WeChat developer tools or on a phone. GREA does not yet produce the platform's project; the division into main package and subpackages is made in the platform's tools.
- The platform's rules change. Its documentation and tools decide.

## Read on

- Everything about building, size and the start check: [Build a web version and check it](../guide.md#build-a-web-version-and-check-it)
- How to split assets into bundles: [Updating content without a new package](content-updates.md#how-to-split-it-into-bundles)
- How areas become bundles that load on entering: [Tide Toys](https://github.com/konanw/GREA/blob/v2.9.0/examples/tide-toys/README.md#代码在哪里) (Chinese)
