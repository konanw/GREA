# Screen shapes fixture

The pages of a small self-made fruit stall, for end-to-end checks of `GreaStepScreens.cs`. Shop, Bag and Mail fit every
screen and hold what is easily taken for a defect: a list that is mostly scrolled out, a caption below its picture, a badge across the border of one, a bar
that runs down to the edge on purpose, and a window over a page that shows through its shade. The other four pages hold
one kind of defect each. The limits are the defaults; a project sets its own.

Build with Unity 6000.7.1f1 like [player-walk](../player-walk/README.md), from this folder and with `Stall.app` as the
name, then:

```sh
grea qa viewport-player --app "$E/Build/Stall.app" --out "$E/Build/vp" --viewport 750x1334
grea qa progression-suite --manifest "$E/suite.json" --out "$E/results" --screens --font <a font with Chinese>
```

Expected: 7 pages, 21 pictures, nothing missing, 12 places to look at, none of them on Shop, Bag or Mail.

| Page | Defect | Finding | Screens |
| --- | --- | --- | --- |
| `Notch` | the title and the back button are pinned to the screen, not to the safe area | `under-notch` twice: `HighTitle`, `HighBack` | notch |
| `Words` | one text hangs from the left, one from the right edge | `text-over-text`: `Price` over `Weight` | normal, notch |
| | words too long for their button | `text-out-of-frame`: `Long/Word` | all |
| | words too long for their box | `text-cut`: `Note` | all |
| `Gaps` | the background follows the safe area and keeps its width | `edge-gap`: `ShortBack` at the top; at the left and right | notch; tablet |
| | another colour begins where the bar at the bottom ends | `edge-seam`: `LowBack` | notch |
| `Taps` | an invisible picture lies over a button | `button-covered`: `Covered`, by `Glass` | all |
| | a button of 26 pixels | `button-small`: `Tiny` | all |
| | a button placed by a distance only a long screen has | `button-off-screen`: `Low` | normal, tablet |
