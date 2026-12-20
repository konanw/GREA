# Troubleshooting

English | [简体中文](../故障排查.md)

Look at `status`, `diagnostics` and `report` in the command output first. To report a problem, open an [issue](https://github.com/konanw/GREA/issues) with the command, the version and the error code. Remove accounts, credentials, local paths and game content.

## Installation and startup

| Symptom | What to do |
| --- | --- |
| `Install uv on PATH` | Install uv and make sure the client can find it. A client started from the desktop may not see the PATH set in your terminal |
| `GREA runtime source is incomplete` | The package is incomplete. Check `SHA256SUMS` and unzip the whole folder again |
| `PROVIDER_OFFLINE` | Offline mode is on but the tool has not been downloaded. Remove `GREA_OFFLINE` and try again, or install the tool first |
| `UNITY_PROJECT_VERSION` | The project was saved with another Unity version, and GREA does not upgrade it for you. Choose one of the two ways the message gives: keep using the GREA release for that version (2.2.x for 6000.6), or copy the project, open the copy with Unity 6000.7.1f1, accept the upgrade and give the copy to GREA. An upgraded project cannot go back to the older version |
| `PROVIDER_INTEGRITY` | The download does not match its fixed checksum. Try again; if it still fails, check whether a network proxy changes downloads |
| `PROVIDER_UNAVAILABLE` | A required tool is missing. Install it with `uv run grea install <tool>` |
| `DEPENDENCY_MISSING` that mentions astc or UnityPy | The optional packages are missing when you run from source. Run `uv sync --frozen --extra unity-visuals` |
| `UNSUPPORTED_HOST` | The tool does not support this system |
| The client does not show the skills | Open a new session and check that the new version's folder is registered |
| Codex says `grea-local` is registered from another folder | Register it again as described under upgrading in [installation](installation.md#install-the-plugin) |

## Running commands

| Symptom | What to do |
| --- | --- |
| A conversion returns `partial` | Its main output is not complete; `result.reason` says why. `completed: true` only means that the files were kept; see the [user guide](guide.md#before-you-start) |
| `OUTPUT_EXISTS` | Choose a new output folder. GREA never overwrites existing content, not even an empty folder |
| `SYMLINK_PATH` | The path contains a symbolic link. Use the real path |
| `PROJECT_UNKNOWN` | The folder is not the root of a Unity project. It should contain `Assets` and `ProjectSettings` |
| `INVALID_JSON`, or broken non-English text | Save the request file as UTF-8. Windows paths can use forward slashes |
| `TIMEOUT` | The task took too long. Raise the time option of the command, or split the input |
| `UNITY_SOURCE_VERSION_UNSUPPORTED` | The Unity version of the source uses a file format that GREA cannot read. The message names the version and the format number. Report the version in an [issue](https://github.com/konanw/GREA/issues), without the game's asset packages. When the message mentions `GREA_UNITY_VERSION`, the bundle was built without its engine version: set this environment variable to the Unity version of the game (for example `2022.3.16f1`; `grea analyze scan-package` reports it) and run again |
| `OUTPUT_LIMIT` | The task was stopped because its log was too large. The saved log is in the run folder named in the report |
| `CLEANUP_INCOMPLETE` | GREA could not confirm that a program it started has ended. Check the processes before you try again |
| Codex cancels a task after about 300 seconds | Set the timeout of a manually registered MCP server to 3700 seconds; see [installation](installation.md#install-the-plugin) |

## Conversion results

| Symptom | What to do |
| --- | --- |
| The project has no UI | It has not been imported by Unity. Open the project in Unity and choose Tools > GreaRecovery > Import Candidate from the menu |
| Text is missing and the report has `FONT_NOT_CONVERTIBLE` | The package uses a system font. Choose a font in Unity. Packages from Cocos 2.4.15 can also be converted again on macOS with `--unity-system-fonts coretext` |
| Animations do not play, images are distorted or layouts collapse | Run `asset check-conversion`; see [check and repair](guide.md#check-and-repair-a-converted-project) |
| A Unity package returns `failed` and the report has `provider_failed` | Read `SourceInspection/provider.log`. When the source version is too new, `UNITY_SOURCE_VERSION_UNSUPPORTED` is reported as well |
| `SOURCE_UNITY_NOT_SUPPORTED` | The source is Unity, but holds no mini-game Player data or WebAssembly. Give the folder with the main package and all subpackages of a mini game, and its download cache with `--remote` when all data is on a server; use `source convert` for an APK or separate bundles |
| `PROBE_FAILED` | The project was imported, but the check that loads every Prefab did not finish. The message holds the first compile error or exception. The project is in the output of the `import` step and can be opened in Unity |
| `BUNDLES_UNREADABLE` | Bundles could not be read, often because the game compressed or encrypted them itself. The run returns `partial`, and the project does not have their content. The recovery report starts with the reason, and `读不出的资源包.txt` beside it has the names |
| `COMPONENTS_UNREAD` | Script components without their fields, often because the metadata was rewritten or has an unsupported version, or the WebAssembly was not given. The run returns `partial`; the section on scripts in the recovery report has the reasons and numbers |
| `UNITY_DATA_MISSING` | Neither the packages nor the downloads hold Unity Player data or bundles. When the data is not in the packages, give the download cache with `--remote` |
| The interface of a Unity mini game is empty or grey, or its scripts have no fields | Read the recovery report first. Grey pictures are textures that were not given: add the download cache and convert again. Elements that a script draws itself have no method bodies and stay empty. When a game rewrote its metadata, only public components have fields; see the [user guide](guide.md#unity-and-tuanjie-mini-games) |
| References are lost and the report lists missing dependencies | Add the referenced packages with `--dependency-source` |
| Spine animations do not appear | The project has no Spine runtime. See [external tools](installation.md#external-tools) for how to provide it |
| Saved progress from an earlier version cannot continue | Progress can only be continued with the version that saved it. Run again in a new folder |

## Unity

| Symptom | What to do |
| --- | --- |
| Unity is not found | `--unity-editor` must point to the executable: `Unity.app/Contents/MacOS/Unity` on macOS, `Editor/Unity.exe` on Windows |
| Unity exits right after it starts | Check that the Unity license is valid and that the project is not open in another Unity |
| `NATIVE_ACCEPTANCE_PARTIAL` | The import finished, but a check failed, for example a missing Prefab or a compile error. `result.failures` gives the effect, the number of objects and what to do for each cause; see [Reading the result of the check](guide.md#reading-the-result-of-the-check). The details are in `Verification/verification.json` |
| Something is empty in a scene or Prefab, and the report has `SOURCE_ASSETS_MISSING` | The source does not contain these files. Give the cache that the game downloaded after start to `workflow to-project` with `--remote` and convert again, or use your own assets in the project |
