# Reskinning: replace every asset without breaking the interface

English | [简体中文](../../专题/换皮.md)

Reskinning sounds like swapping pictures: take the old ones away and put new ones with the same names in their place. In practice there are two common endings. In one, the round corners of the buttons are stretched into ovals and the icons sit askew. The other is worse: after release somebody posts a screenshot of a corner that still shows the original game.

This topic is about avoiding both. The example is Firefly Ferry, the sample game in this repository, which has 187 pictures. Only do this with games you own or have permission for.

## List first, then begin

Do not begin with "let's do the main screen". Answer three questions first: how many pictures are there, where is each one used, and which are shared?

```sh
uv run grea art inventory --project outputs/ferry-single --output outputs/art-list
uv run grea art library --inventory outputs/art-list --output outputs/art-library
```

The first command makes the list in a few seconds without opening Unity. The first thing to look at is which pictures are used most:

| Picture | Windows that use it |
| --- | --- |
| The title board `title.png` and the panel `panel.png` | 18 |
| The panel's shadow `softbox.png` | 17 |
| The amber button `button-amber.png` | 15 |
| The teal button `button-teal.png` | 12 |

Of 187 pictures, these few decide what the whole game looks like. **So replace the shared ones first.** If you begin with the background of the main screen, every window you have accepted has to be looked at again after the panels and buttons change.

The second command stores a fingerprint of every original, and it **must run before you begin**. Once the originals are overwritten, you can no longer prove which ones they were. It is needed in the last step.

## The same size is not enough

Whether a picture can simply be replaced depends on more than its size:

| What has to stay | What happens otherwise |
| --- | --- |
| Size and proportions of the canvas | The picture is stretched or blurred |
| The position of the subject on the canvas | The icon sits askew or seems to change size |
| Transparent areas stay transparent | The icon carries a white box around |
| The width of the borders that are not stretched | Round corners grow long, ornaments break |
| The states of one button line up | The button jumps when it is pressed |

The borders cause the most trouble. A panel of 100×100 can grow to any size, because the engine only stretches its middle and leaves the four corners alone. If the ornament of the new picture is wider than the old one, it reaches into the stretched part and looks ugly. Firefly Ferry has only 10 such pictures, but they are in almost every window.

## Let a program check first

A person who looks at a hundred pictures will miss some. Leave everything that can be decided by a rule to a program. We replaced a trophy with a medal, and then handed in several bad ones on purpose:

| What was handed in | Result |
| --- | --- |
| A proper medal | Accepted, with a hint that the subject is narrower than the original and may look small |
| Wrong proportions | Returned: received 200×144, please crop again |
| Too small | Returned: received 72×72, please draw it at the size asked for |
| With a white background | Returned: the background has to be removed |
| The original itself | Returned: this is the original |
| The original in another colour | Returned: almost the same as the original, likeness 0.92 |
| Without a licence | Returned: the record of the licence is missing |

The last three have nothing to do with beauty, but they are the point of a reskin. You want assets that you have the right to use. The original in another colour is no replacement.

So write down the origin of every new picture: who drew it or which tool made it, and under which licence. When somebody asks later, nobody remembers.

## Do not send the original to the artist

When writing a request, the instinct is to attach the original: "draw one like this". The result is then often too much like it.

It is better to write only what is needed: the size, the area of the subject, what to draw ("a golden medal with a ribbon, for an achievement"), and one style guide for all. A request made by `grea art request` contains no original, file name or feature name by default, and can go to an artist or to a tool.

## See it in place before you replace it

A picture that is beautiful on its own can be completely wrong in the window: so bright that it steals attention from the text, or so detailed that it turns to mush when small. So compare it in the window, not as two pictures side by side:

![The same button, with the original trophy on the left and the new medal on the right](../../images/topics/icon-before-after.jpg)

The tool works in a copy of the project and takes two pictures of every window that uses the asset. The project itself is not changed. When a shared picture is replaced, it lists all the windows that are affected, which nobody can remember completely.

(Two buttons overlap here, and texts appear as keys, because this is a still picture. While the game runs, code decides which button is shown. The old and the new picture are the same in this respect, so the comparison holds.)

A person decides whether to accept or return it. Only then is it imported, and if something goes wrong halfway, everything is taken back.

## The last gate: what was missed?

When everything has been replaced, do not check the project, check **the game that was built**. An old picture that nobody uses may still be brought into the package by a forgotten setting, and a picture you believe to be replaced may have a second copy.

```sh
uv run grea build release-art --build outputs/web-1 --library outputs/art-library --purpose release
```

This compares every picture in the package with the fingerprints from the beginning. It also recognises pictures that were compressed, made smaller or packed into an atlas.

A check that always says "fine" is useless. So we first tried it on a Firefly Ferry in which nothing had been replaced. Of 187 originals it found 187.

## Not only pictures

- **Names in texts**: the names of the game, characters and places, in text tables, in lettering inside pictures and in voices.
- **Sound**: music and effects have rights too and need a list too.
- **Icon, start picture and store pictures**: they are not in any window and are forgotten most easily.
- **Fonts**: many must not be distributed with a game.
- **Package name, and the ids for statistics and login**: keep the old ones, and your data goes to somebody else.

## Trade-offs

- **Keeping the sizes buys speed.** With the original sizes no window has to change, and one person can do the work. If you want a new layout, that is a redesign, not a reskin, and has to be estimated as another project.
- **Finish one complete sample first.** One main screen, one character and one enemy, good enough to release, and only then the rest. If the style turns out to be wrong halfway, everything before it has to be done again.
- **Whatever moves costs the most.** Pictures are replaced one by one, but skeleton animations have to be rigged again and effects tuned again. Count them separately in the list.

## Limits

- The check finds faults of form. It does not say whether a picture is good, or whether a licence is genuine.
- If the result asks to be placed by its subject (`fit: visible`), a picture with a white background currently passes the check, and has to be noticed in the comparison. The table above compared the whole canvas.
- The search for leftovers finds what was forgotten, not what was disguised. An original that was only mirrored, cropped or redrawn may not be recognised. It only checks pictures, and only web builds.
- The comparison shows still pictures. Animations and anything that appears while running have to be looked at in the game.
- For this topic one picture was replaced, not a whole game.

## Read on

- Replace a picture step by step: [Replace UI artwork](../guide.md#replace-ui-artwork)
- Skeleton animations and effects: [Skeleton animation and effects after a conversion](animation-and-effects.md)
- Batches, and how requests and results are written: [reskinning](../../../plugin/skills/grea-develop/references/换皮美术与主题资源.md) (Chinese)
