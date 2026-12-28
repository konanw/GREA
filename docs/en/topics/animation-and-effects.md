# Skeleton animation and effects after a conversion

English | [简体中文](../../专题/骨骼动画和特效.md)

The windows are converted, the pictures are there and the texts are right. But when you play, it does not feel the same. The sparks of a merge look tired, a character turns the long way round, and windows have lost the little bounce when they open.

Animations and effects are the last part of a conversion, and the hardest to call finished. This topic is about why they are difficult, which can be converted exactly and which only approximately, and how to compare them without being fooled. The examples are [Tide Toys](https://github.com/konanw/GREA/tree/v2.9.0/examples/tide-toys), a sample game of ours (its third phase; the source is kept in version 2.9.0), and test data we made ourselves.

## Three kinds, three levels of difficulty

| | What is stored | How far it can go |
| --- | --- | --- |
| Skeleton animation (Spine) | The angle and position of each bone at each time | The data can be computed exactly; the result should be the same |
| Keyframe animation | Values at a few times, and how to get from one to the next | Exact at the keys, within a tolerance between them |
| Particles | A set of random rules, such as "speed 420, give or take 190" | Only an approximation; every playback is different anyway |

The further down, the less you can judge by equal numbers.

## Spine: why the data has to be upgraded

Spine's skeleton data and the runtime that plays it must have the same major and minor version. Old games usually have 3.8 data, and current versions of Unity need a newer runtime, so the data has to move to 4.3.

Changing the version number in the file is not enough, because the versions read the same numbers differently. One example shows it. 3.8 data contains two keys:

| Time | Angle |
| --- | --- |
| 0 s | 170° |
| 0.5 s | -170° |

A 3.8 player always takes the short way, and from 170° to -170° that is 20°. 4.x follows the numbers and goes back from 170° to -170°, which is 340°. Copied as it is, the arm swings all the way round within half a second, although the data looks perfectly right.

The upgrade writes 170° and 190°. 190° is the same direction as -170°, but in 4.x the way there is still 20°.

```sh
uv run grea asset spine-upgrade --input HERO.skel --output outputs/hero
```

There are several changes like this. The control points of curves turn from proportions into real times and values, and three kinds of constraints become one list. All of them can be computed exactly, so there should be no "close enough" with skeleton animations. If it differs, it is wrong.

Two more things: atlases and pictures need no upgrade. And the runtime belongs to Spine; you need a licence of your own to use it.

## The hard part lies between the keys

The keys themselves are easy. The question is how to get from one to the next.

A "bounce" in the original engine goes 10% too far and then comes back. Unity describes curves by tangents and has no exact equivalent, so a few extra keys have to be placed between to follow it. If a conversion only takes the start and the end, the way between becomes even, and the bounce is gone.

Even easier to miss are **animations in code**. A window that pops up or a coin that flies is usually one `tween` in a script and not in any animation file. When assets are converted, nothing reports them, because nobody knows that they exist. The flashes and pieces of a merge in Tide Toys are like this. Everything they do is written in the script `view/board/mergeShow.ts`. After the conversion the pictures are there and none of the movement is; it has to be written again from the script.

## Particles: converted, but not right

In Tide Toys a handful of sand flies up when you scrape sand away. The effect is [`Grains.prefab`](https://github.com/konanw/GREA/blob/v2.9.0/examples/tide-toys/Project/assets/common/pieces/Grains.prefab). After converting it with GREA, the Unity project contains this effect, with its number, lifetime and speed filled in. The report says that the parameters were not compared one by one.

So we compared them. With the values stored in the Prefab, the original engine and the converted project in Unity each played it 30 times, and we recorded how far the grains had spread on average, in pixels:

| Time | Original | Converted | With the parameters completed by hand |
| --- | --- | --- | --- |
| 0.1 s | 37 | 10 | 41 |
| 0.2 s | 80 | 21 | 83 |
| 0.3 s | 127 | 34 | 129 |
| 0.4 s | 181 | 46 | 181 |
| 0.5 s | 241 | 58 | 236 |
| 0.6 s | 313 | All gone | 307 |

The converted grains hardly leave their place, and they all disappear at the same moment. When GREA 2.5.0 converts a whole Creator 3.8 package, it only carries over seven values: duration, lifetime, speed, first size, rate, largest number, and whether it plays by itself. Direction, gravity, random variation, and the size and colour at the end are not carried over. Without a direction Unity uses its default shape and sprays towards the camera, and from the front that does not spread, of course. Without a variation of the lifetime, all grains disappear together.

All the missing numbers are in the original Prefab: an angle of 90±180, which means in all directions, a speed of 420±190, a lifetime of 0.5±0.25 seconds, and a gravity of 1300 downwards. We set the emission to a full circle in Unity and filled these in. From 0.2 seconds on, the result is within 4% of the original. So "particles can only be approximated" does not mean "make do with it". **Complete the parameters first; only the small difference that remains is the real approximation.**

That difference has two sources. The random numbers are made in another way, so no single grain can follow the same path. And some parameters have no counterpart, such as acceleration along the tangent, and have to be imitated by other means.

## How to compare without being fooled

### Very similar, and still wrong

With a recording of the original, the natural idea is to compute how similar each frame is. There is a trap in it.

We made two animations of half a second: a ball that rises, once with a bounce and once evenly. Start, end and length are identical. At the worst moment the ball is 252 pixels away from where it should be, more than a third of the height of the screen. And this is the result of comparing frame by frame:

```text
"meanSsim": 0.9389, "minSsim": 0.9287, "belowThreshold": 0, "status": "passed"
```

All 31 frames "pass". The ball covers only a small part of the screen, the background is the same, and on average the pictures are very similar.

So similarity is good for **finding the frames worth looking at**, not for a conclusion. To make it useful, crop the comparison to the part that moves, and look at the pairs of the worst frames it lists.

### Compare positions, not pictures

Comparing numbers is more reliable: where is this node at this time, how large, and at what angle? The table of particles above was made this way. It does not depend on background or colour, and the size of the difference is plain.

### When there are no numbers

If all you have is a recording from a phone, look at one thing at a time, in this order:

1. **The total length.** Count the frames from beginning to end. If the length is wrong, nothing else matters yet.
2. **Start and end.** Stop at these two frames and look at position and size.
3. **The highest point.** How far does the bounce go, and in which frame?
4. **Does it match everything else?** In the frame in which a building lands, do the shake and the sound happen too?

The last one matters most for the feeling and is forgotten most often. When picture and sound are 0.1 seconds apart, players cannot say what is wrong; it just feels limp. In Tide Toys this is an event in the animation: 0.3 seconds after a building starts to fall, it triggers the shake. After a conversion, check that such events are still there and connected to code.

Take the frames out of a recording at its own frame rate instead of pressing pause and taking screenshots. If the game runs at 60 frames and the recording at 30, convert the times before comparing.

## What to do first

You can tune animations forever. Sort them by how often players see them:

1. Those that appear dozens of times in every game: attacks, hits, merges, coins.
2. Those that appear every time: windows opening, changing screens.
3. Those that appear once: the opening, finishing the game.

The third kind is usually the most splendid and the one everybody wants to do first. Leave it for last.

## Limits

- Only one particle effect was compared, with the values in its Prefab; while the game runs, a script also changes its number and speed. This was done in a browser and the Unity editor on a computer. We compared distance, height and number, not colour and size. Trails were not compared.
- The samples do not use Spine. The example with the arm comes from test data we made; we only checked the computed values and did not play it in Unity.
- The Spine upgrade only reads 3.8 data and writes 4.3 JSON.
- The keyframe animations of Tide Toys were not compared after the conversion.

## Read on

- What has the same name and behaves differently: [How Cocos maps to Unity](cocos-to-unity.md#same-name-different-timing-animation)
- In which order to do the other checks: [How to know that a conversion is right](verify-a-conversion.md)
- All rules of the Spine upgrade: [upgrading Spine data, and runtime licences](../../../plugin/skills/grea-develop/references/Spine数据升级与运行时许可.md) (Chinese)
- When effects do not play or the timing is off: [animations, effects and events in Unity](../../../plugin/skills/grea-develop/references/Unity动画特效与事件时序.md) (Chinese)
