# User guide

English | [简体中文](../使用指南.md)

Find the section for what you want to do. If this is your first time, finish the [quick start in the README](../../README.md#quick-start) first.

- [Before you start](#before-you-start)
- [See what you have](#see-what-you-have)
- [Analyse the technology and scale of a package](#analyse-the-technology-and-scale-of-a-package)
- [Convert a Cocos package to Unity](#convert-a-cocos-package-to-unity)
- [Convert a FairyGUI interface to Unity](#convert-a-fairygui-interface-to-unity)
- [Convert a Unity package to a project](#convert-a-unity-package-to-a-project)
- [Recover C# code](#recover-c-code)
- [Check and repair a converted project](#check-and-repair-a-converted-project)
- [Manage configuration tables](#manage-configuration-tables)
- [Replace UI artwork](#replace-ui-artwork)
- [Test a game automatically](#test-a-game-automatically)
- [Simulate many battles](#simulate-many-battles)
- [Build a web version and check it](#build-a-web-version-and-check-it)
- [Build for Android and iOS](#build-for-android-and-ios)
- [Update the assets of a released game](#update-the-assets-of-a-released-game)
- [Check and package deliveries](#check-and-package-deliveries)
- [Set up a Go server](#set-up-a-go-server)
- [Use with Codex or Claude](#use-with-codex-or-claude)

Detailed references linked from this page are in Chinese.

## Before you start

**How commands are written.** The commands here run in the source folder and start with `uv run grea`. If you use the installation package, open its `grea` folder and replace `uv run grea` with `uv run --no-project --python 3.12 python launch.py`. The rest stays the same. The example files used here are in `examples/`, in the source repository and in the package (from 2.1.1 on).

**The sample project.** From [Manage configuration tables](#manage-configuration-tables) on, the examples use Firefly Ferry, a small game made for GREA. Make its project first:

```sh
uv run python examples/firefly-ferry/create.py --output outputs/my-ferry --online --tests
```

For a project of your own, put its folder in place of `outputs/my-ferry`. Firefly Ferry is only in the source repository, not in the package; if you use the package, make it from the repository or use your own project. If you have not seen it before, start with the [tutorial](tutorial.md).

**Finding commands.** There are more than five hundred commands. Most are low-level steps. You normally only need the common commands and the ones on this page.

```sh
uv run grea commands
uv run grea commands asset
uv run grea commands source convert
uv run grea commands --all
```

These list the common commands by task with the number of commands in each module (descriptions in Chinese), all actions of one module, the options, requirements and written files of one command, and every command. Commands outside the common list work as before.

**Reading results.** Every command prints JSON. Look at `status` first:

| `status` | Exit code | Meaning |
| --- | --- | --- |
| `ok` | 0 | The main output is complete and passed the command's own checks. Work that remains is listed in `followUps` and does not change the status |
| `partial` | 1 | The command ran, but its main output is not complete: a check failed, something essential is missing, or only part was checked. What was written is kept |
| `error` | 2 | Failed, or the check found errors |
| `blocked` | 3 | A requirement is not met; nothing was run. A check that found nothing to check (`not_checked`) also returns 3 |

Conversion and import commands (`source convert`, `project native-import`) and the `workflow` flows describe their main output in `result.product`: `complete` says whether it is finished and `path` where it is. `followUps` lists the work that remains afterwards, such as importing in Unity or comparing with the original screens; when the output is not complete, `reason` or `failures` says why. The old fields are kept: `completed: true` only means that the conversion ran to the end and kept its files, not that the project is usable. `not_run` under `verification` means that the item was not checked. It does not mean that it passed.

**Output folders.** The output must be a new folder. If it exists, the command refuses to run and never overwrites it. Input files are not changed.

## See what you have

List a file or folder with sizes and SHA-256 checksums:

```sh
uv run grea analyze inspect-target --path ./MyPackage
```

Show the version and packages of a Unity project and count its assets:

```sh
uv run grea project inspect --project ./MyUnityProject --assets
```

Unpack WeChat mini-game packages and Android packages first:

```sh
uv run grea source unpack-wxapkg ./game.wxapkg outputs/unpacked
uv run grea source unpack-xapk ./game.xapk --output outputs/unpacked-apk
```

`unpack-xapk` also accepts APK files. Mini-game packages saved by WeChat on macOS are encrypted and have to be decrypted first. Only do this with packages that you own or are allowed to use. `<AppID>` is the AppID of the mini-game and starts with `wx`:

```sh
uv run grea source decrypt-v1mmwx-wxapkg <AppID> ./encrypted.wxapkg ./game.wxapkg
```

## Analyse the technology and scale of a package

Only for packages that you own or are allowed to analyse. One command reads the engine and its version, the scripting backend, UI and network frameworks, third-party SDKs and traces of encryption or hardening, as well as platform facts such as the package name, version, permissions and signature. It then counts Prefabs, scenes, pictures, sounds, animations, code and protocols, and writes a local HTML report:

```sh
uv run grea workflow analyze --source ./game.apk --output outputs/game-analysis
```

The source can be an APK, an XAPK, a plain wxapkg or an unpacked folder. The package is only read, never unpacked. The report is a folder: `product.path` in the receipt is `report/index.html`, with its styles, script and pictures beside it in `assets/`. It opens in any browser and needs no network. `report.zip` in `product.files` is the same folder as an archive; to pass the report on, send the archive and open `index.html` after unpacking. The page has charts, sorting and search, and a dark mode that follows the system. With scripts off, the overview, the figures and the main tables still show, and the page prints. `report.md` has the same content as text.

Most assets of a mini game are downloaded from a server after it starts. Give the downloaded files as well and the remote bundles are counted exactly from their configs: `--remote` takes the WeChat `gamecaches` folder (Cocos) or `__GAME_FILE_CACHE` folder (Unity), a JSON index of `url` and `path`, or a CDN mirror folder, and can be repeated:

```sh
uv run grea workflow analyze --source ./packages --remote ./gamecaches --output outputs/game-analysis
```

A cache only holds what was played. Unity counts are therefore marked as estimates, and the real numbers are higher; when several versions of a bundle were kept, only the newest counts. When a Cocos bundle is missing in the version the package names, the newest other version in the cache stands in and is listed as a follow-up. Textures that WeChat's texture tool moved into files of their own are read as well when the cache holds those files.

The report also analyses the game's own code: the number and size of its classes, a list of systems derived from the class names, the network layer and the number of messages, the platform APIs and third-party libraries it calls, and the configs its code declares and downloads at run time (which of them the given material holds, and in what format). What the engine itself brings is named once, with the engine. The report states conclusions only; what was not covered is summed up at the end with the reason and the material that would cover it. How each conclusion was derived, and where its evidence is, stays in `analysis.json`.

Unity, Cocos Creator and LayaAir 2.x are counted; Egret and Cocos2d-x are only identified for now. LayaAir has no list of its assets, so only the files in the package and in the downloads you give are counted, and the counts are marked as estimates. Unity counts come from the object tables of the asset files; when a file could not be read, they are marked as estimates. `scan-package` alone does not read object contents, so it reports the number of UI texts as unknown; the gameplay evidence below fills it in. Packages of the Tuanjie engine are recognised too.

A WeChat mini game often keeps its engine inside `game.js`, or takes it from an engine plugin of the platform, and leaves its data on a server. The engine and its version are then read from the code and from `game.json` or `app-config.json`: `unityVersion` in the export settings for Unity and Tuanjie, the version in the engine code for Cocos Creator 2.x, LayaAir and Egret, and the declared plugin version when the package uses the Cocos or LayaAir engine plugin. For a Unity package that holds code but no asset data, the engine and version are reported, the counts are unknown and the status is `partial`. A version that the code does not state, or that is obfuscated, is reported as unknown rather than guessed.

An encrypted WeChat package stops with the command that decrypts it.

You can also run the two steps on their own, or add your analysis judgments to the report:

```sh
uv run grea analyze scan-package --source ./game.apk --output outputs/game-scan
uv run grea analyze report --analysis outputs/game-scan/analysis.json --evidence evidence.json --output outputs/game-report
```

### Interface pictures and the recording

With a converted Unity project or a recording of the original, the report gets one more section: pictures of the main window of each feature, the screens seen in the recording, and the pairs between them.

```sh
uv run grea workflow analyze --source ./game.wxapkg --project ./GameProject --recording ./play.mp4 --output outputs/game-analysis
```

- `--project` is a converted or recovered Unity project and is only read. The pictures are rendered in a copy of the project inside the output directory; Unity runs in the background without a window. Pictures are 750×1334 portrait. Interfaces are grouped into features by first-level folder and one main window is chosen per feature, at most 50 by default. Login, main city and main menu bar are told from the start scene, the recording and the layout and always kept; the other features are ranked by the game classes on their interfaces, so the limit leaves out the smallest; inside a feature a window seen in the recording comes first; almost empty pictures are skipped; a feature without a credible main window gets none, and a pick that may be wrong is marked for a person to check.
- A Cocos package without a project can use `--convert` instead, which converts it first; most of the time goes into the conversion and the first import. A Unity package needs `--project`. LayaAir, Egret and unidentified engines get no pictures and are marked not covered.
- `--recording` can be given more than once. The recording is cut into scenes, one keyframe is kept per screen, and screens are paired with pictures by image similarity. The recording part works for any engine.
- **Check the recording for pictures that are not the game before you pass a report on**, such as another app or a message. Look through the recorded screens in the technical appendix, then leave them out with `--exclude` and run again: give a screen id (`S012`, `S012-S015`, see `keyframes.json`) or a time span (`12:30-12:45`); it can be given more than once. What is left out is in none of the keyframes, the report, the comparison page and `report.zip`, and the other screens keep their ids. GREA does not recognise such pictures by itself.
- Scores only order the candidates. Confirm each pair in `compare/compare.html` of the report folder (also in `report.zip`), export `decisions.json`, then run `uv run grea analyze confirm-pairs --pairs PAIRS --decisions decisions.json --output NEW`.

Measured on an Apple M5 Pro: for a project with 58 first-level features and 898 interface Prefabs, pictures of every interface take about 85 s (about 40 s Editor start); keyframes of a 32-minute 1290×2796 HEVC recording about 2 minutes; the rough pairing with every interface and the pairing with the 50 chosen main windows about 25 s each; the whole flow about 4 minutes.

### Gameplay, art, monetization and competitors

After the scan, `workflow analyze` also extracts the gameplay evidence: interface text of the Prefabs and scenes, Chinese strings in the code, the names and fields of the config tables, products that carry a price, the systems named in text and names (first purchase, monthly card, battle pass, gacha, arena, guild and so on), stages and play-mode entries, and the pictures of the package by part (UI, scene, icon, character, effect) with their sizes, dominant colours and contact sheets. With `--project`, `--convert` or `--recording`, the interface pictures and recording keyframes are used for the art statistics automatically; other screenshots can be given with `--screens`:

```sh
uv run grea workflow analyze --source ./packages --remote ./gamecaches --screens ./screenshots --output outputs/game-analysis
```

The contents of Unity bundles are read directly as well: uGUI and TextMeshPro text belongs to its Prefab or scene, an atlas is counted by the pictures cut from it, and configs are recognised in JSON and CSV text and in the ScriptableObjects of the game itself. What cannot be read is listed at the end of the report: binary or encoded configs appear with name and size only and need their plain form through `--configs`; bundles published without type information do not give the text of custom text components; textures and object names of the Tuanjie engine and of some builds of Unity for China are read with the fields they add, and a layout that is not known is reported as unreadable. The first analysis of a Unity package, or of one with compressed textures such as ASTC or KTX, installs UnityPy once from the network.

The overall verdict, the play loop, content and systems, progression and the resource loop, monetization, the art style with image prompts, the comparison with competitors, and the strengths and weaknesses are judged by the analyst (a model or a person) following the `grea-analyze` skill, written to `judgments.json` and combined into the same report. Competitors need a web search, with every source and the date it was read; market figures without a source stay empty:

```sh
uv run grea analyze gameplay-evidence --source ./packages --analysis outputs/game-scan/analysis.json --screens ./screenshots --output outputs/game-gameplay
uv run grea analyze report --analysis outputs/game-scan/analysis.json --gameplay outputs/game-gameplay/gameplay-evidence.json --judgments judgments.json --output outputs/game-report
```

With a project (`--project` or `--convert`) the flow also plays a sample of the Spine skeletons and particle effects and puts them into the art section as GIF pictures, at most 24 by default. The skeleton data comes from the package and is played with the Spine runtime the project already has, in the background. Without a Spine runtime in the project, or with one of another version and no Spine assets of its own, the closing part of the report says it was not covered. The step also runs on its own:

```sh
uv run grea analyze animation-previews --source ./packages --analysis outputs/game-scan/analysis.json --project ./GameProject --output outputs/game-animations
```

The report is written for designers, producers, artists and publishers. The first page says what the game is, how it plays, how it earns and how good it is; then come the core gameplay and its loop, content and systems, progression, monetization, art and interface, competitors, and strengths, weaknesses and lessons. Platform, technology stack, code, config tables and the product list are in the technical appendix at the end. The play loop and the flow of resources each have a moving diagram; select a node to read about it. Without `judgments.json`, the first page says that it holds technical statistics only and that the game analysis is not finished, with the next steps. A `judgments.json` written for an earlier version still works; parts it lacks are not shown. Use the browser's print function for paper or PDF; a table of more than 300 rows in the appendix prints its first 100. In the main part, what GREA counted is marked as program statistics. Before the report is written, GREA checks that the evidence the judgments cite exists, that the links of the diagrams hold together, that every competitor has a source, and that no image prompt names the game or a competitor. Encoded configs are not decoded; plain tables decoded by the project's own tools can be given as a `--configs` folder (one JSON file per table).

## Convert a Cocos package to Unity

This works with the published output of Cocos Creator 2.4 and 3.x: folders that contain `config.json` and the `import` and `native` folders. Unity and Tuanjie mini games use the same command; see [Unity and Tuanjie mini games](#unity-and-tuanjie-mini-games). When you run from source, install the texture decoder first. Without it, the conversion stops with `DEPENDENCY_MISSING` at the first ASTC texture. The plugin already includes the decoder.

```sh
uv sync --frozen --extra unity-visuals
uv run grea workflow to-project --source ./MyCocosPackage --output outputs/my-game --dry-run
uv run grea workflow to-project --source ./MyCocosPackage --output outputs/my-game
```

The second command only identifies the source and lists the planned steps. It writes nothing. The third one converts the package, starts Unity without a window for the import and checks the result. For a large project the conversion and the import take tens of minutes each, and the output can need dozens of times the disk space of the source.

On success `status` is `ok`, `product.path` is the project folder, and `outputs/my-game/report.md` (in Chinese) lists the values that were filled in, the result of each step and the remaining work. `partial` means that the project exists but a check failed; see [Reading the result of the check](#reading-the-result-of-the-check). `blocked` means that a version or Unity is missing or that the source is not suitable; `next` is the command to run. Continue after an interruption or a failure. A finished conversion is not repeated:

```sh
uv run grea workflow run-resume --run outputs/my-game
```

Run large projects in the background. With `--detach` the command returns at once, and closing the terminal, the conversation or the MCP server does not affect the run:

```sh
uv run grea workflow to-project --source ./MyCocosPackage --output outputs/my-game --detach
uv run grea workflow run-status --run outputs/my-game --wait-seconds 60
uv run grea workflow run-stop --run outputs/my-game
```

In the output of `run-status`, `state` is `running` while the run is active; any other value is its result. If the process is gone, it is `interrupted`. With `--wait-seconds` the command returns when the run reaches another step or ends. `run-stop` ends only this run and the Unity it started. Continue later with `run-resume`, which also accepts `--detach`. While the computer sleeps the run is paused, but the 60-minute limit of the Unity import keeps counting, so turn off automatic sleep before a long run.

The main package and the subpackages of a mini game can stay in one folder that holds only wxapkg files; use that folder as the source. Resources that the game downloads after start are not in the packages. Give the download cache with `--remote`, which can be repeated:

```sh
uv run grea workflow to-project --source ./packages --remote ./gamecaches --output outputs/my-game
```

The run first puts the packages and the downloaded bundles into one source directory and then converts it. The original files are not changed and nothing is fetched. Only the version that the package names is used. Bundles that were not given are listed as `REMOTE_BUNDLES_MISSING` in the report, and the project does not have their content. `grea source assemble-package` runs this step on its own.

If the package does not contain its engine version, the command stops and names the option to add. A single bundle or script that cannot be read is left out and named in the report; the rest is converted. A plain rectangular mask becomes a `RectMask2D`; ellipse, image and inverted rectangular masks use Unity's `Mask`.

Main content of the project:

| Location | Content |
| --- | --- |
| `Docs/CONTENT-INDEX.md` | Index of the project content |
| `Docs/CSHARP-DRAFTS.md` | C# drafts generated from JavaScript, with notes on their quality |
| `Analysis/Tasks/` | Content that was not converted automatically and needs manual work |
| `Analysis/Mappings/` | Which original file became which new file |

### Reading the result of the check

During the import, every saved Prefab, scene and animation is opened again and compared with the source item by item. What fails is grouped by cause in `report.md`. Each group says how many objects are affected, what that means and what to do. An object is counted once. The usual groups:

| Group (in Chinese in the report) | Meaning | What to do |
| --- | --- | --- |
| 引用的资源没有转出 | An image, skeleton, material or font is empty | If the package or the download cache has it, add it with `--remote` and convert again; replace unsupported formats in the project |
| 组件没有转出 | The node is there, without the display or behavior of this component | Add the matching Unity component for the listed types |
| 脚本字段的引用是空的 | The script reads an empty value | First supply the component or asset it points to, then assign it in the Inspector |
| Position, text, animation or content differs | The UI can be misplaced, or show or play the wrong thing | Open the listed node or file and correct it against the source |
| Not saved, changed, or without a record | The check has nothing reliable to compare | Do not change the project during the import; import again |

These make the result `partial`. The following are listed as remaining work and do not affect the result:

- `SOURCE_ASSETS_MISSING`: the source does not contain the file, usually because the game downloads it after start.
- `SUBSTITUTE_COMPONENTS`: in a project without the compatibility code, text, outlines, shadows, rich text, masks and Spine are shown by Unity components instead. You can see them, with the listed differences, such as Unity's built-in font.
- `CONTROLS_WAIT_FOR_CODE`: buttons and toggles are converted but switched off. Enable them after you connect their code.
- `EFFECTS_NOT_COMPARED`: particles and motion streaks are played by the compatibility code that comes with the project; their parameters are not compared item by item, so check them against the original.
- `PICTURES_SCALED_DOWN`: a picture has a side longer than 8192 pixels, more than the import can create as a texture, so it was scaled down in proportion. It is shown at the same size with less detail; cut it into several pictures if you need the original detail.

If you run `project native-import` directly, the same groups are in `result.failures`. Every single record that failed is in `Verification/verification.json`.

Each scene of the source is saved as a Unity scene in `Assets/Game/Scenes/Source`. If the start scene is known, it comes first in the build settings.

When there are many Prefabs and scenes, the check works through them in batches, with the same result as a single pass. A Cocos 2.4 project with 32,000 nodes and 45,000 components has a record of 1.6 GB; checking it took 2 minutes and at most 4.6 GB of memory on an Apple silicon Mac with 64 GB. For the same project, the conversion took about 20 minutes and at most about 6 GB, and the Unity import about 35 minutes and at most about 15 GB, both measured while other work was running.

### Running the original scripts

When the start-up script of a Cocos 2.4 package can be found, the project comes with the compatibility code and with C# translated from the original scripts. The script may be a file of its own, part of a subpackage's `game.js`, or packed into one `game.js` with the engine. Such a project does not need its gameplay rewritten first: a build starts at the original launch scene. In `conversion-result.json`, `sourceStartup.status` is `installed` when the scripts are included; when it is `pending`, `reason` says what is missing.

```sh
uv run grea workflow to-player --project outputs/my-game/steps/04-import/attempt-1/output/UnityProject --output outputs/my-player --prepare-method Grea.CreatorAssetBuild.BuildContentForActiveTarget
```

`--prepare-method` packs the assets that scripts load by path; without it, windows lack pictures. The startup check finds the errors that stopped the original scripts and reports them as `PLAYER_SOURCE_ERRORS`, with the place where the script stopped.

What you still have to handle in the project:

- Platform services: sign-in, ads, sharing, rankings, payment and cloud saves have no service on the desktop. Connect local stand-ins, or switch the platform in the scripts to the editor platform they come with.
- Windows that depend on the platform, such as agreements, privacy notices and remote switches, may differ from those on a phone.
- A game that starts is not yet a game that can be played. Check gameplay, saves, leaving and coming back, and a cold start as described in [Test a game automatically](#test-a-game-automatically), and compare the pictures with the original.

One Cocos 2.4.11 mini game (1,550 nodes, 89 Prefabs, 170 scripts) was converted this way. Its main loop, upgrades, shop and saves run on macOS without any gameplay code written by hand; only the platform and one random test group were changed for the desktop.

Not converted yet, to be added by you: particles, motion streaks, animations with a changed speed or a special loop mode, sprite atlases in script fields, real PVR textures, `cc.SafeArea`, `cc.Sorting2D`, model rendering, inverted ellipse and image masks, and a second text on the same node (except rich text beside a label). In a project without the compatibility code, also node animations, sliders, input fields, progress bars, some buttons and grid layouts that need a decision; shadows have no blur, and cameras only keep their order. In a project with the compatibility code, bitmap font text that the original marks as bold looks bolder than in the original.

### Running the steps yourself

For the options below, use `source convert` and run the steps yourself. It returns `ok` when scenes and Prefabs were recovered; `product.path` is the project and `followUps` lists the next steps. It returns `partial` when it only kept the files and recovered no UI; `reason` says why. With `--native`, it returns `ok` only after the Unity import finished and passed its checks.

```sh
uv run grea source convert --source ./MyCocosPackage --target unity6 --out outputs/my-game-manual
uv run grea source convert --source ./MyCocosPackage --target unity6 --out outputs/my-game-native --native --native-out outputs/my-game-unity --unity-editor /Applications/Unity/Hub/Editor/6000.7.1f1/Unity.app/Contents/MacOS/Unity
```

The first command only converts. Then open the project in Unity and choose **Tools > GreaRecovery > Import Candidate** from the menu. The second one also runs the import because of `--native`. Its project is in `outputs/my-game-unity/UnityProject/UnityProject`, and `Verification/verification.json` in the folder above it lists what still differs.

Useful options:

- `--native-unity-controls`: turn 3.x buttons, scroll views, input fields and similar controls into Unity's own controls. Without it, code added to the project imitates how the original engine handles them. You still have to test clicking and scrolling.
- `--unity-system-fonts coretext`: create text from system fonts. Only for macOS and Cocos 2.4.15. Use it only when the report shows `FONT_NOT_CONVERTIBLE`; it gives an error if the package has no text with a system font.
- `--native-budget-seconds`: time limit of one Unity import. The default and the maximum are 1200 seconds. When the limit is reached, the import stops and its records are kept.

## Convert a FairyGUI interface to Unity

Many LayaAir and Cocos mini-games build their interface with FairyGUI and publish it as separate interface packages. First see which packages a source holds. `--source` takes the unpacked directory:

```sh
uv run grea source inspect-fairygui --source outputs/unpacked --output outputs/interface-packages
```

`packages.json` lists the components, atlases and dependencies of each package, and the pictures and items that are missing. Packages and pictures are recognised by their content, so caches that renamed their files and Cocos bundles work too. Packages published by early editors can be read as well: a zip with XML files, and beside it `<package>@sprites.txt` and `<package>@atlas0.png`. Keep these files together. Then convert:

```sh
uv run grea source convert-fairygui --source outputs/unpacked --output outputs/interface-project --unity-editor /Applications/Unity/Hub/Editor/6000.7.1f1/Unity.app/Contents/MacOS/Unity
```

The result is a Unity project. Every component is a Prefab made of uGUI and TextMesh Pro, pictures are cut apart and packed into atlases, and states, lists, buttons, progress bars and animations can be edited as usual. The project holds no FairyGUI code. Unity runs twice in the background: once to build, and once to open every Prefab again and look for lost references. Without `--unity-editor` only the project is written; open it in Unity and choose **Tools > Convert > Import interface**.

Useful options:

- `--package Home`: convert only this package, together with what it uses from others. Can be repeated.
- `--font ./MyFont.ttf`: use this font for texts and copy it into the project. Without it a system font is used, which a phone may not have; replace it with a font you may ship before you release.

Everything without a counterpart is listed in `Analysis/interface-gaps.json`, most often lists with pages, the list that a combo box opens, blend modes and skewed objects. The command returns `partial` when there are gaps. Code that opens the views, fills them and answers clicks is yours to write; the conversion covers the interface itself.

To see how alike the result is, let FairyGUI's official Unity runtime draw the original and put each component beside its Prefab. The runtime does not come with GREA: get [FairyGUI-unity](https://github.com/fairygui/FairyGUI-unity) yourself and name its folder with `--runtime`:

```sh
uv run grea source compare-fairygui --source outputs/unpacked --project outputs/interface-project --runtime ../FairyGUI-unity --output outputs/interface-compare
```

`largest-differences.png` starts with the largest difference, the original at the left and the conversion at the right; the numbers lead to the rows of `comparison.json`. The command measures and sorts, it does not judge, and it does not compare animations or clicks. Early XML packages cannot be compared.

2,382 components from five mini-game sources were built with Unity 6000.7.1f1 without a lost reference, and those whose atlases were complete were compared picture by picture with FairyGUI's own Unity version. It has not been checked on phones. The early XML packages were read with 6,040 packages and 10,420 components of one game, and nothing in them was unknown; one interface was built in Unity and looked at, but not compared with the original.

## Convert a LayaAir game to a Unity project

This works for LayaAir 2.x. Put the decrypted main package and all subpackages into one folder and add the download cache:

```sh
uv run grea workflow to-project --source ./packages --remote ./gamecaches --output outputs/my-game
```

Interfaces, 3D models, animations, particles, maps, pictures, sounds, Spine and JSON tables all go into one project, which holds no LayaAir code. `--dry-run`, `--detach`, `run-resume` and the rest work as for a [Cocos package](#convert-a-cocos-package-to-unity). Spine data is upgraded to 4.3; install its runtime yourself under its own licence.

Materials that the game made itself have no shader in Unity. They get a plain textured or lit material, so the picture looks flatter than the original. `grea source convert-laya-game --materials` lets you give the shaders; the `grea-recover` skill describes the format (in Chinese).

Not converted: game code, LayaAir's own interfaces and skeletons, movements baked into pictures, LayaAir 3.x files, and assets that a game keeps in files of its own. Every gap is listed in the `Analysis` folder of the project.

Two complete LayaAir 2.13 mini games (275 and 139 Prefabs) were converted with Unity 6000.7.1f1 without a lost reference. Only some pictures were looked at; they were not compared one by one with the original, and nothing was checked on phones.

## Convert a Unity package to a project

The first run downloads AssetRipper and UnityPy.

### Unity and Tuanjie mini games

Put the decrypted main package and all subpackages into one folder and add the download cache. One command gives you a project that opens in Unity 6000.7.1f1:

```sh
uv run grea workflow to-project --source ./packages --remote ./__GAME_FILE_CACHE --output outputs/my-game
```

`--source` can also be the unpacked folder. `--remote` is a WeChat `__GAME_FILE_CACHE` or `gamecaches` folder, a JSON index of `url` and `path`, or a mirror of the CDN, and can be repeated. Most mini games keep their interface and textures on a server; without the cache only the part inside the packages is converted. The run downloads no game resources and undoes no encryption. `--dry-run`, `--detach`, `run-resume` and the rest work as for a [Cocos package](#convert-a-cocos-package-to-unity).

The run prepares the source, converts it, starts Unity in the background for the import, runs the health check and writes a report. `product.path` is the project. The report is `恢复报告.md` (in Chinese) in the output of the `report` step; `product.files` in the result gives its location too. It starts with the conclusion: how many bundles were given, how many were read, and the main reason for the others. When something that was given was not recovered, the result is partial, with `status` `partial` and exit code 1: a bundle that cannot be read, a script component without its fields, a Prefab that does not load, or a sound, picture, font, model or scene that is in the project but that Unity cannot use. The project is kept. Bundles and textures that were never given do not change the conclusion; they are listed as remaining work. The report also states:

- how many assets were recovered, how many Prefabs Unity can really load, and the components without a script with the names of those scripts;
- the bundle files and textures that something refers to but that were not given. A missing texture is replaced in the project by a grey picture of the same size;
- the bundles that could not be read (one line for each reason, with all names in `读不出的资源包.txt` beside the report), the objects that could not be read and the Shaders that were not recovered or do not compile, each with the reason.

You get the assets and the interface, not a game you can play:

- **Scripts have fields but no method bodies.** They keep their original values and references and run no logic. An interface element that its own script draws is therefore empty.
- The fields come from the IL2CPP metadata in the package (v29 and v31) or from type information inside the bundles. Metadata that the game rewrote or encrypted is not worked around: only the fields of public components (uGUI, TextMesh Pro) are recovered, the game's own scripts have none, and the report says so.
- For a source that uses URP, the project gets a new default pipeline asset. The original quality, shadow and post-processing settings are not restored.
- Some animation clips, animator controllers, meshes and colliders whose format Tuanjie changed cannot be read; they are listed in the report.
- 12 Prefabs are rendered for a spot check, with the reference resolution and Reference Pixels Per Unit of the CanvasScaler in the project. They are not compared with the original.

It was checked with 25 real mini games: two from Unity 2021.2, five from 2021.3, thirteen from 2022.3 and five from Tuanjie 2022.3. By the rule above, 10 are complete and 15 partial: most bundles of one use a compression of the game's own, and 14 have script components without their fields, six of them only one or two. All 3,538 Prefabs load in Unity 6000.7.1f1 without compile errors. 7,813 of 225,973 components have no script, 6,352 of them in one game whose WebAssembly was not given. On an Apple M5 Pro each run took 1 to 7 minutes. The numbers only describe these samples. At that time the sounds, pictures and other files were not yet checked for use in Unity.

You can also run the steps yourself and look at the results in between:

```sh
uv run grea source prepare-unity-minigame --source ./packages --remote ./__GAME_FILE_CACHE --output outputs/prepared
uv run grea source convert-unity-minigame --prepared outputs/prepared --output outputs/converted
uv run grea project import-unity-minigame --candidate CONVERTED_PROJECT --output outputs/imported
uv run grea source report-unity-minigame --prepared outputs/prepared/prepared.json --conversion outputs/converted/conversion.json --imported outputs/imported/import.json --output outputs/recovery-report
```

`CONVERTED_PROJECT` is `project` in the result of the second command. With many bundles, the second command converts in batches and merges them.

### Bundles inside an Android package

If an Android game keeps its assets in AssetBundles, unpack the package and then take the same four steps as for a mini game. The example is the APK of Firefly Ferry from [Build for Android](#build-for-android-and-ios):

```sh
uv run grea source unpack-xapk outputs/ferry-apk/player/game.apk --output outputs/ferry-unpacked
uv run grea source prepare-unity-minigame --source outputs/ferry-unpacked/Analysis/unpacked/source/assets --output outputs/ferry-prepared
uv run grea source convert-unity-minigame --prepared outputs/ferry-prepared --output outputs/ferry-converted
uv run grea project import-unity-minigame --candidate outputs/ferry-converted/batch-01/attempt-1/out/UnityProject --output outputs/ferry-imported
uv run grea source report-unity-minigame --prepared outputs/ferry-prepared/prepared.json --conversion outputs/ferry-converted/conversion.json --imported outputs/ferry-imported/import.json --output outputs/ferry-report
```

All 24 windows, 187 pictures, 44 sounds and 11 tables of this package come back; the code does not. [Recovering a package](topics/recover-a-package.md) compares the result with the original project item by item. `workflow to-project` does not accept such a source yet, and scenes in the main data are not part of this route.

### Separate bundles

This works with Unity AssetBundles and serialized asset files.

```sh
uv run grea source convert --source ./main.bundle --dependency-source ./shared.bundle --target unity6 --out outputs/my-game
```

Add one `--dependency-source` for each package it depends on. References to missing packages are lost. For many packages, convert in batches as described in [batch conversion and merging](../../plugin/skills/grea-recover/references/Unity分批转换与资产合并.md).

The samples used for checking came from Unity 2021.3, 6000.6 and 6000.7; for 6000.6 and 6000.7 there are only small self-made projects, and the same content reads the same in both versions. In packages without type trees, script fields need a layout from `--unity-schema-manifest`; `[SerializeReference]` fields of 6000.7 cannot be read even then. AssetRipper 2.0.0 cannot read the serialized format of 6000.5 and later, so conversion writes a copy in the older format under `ProviderInput-<index>` in the output folder and gives that copy to AssetRipper. The original package is not changed, and `providerInputs` in `conversion-result.json` lists every copy. When a source uses a format that GREA cannot read, the result reports `UNITY_SOURCE_VERSION_UNSUPPORTED` with the Unity version and file format of the source.

### Export only the assets

To look at the assets or use them as a reference, without a Unity project, export them straight from the bundles. This works with Unity and Tuanjie:

```sh
uv run grea source export-unity-assets --source ./bundles --output outputs/assets
```

Every asset becomes one file below `<kind>/<path of its bundle>/`. Textures and sprites are `.png`, models and terrains are `.glb`, and sounds are `.wav` or the format they were stored in. Videos, texts and fonts come out as they are. Prefabs, scenes, materials, shader properties, animator controllers, clip facts and data assets are `.json`. Animated skeletons are in `animations/`. A `ref` in a JSON file is the path of another exported file, so you can go from a prefab to its models, materials and textures.

- `assets.jsonl` has a line for each exported file with the files it uses. `files.jsonl` has a line for each input file: how many objects of each class were exported or skipped, and why. `unity-assets.json` is the summary.
- When a file or an object cannot be read, or a reference leads nowhere, the exit code is 1. Everything else is still exported.
- After an interruption, run the same command with `--resume`. If the source has changed, export into a new directory instead.
- If it takes too much memory, lower `--jobs`, or leave out very large bundles with `--max-bundle-mb`.

What this command cannot do:

- It does not decrypt. Encrypted bundles have to be decrypted first.
- It reads bundles only, not the loose `level0` and `*.assets` files of an installed game. Use `source convert` for those.
- Shaders keep their name, properties and tags, but not the compiled programs. Light probes, navigation meshes and baked lighting are not exported. Crunched cube maps that hold all six faces in one stream are not supported.
- When a bundle was built without type information, a script component only gives the name of its script, not its fields.
- A model gets its colours from a renderer that draws it. Textures that a game sets while it runs are not recognised; such a model has no texture, or the texture of an effect.

It was tried on a small set of bundles from each of three Unity mobile games, 434 bundles and 10,508 files. Compared with another exporter, 652 pictures were identical in every pixel, and 931 models had the same number of vertices and triangles. 54 script components had no type information, so their fields could not be read.

For characters and animations only, use the first command here:

```sh
uv run grea source export-unity-animation --source ./bundles --output outputs/characters
uv run grea asset check-glb --source outputs/characters
uv run grea asset extract-fmod-banks --source ./sounds --output outputs/sounds
```

The first command writes one `.glb` for each bundle that holds animation, with the skeleton, the animations, the meshes and their main textures. Any glTF viewer opens it. The textures are in `images/`, so keep the output folder together. The skeleton comes from the Avatar in the bundle. Without one it comes from the prefab in the source that plays the animations, or, if no prefab refers to them, from the one whose nodes match. `--source` therefore has to include the bundles with the prefabs and textures, not only the animations. In the report `unity-animation.json`, `prefabRigs` names the prefab used for each file; `candidates` above 1 means that several prefabs fit equally well, usually different looks of one character.

The second command checks that the files are whole and that their textures are there; it does not judge how they look. The third turns FMOD `.bank` and `.fsb` files into `.wav`. Encrypted banks cannot be read.

The export has these limits:

- Only position, rotation and scale are animated. There are no particles or material animations, and no static meshes without bones.
- Materials keep the main texture, its tiling, the kind of transparency and the cut-out threshold. A glow drawn over a character would hide the body, so it is left out and listed in the report as `effectLayer`.
- When a mesh or texture is not in the source, that part is missing. The report says what is missing, and the exit code is 1.

It was tried on a small set of bundles from each of three Unity mobile games, 553 bundles with 1,234 animations: 1,102 of them move something after the export. Most of the others only control effects or switch objects on and off, or have no matching skeleton.

## Find and take assets

An export often has tens of thousands of files, most of them with short names. Build an index first, then search, look at pictures and take what you need. The asset directory is only read. It can be any directory with assets, not only an export of GREA:

```sh
uv run grea asset index-assets --source outputs/assets --output outputs/assets-index --config asset-library.json
uv run grea asset search-assets --index outputs/assets-index --words horse --kinds model --textured
uv run grea asset preview-assets --index outputs/assets-index --assets 262 --assets 343 --output outputs/preview
uv run grea asset take-assets --index outputs/assets-index --assets 262 --output my-game/Assets/Taken
uv run grea asset check-sources --project my-game
```

**The index** holds the kind, name, package, size, triangles, bones, clips and length of every file, and which files refer to which. When the assets have changed, run the same command again; only the changed files are read. `--check` compares without changing the index.

**The configuration** is optional. With it you can search by category and by other words, and the licence is filled in when you take assets:

```json
{
  "contract": "grea-asset-library/1",
  "categories": [
    {"category": "mount", "kinds": ["model", "prefab"], "match": ["mount_", "zuoqi"], "notMatch": ["_shadow"]},
    {"category": "interface", "match": ["(^|/)ui_"]}
  ],
  "synonyms": {"马": ["horse", "_ma_"]},
  "sources": [
    {"match": ["bundles/pack_a"],
     "provenance": {"method": "purchased", "creator": "Some Studio", "license": "commercial", "licenseReference": "contract 2026-07"}}
  ]
}
```

`match` holds regular expressions. They are searched in the path, the name, the package and the path in the original project, without regard to case, and the first rule that fits counts. Assets that no rule fits are in the category `未分类` (unsorted); GREA does not guess.

**Search**: all words have to fit. A word can be in the path, the name or the name of a clip. You can also filter by `--kinds`, `--categories`, triangles, bones, size and length. `--asset <number>` shows everything about one asset, with what it uses and what uses it. When `index.state` is `stale`, the directory has changed since it was indexed; run `asset index-assets` again.

**Preview** puts the pictures on one sheet. Models are drawn from the front and the back, and clips at three moments. Prefabs and materials are shown by the models and pictures they use. Models need Blender. Without it, the result says which ones were not drawn, and pictures are shown all the same. GREA does not install Blender for a preview.

**Take** copies the chosen assets and every file they refer to. The relative paths stay the same, so models still find their textures. A file with the same name and other content is never replaced. `asset-sources.json` next to the files records where each one came from, who made it and on what terms. What is not known is listed in `lacking`, and the exit code is 1. Until it is filled in, `build release-build` only builds with `--development`.

- GREA checks that a licence is written down, not that it is valid.
- A file that was moved or renamed after it was taken is not recognised; it is listed as `absent`.
- Of sounds and videos, only the length of `.wav` files is known. `.fbx` and `.obj` files have no triangle count and no preview.

It was measured on a Mac with an Apple M5 Pro and 64 GB of memory, with a directory of 1.21 million files. The first index took 3 minutes and 40 seconds and has about 1 GB. A query takes less than a second, and a search through MCP about 0.3 seconds. On the command line, each start of `grea` adds about 2 seconds.

## Recover C# code

The result is C# for people to read and edit. It is not the original source. Methods that were not recovered are listed with the reason.

| Source | What to do |
| --- | --- |
| JavaScript in Cocos packages | `source convert` already generates C# drafts |
| Unity Mono (`Assembly-CSharp.dll`) | Open it in a decompiler such as ILSpy |
| Unity IL2CPP, Android ARM64 | Follow the steps below; details are in [IL2CPP method bodies to C#](../../plugin/skills/grea-recover/references/IL2CPP方法体转CSharp.md) |
| Unity IL2CPP, WebAssembly | See [full WASM candidates and compilation](../../plugin/skills/grea-recover/references/WASM全范围候选与全量编译.md) |

The ARM64 steps, in order:

1. `grea code extract-android-il2cpp`: take `libil2cpp.so` and the metadata out of the Android package.
2. `grea code normalize-il2cpp-metadata`: confirm that the metadata is v29, which Unity 2021.3 uses. Other versions give an error in this step.
3. `grea code locate-arm64-registrations`: find the type tables and write the request file for the next step.
4. `grea code recover-arm64-methods`: generate C# and record which original method each one came from.
5. `grea code recover-arm64-report`: measure coverage and list why methods were not recovered.
6. `grea code verify-arm64-methods`: run the original instructions and the generated C#, and compare the results.

These commands ask for the SHA-256 of their input files to make sure every step uses the same files. `analyze inspect-target` prints it.

## Check and repair a converted project

Some conversion defects give no error. Animations do not play, images are distorted or text is in the wrong place. Run a read-only check first:

```sh
uv run grea asset check-conversion --project ./MyUnityProject --output outputs/check
```

If the project came from Unity packages, add the original packages with `--bundles` and the original Unity version with `--source-version`. Otherwise atlas images and the default values of new fields are not checked. `notChecked` lists what was not checked; those items may still have problems. A kind of content the project does not have (no animations or Spine, for example) is listed there too but does not change the result; checks that lack one of the inputs above are also listed in `missingInput` and make the result `partial`. When nothing could be checked at all, the result is `not_checked` (exit code 3).

The report names the command that repairs each problem. Repair commands only create a preview by default. Add `--apply` to write to the project; the original files are kept in `before/` in the output folder. Commit or back up the project first anyway.

| Symptom | Command |
| --- | --- |
| Animations do not play | `grea asset rebind-animation-paths` |
| Material animations have no effect | `grea asset restore-material-curves` |
| References are lost after converting in batches | `grea asset rebind-missing-references` |
| Atlas images are squashed | `grea asset repair-trimmed-sprites` |
| Spine edges show wrong colors | `grea asset keep-spine-border-pixels` |
| Something only looks wrong in a build | `grea asset keep-shader-variants` |
| Text looks wrong | `grea asset use-package-tmp-shaders` |
| Layouts collapse after upgrading to ugui 2.6 (Unity 6000.6); 2.7 no longer does this | `grea asset keep-layout-sizes` |

For example, preview first, then write:

```sh
uv run grea asset keep-layout-sizes --project ./MyUnityProject --output outputs/layout-preview
uv run grea asset keep-layout-sizes --project ./MyUnityProject --output outputs/layout-apply --apply
```

The first four need the original Unity packages, given with `--bundles`.

Spine 3.8 skeletons can be upgraded to 4.3 without the Spine editor:

```sh
uv run grea asset spine-upgrade --input ./hero.skel --output outputs/hero
```

To look at a skeleton or take its contents out, use `export-spine`. It reads `.skel` files of versions 3.6, 3.8, 4.1 and 4.2 and writes JSON of the same version; nothing is upgraded:

```sh
uv run grea asset export-spine --source ./skeletons --output outputs/skeletons
```

The atlas and its pictures have to be beside the skeleton, or have a name that exists only once in the source. Each skeleton gives `<name>.json`, the single parts in `<name>.parts/`, and `<name>.preview.png`. The preview is the setup pose without constraints, clipping and blend modes. It shows what a file holds and is no proof of how it looks in the game. When an atlas or a picture is missing, or a file is damaged, the exit code is 1 and `spine-export.json` names it.

677 skeletons from several games were read (573 of version 3.6, 79 of 4.1 and 25 of 4.2), each exactly to the end of its file. 271 of them were exported with their atlases, and no part was missing. 327 skeletons of version 3.8 from another game were read to the end as well, and the JSON written for them agrees in every value with the older 3.8 reader of GREA; the preview was looked at for only 3 of them. Binary files of 3.7, 4.0 and 4.3 are not supported.

## Write a game again, system by system

If the original still runs on your computer and you want to write it again in new C#, use the `port-*` commands. They list the systems of the original, check the new code, let both versions play the same steps and compare the results, and keep the order: two pilots first, and no other system before they were played. Finished systems are handed to you as versions to accept.

```sh
uv run grea code port-inventory --source ./original/scripts --rules ./port/rules.json --output ./port/inventory
uv run grea code port-check --plan ./port/port.json
uv run grea code port-play-original --url http://127.0.0.1:8080/ --scenario ./port/scenarios/mail.json --start new-account --output ./port/runs/mail-original
uv run grea code port-read-player --log ./player.log --scenario ./port/scenarios/mail.json --start new-account --build 1 --output ./port/runs/mail-new
uv run grea code port-compare --original ./port/runs/mail-original --new ./port/runs/mail-new --output ./port/runs/mail-compare
uv run grea code port-status --plan ./port/port.json
```

- `port-inventory` lists the modules no system claims; forgotten features are usually there. The original scripts are only read as text.
- `port-play-original` plays the original by real touches in its own background browser, which can reach nothing but this computer. It supports web builds of Creator 3.x.
- `port-compare` judges by the messages sent, the texts on screen and the final state. Pictures are ranked by difference for a person to look at.
- The full procedure, the template of a specification and the format of the plan are in the `grea-develop` skill (in Chinese). The tools were tested on self-made samples; no complete game has gone through the procedure yet.

## Check a project after a merge

When several people change one Unity project, a Prefab can be broken although Git reported no conflict: a field is written twice, an override lost a part, or two assets share a GUID. The compiler and unit tests do not notice. Run this after a merge:

```sh
uv run grea project merge-check --project examples/firefly-ferry/Project
```

It only reads files and does not start Unity. With `--changed HEAD^1` it checks only the files this merge changed and the Prefabs that use them; `--output` names a new directory for the complete list of problems. The exit code is 0 when nothing was found and 1 when there are problems, so it fits a commit hook or CI. Every problem has a file, a line, a reason and a fix.

Findings you accept and files made by a script go into a configuration file passed with `--config`; its format is [`merge-check.schema.json`](../../schemas/merge-check.schema.json). The generator commands in it run only with `--run-generators`: the files are made again in a temporary directory and compared.

## Move a branch only when every check passes

When one person merges for several others, write the compiler, the code checks and the fast tests into a configuration file; its format is [`merge-gate.schema.json`](../../schemas/merge-gate.schema.json):

```json
{
  "contract": "grea-merge-gate/1",
  "branch": "next",
  "checks": [
    {"id": "server", "folder": "Server", "command": ["go", "vet", "./..."]},
    {"id": "rules", "command": ["python3", "Tools/check_code.py"], "mustNotSay": ["failed"]}
  ]
}
```

Merge in a working tree of its own, not in a branch that others are using:

```sh
git worktree add --detach ../merge next
uv run grea project merge-gate --project ../merge --config gate.json --from ../colleague --take 1a2b3c4 --message "Add the shop" --advance --output outputs/gate-1
```

It merges the commit from `--from`, runs all checks at the same time, and moves `next` to the new commit only when all of them passed. Nothing is pushed. When a check fails the exit code is 2, and the report names the check and what it said; the full output of each one is in `logs/`. Fix it, commit, and run again without `--take`. With conflicts the exit code is 3 and the files are listed for you to resolve. Many scripts end with 0 although they found something: `mustSay` and `mustNotSay` look at what they printed.

The commands in the configuration are run as they are. Read that file before you merge somebody else's branch.

## Run everything from the merge to the acceptance

Merging, packing tables, building, unit tests and acceptance started one by one need somebody to watch. Write the steps into a list and run them with one command. Try it first with the example of this repository. It makes a small market stall game, a working tree used only for merging, and a colleague's copy. A Python script stands in for the game, so it needs no Unity, but macOS or Linux:

```sh
uv run python examples/acceptance-chain/create.py --output outputs/stall
```

It ends by printing the commit of the colleague, which goes into `--take`:

```sh
uv run grea workflow acceptance --project outputs/stall/merge --config outputs/stall/merge/acceptance.json --from outputs/stall/colleague --take 1a2b3c4 --message "Sell fans" --output outputs/runs/1
```

At the end it lists only what did not pass, with the commit and the package it was for. The same is in `report.md` in the output directory.

Now see it with one broken segment. With `--break` for the same example, the colleague commits once more and makes the drum too expensive to buy. The new commit is printed:

```sh
uv run python examples/acceptance-chain/create.py --output outputs/stall --break
uv run grea workflow acceptance --project outputs/stall/merge --config outputs/stall/merge/acceptance.json --from outputs/stall/colleague --take 5d6e7f8 --message "Raise the price of the drum" --output outputs/runs/2
```

This time the exit code is 1. Only `accept / drum` is listed, marked as newly broken because it passed in run 1.

The format of the list is [`acceptance-chain.schema.json`](../../schemas/acceptance-chain.schema.json); the example uses [`acceptance.json`](../../examples/acceptance-chain/Game/acceptance.json):

```json
{
  "contract": "grea-acceptance-chain/1",
  "generated": ["Content/*"],
  "steps": [
    {"id": "merge", "mergeGate": "gate.json", "advance": true},
    {"id": "content", "command": ["python3", "Tools/pack_content.py"], "mustSay": ["^packed \\d+"]},
    {"id": "package", "command": ["python3", "Tools/build.py"], "mustSay": ["^BUILD Succeeded"], "product": "Build/Stall.app"},
    {"id": "unit", "command": ["python3", "Tools/unit_tests.py"], "results": {"junit": "Logs/tests.xml"}, "onFailure": "go-on"},
    {"id": "accept", "suite": "QA/suite.json"}
  ]
}
```

- **Three kinds of steps**: `mergeGate` is the merge gate of the previous section, `command` is a command of the project, and `suite` is a manifest of `qa progression-suite`, which tests the package that an earlier `product` named.
- **Single results**: `results` reads an NUnit or JUnit file, or finds every segment in the output of the command with regular expressions. No test at all, a result file from before, or a named segment without a result count as failed.
- **After a failure**: a failed command stops the run, and the later steps are listed as not run. `"onFailure": "go-on"` lets them run all the same, which is the default for a suite.
- **The working tree stays clean**: name the files that steps rewrite in `generated`. The next run first sets them back to the commit and keeps what they held in its output directory. A step that changes any other file has failed.
- **Only some segments**: `--segment accept=kite`, repeatable; the step can be left out when only one step has segments. For a command, put `{segments}` into `command`.

A run often takes hours: add `--detach` to run it in the background, watch it with `run-status` and end it with `run-stop`. After it was stopped, or after a fix, continue it:

```sh
uv run grea workflow run-resume --run outputs/runs/2
```

- **After a fix**: make it in the working tree and commit only the source files you changed, not the ones in `generated`. In the example, set `drum` in `outputs/stall/merge/Rules/prices.json` back to 45 and run `git -C outputs/stall/merge commit -m "Lower the price" Rules/prices.json`.
- **After it was killed**: a command it started may still be running, and `run-resume` then refuses. End it with `run-stop` first. The segment that was cut off has not failed; it runs again when you continue. To try this with the example, set `STALL_SECONDS=20` before the run: every segment then takes 20 seconds longer, which leaves time to kill it. The process number is `process.pid` in `run-status`.

While the commit and the package are the same, finished steps and passed segments are not repeated. After a new commit everything runs again, because one result speaks for one commit only. Only one run at a time works in a tree; a later one waits for it.

Every test is compared with the last time it ran, and what is newly broken comes first. Earlier results are taken from runs of the same working tree that lie next to the output directory, so keep the runs together, like `outputs/runs/1` and `outputs/runs/2` above. Use `--previous` to compare with one certain run, and `--previous none` to compare with nothing.

On a machine that is too busy, segments that wait for a number of seconds are the first to fail, and nobody can tell a defect from a delay. Set a limit for the load in the list. The number depends on your machine; this one is only an example:

```json
{"machine": {"maxLoad": 25, "waitMinutes": 30, "whenBusy": "one-at-a-time", "rerunWaitMinutes": 120}}
```

- Before each step it waits until the one-minute load average is below the limit, for `waitMinutes` at most.
- If the machine is still busy, the step runs all the same, one segment at a time; `busyEnv` names the environment variables that make a command of the project do so. With `"whenBusy": "stop"` it stops and waits for a person, for the hours when somebody is watching.
- What failed on a busy machine is listed separately. It neither passed nor really failed. It runs once more after the load has fallen, the second result counts, and the report shows both. If the load never falls, nothing is repeated; do it later with `run-resume`.

When the list lies in the working tree, commit your change before you run it. To only try something, change a copy outside; the places in it still start at the working tree. For the example, set `maxLoad` to 1 and both numbers of minutes to 1, and run once more:

```sh
cp outputs/stall/merge/acceptance.json outputs/busy.json
uv run grea workflow acceptance --project outputs/stall/merge --config outputs/busy.json --output outputs/runs/3
```

Without `machine` the load is only written down. Windows has no such number.

All suites on a machine share one set of Player slots. While a suite of another working tree is running, the acceptance step waits in line and looks as if it stood still. It starts when its turn comes; there is nothing to do.

## Check code and text without Unity

After a change or a merge three commands tell within a minute whether something is obviously wrong. They only read files.

**Does it compile?** The code as it is now is compiled again with the same compiler and the settings Unity used the last time:

```sh
uv run grea project compile-check --project ./MyUnityProject
```

Unity must have opened the project once. For a copy that was never opened, name one that was with `--library`. With `--player` the settings of the last player build are used, which finds code that only compiles in the Editor. New assemblies and new packages cannot be judged: they are listed in `notChecked`, and the exit code is 1, not a pass. Assets are not imported and no test is run.

**Does it follow the rules?** The rules are the project's own; the format is [`style-check.schema.json`](../../schemas/style-check.schema.json):

```json
{
  "contract": "grea-style-check/1",
  "groups": [
    {"id": "client", "files": ["Assets/*.cs"], "tests": ["*/Tests/*"], "maxLine": 140, "maxFunction": 80, "oneStatementPerLine": true,
     "forbiddenUse": [{"files": ["Assets/Rules/*"], "pattern": "^UnityEngine", "reason": "规则代码不能用引擎"}],
     "allowed": {"long-function": 3}}
  ]
}
```

```sh
uv run grea code style-check --config style.json
```

Problems that were there before go into `allowed`; only more than that fails. When there are fewer, the report tells you to lower the number.

**Are the old names gone?** Write down the old and new names and the places to look at; the format is [`rename-check.schema.json`](../../schemas/rename-check.schema.json):

```json
{
  "contract": "grea-rename-check/1",
  "renamed": {"公会": "宗门"},
  "places": [{"id": "tables", "files": ["Config/*.json"]}, {"id": "pages", "files": ["Assets/*.prefab"]}, {"id": "code", "files": ["Assets/*.cs"]}]
}
```

```sh
uv run grea project rename-check --config names.json
```

It looks at the values in tables, the texts shown by Prefabs, changed instances included, and the strings in the code, not at comments. Text that is painted into a picture you have to look at yourself.

All three can go into the `checks` of the merge gate.

## Put a reference and your version side by side

When something looks wrong and nobody can say why, look at both at once. Pictures stand left and right:

```sh
uv run grea evidence side-by-side reference.png ours.png --output outputs/shop
```

Recordings are aligned at the second in which the same event begins. You get a strip of moments and a video in which both play together; this needs ffmpeg:

```sh
uv run grea evidence side-by-side reference.mp4 ours.mp4 --reference-at 12.4 --candidate-at 3.0 --seconds 2 --output outputs/strike
```

For many pages write a list and pass it with `--plan`; its format is [`side-by-side.schema.json`](../../schemas/side-by-side.schema.json). This list compares two designs that come with the repository:

```sh
uv run grea evidence side-by-side --plan examples/remake-design/对照.json --output outputs/compare
```

Open `index.html` in the output directory. A pair with a missing file or a recording that is too short is listed, and the exit code is 1. The command only puts things next to each other; it does not say which side is right.

## Check the sounds

A sound that is fine once can be unbearable every second. Start with the files: the command finds those that ring like a bell, are too loud, too quiet, clipped, empty or too long, or begin or end with a click. This uses Firefly Ferry, the sample game in this repository:

```sh
uv run grea qa sound-check --sounds examples/firefly-ferry/Project/Assets/Game/Content/Audio --output outputs/sounds
```

The built-in limits are only examples. Write down in your own rules which files are music, which sounds you listened to and want to keep, and how loud is too loud. The format is [`sound-rules.schema.json`](../../schemas/sound-rules.schema.json):

```sh
uv run grea qa sound-check --sounds examples/firefly-ferry/Project/Assets/Game/Content/Audio --rules examples/qa/sound-rules.json --output outputs/sounds-with-rules
```

Then check a recording of the game. A test Player that runs with `GREA_AUDIO_TRACE=<directory>` writes down when each sound starts. Give that folder to the same command with `--trace <directory>` to find sounds that start too often in a minute, come in a row or overlap. Sounds that are heard all the time are held to stricter limits and come first.

Open `index.html` in the output directory and listen to each one. The exit code is 1 when there is something to listen to. The command can only point at suspects; whether a sound is pleasant is for a person to decide. See [checking sounds](../../plugin/skills/grea-test/references/声音体检.md) (in Chinese).

## Check the cost of 3D scenes

What makes a 3D game slow is hard to see: shadows, triangles, the number of materials, and the memory that textures take. This command reads the project files without starting Unity and puts the numbers of every scene next to a budget:

```sh
uv run grea project scene-check --project ./MyUnityProject --platform Android --output outputs/scenes
```

Open `index.html` in the output directory (the page is in Chinese). For each kind of cost it says what it is, why it makes a phone hot or slow, and what usually helps. Whatever is over the budget is listed with the things it mostly comes from. The built-in budget is only an example. Write your own limits into a file; the format is [`scene-budget.schema.json`](../../schemas/scene-budget.schema.json):

```sh
uv run grea project scene-check --budget ./MyUnityProject/scene-budget.json --output outputs/scenes-with-budget
```

Every platform has limits of its own. What was over the budget before goes into `allowed`; it may shrink but not grow. Exit code 1 means that something is over the budget, so the command can be one of the [checks before a merge](#move-a-branch-only-when-every-check-passes). No game runs here, so there are no frame rates.

What the camera really sees has to be measured in a running game. Write a few places to look from into the budget and add `--scene-budget` to a test run. Every view is counted: triangles, draws, shadows and layers of see-through things, and how many frames are drawn while nobody touches the game:

```sh
uv run grea qa progression-suite --manifest suite.json --scene-budget ./MyUnityProject/scene-budget.json --output outputs/town-run
uv run grea project scene-check --budget ./MyUnityProject/scene-budget.json --measured outputs/town-run --output outputs/town
```

The report shows a picture of every view and a map of its layers: the more see-through things lie over each other, the redder it is, so the costly spot is easy to see. Numbers from a computer do not count as results for a phone. See [scene budgets](../../plugin/skills/grea-develop/references/3D场景体检和画面预算.md) (in Chinese) for how to choose the limits and the views.

## Bring a 3D scene from a web page into Unity

A scene built with three.js on a web page shows every change after a reload. When it is settled, two commands make a Unity scene of it. Once everything has loaded, the page has to set `window.greaScene = { THREE, scene, camera, renderer }`. All files that it uses belong in one folder:

```sh
uv run grea asset web-scene-read --site ./garden --output outputs/garden
uv run grea asset web-scene-import --read outputs/garden --project ./MyUnityProject --name Garden --unity-editor /path/to/Unity --output outputs/garden-import
```

The first command reads the meshes, places, textures, lights and material code in an invisible browser. It lists whatever would look different in Unity; change the page and read it again. The second one puts the scene into `Assets/WebScenes/Garden/` and takes pictures from the same places. Open `outputs/garden-import/compare/index.html`: the page is on the left, Unity on the right.

After a change to the page, run both again. The GUIDs of the assets stay the same, and files that somebody changed in Unity are not overwritten. Characters, points of light and post-processing are not brought along. See [building a 3D scene on a web page](../../plugin/skills/grea-develop/references/网页搭3D场景再搬进Unity.md) (in Chinese) for how to write the page and which materials work.

## Show samples at one address

Scenes, pictures, sounds and recordings go into the same gallery, which a phone can open too:

```sh
uv run grea evidence gallery-put --gallery ./gallery --id garden --title Garden --source ./garden --state look
uv run grea evidence gallery-serve --gallery ./gallery --network
uv run grea evidence gallery-list --gallery ./gallery
```

Whoever looks can accept or return a sample and write a sentence (the page is in Chinese). The verdict counts only for the version that was seen, and `gallery-list` names samples whose original has changed since. Use `--network` only in a network you trust: there is no encryption, and everybody who has the address can look.

## Bring files that Git ignores to another working copy

When pictures and models stay out of Git, a merge brings only the code. After merging the code, make a list on the receiving side first, then add `--apply` to copy:

```sh
uv run grea project hand-over --from ../town-copy --project . --path Assets/Art/Town --output ../town-list
uv run grea project hand-over --from ../town-copy --project . --path Assets/Art/Town --output ../town-files --apply
```

If the code is not merged yet, a GUID already belongs to another file, or a different file would be replaced, the command stops, gives the reason and changes nothing.

## Manage configuration tables

Write a schema that gives the type and range of each field; see [`shop.schema.json`](../../examples/config/shop.schema.json). Then check the data. Errors name the exact position. The sample data contains a wrong price on purpose:

```sh
uv run grea config schema-validate --schema examples/config/shop.schema.json --input examples/config/shop.json
```

Generate C# and Go types and reading code, so that both sides use the same definition:

```sh
uv run grea config schema-generate --schema examples/config/shop.schema.json --output outputs/shop-config
```

The generated C# needs Newtonsoft Json. For a project with `com.grea.framework`, add `--json framework`: it writes C# only, reads with the framework's own `Json` without Newtonsoft, and can also be used in battle rules outside Unity. That code checks names, types, enum values and integer widths; ranges and references are checked before packing by `schema-validate`. To check that every text ID and error code used in code is defined, use `grea config reference-audit`.

Firefly Ferry shows this in a complete game. Its nine tables share one [`game.schema.json`](../../examples/firefly-ferry/Project/Tools/Config/game.schema.json), and after a change one command checks all of them and the generated code:

```sh
uv run python examples/firefly-ferry/config.py --project outputs/my-ferry
```

## Replace UI artwork

Start with a list of the art in the project, where it is used and the order to replace it in:

```sh
uv run grea art inventory --project outputs/my-ferry --output outputs/art-list
uv run grea art library --inventory outputs/art-list --output outputs/art-library
```

- `art inventory` only reads files and does not start Unity. Open `outputs/art-list/index.html` to filter by batch, kind and feature. Pictures come with their size, transparent margin, nine-slice border, display size and the interfaces that use them. Spine skeletons come with their animation and event names. Sounds, fonts and particle effects are listed too. Files with the same content count as one item.
- **Batches**: replace shared parts first, then the pictures of each feature and the icon sets. The later shared parts change, the more accepted interfaces have to be done again.
- **Pictures loaded by name** have no reference. The list only gives clues from folder and file names, and a person has to confirm them. If config tables live outside the project, name their folder with `--configs` to find more clues.
- `--analysis analysis.json`, the result of `grea analyze scan-package`, compares the counts with the original package. Art that the project lacks does not appear in the list.
- `art library` records fingerprints of the original art. **Create it before you replace anything**; changed files are refused. It holds a 24×24 likeness of every original, so keep it in the game project's own private repository and do not publish it. The list folder contains small pictures of the originals and should stay local as well.

With the list and the library in place, replace the pictures in batches. This example turns the cup on the ranking button of Firefly Ferry into a medal. Its files are in [`examples/art`](../../examples/README.md) (Chinese), so you can run it as it is:

```sh
uv run grea art request --inventory outputs/art-list --item art-500b9596d668de69 --style examples/art/style.md --purposes examples/art/purposes.json --output outputs/icon-request
uv run python examples/art/draw.py --request outputs/icon-request --output outputs/icon-result
uv run grea art check --inventory outputs/art-list --library outputs/art-library --request outputs/icon-request --result outputs/icon-result --output outputs/icon-check
uv run grea art compare --check outputs/icon-check --contract examples/art/change-contract.json --output outputs/icon-compare
uv run grea art confirm --compare outputs/icon-compare --review review.json --output outputs/icon-confirmed
uv run grea art import --check outputs/icon-check --confirmed outputs/icon-confirmed --contract examples/art/change-contract.json --output outputs/icon-import
```

1. **`request` says what to draw**: size, visible area, nine-slice border, purpose and style. `--item` asks for one picture by its id in the list, `--interface` for everything a window uses, and `--batch` for a batch of the list. The request holds no original picture, file path or feature name, so you can hand it to an artist, a script or an image tool. To include the originals, you have to name the person who allowed it.
2. **Write a `result.json` for the finished pictures** that gives the source and licence of each one, then run `check`. In the example, `draw.py` takes the place of the artist and draws the medal. It refuses pictures of the wrong size, pictures without the transparency they need, panels with an empty middle, pictures without a source or licence, and originals. Each refusal comes with the reason. `art request --refused` asks for those pictures again.
3. **`compare` photographs the interfaces with the old and the new pictures** in a copy of the project, and includes other interfaces that share them. Open `index.html`, pass or return each interface, and export `review.json`. A person has to make these decisions.
4. **`confirm` records the decisions** for exactly the pictures that were seen. If a picture or the project file changes later, its confirmation no longer counts.
5. **`import` brings in confirmed pictures only**, through Unity, and puts everything back if something fails. To undo it, run `grea art rollback --import outputs/icon-import --output outputs/icon-rollback`; the file is then exactly what it was. To see the effect in a copy of the project first, skip the confirmation and use `--unconfirmed` instead of `--confirmed`.

Only PNG files imported as a single Sprite can be replaced; the others are listed. The screenshots are stills, so check animations and content that is filled in at run time in the game. The format of `result.json` and of the change contract is described in [reskinning and theme assets](../../plugin/skills/grea-develop/references/换皮美术与主题资源.md#从请求到导入).

Automated tests can show where pictures loaded by name are used. Run `grea qa progression-suite` with `--capture-windows`, then create the list again with `grea art inventory --shown <test output folder>`.

GREA does not create images and does not judge whether a licence is valid. To replace pictures from a mapping file of your own, use `grea ui theme-assets`.

## Test a game automatically

Tests simulate clicks inside the game, so they do not take your mouse or window focus. You need a Unity project that runs and uses uGUI. This has only been checked on macOS.

See what it looks like first. This command builds Firefly Ferry for background tests, opens its main windows with an empty account, plays by itself up to level ten, starts the game again and checks the save. It takes about seven minutes on an Apple M5 Pro. Pictures and the report are in `outputs/my-player`:

```sh
uv run grea workflow to-player --project outputs/my-ferry --output outputs/my-player --define FERRY_QA --prepare-method Ferry.EditorTools.FerryContentBuild.App --suite examples/qa/ferry-suite.json
```

To write a test from nothing, follow [Let it test itself](tutorial/05-let-it-test-itself.md) in the tutorial. For a project of your own, start with one command that runs a first test:

```sh
uv run grea workflow to-player --project outputs/my-ferry --output outputs/my-first-test --starter
```

It adds the step runner to a copy of the project, builds and starts it, sees which buttons the first screen has, writes a first step file and manifest, and runs them. The project itself is not changed; its interface has to use uGUI. The version of Firefly Ferry without a server takes about two minutes. The buttons named in the result are the names you can use in your next steps. Both files are in `outputs/my-first-test/first-suite`, and you can change them without building again:

```sh
uv run grea qa progression-suite --manifest outputs/my-first-test/first-suite/suite.json --output outputs/my-second-test
```

This first test only waits for the screen and takes a picture. It does not click anything. If your game shows no screen until its own server runs, write the manifest as described below. The steps from here:

1. **Write the steps.** Each step says which window to use, what to click and what should appear; see [`buy-item.json`](../../examples/qa/buy-item.json). Check the file first:

   ```sh
   uv run grea qa steps-check --scenarios examples/qa/buy-item.json
   ```

2. **Add the runner to your project.** Skip this while you only write ordinary steps: `workflow to-player` adds the runner to the copy if the project has none. You need it for extensions of your own, for example to check numbers in the account. Generate the scripts and copy the files from the output folder into the project, in an assembly that is only used for testing. For Firefly Ferry, `create.py --tests` has done this. If you build the game yourself and need screenshots in the background, also add the component from the second command. `workflow to-player` in the next step adds it for you.

   ```sh
   uv run grea qa steps-stage --project outputs/my-ferry --output outputs/steps --directory Assets/Tools/QA
   uv run grea qa viewport-stage --project outputs/my-ferry --output outputs/viewport
   ```

3. **Build and run.** List your cases in a manifest. Every case uses its own save data, and the game can be started again afterwards to check what was saved. Build and run with the `workflow to-player` command from the beginning of this section. It builds a copy of the project, so the project itself is not changed, runs the game for 30 seconds, reports a screenshot and the number of exceptions, and then runs the manifest. Without `--suite` it only checks that the game starts, not that it plays correctly. `--detach` runs it in the background as for [converting a project](#convert-a-cocos-package-to-unity). If the project has to pack its content before a build, name its static Editor method with `--prepare-method`. If your test code is only compiled with a scripting symbol, add it with `--define`. Do not release the test version.

   If only the steps or the manifest changed, you need not build again: set `runner.app` in the manifest to the `product.path` of the last result and run `grea qa progression-suite --manifest <manifest> --output <new folder>`.

   For a game without a server that keeps its save on the device, `runner.save` in the manifest names the save file instead of the server, the gateway and the database; see [`ferry-suite.json`](../../examples/qa/ferry-suite.json). Paths in the manifest may be relative to its own folder. `acceptance.py` of [Firefly Ferry](../../examples/firefly-ferry/README.md) (in Chinese) has larger examples with a real server and two devices.

   `--rerun` runs failed cases again and separates occasional failures from constant ones. `--workers` runs several games at the same time.

   You do not need a real platform SDK to test purchases, ads and login. If the project uses the framework's platform adapter, a `platform` section in a step can cancel a payment, let it time out or cut the network after it. See [`purchase.json`](../../examples/qa/purchase.json) for an example and [the platform SDK adapter](../../plugin/skills/grea-develop/references/平台SDK适配层.md) for the setup. [Firefly Ferry](../../examples/firefly-ferry/README.md) (in Chinese) shows how a complete game handles every way a payment or an ad can end.

   **Whether a player finds the way alone** is something steps do not show: they keep pressing when the guide has ended or a button is covered. With `walk` instead of `steps` the runner only does what a person can: touch nothing, press only what the guide points at, follow the red dots, or walk to every place an item is said to come from and see whether it arrives. It presses only what is visible, reachable and not covered, writes down what happened at which second, and takes a picture where it gets stuck. It also lists what the game claimed or bought without a press, and windows that keep coming back by themselves. The project decides how long is stuck and how often is too often; a limit it does not give is reported as not checked. The project has to tell the runner where the guide points and which dots are lit; see [walking like a player](../../plugin/skills/grea-test/references/游戏内步骤执行器.md#按玩家的走法走) (in Chinese).

4. **Read the results and judge the failures.** The results say how many cases were selected, executed and passed. A case that was named but not executed counts as failed. When you know the cause of a failure, record whether it was a real defect (`defect`), a false alarm (`false-alarm`) or a test that no longer matches the game (`outdated`). This is for a person to decide; the tool does not guess:

   ```sh
   uv run grea qa conclude --results outputs/my-second-test --case first --as false-alarm --reason "界面还没出来就去查" --log outputs/qa-conclusions.json
   uv run grea qa report --input outputs/my-second-test --conclusions outputs/qa-conclusions.json --output outputs/my-report
   ```

   The report lists the false alarms of each case in the last 30 days, and the failures nobody has judged yet. Keep the file with your project.

   `grea qa report` also combines several runs, `grea qa text-audit` finds untranslated IDs and placeholders, and `grea qa captures-compare` compares the screenshots of two runs, including changes in colour only.

Step files are described in [the in-game step runner](../../plugin/skills/grea-test/references/游戏内步骤执行器.md), and manifests in [automated Player tests](../../plugin/skills/grea-test/references/Player自动化验收与虚拟输入.md#按清单运行存档功能套件).

`--capture-windows` also takes a screenshot of every window and never changes a result. The game needs the current step runner for this: after upgrading GREA, update it with `qa steps-stage --replace` and build again.

`--screens` photographs every window on a plain phone, a phone with a notch and a tablet and puts the three pictures side by side. Red frames mark what the notch covers, texts that overlap or do not fit, backgrounds that stop before the edge, and buttons that cannot be tapped; open `screens/index.html` in the output folder. A person decides whether a marked place is a defect, and pages that could not be photographed are listed. Screen sizes and limits go into `runner.screens` of the manifest, see [three screens at once](../../plugin/skills/grea-test/references/Player自动化验收与虚拟输入.md#三种屏幕一次拍完).

A case can have several players: list them under `players` of the case in the manifest. Each is a program without a picture that speaks the game's protocol, and the suite connects all of them and the visible game to one server. A step can wait until another player has done something. If somebody was not seen, never came in or was lost on the way, the case fails and names that player. It can also check who owns what they did together and whether a player comes back as it was after losing its connection; what the server decided goes first. See [several players](../../plugin/skills/grea-test/references/Player自动化验收与虚拟输入.md#几个玩家一起验).

A check that finds nothing to look at returns `not_checked`, which is not a pass. For example, `text-audit` can only read the logs of step scenarios; if some cases have no text to check, it lists them.

## Simulate many battles

Run thousands of battles in seconds without opening Unity. Find out how often a given account state wins a given level, and which levels suddenly get harder. The battle rules have to be separate from the pictures, so their code does not refer to Unity. Try it with Firefly Ferry:

```sh
uv run grea qa battle-simulate --project outputs/my-ferry --spec Tools/Battle/battle.json --output outputs/battle
```

It fights 500 battles in each of 10 levels for 5 account states, 25,000 in all, in ten-odd seconds on an Apple M5 Pro.

Open `outputs/battle/index.html`. It shows one difficulty curve per account state with the range of each win rate, the length of battles, average gains and costs, and levels that are harder than both neighbours. Use `--profile` and `--level 15..20` for a part, and `--battles` for more battles. The result stands for the automatic play style, not for real players.

A battle follows from its seed and inputs, so it can be repeated exactly:

```sh
uv run grea qa battle-replay --project outputs/my-ferry --spec Tools/Battle/battle.json --record battle-0001.json
```

Battles lost in an automatic test leave a record with their seed, below `battles` in the output of the test. If the repeated battle is the same, the rules and numbers decided it, not the pictures or the timing. If it differs, the command names the first event that went another way.

To connect your own project, see [simulating and replaying battles](../../plugin/skills/grea-test/references/战斗批量模拟与重放.md). The tool repeats some battles as a check. If the rules use the system clock or system random numbers, it says that the result cannot be trusted. Battles match those played in both kinds of macOS Player. Phones have not been checked.

## Build a web version and check it

Build a Unity project as a plain web (WebGL) version to see whether it starts and how large it is. This is the first step towards a mini-game package. It needs Unity 6000.7.1f1 with the WebGL module. The check also needs Chrome, Edge or Chromium. Firefly Ferry is built from its offline project; the content updates of the online one are not adapted to the web:

```sh
uv run python examples/firefly-ferry/create.py --output outputs/ferry-single
uv run grea build release-build --project outputs/ferry-single --platform web --output outputs/web-1
uv run grea build release-smoke --build outputs/web-1
```

The build runs in a copy of the project, so your project is not changed. The first build imports every asset again, which is slow for a large project. Close Unity and add `--reuse-library` to start from the existing import results. The copy stays in `workspace` below the output directory. It can be large, so delete it when you no longer need it.

The check starts a separate browser in the background. It passes only when the game loads, reports no errors and shows a picture in the screenshots. **A successful Unity build may still not start**, so do not skip this step. The screenshots, the result and the page log are in `smoke/attempt-1` below the output directory, and every further run gets a new folder. Passing only shows that the web version starts. It does not show that the gameplay works, or that the game runs in WeChat, Douyin or on a phone.

Do not call `FileStream.Flush(true)` in a web version: Unity 6000.7 suspends that code and runs the next frame meanwhile, which can corrupt the memory; the crash that follows is different every time. The check says so when it happens. A project with a `com.grea.framework` older than 0.20.2 has this problem in its save store; replace the package with the new version. After writing a save, the new version lets the browser store it in its own database.

By default the enabled scenes of the build settings are built. If asset bundles or the entry scene have to be generated first, add `Release/release.json` to the project:

```json
{
  "contract": "grea-release-config/1",
  "scenes": ["Assets/Game/Scenes/Boot.unity"],
  "viewport": "750x1334",
  "contentBuild": "MyGame.Editor.ReleaseContent.Build",
  "extraInputs": ["Tools/Content"]
}
```

Only `contract` is required. `contentBuild` is a static method without parameters that runs before the build. `extraInputs` lists files it reads outside the three standard folders.

`release-manifest.json` records the source commit, tool versions, and the size and checksum of every file. It also lists raw and compressed bytes by category. Only code, data and scripts are compressed with Brotli for this figure. Other files count at their raw size. To find out whether two builds have the same content:

```sh
uv run grea build release-compare --left outputs/web-1 --right outputs/web-2
```

If they differ, the result lists the files, inputs and tool versions that differ.

### Check sizes

```sh
uv run grea build release-size --build outputs/web-1
```

- **Hard limits** are built in from the official WeChat mini-game documentation: 30M for the main package and all subpackages together, and 4M for the main package. The result names the documents and the date they were read. Over a hard limit the exit code is 1, and `problems` gives the excess, the largest file, and the largest asset in the data file with the scenes that use it.
- **A web build has no main package of its own**, so this item is `not_checked`. When you have made a WeChat mini-game package from it, add `--weixin-package <package>` to judge the main package and the whole package by that one. The package counts the page, scripts and code. By default the data file is served from a server; add `"startupData": "package"` to count it in the package.
- **The first download** is the page, scripts, code and data file. It excludes `StreamingAssets` and anything the game downloads after it starts. The platform sets no hard limit for it.
- **Asset attribution**: the build records every asset Unity packs into the data file. The result lists the 20 largest and why each one is included: the scenes that use it, the `Resources` folder or an asset there that references it, Unity's built-in assets, or a reference from other assets or settings. Asset sizes are uncompressed packed bytes, so do not add them to compressed file sizes.

A project can set its own targets in `Release/release.json`. A target stricter than the hard limit only gives a reminder (`warnings`) and never fails the check. A target looser than the hard limit has no effect:

```json
{
  "contract": "grea-release-config/1",
  "budget": {"main": "3.5MiB", "package": "20MiB", "startup": "10MiB"},
  "startupData": "remote",
  "remote": ["ServerData/WebGL"]
}
```

Give a target as a byte count or as a binary unit such as `512KiB` or `3.5MiB` (1 MiB = 1,048,576 bytes). `remote` lists the folders, relative to the project, where `contentBuild` writes content served from a server. Their files are counted separately. A changed target needs no new build: pass the new settings file with `--config`. The result is saved in `size/attempt-1` below the output directory. All sizes are compressed bytes and a local estimate; the platform's developer tools decide its package limits.

### Make a WeChat mini-game package

One command turns a Unity project into a WeChat mini-game package. It builds the game, converts it with WeChat's plugin, applies corrections, splits the package, measures it and checks it.

You need two things first. WeChat's Unity converter is third-party software and does not come with GREA. Download it and check out the registered commit:

```sh
git clone https://github.com/wechat-miniprogram/minigame-tuanjie-transform-sdk.git outputs/weixin-sdk
git -C outputs/weixin-sdk checkout 71c054b05ccde920898277fe9c8e8c2c5a3b8055
```

Then put the AppID of your mini-game into the environment variable `GREA_WEIXIN_APPID` and export, here with the sample project made above for the web version:

```sh
uv run grea build weixin-export --project outputs/ferry-single --sdk outputs/weixin-sdk --output outputs/ferry-weixin
```

- Open `outputs/ferry-weixin/minigame` in the WeChat DevTools. The command signs in nowhere, uploads nothing and makes no preview code.
- Your project is not changed and does not need the converter. Everything that is missing is listed at the start, not after the build.
- The corrections are only for the registered versions of Unity and the converter. With another version, or when one of them does not fit, the command stops instead of guessing.
- `outputs/ferry-weixin/weixin-export.json` records the versions, the corrections and the files of the package. Two exports of the same source on the same computer give the same document.
- When the project has `StreamingAssets`, write their download address into `weixin.cdn` of `Release/release.json`. The files for your server are then in the folder `cdn` of the output directory.

A passed check does not prove that the game starts. When you are signed in to the WeChat DevTools and their service port is on (Settings, Security), GREA can start it on this computer:

```sh
uv run grea build weixin-run --package outputs/ferry-weixin/minigame --output outputs/ferry-weixin-run
```

This checks whether the game starts, reports errors, or shows a black or stretched picture. With `--previous` it also compares the memory with an earlier version. Add `--like-iphone` to find black screens that only happen on iPhones. It uploads nothing, but it clears the compile cache of the DevTools. The simulator does not replace a phone, so still look at the game on phones yourself.

Saves are kept on the phone without a change to your game. To keep the interface clear of the buttons in the top right corner, use `UIHost` or `SafeScreen.Area` of the framework.

### Check and send a WeChat mini-game package

These three commands check a package, send it and prepare the review. The package can come from `weixin-export` or from WeChat's own plugin. `--package` is the folder with `game.json` that the WeChat DevTools open:

```sh
uv run grea build weixin-check --package <package>
uv run grea build weixin-send --package <package> --action upload --version 1.2.0 --description "Shop fix"
uv run grea build weixin-review --package <package> --version 1.2.0 --output outputs/review-1
```

- **`weixin-check`** only reads the package and finds what would waste an upload: a stripped program, a size over the limit, new syntax WeChat refuses, a render setting that leaves iPhones black, and test code or local addresses in a release package. The syntax check needs Node.js. What it cannot check is `not_run`, with exit code 3, and does not count as passed.
- **`weixin-send`** only lists what it would send unless you add `--execute`. With it, the command clears the caches of the DevTools, sends the package, and compares the size of each subpackage the platform received. The DevTools sometimes send an old package and still report success; this finds it. The command never submits a version for review and never releases one.
- **`weixin-review`** writes a list. It looks up what it can; for the rest, a person fills in who confirmed it and when in `answers.json`, and you run it again with `--answers`. An item nobody confirmed stays `not_run`.

Keep the real AppID in the environment variable `GREA_WEIXIN_APPID`. The commands compare it and never print it. A passed check does not prove that the game starts, so still look at it on phones. No real upload has been made with this command; its comparison was verified with a simulated command line tool.

### Check for original art that was not replaced

Before you release a project whose art was replaced, check the build against the fingerprints taken before the replacement:

```sh
uv run grea build release-art --build outputs/web-1 --library outputs/art-library --purpose release
```

It looks in three ways: pictures packed from unchanged original files, textures with identical pixels, and textures that look alike after compression, shrinking or atlas packing. The result names the original's path, its place in the build and the scenes that use it. Pictures side by side are in `art/attempt-1/index.html` below the output directory.

| Result | Meaning | Exit code |
| --- | --- | --- |
| `clean` | No original was found | 0 |
| `residue` | Originals remain (likeness of 0.85 or more, identical pixels or the original file) | 1 |
| `review` | Only pictures with a likeness of 0.70–0.85, which a person has to confirm | 1 with `--purpose release`; 0 and a reminder with `--purpose daily` |
| `not_checked` | Some textures or files could not be read; this does not mean there are no originals | 3 |

Builds made by Unity 6000.7 can be read. Files in a newer Unity format, damaged files and encrypted files cannot; they are listed in `notChecked`, and the result is then never `clean`.

Record confirmed pictures in a decisions file and pass it with `--decisions`. `original` alone means that this original may stay. With `picture` it means that this picture in the build is not that original. `files` lists files in unknown formats that hold no pictures:

```json
{
  "contract": "grea-art-decisions/1",
  "pictures": [{"original": "art-0123456789abcdef", "reason": "平台标志", "confirmedBy": "负责人"}],
  "files": [{"path": "StreamingAssets/*.dat", "reason": "关卡数据", "confirmedBy": "程序"}]
}
```

It finds forgotten originals, not disguised ones: recoloured, mirrored, cropped or repainted art can pass. Very small or nearly plain pictures are not compared by likeness. Once their file was saved again and compressed, they cannot be recognised; `notes` gives their number. Effect textures such as glows and sparks often resemble each other and make up most of the pictures to confirm. For now it checks pictures only, in web builds made by `release-build`.

## Build for Android and iOS

Unity 6000.7.1f1 needs the module of the platform. For Android, also select its SDK, NDK and OpenJDK. As with the web version, the build runs in a copy. `Release/release.json`, the recorded identity and `release-compare` work the same way.

```sh
uv run grea build release-build --project outputs/my-ferry --platform android --app-version 1.0.0 --build-number 1 --output outputs/ferry-apk
uv run grea build release-size --build outputs/ferry-apk
uv run grea build release-smoke --build outputs/ferry-apk --device emulator-5554
```

Before the first build, open the project once in Unity so that it writes `Packages/packages-lock.json`.

- **Package format**: the default is an APK that can be installed directly. Use `--package aab` for Google Play. Both are built with IL2CPP and contain only 64-bit code by default.
- **The application id and architectures** go in `Release/release.json`: `"applicationId": "com.studio.game"` and, if needed, `"androidArchitectures": ["arm64-v8a", "armeabi-v7a"]`. Every upload to a store needs a higher `--build-number`.
- **The start check** needs `--device`, with the name that `adb devices` lists. It installs the game, runs it for a while, takes screenshots and removes it. A crash, a script exception, a game that ends by itself or leaves the screen, and a black picture all fail. If the device already has the game, the check stops, so no saved game is lost.
- **The first build** downloads about 700 MB of Gradle dependencies. They are kept with the test key in `~/.grea/android` and reused.

### Signing and channel packages

A build is signed with a test key. Release signing is a separate step. The key is read only from environment variables and never appears in a command line, log or result:

```sh
export GREA_ANDROID_KEYSTORE=/path/to/release.jks
export GREA_ANDROID_KEY_ALIAS=game
read -s GREA_ANDROID_KEYSTORE_PASSWORD && export GREA_ANDROID_KEYSTORE_PASSWORD
uv run grea build release-package --build outputs/ferry-apk --output outputs/ferry-signed --channel store-a --channel store-b
```

Without a release key at hand, try it with the test key; the three variables above are not needed:

```sh
uv run grea build release-package --build outputs/ferry-apk --output outputs/ferry-test-signed --test-signing --channel store-a --channel store-b
```

Set `GREA_ANDROID_KEY_PASSWORD` too if the key has its own password. Every channel gets one package with the same code and assets plus one small file. The game reads `channel` from `Application.streamingAssetsPath + "/grea-channel.json"` with `UnityWebRequest`. Without `--channel` the build is only signed. Development builds and Unity's default application id are refused for release signing. `release-package.json` records the version, the certificate fingerprint and the checksum of every package.

### Sizes and crash stacks

For Android, `release-size` checks the Google Play limits: 100 MB for an APK, and for an AAB 500 MB for the base module and 4 GB for everything installed at first. AAB sizes are the download sizes that bundletool estimates. The limits of other stores are not built in, so set your own target with `budget.package`.

The symbols that make a crash stack readable are in `symbols/` below the output directory, not in the package. The build has already checked that they match the code in the package. **Keep this file for every version you release.** Unpack it and pass an address from the stack to `llvm-symbolizer` from Unity's NDK to get the function name:

```sh
llvm-symbolizer --obj=arm64-v8a/libil2cpp.so.sym 0x197f148
```

### iOS

```sh
uv run grea build release-build --project outputs/my-ferry --platform ios --app-version 1.0.0 --build-number 1 --output outputs/ferry-ios
```

The result is the Xcode project in `player/xcode`. Signing, archiving and exporting the app are done in Xcode. GREA does not support them yet, and it has not been verified that the project compiles in Xcode. Xcode creates the crash symbols when it archives the app.

### Repeated builds

Repeated builds on the same machine with the same output path contain the same game code and assets, but a few engine files differ every time: `libswappywrapper.so` on Android and Burst's static library on iOS. With another output path, the build IDs of the native libraries differ too. `release-compare` lists the files. Unity rewrites some settings when it opens a project for the first time after an upgrade, so open and save the project once before you compare.

## Update the assets of a released game

Update what a game downloads without releasing a new app: give it to a few players first, then to more, and take it back with one command if something is wrong. Packing, downloading and caching stay with the game's own asset system (YooAsset in projects made by GREA). These commands manage versions and who gets them.

```sh
uv run grea build content-publish --store outputs/ferry-content --build outputs/ferry-apk --source outputs/ferry-apk/workspace/Bundles/Android/Ferry/1.0.0 --version 1.0.0
uv run grea build content-rollout --store outputs/ferry-content --platform android --channel stable --version 1.0.0 --percent 100
uv run grea build content-publish --store outputs/ferry-content --build outputs/ferry-apk --source outputs/my-ferry/Bundles/Android/Ferry/1.0.1 --project outputs/my-ferry --version 1.0.1
uv run grea build content-diff --store outputs/ferry-content --platform android --from 1.0.0 --to 1.0.1
uv run grea build content-rollout --store outputs/ferry-content --platform android --channel stable --version 1.0.1 --percent 5
uv run grea build content-rollout --store outputs/ferry-content --platform android --channel stable --version 1.0.1 --percent 100
uv run grea build content-rollback --store outputs/ferry-content --platform android --channel stable --reason "typo on the main screen"
uv run grea build content-status --store outputs/ferry-content --verify
```

The first two publish the content that the package carries, as the first version. Before the third, change the content in Unity and pack it as 1.0.1. How to do that, and how to see the result on a phone, is in [Update without a new package](tutorial/09-update-content.md) in the tutorial.

- **The content store** (`--store`) is a plain folder. Copy it as it is to a static server or CDN. A published version never changes, and every file is stored once.
- **Compatibility**: `--build` is the build directory of the released app. Publishing checks the engine version and compares the project's code with the app's. It refuses different code, because the assets would refer to scripts the app does not have. Only apps with a build number between `--min-build` and `--max-build` get the version.
- **Share**: `--percent` takes 0.01 to 100. When you raise it, everyone who already has the version keeps it. 100 makes it the current version. The first version of a channel has to take 100.
- **Rollback** stops the version on its way, or else returns to the last current version. `--to` names another one. A version that was taken back cannot be handed out again, so publish the correction under a new version. Players change back at their next start.
- **Upload order**: `files/` and `releases/` first, `channels/` last. The CDN must not cache the files in `channels/`. It can keep all others for a long time.
- `content-diff` shows how much players download between two versions, and `--archive` packs those files into one ZIP. `content-status --verify` shows every channel and checks every file.

In the game, `ContentRollout` from the Unity framework package decides which version to use. See [the framework's description](../../tools/unity/framework/packages/com.grea.framework/README.md). If a new version keeps the game from starting several times in a row, the game returns to the last version that worked. With YooAsset, set `CopyBuiltinPackageManifest` on the built-in file system; without it, the first start after installation fails when there is no network. A complete rehearsal with a small project is [here](../../tools/unity/fixtures/content-rollout/README.md).

Only Android and iOS apps are supported, and iOS has not been checked on a device. Code updates are not part of this.

## Check and package deliveries

Compare file names, sizes and SHA-256 checksums of two folders to confirm that you deliver what you tested:

```sh
cp -R outputs/ferry-apk/player outputs/ferry-delivery
uv run grea build verify-payload-tree outputs/ferry-apk/player outputs/ferry-delivery
```

It returns `ok` when the folders are identical, or `partial` with a list of differences.

`grea build package-windows-portable` turns a finished Windows build into a single EXE. You have to install NSIS and 7-Zip.

GREA cannot build WeChat or Douyin mini-game packages; it can only check and send a finished WeChat package. For iOS it only creates the Xcode project; you sign and package it yourself. Submitting to any store is also up to you.

## Set up a Go server

To see the server of a complete game first, run the one of Firefly Ferry, with sign-in, cloud saves, orders and a ranking. It needs [Go](https://go.dev/dl/) 1.26; the tutorial explains it in [Go online](tutorial/07-go-online.md):

```sh
uv run python examples/firefly-ferry/serve.py --project outputs/my-ferry
```

To start your own, create a small server that runs, with the framework, an example module and tests:

```sh
uv run grea server server-go-project --output outputs/my-server --game demo --module example.com/demo
```

The same code can run as a local service shipped with the client, as a single process or as several distributed processes. Start it as a local service first. Run this in the new folder; both paths must be absolute:

```sh
mkdir -p data
go build -o bin/server ./cmd/server
./bin/server companion -bundle "$PWD/configs/local" -data "$PWD/data"
```

The server is running when a line starting with `GREA_SERVER_READY` appears. The other two forms need MySQL and Redis; see the `README.md` in the new folder.

The framework is an ordinary Go module, pinned in `go.mod`. To check the reference, or to move to the version this GREA carries (no network access needed):

```sh
uv run grea server framework-check --project outputs/my-server
uv run grea server framework-sync --project outputs/my-server
```

Servers created with GREA 2.1 or earlier keep the framework in `third_party/`. The same `framework-sync` command migrates them to the direct reference. If the copy was edited, it refuses and leaves the project unchanged.

The server owns the orders: the client creates one, the channel's callback or a query confirms the payment, and then the server delivers the goods. An order without a conclusion expires after 24 hours and is checked every 30 seconds by default. Both can be changed in the configuration:

```json
"billing": {"provider": {"type": "sandbox", "keyFile": "sandbox.key"}, "expireAfter": "24h", "reconcileEvery": "30s"}
```

### Deploy to a server

Create the settings once, review them, then build the package. It needs Docker; add `--pull` to download the pinned MySQL and Redis images when they are missing:

```sh
uv run grea server release-init --project outputs/my-server --package ./cmd/server
uv run grea server release-pack --project outputs/my-server --settings outputs/my-server/release/release.json --version 1.0.0 --out outputs/server-1.0.0
```

Copy the `.tar` to a Linux server with Docker, unpack it and follow the `README.md` inside (in Chinese). It needs neither root nor network access. The one script `ops.py` installs, upgrades, rolls back, backs up, restores and resets:

- An upgrade makes a backup first. When the new version does not start, the old version and its saves return by themselves, with the reason.
- Restoring, resetting and rolling back with the saves happen only after you type a given phrase, and make a backup first.
- A missing key, a full disk, a damaged package or a damaged backup is refused before the server stops.
- After a power cut in the middle, `ops.py recover` goes back.
- Once the server is live, `ops.py admin` looks players up, makes up for losses, announces, disconnects, bans and checks the ledger.
- To see when real players reach a step and where they stop, export with `ops.py admin progress` and compare with your targets by `grea server calibrate`; see [calibrating with real progress](../../plugin/skills/grea-release/references/真实进度校准.md) (Chinese).

Before each upgrade, make the package of the new version and rehearse on your machine with the old and the new one. `--play` names a program of your project that stands for the players; without it only the database tables are compared and the result is incomplete:

```sh
uv run grea server release-pack --project outputs/my-server --settings outputs/my-server/release/release.json --version 1.1.0 --out outputs/server-1.1.0
uv run grea server release-rehearse --old outputs/server-1.0.0/demo-1.0.0-linux-amd64.tar --new outputs/server-1.1.0/demo-1.1.0-linux-amd64.tar --play "./player" --out outputs/rehearsal
```

The packages must be for the processor of this machine: on Apple silicon build them once more with `--architecture arm64`. The settings, the program for the players and the checklist are described in [server releases and rehearsals](../../plugin/skills/grea-release/references/服务端正式部署与升级演练.md).

**Known limits**: the whole flow ran in Docker on macOS and with a separate Docker inside a Linux container (arm64), where the whole Docker engine was also killed and recovered. It has not run on a real Linux server, and of the `amd64` package only the images were checked. Load balancer, public certificate, `crontab` and copying backups were not rehearsed. Only the single-process form is supported.

### Example and references

[Firefly Ferry](../../examples/firefly-ferry/README.md) (in Chinese) is a complete example with login, cloud saves, orders and a ranking. The built-in `sandbox` is for development only, and there is no real channel yet. An order paid twice is delivered once, and the extra payment is recorded as due for a refund. A payment whose amount or currency differs from the order is not delivered and is recorded the same way. The rules are in [orders and payment callbacks](../../plugin/skills/grea-develop/references/服务器命令事务与回执.md#订单与支付回调).

Read [the Go server framework](../../plugin/skills/grea-develop/references/Go服务端六服框架.md) for development, and the [framework README](../../tools/server-go/framework/README.md) for its source code.

## Use with Codex or Claude

After you [install the plugin](installation.md#install-the-plugin), say what you want and the agent chooses a skill. You can also name one:

| Skill | Used for |
| --- | --- |
| `grea` | General entry, when you are not sure which one to use |
| `grea-analyze` | Studying gameplay and systems, estimating cost and feasibility |
| `grea-recover` | Recovering assets and code from a package |
| `grea-develop` | Changing Unity projects, configuration, artwork and servers |
| `grea-test` | Writing and running automated tests |
| `grea-release` | Checking and packaging deliveries |
| `grea-remake` | Carrying a recovered or existing game through to a new released version: what each step must deliver and what you decide first, with a design standard for interfaces and art |

It helps to say where the input is, where the result should go and which files must not change. For example:

> Convert `~/games/my-cocos-package` to a Unity project in `~/games/my-unity`. Do not change the original folder. When you are done, list what was not converted.
