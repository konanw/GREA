"""Command: put the converted Prefabs of FairyGUI packages beside the original, drawn by the official runtime."""

import argparse
import shutil
from pathlib import Path

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome, seconds


def _compare(args):
    from grea.contracts.interface_packages import COMPARISON
    from grea.features.analyze.prefab_shots import clone
    from grea.features.workflow.editors import find_editor, log_failure
    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.kernel.unity_version import require_project
    from grea.recovery.fairygui import compare

    from .fairygui import _chosen, _source

    runtime = compare.find_runtime(args.runtime and safe(args.runtime))
    root, source = _source(args.source)
    chosen = _chosen(source, args.package)
    project = safe(args.project)
    if not (project / compare.MAP).is_file():
        fail("FAIRYGUI_PROJECT", str(project), f"No project of convert-fairygui: {compare.MAP} is missing", "blocked")
    require_project(project, fail)
    editor = args.unity_editor or find_editor()
    if not editor or not Path(editor).is_file():
        fail("UNITY_EDITOR", str(editor or "--unity-editor"), "Expected the Unity executable", "blocked")
    output = new_output(args.output, [root, project, runtime])
    copy = output / "project"
    try:
        clone(project, copy)
        views, skipped, clockwise = compare.prepare(source, copy, runtime, chosen)
        code = compare.draw(editor, copy, args.budget_seconds)
        work = copy / compare.FOLDER
        finished = (work / "finished.txt").is_file()
        if (work / "editor.log").is_file():
            shutil.copyfile(work / "editor.log", output / "editor.log")
        shutil.move(work / "pictures", output / "pictures")
        rows, failed = [], []
        if (work / "rows.jsonl").is_file():
            shutil.copyfile(work / "rows.jsonl", output / "rows.jsonl")
            rows, failed = compare.measure(output, views)
        problems = (work / "problems.txt").read_text(encoding="utf-8", errors="replace").splitlines() if (work / "problems.txt").is_file() else []
    finally:
        if not args.keep_project:
            shutil.rmtree(copy, ignore_errors=True)
    if not rows and not failed:
        log = output / "editor.log"
        reason = log_failure(log.read_text(encoding="utf-8", errors="replace")) if log.is_file() else None
        fail("FAIRYGUI_COMPARE_FAILED", str(log), f"{reason['message']} {'; '.join(map(str, reason.get('details', [])[:3])) if isinstance(reason.get('details'), list) else ''}".strip() if reason
             else f"Unity drew nothing within {args.budget_seconds} seconds" if code is None else f"Unity ended with code {code} and drew nothing")
    (output / "rows.jsonl").unlink(missing_ok=True)
    (output / "pictures/background.png").unlink(missing_ok=True)
    worst = [row for row in rows if row["share"]][:args.top]
    if worst:
        compare.contact_sheet(output, worst, output / "largest-differences.png")
    drawn = {row["prefab"] for row in rows}
    counts = dict(views=len(views), drawn=len(drawn), pictures=len(rows), empty=sum(row["share"] is None for row in rows), failed=len(failed), skipped=len(skipped), unityErrors=len(problems))
    complete = finished and not failed and not skipped and len(drawn) == len(views)
    document = dict(schemaVersion=1, contract=COMPARISON, status="ok" if complete else "partial" if rows else "not_checked", project=str(project), runtime=dict(path=str(runtime), turnedClockwise=clockwise),
                    counts=counts, summary=compare.summary(rows), rows=rows, failed=failed, skipped=skipped, unityErrors=list(dict.fromkeys(problems))[:50],
                    **(dict(sheet="largest-differences.png") if worst else {}), **({} if finished else dict(stopped="time" if code is None else f"exit code {code}")))
    write_json(output / "comparison.json", document)
    short = {name: document[name] for name in ("status", "runtime", "counts", "summary", "stopped") if name in document}
    largest = [dict(number=number, share=row["share"], prefab=row["prefab"], size=row["size"], **(dict(state=row["state"]) if "state" in row else {})) for number, row in enumerate(worst[:12], 1)]
    return dict(short, largest=largest, failed=failed[:10], skipped=skipped[:10], unityErrors=document["unityErrors"][:5], sheet=str(output / document["sheet"]) if worst else None,
                report=str(output / "comparison.json")), 0 if complete else 1 if rows else 3


def _count(text):
    value = int(text)
    if not 1 <= value <= 200:
        raise argparse.ArgumentTypeError("expected 1..200")
    return value


_count.__name__ = "int"


def fairygui_compare_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="The unpacked directory that was converted; it is only read")
    parser.add_argument("--project", required=True, help="The project convert-fairygui made and built; it is only read, Unity works in a copy")
    parser.add_argument("--runtime", help="Local copy of FairyGUI-unity, the official runtime (https://github.com/fairygui/FairyGUI-unity). It does not come with GREA and is needed")
    parser.add_argument("--output", required=True, help="New directory for the pictures and comparison.json")
    parser.add_argument("--package", action="append", metavar="NAME", help="Name or id of a package to compare, repeatable. Default: all in the project")
    parser.add_argument("--unity-editor", help="Unity executable. Default: the installed supported version")
    parser.add_argument("--top", type=_count, default=24, help="How many of the largest differences go on the sheet")
    parser.add_argument("--budget-seconds", type=seconds(60, 7200), default=1800, help="Limit for the Editor run; what was drawn until then is still measured")
    parser.add_argument("--keep-project", action="store_true", help="Keep the copy of the project with the runtime in it, for looking into a difference")
    command_help(parser, inputs=("Binary packages only: the official runtime does not read the XML packages of early editors.",),
                 effects=("Draws every component at its own size, stretched, and on its other pages, in the background. Writes the pairs of pictures, a sheet of the largest differences and comparison.json.",),
                 conditions=("Exit code 0: everything was drawn on both sides; 1: something failed, was skipped or ran out of time; 3: nothing could be compared.",
                             "It measures and sorts; it does not judge. share is the part of the drawn pixels that differ clearly. Texts always differ a little.",
                             "Still pictures only: animations, scrolling and touches are not compared."),
                 next_steps=("Look at largest-differences.png from the top; the numbers lead to the rows of comparison.json.", "The pictures show the original game: keep them on this computer."))
    return Command("source", "compare-fairygui", ("compare-fairygui",), parser, {}, "Draw FairyGUI components with the official runtime and put them beside the converted Prefabs, sorted by the size of the difference.",
                   outcome(_compare))
