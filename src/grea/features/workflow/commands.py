"""Command ownership for the workflow feature."""

import argparse

HELPERS = ()
OPERATIONS = ("plan_workflow", "init_case", "start_case_revision", "case_status")
RECOVERY = None
DEVELOPMENT = None


def _to_project(args):
    from .to_project import run

    return run(args)


def _to_player(args):
    from .to_player import run

    return run(args)


def _analyze(args):
    from .analyze import run

    return run(args)


def _acceptance(args):
    from .acceptance import run

    return run(args)


def _acceptance_step(args):
    from grea.development.acceptance_step import run

    return run(args.project, args.config, args.step, args.out, segments=args.segment, product=args.product, busy=args.busy)


def _run_resume(args):
    from .flows import resume

    return resume(args.run, args.start, args.editor_path, args.detach)


def _run_status(args):
    from .background import watch

    return watch(args.run, args.wait_seconds), 0


def _run_stop(args):
    from .background import halt

    return halt(args.run), 0


def _wait_seconds(text):
    value = int(text)
    if not 0 <= value <= 3000:
        raise argparse.ArgumentTypeError("expected 0..3000 seconds")
    return value


DETACH = "Run in the background and return at once; watch it with run-status and end it with run-stop"


def acceptance_commands():
    from grea.contracts.acceptance import CONTRACT
    from grea.contracts.command import Command, command_help, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Git working tree used only for merging and accepting, without uncommitted changes")
    parser.add_argument("--config", required=True, help=f"{CONTRACT} JSON with the steps of the project")
    parser.add_argument("--output", required=True, help="New directory outside the tree for this run; every step keeps its log and results there")
    parser.add_argument("--take", metavar="COMMIT", help="Merge this commit in the first mergeGate step. Without it, what is already committed is accepted")
    parser.add_argument("--from", dest="source", metavar="REPOSITORY", help="Folder or remote that has the commit of --take")
    parser.add_argument("--message", help="Text of the merge commit; required with --take")
    parser.add_argument("--segment", action="append", default=[], metavar="[STEP=]NAME",
                        help="Run only this segment of a suite, or of a command that takes {segments}; repeatable. Default: all of them")
    parser.add_argument("--previous", metavar="RUN", help="Compare with this earlier run, or none. Default: every test with its latest result "
                        "in the runs of the same tree next to --output")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--detach", action="store_true", help=DETACH)
    mode.add_argument("--dry-run", action="store_true", help="Check the settings and list the steps without writing or starting anything")
    command_help(parser,
                 conditions=("The steps are commands written in --config and run with your rights. Review the file first.",
                             "Only one run at a time works in a tree; a second one waits until the first has ended.",
                             "Exit code 0: everything passed. 1: every step ran, but something did not pass. 2: a step failed and the later ones "
                             "did not run. 3: a person has to settle something first, for example a merge conflict."),
                 effects=("Runs the steps in the tree. Files listed as generated are first set back to the commit; what they held is kept in the output "
                          "directory. A mergeGate step may merge and move one local branch. Nothing is pushed.",),
                 next_steps=("Read report.md: it lists only what did not pass, with the commit and the package it was for.",
                             "After an interruption or a fix run grea workflow run-resume. Finished steps and passed segments are kept as long as "
                             "the commit and the package are the same."))
    yield Command("workflow", "acceptance", ("acceptance",), parser, {}, "Merge, build, test and accept a project in one run by its own list of steps, "
                  "continue after an interruption, and name only what did not pass.", structured(_acceptance))

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Git working tree in which the command runs")
    parser.add_argument("--config", required=True, help=f"{CONTRACT} JSON with the step")
    parser.add_argument("--step", required=True, help="Id of a step with a command")
    parser.add_argument("--segment", action="append", default=[], metavar="NAME", help="Run only this segment; the command must take {segments}; repeatable")
    parser.add_argument("--product", metavar="PATH", help="What an earlier step made, for {product} in the command")
    parser.add_argument("--busy", action="store_true", help="Add the busyEnv of the step, as on a busy machine")
    parser.add_argument("--out", required=True, help="New directory outside the tree for step.json and the full log")
    command_help(parser, conditions=("Exit code 0: the command and all its tests passed. 2: something failed, a selected segment has no result, or no test ran.",),
                 effects=("Runs one command of the project in the tree, with your rights.",),
                 next_steps=("Use it to try a step while writing the settings; grea workflow acceptance runs all of them.",))
    yield Command("workflow", "acceptance-step", ("acceptance-step",), parser, dict(command="workflow", action="acceptance-step"),
                  "Run one command step of an acceptance chain and read the result of its single tests.",
                  structured(lambda args: development_result(args, operation=_acceptance_step)))


