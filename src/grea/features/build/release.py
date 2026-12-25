"""Release build commands: a web, Android or iOS build with a content identity, its sizes and limits, its start check, the
signed packages and the comparison of two builds."""

import argparse
import json
from pathlib import Path

from grea.contracts.command import Command, CommandResult, command_help
from grea.contracts.release import PLATFORMS, TARGETS
from grea.kernel.errors import DevelopmentError, fail


def outcome(operation):
    """A refused precondition ends with 3, a failed run with 2, a check that found a problem with 1."""

    def execute(arguments, argv, parser):
        try:
            value, code = operation(arguments)
        except DevelopmentError as error:
            problem = error.as_dict()
            return CommandResult(exit_code=3 if error.status == "blocked" else 2, error=problem,
                                 diagnostics=json.dumps(problem, ensure_ascii=False))
        return CommandResult(value, code)

    return execute


def seconds(minimum, maximum):
    def parse(text):
        value = int(text)
        if not minimum <= value <= maximum:
            raise argparse.ArgumentTypeError(f"expected {minimum}..{maximum} seconds")
        return value

    parse.__name__ = "int"
    return parse


def number(minimum, maximum):
    def parse(text):
        value = int(text)
        if not minimum <= value <= maximum:
            raise argparse.ArgumentTypeError(f"expected {minimum}..{maximum}")
        return value

    parse.__name__ = "int"
    return parse


def _build(args):
    from grea.development.release.build import build
    from grea.features.workflow.flow_runner import announce

    editor = _editor(args)
    for scene in args.scene or ():
        if not scene.startswith("Assets/") or not scene.endswith(".unity") or ".." in Path(scene).parts:
            fail("RELEASE_SCENES", scene, "场景写工程内的路径，例如 Assets/Game/Scenes/Boot.unity。")
    if args.package and args.platform != "android":
        fail("RELEASE_PACKAGE_FORMAT", args.platform, "--package 只用于 Android。")
    if args.platform == "web" and (args.app_version or args.build_number):
        fail("RELEASE_VERSION", args.platform, "--app-version 和 --build-number 只用于 Android 和 iOS。")
    if not args.development:
        _known_sources(args.project)
    return build(args.project, args.output, editor, scenes=args.scene or (), development=args.development,
                 reuse_library=args.reuse_library, timeout=args.timeout, platform=args.platform, package=args.package or "apk",
                 version=args.app_version, build_number=args.build_number, progress=announce), 0


def _known_sources(project):
    """A release must not hold assets that were taken from somewhere without a maker and a licence on record."""
    from grea.kernel.asset_sources import check

    lacking = check(Path(project).absolute())["incomplete"]
    if lacking:
        fail("RELEASE_ASSET_SOURCES", lacking[0]["file"], f"有 {len(lacking)} 个取用的素材没有写明来源或授权，不能做正式构建。用 grea asset check-sources --project 查看，"
             "在 asset-sources.json 里补齐；试验构建可以加 --development。", "blocked")


def _editor(args):
    from grea.features.workflow.editors import declared_editor, find_editor, missing_editor

    editor = declared_editor(args.editor_path) if args.editor_path else find_editor()
    if not editor:
        fail("EDITOR_MISSING", "--editor-path", missing_editor()["message"])
    return editor


def _smoke(args):
    from grea.development.release.artifact import platform_of
    from grea.development.release.smoke import smoke
    from grea.host.browser import BrowserError, find_browser

    if platform_of(args.build) == "android":
        from grea.development.release.android_tools import find_adb
        from grea.features.workflow.editors import find_editor

        adb = args.adb_path or find_adb(find_editor())
        if not adb or not Path(adb).is_file():
            fail("ADB_MISSING", adb or "--adb-path", "没有找到 adb。安装 Android SDK Platform-Tools，或用 --adb-path 指定。")
        result = smoke(args.build, seconds=args.seconds, adb=adb, device=args.device)
        return result, 0 if result["status"] == "passed" else 1
    browser = args.browser_path or find_browser()
    if not browser or not Path(browser).is_file():
        fail("BROWSER_MISSING", browser or "--browser-path", "没有找到 Chrome、Edge 或 Chromium。安装其中一个，或用 --browser-path 指定。")
    try:
        result = smoke(args.build, browser, viewport=args.viewport, start_timeout=args.start_timeout, seconds=args.seconds)
    except BrowserError as error:
        fail("RELEASE_BROWSER_FAILED", browser, str(error))
    return result, 0 if result["status"] == "passed" else 1


def _package(args):
    from grea.development.release.package import package
    from grea.features.workflow.flow_runner import announce

    return package(args.build, args.output, _editor(args), channels=args.channel or (), test=args.test_signing, progress=announce), 0


