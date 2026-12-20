"""Command that opens a converted Unity mini game in the target Editor and counts what it can load."""

import argparse


def run(args):
    from grea.kernel.errors import fail
    from grea.recovery.unity.unity_minigame_import import import_project

    from ..workflow.editors import find_editor

    editor = args.editor_path or find_editor()
    if not editor:
        fail("EDITOR_MISSING", "--editor-path", "没有找到受支持的 Unity。安装后重试，或用 --editor-path 指定。")
    receipt, report = import_project(args.candidate, args.output, editor, args.budget_seconds, args.previews)
    if report["status"] != "completed":
        fail(report["reason"]["code"], str(receipt), report["reason"]["message"])
    partial = report["unloadablePrefabs"] or report["scriptsLeftOut"] or report["shaderErrors"] or report["counts"]["missingScripts"]
    return dict(status="partial" if partial else "ok", report=str(receipt), project=report["project"], counts=report["counts"],
                unloadablePrefabs=len(report["unloadablePrefabs"]), scriptsLeftOut=len(report["scriptsLeftOut"]),
                shaderErrors=len(report["shaderErrors"]), previews=len(report["previews"]), visual="not_compared")


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", required=True, help="Unity project written by grea source convert-unity-minigame; it is only read")
    parser.add_argument("--output", required=True, help="New directory for the imported project, previews and import.json")
    parser.add_argument("--editor-path", help="Unity Editor executable; default: the installed supported version")
    parser.add_argument("--budget-seconds", type=int, default=3000, help="Time for all Editor runs together")
    parser.add_argument("--previews", type=int, default=12, metavar="NUMBER", help="Prefabs to render as pictures; 0 for none")
    command_help(parser, conditions=("The pictures show the converted Prefabs. They are not compared with the original game.",),
                 effects=("Starts Unity in the background for a copy of the project; the candidate is not changed.",
                          "Generated scripts that do not compile are moved to SourceRecovery/Code/NotCompiled and listed."),
                 next_steps=("Open the project in Unity and read import.json for missing scripts and Shaders with errors.",))
    return Command("project", "import-unity-minigame", (), parser, dict(command="project", action="import-unity-minigame"),
                   "Open a converted Unity or Tuanjie mini game in the target Unity version and check what loads.",
                   structured(lambda args: development_result(args, operation=run)))
