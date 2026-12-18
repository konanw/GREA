"""Every Unity launch checks the project's Editor version first.

Unity upgrades a project it opens in batch mode without asking.  A function that builds a command line with
``-projectPath`` must therefore call ``grea.kernel.unity_version.require_project`` itself, so a project saved with
another Editor stops with ``UNITY_PROJECT_VERSION`` instead of being upgraded.
"""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src/grea"
# Functions that only record a command line for a person to run; they start nothing.
RECORDED_ONLY = {"src/grea/recovery/editor/native_font_stage.py"}


def launches():
    for path in sorted(SOURCE.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and node.value == "-projectPath"
                    and isinstance(parents.get(node), (ast.List, ast.Tuple))):
                continue
            owner = node
            while owner in parents and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                owner = parents[owner]
            yield relative, node.lineno, owner


def guarded(function):
    return any(isinstance(call, ast.Call) and getattr(call.func, "id", getattr(call.func, "attr", None)) == "require_project"
               for call in ast.walk(function))


class UnityLaunchGuardTests(unittest.TestCase):
    def test_every_launch_checks_the_project_version(self):
        found = list(launches())
        self.assertGreater(len(found), 20)
        missing = [f"{path}:{line}" for path, line, owner in found
                   if path not in RECORDED_ONLY and not (isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef))
                                                         and guarded(owner))]
        self.assertEqual([], missing, "Call require_project(project) before starting Unity on it")

    def test_recorded_only_entries_still_exist(self):
        self.assertEqual(RECORDED_ONLY, RECORDED_ONLY & {path for path, _, _ in launches()})


if __name__ == "__main__":
    unittest.main()