def flow_commands():
    """Executable flows. They are declared directly, so the historical stage CLIs gain no commands."""
    from grea.contracts.command import Command, command_help, structured

    from .flows import step_names

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Original Creator package, a LayaAir 2.x game, or a Unity or Tuanjie mini game: a plain wxapkg, an APK "
                        "(Creator only), an unpacked directory, or a folder with the main package and its subpackages")
    parser.add_argument("--remote", action="append", metavar="PATH",
                        help="Resources the game downloaded: a WeChat gamecaches or __GAME_FILE_CACHE folder, a JSON index of url and path, or a CDN "
                             "mirror folder; repeatable. Without them only the content of the package is converted")
    parser.add_argument("--output", required=True, help="New directory for the run; every step writes only below it")
    parser.add_argument("--source-profile", help="Creator profile when the package carries no version, e.g. cocos-2.4-bundle")
    parser.add_argument("--editor-path", help="Unity Editor executable; default: the installed supported version")
    parser.add_argument("--stop-after", choices=["convert", "import"], help="Stop after this step to review its result; continue with run-resume")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--detach", action="store_true", help=DETACH)
    mode.add_argument("--dry-run", action="store_true", help="Identify the source and print the planned commands without writing or starting anything")
    command_help(parser, inputs=("A Creator 2.x or 3.x package or directory, a LayaAir 2.x mini game, or a WeChat mini game made with Unity 2021.2 or newer or Tuanjie 2022.3. "
                         "Other sources stop with the commands to use instead.",
                         "Most content of Unity and LayaAir mini games is downloaded after start: give the download cache with --remote.",),
                 conditions=("Scripts of a Unity game keep their fields but have no method bodies; scripts of a LayaAir game are not converted. Encrypted or rewritten data is reported, never undone.",),
                 effects=("Writes the output directory and starts Unity for the import. The source and other projects are not changed.",),
                 next_steps=("Open product.path from the receipt in Unity, and read report.md for follow-up work.",
                             "After a failure run grea workflow run-resume; finished steps are not repeated.",
                             "Use --detach when the caller limits the time of one call, for example MCP run_tool."))
    yield Command("workflow", "to-project", ("to-project",), parser, {}, "Turn an original Creator package, a LayaAir 2.x game or a Unity mini game into a Unity project that opens: "
                  "identify, assemble or prepare, convert, import, health check and one report.", structured(_to_project))

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project; it is only read")
    parser.add_argument("--output", required=True, help="New directory outside the project for the copy, the Player and the report")
    parser.add_argument("--scene", action="append", help="Scene to build, below Assets; repeatable, the first one starts. "
                        "Default: the enabled scenes of the build settings, else the only Boot scene")
    parser.add_argument("--prepare-method", action="append", default=[], metavar="CLASS.METHOD",
                        help="Static Editor method of the project to run in the copy before the build, for example to pack content; repeatable")
    parser.add_argument("--define", action="append", default=[], metavar="SYMBOL",
                        help="Scripting symbol for this build only, for example the one that enables the project's test assembly; repeatable")
    parser.add_argument("--viewport", default="750x1334", metavar="WIDTHxHEIGHT", help="Screen size the Player is tested at")
    tests = parser.add_mutually_exclusive_group()
    tests.add_argument("--suite", help="Progression suite manifest for grea qa progression-suite; its runner.app is replaced by the new Player")
    tests.add_argument("--starter", action="store_true", help="No suite yet: write a first one from the screen the game starts with to "
                       "first-suite in the output directory, and run it")
    parser.add_argument("--editor-path", help="Unity Editor executable; default: the installed supported version")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--detach", action="store_true", help=DETACH)
    mode.add_argument("--dry-run", action="store_true", help="Show what was found and the planned commands without writing or starting anything")
    command_help(parser, conditions=("macOS only. Without --suite only the start of the Player is checked, not the gameplay.",
                                     "The step runner and the viewport runtime are added to the copy when the project has none of its own.",),
                 effects=("Writes the output directory, starts Unity for a copy of the project and runs the Player in the background. "
                          "The project itself is not changed.",),
                 next_steps=("Look at the startup screenshot named in the receipt and read report.md.",
                             "After a failure run grea workflow run-resume; after a change of the project start again in a new directory."))
    yield Command("workflow", "to-player", ("to-player",), parser, {}, "Turn a Unity project into a macOS Player that is tested in the "
                  "background: copy, build, package, startup check and an optional test suite.", structured(_to_player))

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Original package you may analyse: APK, XAPK, plain wxapkg or an unpacked directory")
    parser.add_argument("--output", required=True, help="New directory for the run; every step writes only below it")
    parser.add_argument("--evidence", help="Input or evidence.json of grea analyze evidence-report, to add the analyst's judgments to the report")
    parser.add_argument("--remote", action="append", metavar="PATH",
                        help="Remote resources: a WeChat gamecaches or __GAME_FILE_CACHE folder, a JSON index of url and path, or a CDN "
                             "mirror folder; repeatable")
    parser.add_argument("--recording", action="append", help="Gameplay recording to cut into screens and pair with interface pictures; repeatable")
    parser.add_argument("--project", help="Converted or recovered Unity project of this game, for interface pictures; it is only read")
    parser.add_argument("--convert", action="store_true", help="Convert a Cocos package to a Unity project for interface pictures (slow)")
    parser.add_argument("--crop", help="Game area of the recordings as fractions l,t,r,b, or auto")
    parser.add_argument("--exclude", action="append", metavar="SPAN",
                        help="Leave out what is not the game: a screen (S012), screens (S012-S015) or a time span "
                             "(12:30-12:45); the pictures are deleted, the other screens keep their ids; repeatable")
    parser.add_argument("--editor-path", help="Unity Editor executable for interface pictures; default: the installed supported version")
    parser.add_argument("--screens", action="append", metavar="DIR",
                        help="Folder of screenshots or recording frames for the art statistics; repeatable")
    parser.add_argument("--configs", metavar="DIR", help="Plain config tables decoded by the project's own tools, one JSON per table")
    parser.add_argument("--judgments", help="judgments.json of the analyst (grea-analysis-judgments/1): verdict, loops, "
                                            "content, progression, monetization, art, competitors, strengths and weaknesses; "
                                            "without it the report holds technical statistics only")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--detach", action="store_true", help=DETACH)
    mode.add_argument("--dry-run", action="store_true", help="Identify the source and print the planned commands without writing anything")
    command_help(parser, inputs=("Unity, Cocos Creator and LayaAir 2.x are counted; Egret is only identified. "
                                 "An encrypted WeChat package stops with the command that decrypts it.",
                                 "With --recording, --project or --convert a captures step adds interface pictures and the recording comparison.",
                                 "The gameplay step extracts interface text, configs, products and picture statistics; the pictures of "
                                 "the captures step are used like --screens. The judgments are written afterwards and passed with "
                                 "--judgments, in a new run or to analyze report."),
                 effects=("Reads the package where it is and writes the output directory. The package is never unpacked in place or run; "
                          "interface pictures are rendered in a copy of the project.",),
                 next_steps=("Open product.path from the receipt (report/index.html) in a browser; product.files names report.zip.",
                             "After a failure run grea workflow run-resume; finished steps are not repeated."))
    yield Command("workflow", "analyze", ("analyze",), parser, {}, "Turn an original game package into a local analysis "
                  "report: technology stack, platform facts and scale, each with its evidence.", structured(_analyze))

    yield from acceptance_commands()

    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True, help="Output directory of an earlier workflow run")
    parser.add_argument("--from", dest="start", metavar="STEP", help="Repeat this step and the following ones: " + ", ".join(step_names())
                        + "; for an acceptance run the ids in its settings")
    parser.add_argument("--editor-path", help="Use this Unity Editor from now on; finished steps that do not use it are kept")
    parser.add_argument("--detach", action="store_true", help=DETACH)
    command_help(parser, conditions=("A step is reused only with the same GREA version, inputs and result files.",),
                 effects=("Runs the remaining steps in the same directory. Earlier attempts are kept.",))
    yield Command("workflow", "run-resume", ("run-resume",), parser, {}, "Continue a workflow run after its last verified step.",
                  structured(_run_resume))

    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True, help="Output directory of a workflow run")
    parser.add_argument("--wait-seconds", type=_wait_seconds, default=0, metavar="SECONDS",
                        help="Return when the run ends or reaches another step, at the latest after this time (0..3000)")
    command_help(parser, conditions=("Exit code 0 means that the status could be read. The result of the run is the field state.",
                                     "Through MCP, set timeout_seconds of run_tool above --wait-seconds."),
                 effects=("Reads the run directory. Nothing is changed or started.",),
                 next_steps=("state running: ask again. interrupted or error: read reason, then run the command in next.",))
    yield Command("workflow", "run-status", ("run-status",), parser, {}, "Show whether a workflow run is running, at which step, "
                  "or how it ended.", structured(_run_status))

    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True, help="Output directory of a workflow run")
    command_help(parser, conditions=("May take up to two minutes while Unity closes.",),
                 effects=("Ends the run and the programs it started, including its Unity. Other programs are not touched.",
                          "Finished steps are kept; the interrupted step starts again with run-resume."))
    yield Command("workflow", "run-stop", ("run-stop",), parser, {}, "Stop a workflow run so that run-resume can continue it later.",
                  structured(_run_stop))


def declared_commands():
    from grea.features.adapters import core_commands, helper_commands, stage_commands

    yield from flow_commands()
    yield from core_commands("workflow", OPERATIONS)
    yield from helper_commands("workflow", HELPERS)
    if RECOVERY:
        yield from stage_commands("workflow", RECOVERY, "recovery")
    if DEVELOPMENT:
        yield from stage_commands("workflow", DEVELOPMENT, "development")
