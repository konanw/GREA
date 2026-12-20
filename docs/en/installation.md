# Installation and platforms

English | [简体中文](../安装与平台.md)

There are two ways to use GREA. You can use both.

- **Run from source**: for the command line, for a first try and for contributing.
- **Install the plugin**: for Codex or Claude.

Both need [uv](https://docs.astral.sh/uv/getting-started/installation/), which prepares Python. Running from source also needs Git.

## Run from source

```sh
git clone https://github.com/konanw/GREA.git
cd GREA
uv run grea system version
```

The first run downloads about 60 MB of Python packages. Before you convert Cocos packages, also install the optional packages. They contain the ASTC texture decoder and UnityPy:

```sh
uv sync --frozen --extra unity-visuals
```

To update, pull the new code and run any command again.

## Install the plugin

1. Download `grea-plugin.zip` and `SHA256SUMS` from [Releases](https://github.com/konanw/GREA/releases), check the checksum and unzip the file. macOS, Linux and Windows use the same file.
2. In the `grea` folder, prepare the runtime and install UnityPy, AssetRipper, Cpp2IL and the Unity CLI. Each tool is downloaded from its official source.

   ```sh
   uv run --no-project --python 3.12 python launch.py install
   uv run --no-project --python 3.12 python launch.py system version
   ```

3. Register the plugin with your client. Codex:

   ```sh
   codex plugin marketplace add .
   codex plugin add grea@grea-local
   ```

   Claude:

   ```sh
   claude plugin marketplace add ./
   claude plugin install grea@grea-local
   ```

4. Open a new session.

**To upgrade**, unzip the new version, register it again from the new folder and open a new session. If Codex says that `grea-local` is already registered from another folder, remove the old entry first:

```sh
codex plugin marketplace remove grea-local
codex plugin marketplace add .
codex plugin add grea@grea-local
codex plugin list --marketplace grea-local --json
```

The last command shows which version is enabled. When you upgrade from 2.0.0, also remove the old `grea-research` skill. Its new name is `grea-analyze`.

**Registering the MCP server by hand** is not needed when you install the plugin. For other clients, follow [`plugin/.mcp.json`](../../plugin/.mcp.json), replace `./launch.py` with an absolute path and set the tool timeout to 3700 seconds. A shorter timeout stops long tasks.

## External tools

Some features need other programs. GREA downloads a fixed version when a feature first needs it and checks its checksum. You can also install tools in advance:

```sh
uv run grea install assetripper cpp2il
```

To see which tools are ready:

```sh
uv run grea system doctor
```

A missing tool is shown as `unavailable` and only affects the features that use it. The full list is in [external tools and dependencies](../../plugin/skills/grea/references/外部工具与第三方依赖.md) (Chinese).

Install these yourself and follow their licenses:

| Software | Used for |
| --- | --- |
| Unity 6000.7.1f1 | Importing converted projects and building games |
| Spine runtime 4.3 | Playing Spine animations. Put the folder of the runtime in the `GREA_SPINE43_RUNTIME` environment variable; the required layout is described under `GREA_SPINE43_RUNTIME` in [Cocos to Unity mapping](../../plugin/skills/grea-recover/references/Cocos到Unity映射.md) (Chinese) |
| Cocos Creator | Its type declarations, for code analysis of some Cocos sources |

GREA supports Unity 6000.7.1f1 only. After upgrading from GREA 2.2.x, which supported 6000.6, saved intermediate recovery results are computed again; a project saved with 6000.6 has to be upgraded to 6000.7.1f1 in a copy first, and the upgrade cannot be undone.

To use a tool you installed yourself, write a configuration file like [`providers.example.json`](../../providers.example.json) and put its path in the `GREA_PROVIDERS` environment variable.

## Download location and offline use

Dependencies and tools are stored in `~/.grea`. Set the `GREA_TOOLS_HOME` environment variable to another absolute path to change this. Deleting the folder does not affect your projects; files are downloaded again when needed. The Gradle dependencies of Android builds and the test signing key are kept here too (`android`). After deleting them a new test key is created, and packages installed with the old test key must be removed before they can be updated.

| Folder | Content |
| --- | --- |
| `environments/` | Python environments of the plugin |
| `downloads/` | Downloads with a verified checksum |
| `tools/` | Installed tools |

For offline use, finish the installation while you are online, then set `GREA_OFFLINE=1` and `UV_OFFLINE=1`. A missing tool then gives an error instead of a download.

Some commands, such as `source convert`, also have an `--offline` option. It only stops that conversion from downloading game assets. It does not affect tool downloads.

### Files outside the managed folder

Apart from the output folders you choose, GREA leaves files only in the places below. They belong to programs you installed yourself or are shared with your other projects, so they are not moved.

When the plugin and its default tools are installed:

| Program | Place | Content and reason |
| --- | --- | --- |
| uv | macOS, Linux: `~/.cache/uv`, `~/.local/share/uv`<br>Windows: `%LOCALAPPDATA%\uv`, `%APPDATA%\uv` | Download cache for Python packages, and the Python that uv downloads when the computer has no Python 3.12. uv is your own program and all projects share its cache. `UV_CACHE_DIR` and `UV_PYTHON_INSTALL_DIR` change the places |
| Unity CLI | macOS: `~/Library/Application Support/UnityHub`<br>Linux: `~/.config/unityhub`<br>Windows: `%APPDATA%\UnityHub` | Written on every run, including tool checks and finding or installing an Editor: settings, language, account database, update check and logs. This is the folder of Unity Hub. It holds your sign-in, licenses and Editor locations, so the installed Editors and licenses would not be found from another place |

When you use the features that need them:

| Program | Place | Content and reason |
| --- | --- | --- |
| Unity Editor | Chosen by Unity | Preferences, licenses, package cache and logs, as when you open Unity yourself |
| Go | The folders shown by `go env GOCACHE GOMODCACHE` | Build and module cache of server projects, as when you run `go build` yourself |
| .NET SDK | `~/.dotnet`, `~/.nuget`, on macOS and Linux also `~/.local/share/NuGet`, on macOS also `~/Library/Application Support/Microsoft/DeveloperTools` | First-run markers, NuGet configuration and cache, and telemetry data that the SDK writes when C# analysis helpers are compiled or ILSpy is installed |

Other tools installed on demand may keep settings of their own in your home folder. They have not been checked one by one.

The local telemetry of the Go tools, the libraries that programs such as Cpp2IL unpack, and the packages Pixi downloads to install tools stay in the managed folder, in `go-telemetry/`, `dotnet-bundles/` and `pixi-cache/`. Your own Go settings (`go env -w`, `GOPROXY`, `.netrc` and others) still apply. You can delete `~/.net/Cpp2IL-*` left by earlier versions.

## Platform support

| Platform | Status |
| --- | --- |
| macOS (Apple silicon) | Main platform; regression on complete projects has been done |
| Linux x64 | Automated tests and installation checks; no regression on complete projects |
| Windows x64 | Automated tests and installation checks; no regression on complete projects |

Automated game tests in the background have only been checked on macOS. External tools support different platforms; `system doctor` shows `unsupported` where a tool is not available.
