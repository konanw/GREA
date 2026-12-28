# GreaStepRunner Player fixture

A one-scene uGUI Player for end-to-end checks of `GreaStepRunner.cs`: a main window, a 20-item scrolling shop, a
confirm popup and a sold-out state that appears 1.25 s after confirming (longer than a step's default wait), so a
single-shot assertion races it and a polled one does not.

Build and run with Unity 6000.7.1f1 from any scratch directory `$E`:

```sh
mkdir -p "$E/Project/ProjectSettings" "$E/Project/Packages"
cp -R Assets "$E/Project/" && cp manifest.json "$E/Project/Packages/" && cp -R scenarios autoplay run.py "$E/"
echo "m_EditorVersion: 6000.7.1f1" > "$E/Project/ProjectSettings/ProjectVersion.txt"
grea qa steps-stage --project "$E/Project" --out "$E/stage" --directory Assets/QA && cp -R "$E/stage/Assets/QA" "$E/Project/Assets/"
grea qa viewport-stage --project "$E/Project" --out "$E/vstage" && cp -R "$E/vstage/Assets/GreaViewport" "$E/Project/Assets/"
FIXTURE_OUT="$E/Build/Fixture.app" Unity -batchmode -quit -projectPath "$E/Project" -buildTarget OSXUniversal \
  -executeMethod FixtureBuild.Run -logFile "$E/editor.log"
plutil -replace LSBackgroundOnly -bool YES "$E/Build/Fixture.app/Contents/Info.plist"
codesign --force --deep --sign - "$E/Build/Fixture.app"
grea qa viewport-player --app "$E/Build/Fixture.app" --out "$E/Build/vp" --viewport 750x1334
FIXTURE_APP=Build/vp/Fixture.app GREA_VIEWPORT=750x1334 python3 "$E/run.py" "$E" pass assert-fail blocked invalid once-race poll-race lost-click long-settle skipped-captures absent-settle
```

Expected exit codes: `pass` 0 (with one capture of the sold-out list), `assert-fail` 4, `blocked` 3, `invalid` 2,
`once-race` 4 (`assertSeconds: 0` checks once, before the delayed text), `poll-race` 0 (same steps, polled),
`lost-click` 0 with one `click lost` line (the button slides away under the first press), `long-settle` 0 (the settlement
comes up 20 s after the click), `skipped-captures` 0 with two `capture skipped` lines (pictures planned by the suite never
fail a step), `absent-settle` 3 at step 2 about 5 s after step 0 (the planned picture in front of it uses the same wait).
Run `long-settle` through `qa progression-suite` with and without `--capture-windows`: both pass.
Without the viewport runtime a batch-mode Player is 640×480 and cannot capture; `pass` then fails at its capture step.

## Comparison with an original

`record` 0: buys one item and records the message, the answer and the state with `GreaStepRunner.RecordMessage` and
`RecordState`. `tests/fixtures/port` holds a web page that behaves the same and the log of one such run; the test
`tests/development/test_port.py` plays the page and compares both. After a change of the shop or of the log lines, run
`record` again and replace `player-log.txt` (only the `GREA-STEPS` lines, pictures as `/captures/step-NN.png`).

## Autoplay

`FixtureLevels` adds a level game to the main window: 闯关 opens a battle that waits for a skill choice (攻击/防御/治疗),
then a victory popup (继续); every second win shows a reward popup (领取) and the second win also opens an unannounced
`PromoWindow` closed by `m_btnConfirm` (the second `closeUnknown` name), and a permanent
`DecorationLayer` without buttons that must not be taken for a popup. `FixtureAutoplay` is the project extension: flow kind `levels` (starts the next level
until `target` wins; optional `levelSeconds` per battle), check `won-at-least`, the win count as progress and the open top-level windows
(declared in `autoplay-extension.json` for `grea qa steps-check`).

```sh
FIXTURE_APP=Build/vp/Fixture.app GREA_VIEWPORT=750x1334 python3 "$E/run.py" "$E" autoplay/pass autoplay/stall autoplay/stuck autoplay/timeout autoplay/level-timeout autoplay/last-win autoplay/invalid
```

Expected exit codes: `autoplay/pass` 0 (three wins recorded, the promo closed as an unknown window, one victory
capture plus one capture 1 s after each skill pick, a numbered victory capture per win after the popup has held
for 0.3 s, and a `won-N` capture the flow requests per win), `autoplay/stall` 3 (no skill rule, so the battle never moves), `autoplay/stuck` 4 (the levels flow exceeds
its `maxSeconds`), `autoplay/timeout` 5, `autoplay/level-timeout` 5 (the flow's own `levelSeconds` limit while a hold rule keeps the
battle from stalling), `autoplay/last-win` 0 with a
`won-1` capture (a capture the last flow requests as it finishes is still taken), `autoplay/invalid` 2 (a rule and a
flow share an id).
