# GREA

English | [简体中文](README.zh-CN.md)

GREA turns game packages you have the right to use into Unity projects you can keep developing, and provides tools for the development, testing and release work that follows. It is for developers who need to move a game to another engine, rebuild a lost project or take over an old one. Use it from the command line, or as a plugin for Codex or Claude.

![Converted example](docs/images/cocos-shop-unity.png)

*The Cocos example in this repository, [`examples/cocos-shop`](examples/README.md) (notes in Chinese), converted and rendered in Unity. All artwork is self-made.*

## Quick start

You need Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv prepares Python and the dependencies. Unity is not needed for this step.

```sh
git clone https://github.com/konanw/GREA.git
cd GREA
uv run grea system version
uv run grea source convert --source examples/cocos-shop --target unity6 --out outputs/shop
```

The second `grea` command converts the example into a Unity project in `outputs/shop/UnityProject`. It now contains images, fonts and import data, but Unity still has to create the UI: open the project with Unity 6000.6.2f1 and choose **Tools > GreaRecovery > Import Candidate** from the menu. When it finishes, open `Assets/Game/Content/Prefabs/Shop/Shop.prefab` to see the UI in the picture above.

The command returns `"status": "partial"` and exit code 1. This is the normal result: `"completed": true` means that the conversion finished, and `partial` means that some content still has to be imported or checked.

You can also add `--native` and let the command start Unity and run the import. On macOS:

```sh
uv run grea source convert --source examples/cocos-shop --target unity6 --out outputs/shop-source --native --native-out outputs/shop-project --unity-editor /Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/MacOS/Unity
```

The imported project is in `outputs/shop-project/UnityProject/UnityProject`.

## What it does

These examples use files from this repository. You can run them after the quick start.

**Analyze**: list what a package or project contains, with the size and checksum of every file. It only reads; it never runs the code inside.

```sh
uv run grea research inspect-target --path examples/cocos-shop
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
uv run grea build verify-payload-tree examples/cocos-shop outputs/shop/InputTree/source
```

Run `uv run grea commands` to list all modules (their short descriptions are in Chinese), or `uv run grea commands source convert` to see the options of one command.

## Supported sources

| Source | Current support |
| --- | --- |
| Cocos Creator 2.4 | Published packages and projects; checked with 2.4.11 and 2.4.15 |
| Cocos Creator 3.x | Published packages; checked with 3.4.1 and 3.8.7 |
| Unity | AssetBundles and other asset files; samples came from Unity 2021.3; assets are exported with AssetRipper |
| Unity IL2CPP code | ARM64 and WebAssembly; only v29 metadata; samples came from Unity 2021.3 |
| WeChat mini-game packages, APK, XAPK | Unpacked, then handled by the engine found inside |
| Egret | Some asset formats only |

Unity is the only output. Results are checked with 6000.6.2f1.

## What it cannot do

- **It cannot restore the original project.** Published packages have no comments, incomplete names and no editor settings. You have to review and edit the result.
- **It cannot recover a server.** Server code and data are not in the client package.
- **It does not build mini-games, Android or iOS packages.** Build them in Unity yourself for now. Progress: [#7](https://github.com/konanw/GREA/issues/7) and [#13](https://github.com/konanw/GREA/issues/13).
- **It has no platform SDKs for login, payment or ads.** Progress: [#9](https://github.com/konanw/GREA/issues/9).
- **It does not include Unity or the Spine runtime.** Install them yourself and follow their licenses.

## Known limits

- Results can differ a lot between games. ARM64 code recovery covered 94.73% of the methods in one test package; the number only describes that sample.
- Regression on complete projects has only been done on macOS. Linux and Windows run the automated tests, but not complete projects.
- AssetBundles built with Unity 6000.6 cannot be read yet.
- Text that uses a system font is not converted by default. You have to choose a font.
- The playback of converted Spine animations, and clicking and scrolling in converted controls, have not been checked item by item.
- Conversion and import often return `partial` even when they finish. See [#4](https://github.com/konanw/GREA/issues/4).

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
- [Installation and platforms](docs/en/installation.md): plugin, offline use, external tools
- [Troubleshooting](docs/en/troubleshooting.md): common errors and what to do
- [Interface and results](docs/接口与证据说明.md) (Chinese): for scripts and other programs
- [Roadmap](docs/路线图.md) (Chinese) and [task list](https://github.com/konanw/GREA/issues/1)
- [Contributing](CONTRIBUTING.md)
- [Issues](https://github.com/konanw/GREA/issues): remove accounts, credentials and game content before you post

The code is released under the [MIT](LICENSE) license. Third-party components are listed in [THIRD_PARTY.md](THIRD_PARTY.md) (Chinese).
