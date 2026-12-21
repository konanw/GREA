# How Cocos maps to Unity

English | [简体中文](../../专题/从Cocos到Unity.md)

Both engines have nodes, components, prefabs and animations, so it looks as if everything could be translated item by item. In practice about half of it moves straight across. The other half has the same name and behaves differently. This topic shows which is which, and how to choose when you meet the second kind.

It is for anyone moving a Cocos Creator 2.4 or 3.x game to Unity, with or without GREA.

## First decide what to move

There are two roads:

| | Rebuild the way Cocos runs inside Unity | Change to Unity's own way |
| --- | --- | --- |
| What you do | Write a compatibility layer with `cc.Node`, `cc.tween` and a scheduler; the original scripts stay almost as they are | Nodes become GameObjects, layout becomes anchors, animation becomes AnimationClips, scripts are rewritten in C# |
| What you gain | It runs soon, and the order of execution is close to the original | Anyone who knows Unity can take over, and all editor tools work |
| What it costs | Every later change needs knowledge of both engines, and every fault has two places to hide | More work at the start, and a decision for each difference in behaviour |

Take the first road if you want to see pictures soon. For a project that has to live on, the second is less work, because nobody but you can repair the compatibility layer. GREA converts interface, pictures and animation the second way. Original code that has not been rewritten can run on a compatibility layer for a while; that is a stage, not the destination.

The rest goes from easy to hard.

## Almost a straight copy: position, size and pictures

A Cocos node's position is relative to its parent's anchor point. Unity's `anchoredPosition` is relative to the anchors you set. Set both anchors of the Unity node to the parent's anchor point and the numbers can be used as they are, with no calculation.

The repository contains a small Cocos shop window made for this purpose, so you can see it yourself:

```sh
uv run grea workflow to-project --source examples/cocos-shop --output outputs/shop
```

In the converted `Shop.prefab`, the first item and its button look like this:

| Node | Position and size in Cocos | `anchoredPosition` and `sizeDelta` in Unity | Anchors |
| --- | --- | --- | --- |
| `Item1` | (0, 105), 540×110 | (0, 105), 540×110 | (0.5, 0.5) |
| `Icon` | (-215, 0), 72×72 | (-215, 0), 72×72 | (0.5, 0.5) |
| `Buy` | (180, 0), 140×60 | (180, 0), 140×60 | (0.5, 0.5) |

These are just as easy:

- **How a picture is drawn**: simple, nine-slice, tiled and filled exist on both sides. The border goes into the picture's import settings.
- **Scale and mirroring**: the same numbers, negative ones included.
- **Buttons, toggles and scroll lists**: each has a counterpart; only the feel of scrolling needs tuning again.

Two things are easy to miss. The old `rotation` property of Creator 2.x counts clockwise, the opposite of Unity; only the newer `angle` agrees. And opacity affects child nodes by default, which is a `CanvasGroup` in Unity. If you only change the alpha of the picture, the text below it stays solid.

## Needs another way of thinking: layout

A Cocos `Widget` is a script that moves a node when the game starts, or every frame. Unity's anchors are not a script. They are part of a node's coordinates and always apply.

So do not translate a `Widget` into a script that aligns every frame. Calculate the equal anchors and offsets and write them into the Prefab. The result is simpler, but it uncovers conflicts that were hidden before. If an animation moves a node that is aligned every frame, alignment comes last in Cocos and the animation has no effect. Copy its curve to Unity and it suddenly moves. GREA leaves out the curve on such an axis and reports it instead of guessing.

## Looks alike but is not: text

Text takes the most work, for three reasons.

1. **The font is often not in the package.** For text in a system font, the package holds only the string, not the glyphs. Any other font changes the width, and with it line breaks and the space inside buttons.
2. **Line height is calculated differently.** Cocos uses an absolute value. TextMeshPro uses spacing relative to the font's own metrics, so you must know the final font first.
3. **"No size limit" means something else.** A Cocos text node grows with its content by default. Unity needs a `ContentSizeFitter` for that, and then the width and height written on the node no longer count.

You can see the third point in the example above. The price has 130×50 in Cocos; after conversion its `sizeDelta` is 0×0 and the content decides at run time. No data was lost.

The only way to check text is to look at both pictures side by side. Look at least at the longest sentence, the paragraph with the most lines, and numbers that change.

