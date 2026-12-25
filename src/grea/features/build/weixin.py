"""WeChat mini-game commands: make a package from a Unity project, check a finished package, send it and prove what arrived, and the list before review."""

import argparse

from grea.contracts.command import Command, command_help

from .release import outcome, seconds
from .weixin_check import APP_ID_VARIABLE
from .weixin_recipes import SDK_VARIABLE
from .weixin_send import CLI_VARIABLE

CONDITIONS = "The AppID is read from the package and from " + APP_ID_VARIABLE + "; it is never printed or stored."


def _export(args):
    from grea.features.workflow.flow_runner import announce

    from .release import _editor, _known_sources
    from .weixin_export import export

    if not args.development:
        _known_sources(args.project)
    result = export(args.project, args.output, _editor(args), sdk=args.sdk, scenes=args.scene or (), development=args.development,
                    reuse_library=args.reuse_library, timeout=args.timeout, progress=announce)
    return result, {"passed": 0, "failed": 1, "not_checked": 3}[result["verdict"]]


def _check(args):
    from .weixin_check import check

    result = check(args.package, args.config, args.data, args.output)
    return result, {"passed": 0, "failed": 1, "not_checked": 3}[result["verdict"]]


def _send(args):
    from .weixin_send import send

    result = send(args.package, args.action, version=args.version, description=args.description, qr=args.qr, execute=args.execute,
                  cli=args.cli_path, config=args.config, data=args.data, also_close=args.also_close or (), settle=args.settle)
    return result, {"planned": 0, "sent": 0, "mismatch": 1, "unverified": 3}[result["status"]]


def _review(args):
    from .weixin_review import review

    result = review(args.package, args.version, args.output, answers=args.answers, sources=args.source or (), server=args.server,
                    config=args.config, data=args.data)
    return result, {"ready": 0, "problem": 1, "incomplete": 3}[result["verdict"]]


def _package(parser):
    parser.add_argument("--package", required=True, metavar="FOLDER", help="Mini-game package: the folder with game.json that the WeChat DevTools open")
    parser.add_argument("--config", help="Release settings of the project (Release/release.json); its weixin section names subpackage limits, test code and the smallest program")
    parser.add_argument("--data", metavar="FILE", help="Unity data file, when the package leaves it on a server")


