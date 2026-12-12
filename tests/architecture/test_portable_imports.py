"""POSIX-only modules stay behind a platform check, so every module and test still imports on Windows.

fcntl is reached only through grea.host.files (lock_descriptor / file_lock), which uses LockFileEx on Windows.
Other POSIX-only modules must be imported inside a try/except ImportError or under an os.name / sys.platform check.
The check covers src/, tests/ and the Python assets shipped in plugin/ (copied into workspaces and run there), which
run on every host; standalone maintenance scripts under scripts/ (process-group watchdogs, RSS benchmarks) are POSIX
tools. Shipped assets cannot import grea, so they may import fcntl only inside an os.name / sys.platform branch.
"""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POSIX_ONLY = {"fcntl", "termios", "tty", "pty", "pwd", "grp", "resource"}
OWNERS = {Path("src/grea/host/files.py")}


def _guarded(node, parents):
    """True when an import sits inside a try that catches ImportError or under an if that tests the platform."""
    for parent in parents:
        if isinstance(parent, ast.Try) and any(
                isinstance(h.type, ast.Name) and h.type.id in ("ImportError", "ModuleNotFoundError")
                or isinstance(h.type, ast.Tuple) and any(getattr(e, "id", "") in ("ImportError", "ModuleNotFoundError") for e in h.type.elts)
                for h in parent.handlers):
            return True
        if isinstance(parent, (ast.If, ast.IfExp)) and any(
                isinstance(n, ast.Attribute) and n.attr in ("name", "platform")
                for n in ast.walk(parent.test)):
            return True
    return False


def unguarded_posix_imports():
    found = []
    for path in sorted([*ROOT.glob("src/**/*.py"), *ROOT.glob("tests/**/*.py"), *ROOT.glob("plugin/**/*.py")]):
        rel = path.relative_to(ROOT)
        if rel in OWNERS:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        stack = [(tree, [])]
        while stack:
            node, parents = stack.pop()
            names = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module.split(".")[0]]
            for name in names:
                strict = name == "fcntl" and rel.parts[0] != "plugin"
                if name in POSIX_ONLY and (strict or not _guarded(node, parents)):
                    found.append(f"{rel.as_posix()}:{node.lineno} imports {name}")
            for child in ast.iter_child_nodes(node):
                stack.append((child, [*parents, node]))
    return found


def zero_signal_probes():
    """os.kill(pid, 0) probes a PID on POSIX but sends CTRL_C_EVENT to the whole console group on Windows, which
    interrupts the caller itself. Liveness checks go through grea.host.interactive.probe_pid."""
    found = []
    for path in sorted([*ROOT.glob("src/**/*.py"), *ROOT.glob("tests/**/*.py"), *ROOT.glob("plugin/**/*.py")]):
        rel = path.relative_to(ROOT)
        if rel == Path("src/grea/host/interactive.py"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "kill"
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "os" and len(node.args) == 2
                    and isinstance(node.args[1], ast.Constant) and node.args[1].value == 0):
                found.append(f"{rel.as_posix()}:{node.lineno} os.kill(..., 0)")
    return found


class PortableImportTests(unittest.TestCase):
    def test_posix_only_modules_are_guarded(self):
        self.assertEqual(unguarded_posix_imports(), [])

    def test_process_liveness_never_sends_signal_zero(self):
        self.assertEqual(zero_signal_probes(), [])


if __name__ == "__main__":
    unittest.main()
