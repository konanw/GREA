"""Command ownership for the workflow feature."""

import argparse

HELPERS = ()
OPERATIONS = ("plan_workflow", "init_case", "start_case_revision", "case_status")
RECOVERY = None
DEVELOPMENT = None


def _to_project(args):
    from .to_project import run

    return run(args)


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


def flow_commands():
    """Executable flows. They are declared directly, so the historical stage CLIs gain no commands."""
    from grea.contracts.command import Command, command_help, structured

    from .flows import step_names

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Original Creator package: a plain wxapkg, an APK or an unpacked directory")
    parser.add_argument("--output", required=True, help="New directory for the run; every step writes only below it")
    parser.add_argument("--source-profile", help="Creator profile when the package carries no version, e.g. cocos-2.4-bundle")
    parser.add_argument("--editor-path", help="Unity Editor executable; default: the installed supported version")
    parser.add_argument("--stop-after", choices=["convert", "import"], help="Stop after this step to review its result; continue with run-resume")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--detach", action="store_true", help=DETACH)
    mode.add_argument("--dry-run", action="store_true", help="Identify the source and print the planned commands without writing or starting anything")
    command_help(parser, inputs=("A Creator 2.x or 3.x package or directory. Other sources stop with the commands to use instead.",),
                 effects=("Writes the output directory and starts Unity for the import. The source and other projects are not changed.",),
                 next_steps=("Open product.path from the receipt in Unity, and read report.md for follow-up work.",
                             "After a failure run grea workflow run-resume; finished steps are not repeated.",
                             "Use --detach when the caller limits the time of one call, for example MCP run_tool."))
    yield Command("workflow", "to-project", ("to-project",), parser, {}, "Turn an original Creator package into a Unity project that opens: "
                  "identify, convert, import, health check and one report.", structured(_to_project))

    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True, help="Output directory of an earlier workflow run")
    parser.add_argument("--from", dest="start", metavar="STEP", help="Repeat this step and the following ones: " + ", ".join(step_names()))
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