def _size(args):
    from grea.development.release.artifact import platform_of
    from grea.development.release.size import size
    from grea.features.workflow.editors import declared_editor, find_editor

    editor = declared_editor(args.editor_path) if args.editor_path else find_editor() if platform_of(args.build) == "android" else None
    result = size(args.build, args.config, args.platform, editor, args.weixin_package)
    return result, {"within": 0, "exceeded": 1, "not_checked": 3}[result["verdict"]]


def _art(args):
    from .release_art import check

    result = check(args.build, args.library, args.purpose, args.decisions)
    return result, {"clean": 0, "residue": 1, "review": 1 if args.purpose == "release" else 0, "not_checked": 3}[result["verdict"]]


def _compare(args):
    from grea.development.release.compare import compare

    result = compare(args.left, args.right)
    return result, 0 if result["identical"] else 1


def release_commands():
    """Declared directly, so the historical stage CLIs gain no commands."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project; it is copied and never changed")
    parser.add_argument("--platform", required=True, choices=list(TARGETS), help="Build target. web: a plain WebGL Player; android: an APK or AAB signed with a test key; ios: an Xcode project")
    parser.add_argument("--output", required=True, help="New directory for the Player, manifest, logs and project copy")
    parser.add_argument("--scene", action="append", metavar="ASSET", help="Scene to build, in order; default: Release/release.json, then the enabled scenes of the build settings")
    parser.add_argument("--package", choices=["apk", "aab"], help="Android package format; default: apk. aab is for Google Play and cannot be installed directly")
    parser.add_argument("--app-version", metavar="TEXT", help="Android and iOS version shown to players; default: the project's own")
    parser.add_argument("--build-number", type=number(1, 2100000000), metavar="N", help="Android version code or iOS build number; every upload to a store needs a higher one. Default: the project's own")
    parser.add_argument("--development", action="store_true", help="Development build with readable function names, for finding a fault")
    parser.add_argument("--reuse-library", action="store_true", help="Start from a copy of the project's Library to save the import time; close the project in Unity first")
    parser.add_argument("--editor-path", help="Unity Editor executable; default: the installed supported version")
    parser.add_argument("--timeout", type=seconds(60, 86400), default=7200, help="Limit for the Unity run in seconds")
    command_help(parser, conditions=("The Editor needs the module of the platform; for Android with its SDK, NDK and OpenJDK. "
                                     "Git LFS files must be downloaded.",
                                     "Files from asset take-assets need a maker and a licence on record; without them only --development builds."),
                 inputs=("A Unity project, optionally with Release/release.json (release-config.schema.json): scenes, viewport, contentBuild, extraInputs, budget, startupData, remote, applicationId and androidArchitectures.",),
                 effects=("Writes only the output directory and starts Unity on a copy of the project. The copy with its Library stays there; delete it when it is no longer needed.",
                          "Android: Gradle's downloads and the test key are kept in GREA's folder. The symbols for native crashes go to symbols/."),
                 next_steps=("Web and APK: run grea build release-smoke, a successful Unity build may still not start.",
                             "Android: sign for release with grea build release-package.",
                             "iOS: open player/xcode in Xcode to sign, archive and export the app; GREA does not do this yet."))
    yield Command("build", "release-build", ("release-build",), parser, {}, "Build a WebGL Player, an Android package or an Xcode "
                  "project from a copy of a Unity project and record its source, tools, sizes, packed assets and content identity.", outcome(_build))

    parser = argparse.ArgumentParser()
    parser.add_argument("--build", required=True, help="Output directory of release-build")
    parser.add_argument("--viewport", help="Canvas size, e.g. 750x1334; default: the project's release settings, then 750x1334")
    parser.add_argument("--seconds", type=seconds(5, 3600), default=20, help="How long to watch the game after it has loaded")
    parser.add_argument("--start-timeout", type=seconds(10, 3600), default=180, help="Web: limit for loading in seconds")
    parser.add_argument("--browser-path", help="Web: Chrome, Edge or Chromium executable; default: an installed one")
    parser.add_argument("--device", metavar="SERIAL", help="Android, required: the device or emulator to use, as adb devices lists it")
    parser.add_argument("--adb-path", help="Android: adb executable; default: the one of the installed Android SDK, then the Editor's")
    command_help(parser, conditions=("Passes only when the game loads, keeps running, reports no problem and both screenshots show a picture.",
                                     "Android needs an APK build. A device that already has the game is refused, so no saved game is lost."),
                 effects=("Web: starts an own headless browser and a local server, and ends both. Android: installs the game on the named "
                          "device, clears the device log, and removes the game again. Writes smoke/attempt-N below the build.",),
                 next_steps=("Read smoke.json and the screenshots. Use release-build --development for readable stack traces.",))
    yield Command("build", "release-smoke", ("release-smoke",), parser, {}, "Start a web build in a headless browser, or an APK on one "
                  "named Android device or emulator, and check loading, errors and the picture. It proves nothing about a mini-game "
                  "platform or other devices.", outcome(_smoke))

    parser = argparse.ArgumentParser()
    parser.add_argument("--build", required=True, help="Output directory of release-build --platform android")
    parser.add_argument("--output", required=True, help="New directory for the signed packages and release-package.json")
    parser.add_argument("--channel", action="append", metavar="NAME", help="Distribution channel; repeat it for one package per channel. "
                        "The game reads it from StreamingAssets/grea-channel.json")
    parser.add_argument("--test-signing", action="store_true", help="Sign with the test key of this machine instead of the release key")
    parser.add_argument("--editor-path", help="Unity Editor executable whose Android tools are used; default: the installed supported version")
    command_help(parser, conditions=("The release key is read from GREA_ANDROID_KEYSTORE (path), GREA_ANDROID_KEYSTORE_PASSWORD, "
                                     "GREA_ANDROID_KEY_ALIAS and, when it differs, GREA_ANDROID_KEY_PASSWORD. No value is printed or stored.",
                                     "A development build or Unity's default application id is refused for release signing."),
                 effects=("Only reads the build and writes the output directory. All channels contain the same code and data.",),
                 next_steps=("Keep release-package.json with the symbols of the build: it names the certificate and every package.",))
    yield Command("build", "release-package", ("release-package",), parser, {}, "Sign an Android build with the release key, once per "
                  "distribution channel, and verify and record the signed packages.", outcome(_package))

    parser = argparse.ArgumentParser()
    parser.add_argument("--build", required=True, help="Output directory of release-build")
    parser.add_argument("--platform", choices=list(PLATFORMS), help="Platform whose hard package limits apply; default: weixin for a web build, googleplay for Android")
    parser.add_argument("--editor-path", help="Unity Editor whose bundletool measures an AAB; default: the installed supported version")
    parser.add_argument("--weixin-package", metavar="FOLDER", help="Mini-game package made from this web build; without it the main package is not_checked")
    parser.add_argument("--config", help="Release settings with the project's targets; default: the Release/release.json the build used")
    command_help(parser, conditions=("The platform's hard limits are built in, with their source and date. Targets are main, "
                                     "package and startup in Release/release.json, as bytes or e.g. 3.5MiB; missing one only "
                                     "reminds. Both apply to the delivered (compressed) bytes.",),
                 effects=("Only reads the build and writes size/attempt-N/size.json below it. Exit code 0: within the hard "
                          "limits; 1: over one; 3: no hard limit could be measured (not_checked).",),
                 next_steps=("Over a limit: shrink the named file or asset. A target can be changed in the project, or given "
                             "with --config without a new build.",))
    yield Command("build", "release-size", ("release-size",), parser, {}, "Report the sizes of a web or Android build by partition and the largest "
                  "assets with the scenes that use them, and check them against the platform's hard limits and the project's "
                  "targets.", outcome(_size))

    parser = argparse.ArgumentParser()
    parser.add_argument("--build", required=True, help="Output directory of release-build")
    parser.add_argument("--library", required=True, help="Directory of grea art library, taken before the art was replaced")
    parser.add_argument("--purpose", required=True, choices=["release", "daily"],
                        help="release: unresolved likenesses fail the check. daily: they are only a reminder. Original art fails both")
    parser.add_argument("--decisions", help="art-decisions.json of the project: originals that may stay, pictures confirmed as new, files without pictures")
    command_help(parser, conditions=("Exit code 0: clean, or with --purpose daily only likenesses left to confirm; 1: original art, or with "
                                     "--purpose release an unresolved likeness; 3: part of the build could not be read (not_checked).",
                                     "It finds forgotten originals, not disguised ones: recoloured, mirrored or repainted art can pass."),
                 effects=("Only reads the build and writes art/attempt-N/art.json, index.html and thumbs/ below it.",),
                 next_steps=("Open index.html, replace what is named, or record a decision with its reason and who confirmed it.",))
    yield Command("build", "release-art", ("release-art",), parser, {}, "Search a web build for original art that was not replaced: packed "
                  "files, exact pixels and likeness after compression, shrinking or atlas packing.", outcome(_art))

    parser = argparse.ArgumentParser()
    parser.add_argument("--left", required=True, help="Output directory of one release-build")
    parser.add_argument("--right", required=True, help="Output directory of the other release-build")
    command_help(parser, effects=("Only reads both directories. Exit code 0: the same bytes; 1: different.",))
    yield Command("build", "release-compare", ("release-compare",), parser, {}, "Tell whether two builds contain the same bytes, and "
                  "otherwise which files, inputs or tools differ.", outcome(_compare))
