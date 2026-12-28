"""Command that lets Unity build the assets of a converted LayaAir game and opens them again."""

import argparse
import shutil

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome, seconds

CONTRACT = "grea-laya-game-import/1"


def _import(args):
    from grea.kernel.errors import DevelopmentError, fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.laya.game import build

    from ..workflow.editors import find_editor

    candidate, editor = safe(args.candidate), args.editor_path or find_editor()
    if not (candidate / "ProjectSettings/ProjectVersion.txt").is_file():
        fail("LAYA_PROJECT", str(candidate), "Expected the UnityProject of grea source convert-laya-game", "blocked")
    if not editor:
        fail("EDITOR_MISSING", "--editor-path", "没有找到受支持的 Unity。安装后重试，或用 --editor-path 指定。", "blocked")
    editor = safe(editor)
    out = new_output(args.output, [candidate])
    project, report = out / "UnityProject", out / "import.json"
    shutil.copytree(candidate, project, ignore=shutil.ignore_patterns("Library", "Temp", "Logs"))
    document = dict(schemaVersion=1, contract=CONTRACT, project=str(project), status="failed")
    try:
        parts = build(project, editor, args.budget_seconds)
    except DevelopmentError as error:
        write_json(report, dict(document, reason=dict(code=error.code, message=error.message)))
        raise
    checks = [part["verification"] for part in parts.values()]
    counts = {name: sum(run.get(name, 0) for run in checks) for name in ("prefabs", "scenes", "nodes", "missingScripts", "missingReferences")}
    problems = [problem for part in parts.values() for run in part.values() for problem in run["problems"]]
    document.update(status="completed" if not problems and not counts["missingScripts"] and not counts["missingReferences"] else "completed_with_problems",
                    counts=counts, problems=problems, unity=next((run["unity"] for run in checks), None), parts={name: {run: dict(row, problems=len(row["problems"])) for run, row in part.items()} for name, part in parts.items()})
    write_json(report, document)
    return dict(document, problems=problems[:10], problemCount=len(problems), report=str(report)), 0 if document["status"] == "completed" else 1


def command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", required=True, help="UnityProject written by grea source convert-laya-game; it is only read")
    parser.add_argument("--output", required=True, help="New directory for the imported project and import.json")
    parser.add_argument("--editor-path", help="Unity Editor executable; default: the installed supported version")
    parser.add_argument("--budget-seconds", type=seconds(60, 14400), default=7200, help="Limit for each Editor run")
    command_help(parser, effects=("Starts Unity in the background, up to four times, for a copy of the project; the candidate is not changed.",),
                 conditions=("Exit code 0: everything was built and no reference is lost; 1: see problems in import.json. The pictures are not compared with the original game.",),
                 next_steps=("Open the project in Unity and go through UnityProject/Analysis for what was not converted.",))
    return Command("project", "import-laya-game", (), parser, {}, "Build the Prefabs, scenes and materials of a converted LayaAir game in Unity and check them.", outcome(_import))
