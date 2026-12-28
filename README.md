# GREA

English | [简体中文](README.zh-CN.md) | [Documentation site](https://konanw.github.io/GREA/en/)

GREA turns game packages you have the right to use into Unity projects you can keep developing, and provides tools for the development, testing and release work that follows. It is for developers who need to move a game to another engine, rebuild a lost project or take over an old one. Use it from the command line, or as a plugin for Codex or Claude.

![The original game on the left, the recovered project on the right](docs/images/recovered-home.jpg)

*Left: the original game. Right: the Unity project recovered from nothing but its package. The buttons on the right show label keys, because code fills in these texts while the game runs, and the code cannot be recovered. [Recover a package](docs/en/topics/recover-a-package.md) has the steps and compares every item. The game is the sample in this repository, with self-made artwork.*

## Quick start

You need Git, [uv](https://docs.astral.sh/uv/getting-started/installation/) and Unity 6000.7.1f1. uv prepares Python and the dependencies. Unity is found automatically in its default location.

```sh
git clone https://github.com/konanw/GREA.git
cd GREA
uv run grea system version
uv run grea workflow to-project --source examples/cocos-shop --output outputs/shop
```

The second `grea` command turns the example into a Unity project that opens: it identifies the source, converts it, starts Unity for the import and checks the result. This takes about half a minute. On success `status` is `ok`, the exit code is 0 and `product.path` is the project folder. Open it in Unity, then open `Assets/Game/Content/Prefabs/Shop/Shop.prefab` to see the converted shop window. `outputs/shop/report.md` lists the result of each step and the remaining work (in Chinese).

Continue after an interruption or a failure. Finished steps are not repeated:

```sh
uv run grea workflow run-resume --run outputs/shop
```

Without Unity you can run only the conversion, which gives you images, fonts and import data, and import them later:

```sh
uv run grea workflow to-project --source examples/cocos-shop --output outputs/shop-files --stop-after convert
```

## Build a game with GREA

![The main screen, the dock and a battle of Firefly Ferry](docs/images/tutorial/game-en.jpg)

*Firefly Ferry, the sample game in this repository, in Unity.*

GREA also has a framework and tools for making games: windows, saves, tables, battle simulation, automatic tests, one interface for payments and advertisements, a Go server, builds, and content updates without a new package. [Firefly Ferry](examples/firefly-ferry/README.md) (Chinese) uses them in a complete small game for portrait screens that works offline and online. Make the project, open it in Unity and run the scene `Assets/Game/Scenes/Main.unity`:

```sh
uv run python examples/firefly-ferry/create.py --output outputs/firefly-ferry
```

**Changing an existing game** has its own skill, `grea-remake`. It leads from the first decision to the release, and comes with a design standard for interfaces and art. Below is one page designed again by that standard; the first picture is the game as it is now, and no new artwork was made. [Both example pages](examples/remake-design/README.md) come with the filled-in design table (Chinese):

![The market page before and after](examples/remake-design/集市.jpg)

The [tutorial](docs/en/tutorial.md) changes it in nine chapters, from editing a table to updating released content. The sample game is only in the source repository, not in the plugin package. Its sounds are not covered by the MIT license; see [the notes of the sample](examples/firefly-ferry/README.md#素材) (Chinese).

## What it does

These examples use files from this repository. You can run them after the quick start.

**Analyze**: list what a package or project contains, with the size and checksum of every file. It only reads; it never runs the code inside.

```sh
uv run grea analyze inspect-target --path examples/cocos-shop
```

**Recover**: take images, fonts, UI, animations, configuration and code out of a published Cocos or Unity package and build a new Unity project. This is the conversion and import in the quick start. The original package is not changed.

**Develop**: check configuration tables and generate C# and Go code that reads them. There are also tools for UI changes, asset repairs, reskinning and a Go game server framework. The example table contains one wrong price on purpose; this command reports it at `/items/1/price`.

```sh
uv run grea config schema-validate --schema examples/config/shop.schema.json --input examples/config/shop.json
```

**Test**: describe clicks and checks in JSON and run them inside the game in the background, without using your mouse. This command checks that the steps are written correctly. Running them needs your own game build.

```sh
uv run grea qa steps-check --scenarios examples/qa/buy-item.json
```

**Release**: confirm that the files you deliver are the files you tested, or make a portable Windows package. Here the command confirms that the conversion did not change its input.

```sh
uv run grea build verify-payload-tree examples/cocos-shop outputs/shop/steps/02-convert/attempt-1/output/InputTree/source
```

Run `uv run grea commands` to list the common commands by task (with short descriptions in Chinese), add `--all` to list every command, or run `uv run grea commands source convert` to see the options of one command.

## Supported sources

| Source | Current support |
| --- | --- |
| Cocos Creator 2.4 | Published packages and projects; real games converted from 2.4.7 to 2.4.18 |
| Cocos Creator 3.x | Published packages; real games converted from 3.4.1, 3.7.3 and 3.8.2 to 3.8.8 |
| FairyGUI | Interface packages of version 1 to 7, converted to uGUI; checked with real sources of version 6 and 7 |
| Unity | AssetBundles and other asset files; samples came from Unity 2021.3, 6000.6 and 6000.7; assets are exported with AssetRipper |
| Unity and Tuanjie mini games for WeChat | Main package, subpackages and download cache; recovers assets, interface and script fields, not the game logic; checked with real sources of Unity 2021.2, 2021.3, 2022.3 and Tuanjie 2022.3 |
| Unity IL2CPP code | ARM64 and WebAssembly; only v29 metadata; samples came from Unity 2021.3 |
| WeChat mini-game packages, APK, XAPK | Unpacked, then handled by the engine found inside |
| Egret | Some asset formats only |

Unity is the only output. Results are checked with 6000.7.1f1.

## What it cannot do

- **It cannot restore the original project.** Published packages have no comments, incomplete names and no editor settings. You have to review and edit the result.
- **It cannot recover a server.** Server code and data are not in the client package.
- **It does not build WeChat or Douyin mini-games.** Progress: [#7](https://github.com/konanw/GREA/issues/7). It builds APK and AAB files for Android; for iOS it only creates the Xcode project, and you sign and package it yourself. Progress: [#13](https://github.com/konanw/GREA/issues/13).
- **It has no platform SDKs for login, payment or ads.** Progress: [#9](https://github.com/konanw/GREA/issues/9).
- **It does not include Unity or the Spine runtime.** Install them yourself and follow their licenses.

## Known limits

- Results can differ a lot between games. ARM64 code recovery covered 94.73% of the methods in one test package; the number only describes that sample.
- Regression on complete projects has only been done on macOS. Linux and Windows run the automated tests, but not complete projects.
- Only Unity 6000.7.1f1 is supported. For a project saved with 6000.6, GREA stops and offers two ways on: keep using GREA 2.2.x, or copy the project and upgrade the copy to 6000.7.1f1. An upgraded project cannot be opened with 6000.6 again.
- Assets built with Unity 6000.6 and 6000.7 have only been checked with small self-made projects. AssetRipper 2.0.0 cannot read the file formats of these versions, so conversion gives it a copy in the older format.
- After a Cocos project is imported into Unity, GREA checks it item by item and groups what fails by cause, with what to do. Most real games still have content that is not converted, usually particles, motion streaks and images that the package does not contain; see [Reading the result of the check](docs/en/guide.md#reading-the-result-of-the-check).
- Text that uses a system font is not converted by default. You have to choose a font.
- After a Creator 3.x project is converted, windows at the edges of the screen may be moved by half a screen. Removing the `NativeRectConstraints` component from the canvas of the scene avoids it.
- In Creator 3.x projects, the import into Unity may stop when the root node of a nested Prefab only blocks touches and has no image, which is common in popups. Adding an image to the root node, or moving the blocking component to a child node, avoids it.
- One converted Cocos 2.4.11 mini game can be played on macOS from its start to the settlement; see [Running the original scripts](docs/en/guide.md#running-the-original-scripts). The gameplay of 3.x games and the playback of Spine animations have not been checked item by item.

## Use with Codex or Claude

1. Download `grea-plugin.zip` from [Releases](https://github.com/konanw/GREA/releases), unzip it and open the `grea` folder.
2. Prepare the runtime. This downloads AssetRipper and other tools from their official sources.

   ```sh
   uv run --no-project --python 3.12 python launch.py install
   ```

3. Register the plugin with one of the two clients.

   ```sh
   codex plugin marketplace add .
   codex plugin add grea@grea-local
   ```

   ```sh
   claude plugin marketplace add ./
   claude plugin install grea@grea-local
   ```

4. Open a new session and say what you want, for example "Convert this Cocos package to a Unity project and tell me what is still missing."

## Permission to use content

Use GREA only with games and assets that you own or that the rights holder has allowed you to use. GREA's open-source license gives no rights to any game content, and does not replace the licenses of Unity, Spine or other third-party software.

## Documentation and feedback

- [User guide](docs/en/guide.md): steps for each task
- [Topics](docs/en/topics/README.md): 16 articles on reasons and trade-offs, such as verifying a conversion, testing, tuning difficulty and updating content
- [Tutorial](docs/en/tutorial.md): with Firefly Ferry from editing a table to updating released content
- [Installation and platforms](docs/en/installation.md): plugin, offline use, external tools
- [Troubleshooting](docs/en/troubleshooting.md): common errors and what to do
- [Interface and results](docs/接口与证据说明.md) (Chinese): for scripts and other programs
- [Roadmap](docs/路线图.md) (Chinese) and [task list](https://github.com/konanw/GREA/issues/1)
- [Contributing](CONTRIBUTING.md)
- [Issues](https://github.com/konanw/GREA/issues): remove accounts, credentials and game content before you post

The code is released under the [MIT](LICENSE) license. Third-party components are listed in [THIRD_PARTY.md](THIRD_PARTY.md) (Chinese).
