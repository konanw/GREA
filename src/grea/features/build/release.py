"""Release build commands: a web Player with a content identity, its sizes and budget, its browser check and the comparison of two builds."""

import argparse
import json
from pathlib import Path

from grea.contracts.command import Command, CommandResult, command_help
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


def _build(args):
    from grea.development.release.build import build
    from grea.features.workflow.flow_runner import announce
    from grea.features.workflow.editors import declared_editor, find_editor, missing_editor

    editor = declared_editor(args.editor_path) if args.editor_path else find_editor()
    if not editor:
        fail("EDITOR_MISSING", "--editor-path", missing_editor()["message"])
    for scene in args.scene or ():
        if not scene.startswith("Assets/") or not scene.endswith(".unity") or ".." in Path(scene).parts:
            fail("RELEASE_SCENES", scene, "场景写工程内的路径，例如 Assets/Game/Scenes/Boot.unity。")
    return build(args.project, args.output, editor, scenes=args.scene or (), development=args.development,
                 reuse_library=args.reuse_library, timeout=args.timeout, progress=announce), 0


def _smoke(args):
    from grea.development.release.smoke import smoke
    from grea.host.browser import BrowserError, find_browser

    browser = args.browser_path or find_browser()
    if not browser or not Path(browser).is_file():
        fail("BROWSER_MISSING", browser or "--browser-path", "没有找到 Chrome、Edge 或 Chromium。安装其中一个，或用 --browser-path 指定。")
    try:
        result = smoke(args.build, browser, viewport=args.viewport, start_timeout=args.start_timeout, seconds=args.seconds)
    except BrowserError as error:
        fail("RELEASE_BROWSER_FAILED", browser, str(error))
    return result, 0 if result["status"] == "passed" else 1


def _size(args):
    from grea.development.release.size import size

    result = size(args.build, args.config, args.platform)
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
    parser.add_argument("--platform", required=True, choices=["web"], help="Build target. web: a plain WebGL Player")
    parser.add_argument("--output", required=True, help="New directory for the Player, manifest, logs and project copy")
    parser.add_argument("--scene", action="append", metavar="ASSET", help="Scene to build, in order; default: Release/release.json, then the enabled scenes of the build settings")
    parser.add_argument("--development", action="store_true", help="Development build with readable function names, for finding a fault")
    parser.add_argument("--reuse-library", action="store_true", help="Start from a copy of the project's Library to save the import time; close the project in Unity first")
    parser.add_argument("--editor-path", help="Unity Editor executable; default: the installed supported version")
    parser.add_argument("--timeout", type=seconds(60, 86400), default=7200, help="Limit for the Unity run in seconds")
    command_help(parser, conditions=("The Editor needs its WebGL module. Git LFS files must be downloaded.",),
                 inputs=("A Unity project, optionally with Release/release.json (release-config.schema.json): scenes, viewport, contentBuild, extraInputs, budget, startupData and remote.",),
                 effects=("Writes only the output directory and starts Unity on a copy of the project. The copy with its Library stays there; delete it when it is no longer needed.",),
                 next_steps=("Run grea build release-smoke: a successful Unity build may still not start.",))
    yield Command("build", "release-build", ("release-build",), parser, {}, "Build a WebGL Player from a copy of a Unity project "
                  "and record its source, tools, sizes, packed assets and content identity.", outcome(_build))

    parser = argparse.ArgumentParser()
    parser.add_argument("--build", required=True, help="Output directory of release-build")
    parser.add_argument("--viewport", help="Canvas size, e.g. 750x1334; default: the project's release settings, then 750x1334")
    parser.add_argument("--seconds", type=seconds(5, 3600), default=20, help="How long to watch the game after it has loaded")
    parser.add_argument("--start-timeout", type=seconds(10, 3600), default=180, help="Limit for loading in seconds")
    parser.add_argument("--browser-path", help="Chrome, Edge or Chromium executable; default: an installed one")
    command_help(parser, conditions=("Passes only when the game loads, reports no problem and both screenshots show a picture.",),
                 effects=("Starts an own headless browser and a local server, and ends both. Writes smoke/attempt-N below the build.",),
                 next_steps=("Read smoke.json and the screenshots. Use release-build --development for readable stack traces.",))
    yield Command("build", "release-smoke", ("release-smoke",), parser, {}, "Start a web build in a headless browser and check loading, "
                  "errors and the picture. It proves nothing about a mini-game platform or a device.", outcome(_smoke))

    parser = argparse.ArgumentParser()
    parser.add_argument("--build", required=True, help="Output directory of release-build")
    parser.add_argument("--platform", choices=["weixin"], default="weixin", help="Platform whose hard package limits apply")
    parser.add_argument("--config", help="Release settings with the project's targets; default: the Release/release.json the build used")
    command_help(parser, conditions=("The platform's hard limits are built in, with their source and date. Targets are main, "
                                     "package and startup in Release/release.json, as bytes or e.g. 3.5MiB; missing one only "
                                     "reminds. Both apply to the delivered (compressed) bytes.",),
                 effects=("Only reads the build and writes size/attempt-N/size.json below it. Exit code 0: within the hard "
                          "limits; 1: over one; 3: no hard limit could be measured (not_checked).",),
                 next_steps=("Over a limit: shrink the named file or asset. A target can be changed in the project, or given "
                             "with --config without a new build.",))
    yield Command("build", "release-size", ("release-size",), parser, {}, "Report a web build's sizes by partition and the largest "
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
