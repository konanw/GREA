# Player walk fixture

The first minutes of a small self-made idle game, for end-to-end checks of `GreaStepWalk.cs`: a hero who fights by
himself, a guide through signing in and two upgrades, red dots, a notice that closes by itself, and three places that
give a gem, one of them at the end of a list that has to be dragged. `NewcomerWalk` is the project side: where the guide points, which dots are lit, what is sent, what the player owns.
`FIXTURE_FAULT` puts one defect into the game. The limits in `scenarios/` fit this fixture only; a project sets its own.

Build and run with Unity 6000.7.1f1 from any scratch directory `$E`:

```sh
mkdir -p "$E/Project/ProjectSettings" "$E/Project/Packages"
cp -R Assets "$E/Project/" && cp manifest.json "$E/Project/Packages/" && cp -R scenarios suite.json "$E/"
echo "m_EditorVersion: 6000.7.1f1" > "$E/Project/ProjectSettings/ProjectVersion.txt"
grea qa steps-stage --project "$E/Project" --out "$E/stage" --directory Assets/QA && cp -R "$E/stage/Assets/QA" "$E/Project/Assets/"
grea qa viewport-stage --project "$E/Project" --out "$E/vstage" && cp -R "$E/vstage/Assets/GreaViewport" "$E/Project/Assets/"
FIXTURE_OUT="$E/Build/Newcomer.app" Unity -batchmode -quit -projectPath "$E/Project" -buildTarget OSXUniversal \
  -executeMethod FixtureBuild.Run -logFile "$E/editor.log"
plutil -replace LSBackgroundOnly -bool YES "$E/Build/Newcomer.app/Contents/Info.plist"
codesign --force --deep --sign - "$E/Build/Newcomer.app"
grea qa viewport-player --app "$E/Build/Newcomer.app" --out "$E/Build/vp" --viewport 750x1334
grea qa progression-suite --manifest "$E/suite.json" --out "$E/results"
grea qa report --input "$E/results" --out "$E/report"
```

Expected: the four `sound/` cases pass; every `faulty/` case fails with its own finding.

| Case | Defect | Finding |
| --- | --- | --- |
| `guide-stops` | the guide ends after the first claim while the fight goes on | The player got stuck: the guide has pointed at nothing |
| `covered-guide`, `covered-dots` | an invisible picture lies over the sign-in button | The player got stuck: … `Cover` lies over it |
| `claims-alone-idle`, `claims-alone-dots` | the game claims the reward by itself | Done without a press: claim-sign |
| `popup-idle`, `popup-dots` | the notice returns whenever it closes | A window keeps coming back by itself: NoticeWindow |
| `source-gives-nothing` | the forge gives no gem | A source that gives nothing: gem from 锻造 |
| `useless-button` | the upgrade button takes the press and does nothing | The player got stuck: pressing 升级 changes nothing |
| `freezes` | the fight stands still for nine seconds | The player got stuck: nothing has changed; the time line shows when the game went on |