## Same name, different timing: animation

Keyframes convert. The difficulty is what happens between them and after them.

- **Easing.** Most named easings and custom Bézier curves of Cocos have no exact tangent in Unity. Extra keyframes bring the curve within an accepted error.
- **Motion along a path.** Cocos samples by arc length, so speed is even. Fitting only the end tangents makes the object speed up and slow down in bends; it has to be sampled frame by frame.
- **Animation in code.** `cc.tween` is written in scripts. It is not an asset, so converting assets does not find it. A window that bounces open or coins that fly to a counter are usually here, and must be rewritten with the scripts.
- **Frame events.** An animation can say "call this function at frame 12". The time survives; the function has to be written before it can be connected.

Particles and trails can only be approximated. The emitters of the two engines do not have matching parameters. Aim for the same look, not the same numbers.

## The hidden part: order and numbers

These faults report nothing and the interface looks fine. The results are wrong.

**Touch.** Press a button, slide off it and let go: Cocos sends "cancel"; Unity sends "pointer up" but no "click". Logic that was in cancel, such as stopping continuous fire, must move to pointer up, or it never stops.

**Life cycle.** `onLoad`, `start` and `update` all have a method of the same kind, but the order between several nodes differs. Where start-up depends on order, call the steps explicitly from one place. Do not imitate the order with script execution settings.

**Numbers.** JavaScript has one kind of number, a double. In C# choose by purpose:

| Purpose | Type | What goes wrong otherwise |
| --- | --- | --- |
| Counts, levels, indexes | `int` | `5 / 2` is 2 in C# and 2.5 in JavaScript |
| Totals such as coins and experience | `long` | an `int` turns negative beyond 2.1 billion |
| Steps inside a formula: damage, chance | `double` | with `float`, rounding is sometimes off by one, and every random result after that differs |
| Positions, durations | `float` | nothing |

The third row is the hardest to find. What players see is "the same seed, but it is different after turn 40". Run the original code on a fixed set of inputs, record the result of every step, compare the C# step by step and look for the first difference. Do not compare only who won.

## How to know that it is right

A project that opens without compile errors only shows that the files are complete. Check in this order:

1. **References and silent faults**: `to-project` has already checked during the import that nodes, pictures and fonts are connected; the result is in `outputs/shop/report.md`. After you change the project, look again for faults that report nothing, such as an animation that points at a missing node:

   ```sh
   uv run grea asset check-conversion --project PROJECT --output outputs/check
   ```

   `PROJECT` is `product.path` in the result of the first command. If `found` is empty, no fault was found. For a Cocos source `status` is `partial` and the exit code is 1, because two of the checks only apply to Unity sources; they are listed in `missingInput`.

2. **Still pictures**: the same window next to the original, at two or three screen shapes.
3. **Animation**: start, end and total time against a recording.
4. **Rules**: the same input, compared number by number.
5. **Operation**: slide off a button, tap quickly, leave the game and come back.

After this example is converted, the report still has 17 remarks about line height and glyph positions. They are not failures. The tool is saying: I cannot confirm these for you, please look.

## What cannot be done

- **The original project does not come back.** A published package has no comments, editor layout or unused assets.
- **Game code does not turn into good C# by itself.** GREA writes C# drafts for reading; the real code has to be rewritten.
- **Features without a counterpart need another solution**: skewed nodes, custom shaders that use the engine's internal variables, and shapes drawn by code.
- **Creator 3.x uses other field names than 2.x.** Size is on `UITransform` and opacity on `UIOpacity`, for example; the tool handles each version separately. For the versions checked with real games see [Supported sources](../../../README.md#supported-sources).
- With another game, the remaining gaps can be very different.

## Read on

- Step by step: [Convert a Cocos package to Unity](../guide.md#convert-a-cocos-package-to-unity)
- Every component and field: [Cocos Creator to Unity mapping](../../../plugin/skills/grea-recover/references/Cocos到Unity映射.md) (Chinese)
- Why the finished game should not keep a compatibility layer: [Rules for native conversion](../../../plugin/skills/grea-recover/references/跨引擎原生转换规范.md) (Chinese)
- Comparing rules step by step: [Game rules and randomness](../../../plugin/skills/grea-develop/references/玩法规则与随机一致性.md) (Chinese)
