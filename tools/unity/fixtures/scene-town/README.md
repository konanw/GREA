# Scene town fixture

A small 3D town made by code, for end-to-end checks of `GreaSceneMeter.cs` and of `grea project scene-check`. `Good.unity`
stays within the built-in budget; `Faulty.unity`, which `FIXTURE_FAULT=1` opens, has the six faults the budget is there for.
`TownBuild` also writes `truth.json`: what Unity itself counts in both scenes, and the size of every texture. The numbers in
`budget.json` are the built-in ones; a project sets its own.

Build with Unity 6000.7.1f1 like [player-walk](../player-walk/README.md), from this folder, with `TownBuild.Run` as the
method, `$E/Build` as `FIXTURE_OUT` and `budget.json` copied next to `suite.json`. The Player is `$E/Build/Town.app`. Then:

```sh
grea qa viewport-player --app "$E/Build/Town.app" --out "$E/Build/vp" --viewport 750x1334
grea qa progression-suite --manifest "$E/suite.json" --scene-budget "$E/budget.json" --out "$E/run"
grea project scene-check --budget "$E/budget.json" --measured "$E/run" --out "$E/report"
```

Expected: nothing is over the budget in `Good.unity` and in the views of the case `good`, whose idle game draws 20 frames a second.

| Fault | Finding | Named |
| --- | --- | --- |
| the sun throws shadows | `realtime-shadows`, `view-shadows` | `Sun`; most of it is drawn again for `Statue` |
| a statue of 60,000 triangles | `triangles`, `without-lod` | `Statue.asset`, at `Statue` |
| a sign of 2048 pixels that is not packed | `texture-size`, `texture-unpacked` | `Sign.png` |
| twenty layers of fog | `view-layers`, `view-layers-peak` | `Fog 0`, twenty times; deep red on the map |
| seventy tiles with a material each | `materials`, `view-draws` | `Leaf` and other materials that are used once; `Tile 0`, seventy-two times with the two pictures of the same mesh |
| 60 frames a second while nobody plays | `idle-frames` | the frame rate the game asks for |

The triangles, materials and draws of both scenes equal those in `truth.json`. In a view, the counter of Unity equals what is
seen, plus what the shadows draw again, plus five triangles for the interface and the copy to the screen. A second run of the
same Player gives the same counts.
