"""FairyGUI commands: list the interface packages of a source, and turn them into a native Unity interface."""

import argparse

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome, seconds


def _source(path):
    from grea.kernel.errors import fail
    from grea.kernel.io import safe

    root = safe(path)
    if not root.is_dir():
        fail("FAIRYGUI_SOURCE", str(root), "Expected an unpacked source directory", "blocked")
    from grea.recovery.fairygui.find import Source

    return root, Source(root)


def _inspect(args):
    from grea.kernel.io import new_output, write_json
    from grea.recovery.fairygui.find import listing

    root, source = _source(args.source)
    output = new_output(args.output, [root])
    document = listing(source)
    write_json(output / "packages.json", document)
    packages = [dict(name=row["name"], id=row["id"], file=row["file"], components=len(row["components"]), atlases=f"{sum(atlas['found'] for atlas in row['atlases'])}/{len(row['atlases'])}",
                     missingItems=len(row["missingItems"])) for row in document["packages"]]
    result = dict(status=document["status"], counts=document["counts"], packages=packages[:40], packageCount=len(packages), duplicates=len(document["duplicates"]), report=str(output / "packages.json"))
    return result, {"ok": 0, "partial": 1, "not_checked": 3}[document["status"]]


def _fonts(values):
    from grea.kernel.errors import fail
    from grea.kernel.io import safe

    fonts = {}
    for value in values:
        name, mark, path = value.partition("=")
        if not mark:
            name, path = "", value
        file = safe(path)
        if not file.is_file() or file.suffix.lower() not in (".ttf", ".otf", ".ttc"):
            fail("FAIRYGUI_FONT", value, "Expected FILE or NAME=FILE with a TTF, OTF or TTC font", "blocked")
        fonts[name] = file
    return fonts


def _chosen(source, wanted):
    from grea.kernel.errors import fail

    if not wanted:
        return None
    chosen = {found.package.id for found in source.packages.values() if found.package.id in wanted or found.package.name in wanted}
    known = {name for found in source.packages.values() for name in (found.package.id, found.package.name)}
    if missing := sorted(set(wanted) - known):
        fail("FAIRYGUI_PACKAGE", ", ".join(missing), "No such package in the source; see grea source inspect-fairygui", "blocked")
    return chosen


def _convert(args):
    from grea.contracts.interface_packages import CONVERSION
    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.fairygui.project import build, write

    root, source = _source(args.source)
    if not source.packages:
        fail("FAIRYGUI_NOT_FOUND", str(root), "The source holds no FairyGUI package", "blocked")
    fonts, chosen = _fonts(args.font or ()), _chosen(source, args.package)
    editor = safe(args.unity_editor) if args.unity_editor else None
    if editor and not editor.is_file():
        fail("UNITY_EDITOR", str(editor), "Expected the Unity executable", "blocked")
    project = new_output(args.output, [root, *fonts.values()])
    document = dict(schemaVersion=1, contract=CONVERSION, project=str(project), native="not_run", **write(source, project, chosen, fonts))
    if editor:
        document["unity"] = build(project, editor, args.budget_seconds)
        states = [run["status"] for run in document["unity"].values()]
        document["native"] = "completed" if states == ["completed", "completed"] else "completed_with_problems"
    else:
        document["nextStep"] = "Open the project in Unity and choose Tools > Convert > Import interface, or run the command again with --unity-editor and a new output"
    document["status"] = "ok" if document["native"] == "completed" and not document["gaps"] else "partial"
    write_json(project / "Analysis/interface-conversion.json", document)
    result = dict(document, gaps=[dict(gap, examples=gap["examples"][:2]) for gap in document["gaps"]], report=str(project / "Analysis/interface-conversion.json"))
    if editor:
        result["unity"] = {name: dict(run, problems=run["problems"][:10]) for name, run in document["unity"].items()}
    return result, 0 if document["status"] == "ok" else 1


def fairygui_commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Unpacked game directory; it is only read. Packages are found by their content, whatever their names")
    parser.add_argument("--output", required=True, help="New directory for packages.json")
    command_help(parser, inputs=("Plain, Brotli and zlib packages of version 1 to 7. Their pictures are looked up beside them, through the index of a cache that renamed files, "
                                 "and through config.json of Cocos bundles.",),
                 effects=("Reads the source; writes one report.",),
                 conditions=("Exit code 0: every picture and reference was found; 1: something is missing, see atlases and missingItems; 3: no package in the source.",),
                 next_steps=("grea source convert-fairygui --source DIR --output PROJECT",))
    yield Command("source", "inspect-fairygui", ("inspect-fairygui",), parser, {}, "Find the FairyGUI interface packages of a source and list their components, pictures, dependencies and what is missing.",
                  outcome(_inspect))

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Unpacked game directory; it is only read")
    parser.add_argument("--output", required=True, help="New directory for the Unity project")
    parser.add_argument("--package", action="append", metavar="NAME", help="Name or id of a package to convert, repeatable; what it uses from others comes along. Default: all")
    parser.add_argument("--font", action="append", metavar="[NAME=]FILE", help="Font file for texts; with NAME only for the texts that ask for this font. Repeatable. Default: a font of the system, "
                        "which a phone may not have")
    parser.add_argument("--unity-editor", help="Unity executable that builds and checks the Prefabs in the background. Without it the project is written and the Prefabs are not built yet")
    parser.add_argument("--budget-seconds", type=seconds(60, 7200), default=3600, help="Limit for each of the two Editor runs")
    command_help(parser, inputs=("The same sources as inspect-fairygui. Fonts are copied into the project: use ones you may ship.",),
                 effects=("Writes a project with uGUI and TextMesh Pro Prefabs, sprites, atlases, fonts and animations, and no FairyGUI code. The Editor runs twice without a window: once to build, once to look for lost references.",),
                 conditions=("Exit code 0: built, and everything has a counterpart; 1: there are gaps, or no Editor was given.",
                             "Analysis/interface-gaps.json lists every feature that was not converted, with the component and object."),
                 next_steps=("Go through the gaps, then delete Assets/Game/Editor/Conversion. Views are opened and filled by scripts of your own.",))
    yield Command("source", "convert-fairygui", ("convert-fairygui",), parser, {}, "Turn FairyGUI interface packages into a Unity project with native Prefabs, states, lists, controls and animations.",
                  outcome(_convert))