def weixin_commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project; it is copied and never changed")
    parser.add_argument("--output", required=True, help="New directory; the package is minigame/ in it")
    parser.add_argument("--sdk", metavar="FOLDER", help=f"WeChat's Unity converter, downloaded by you; default: {SDK_VARIABLE}")
    parser.add_argument("--scene", action="append", metavar="ASSET", help="Scene to build, in order; default: Release/release.json, then the enabled scenes of the build settings")
    parser.add_argument("--development", action="store_true", help="Development build, for finding a fault. weixin-check refuses it for release")
    parser.add_argument("--reuse-library", action="store_true", help="Start from a copy of the project's Library to save the import time; close the project in Unity first")
    parser.add_argument("--editor-path", help="Unity Editor executable; default: the installed supported version")
    parser.add_argument("--timeout", type=seconds(60, 86400), default=7200, help="Limit for each of the two Unity runs in seconds")
    command_help(parser, conditions=("The Editor needs its WebGL module. The converter is not part of GREA; only registered versions are accepted, "
                                     "recognised by their content, and GREA's corrections stop when a text is not found exactly once.",
                                     f"{APP_ID_VARIABLE} holds the AppID. It is written into the package and into nothing else.",
                                     "Exit code 0: exported and checked; 1: exported, but weixin-check or a size limit failed; 2: Unity or the converter "
                                     "failed; 3: something is missing or not registered, or a check could not run."),
                 inputs=("Release/release.json, section weixin: orientation, memoryMegabytes, cdn, and the settings of weixin-check.",),
                 effects=("Writes only the output directory and starts Unity twice on a copy of the project: once for the web Player, once for the converter.",
                          "Signs in nowhere, uploads nothing and makes no preview code. Files for the project's server are only laid out in cdn/."),
                 next_steps=("Open minigame/ in the WeChat DevTools. A passed check does not prove that it starts.",
                             "Preview or upload with grea build weixin-send, after the owner agreed."))
    yield Command("build", "weixin-export", ("weixin-export",), parser, {}, "Make a WeChat mini-game package from a Unity project in one run: "
                  "build, convert with WeChat's converter, correct it for this Unity, split, measure and check.", outcome(_export))

    parser = argparse.ArgumentParser()
    _package(parser)
    parser.add_argument("--output", metavar="FILE", help="Also write the result to this new file, outside the package")
    command_help(parser, conditions=("Reads the package alone; the Unity project is not needed. The syntax check needs Node.js.", CONDITIONS,
                                     "Exit code 0: passed; 1: failed; 3: nothing failed, but a check could not run (not_run)."),
                 effects=("Only reads the package.",),
                 next_steps=("Send it with grea build weixin-send, then look at it on real phones: a passed check does not prove that it starts.",))
    yield Command("build", "weixin-check", ("weixin-check",), parser, {}, "Check a finished WeChat mini-game package: stripped program, "
                  "entry, package sizes, syntax the platform refuses, a render setting iPhones cannot draw, test code and local addresses.", outcome(_check))

    parser = argparse.ArgumentParser()
    _package(parser)
    parser.add_argument("--action", required=True, choices=["preview", "upload"], help="preview: a QR code for project members; upload: a development version in the platform's console")
    parser.add_argument("--version", metavar="TEXT", help="upload: version shown in the console")
    parser.add_argument("--description", metavar="TEXT", help="upload: what changed, shown in the console")
    parser.add_argument("--qr", metavar="FILE", help="preview: new .png file for the QR code")
    parser.add_argument("--execute", action="store_true", help="Really send. Without it the command only checks and shows what would be sent")
    parser.add_argument("--also-close", action="append", metavar="FOLDER", help="Another project the DevTools may have open; repeat it. An open one can keep old files in the cache")
    parser.add_argument("--settle", type=seconds(0, 60), default=4, help="Seconds to wait for closing windows before the caches are cleared")
    parser.add_argument("--cli-path", help=f"Command line tool of the WeChat DevTools; default: {CLI_VARIABLE}, then its usual place")
    command_help(parser, conditions=("Preview and upload hand the package to WeChat: get the owner's agreement for each one first.",
                                     "The DevTools are signed in and their service port is on (Settings, Security).",
                                     "An upload is refused when weixin-check fails. " + CONDITIONS,
                                     "Exit code 0: planned, or sent and the same sizes arrived; 1: the platform has another package; 2: the "
                                     "transfer failed; 3: sent, but no part could be compared."),
                 effects=("With --execute: closes the named projects in the DevTools, clears their compile and file caches for all projects, and sends the package.",
                          "It never submits a version for review, releases one or changes the trial version."),
                 next_steps=("On a mismatch do not use the QR code or the version; close the DevTools and send again.",))
    yield Command("build", "weixin-send", ("weixin-send",), parser, {}, "Preview or upload a mini-game package through the WeChat DevTools "
                  "with cleared caches, and compare the sizes the platform received with the local package.", outcome(_send))

    parser = argparse.ArgumentParser()
    _package(parser)
    parser.add_argument("--version", required=True, metavar="TEXT", help="Version that is to be submitted")
    parser.add_argument("--output", required=True, help="New directory for review.md, review.json and answers.json")
    parser.add_argument("--answers", metavar="FILE", help="answers.json of an earlier run, filled in by a person")
    parser.add_argument("--source", action="append", metavar="FOLDER", help="The game's own client source, searched for interfaces that have to be declared; repeat it")
    parser.add_argument("--server", metavar="FOLDER", help="The game's server source, searched for calls of the content security interfaces")
    command_help(parser, conditions=("Only a named person confirms an item (by and date in answers.json). An item without an answer stays not_run, "
                                     "and confirmations that belong to one version do not count for the next.", CONDITIONS,
                                     "Exit code 0: every item is settled; 1: a problem; 3: an item is still not_run."),
                 effects=("Only reads the inputs and writes the output directory. Submits nothing and opens no website.",),
                 next_steps=("Fill in answers.json and run it again with --answers and a new --output.",))
    yield Command("build", "weixin-review", ("weixin-review",), parser, {}, "List what WeChat asks for before a mini-game version is "
                  "submitted for review, look up what can be looked up, and leave the rest to a named person.", outcome(_review))
