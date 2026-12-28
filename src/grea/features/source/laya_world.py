"""LayaAir command: turn models, effects, animations and maps of a LayaAir 2.x game into native Unity assets."""

import argparse

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome, seconds

CONTRACT = "grea-laya-world/1"


def _convert(args):
    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.laya.project import Source, build, write

    root = safe(args.source)
    if not root.is_dir():
        fail("LAYA_SOURCE", str(root), "Expected an unpacked source directory", "blocked")
    mapping, editor = (safe(value) if value else None for value in (args.materials, args.unity_editor))
    if editor and not editor.is_file():
        fail("UNITY_EDITOR", str(editor), "Expected the Unity executable", "blocked")
    project = new_output(args.output, [path for path in (root, mapping) if path])
    document = dict(schemaVersion=1, contract=CONTRACT, project=str(project), native="not_run", **write(Source(root), project, set(args.name or ()), mapping))
    if editor:
        document["unity"] = build(project, editor, args.budget_seconds)
        states = [run["status"] for run in document["unity"].values()]
        document["native"] = "completed" if states == ["completed", "completed"] else "completed_with_problems"
    else:
        document["nextStep"] = "Open the project in Unity and choose Tools > Convert > Import world, or run the command again with --unity-editor and a new output"
    document["status"] = "ok" if document["native"] == "completed" and not document["gaps"] else "partial"
    write_json(project / "Analysis/world-conversion.json", document)
    result = dict(document, gaps=[dict(gap, examples=gap["examples"][:2]) for gap in document["gaps"]], report=str(project / "Analysis/world-conversion.json"))
    if editor:
        result["unity"] = {name: dict(run, problems=run["problems"][:10]) for name, run in document["unity"].items()}
    return result, 0 if document["status"] == "ok" else 1


def command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Unpacked game directory; it is only read. References in the files are paths from this directory")
    parser.add_argument("--output", required=True, help="New directory for the Unity project")
    parser.add_argument("--name", action="append", help="Name of a .lh or .ls file without its ending, repeatable; what it uses comes along. Default: all")
    parser.add_argument("--materials", metavar="FILE", help="JSON that gives the material types of the game their own shaders: {type: {shader, name, properties, modes, numbers}}")
    parser.add_argument("--unity-editor", help="Unity executable that builds and checks the assets in the background. Without it the project is written and the assets are not built yet")
    parser.add_argument("--budget-seconds", type=seconds(60, 7200), default=3600, help="Limit for each of the two Editor runs")
    command_help(parser, inputs=(".lh and .ls node trees as JSON, .lm meshes of version 05 and 0501 and .lani animations of version 04, plain or packed, and pictures as PNG, JPEG, KTX or ASTC. "
                                 "A game that keeps them in files of its own must be unpacked first.",),
                 effects=("Writes a project for the Universal Render Pipeline with meshes, materials, Prefabs, scenes, particle systems and animations, and no LayaAir code. The Editor runs twice without a window.",),
                 conditions=("Exit code 0: built, and everything has a counterpart; 1: there are gaps, or no Editor was given.", "Analysis/world-gaps.json lists what was not converted."),
                 next_steps=("Go through the gaps, then delete Assets/Game/Editor/Conversion. Interfaces are converted with grea source convert-fairygui.",))
    return Command("source", "convert-laya", ("convert-laya",), parser, {}, "Turn models, effects, animations and maps of a LayaAir 2.x game into a Unity project with native assets.", outcome(_convert))
