"""Generated text must not inherit the host's newline convention."""

import ast
from collections import defaultdict
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"

# Every text write in src/ sets newline explicitly; writes inside recovery checkpoint dependencies were made
# explicit together with the portable signature keys (2026-12-12), so no exceptions remain.
PENDING_SIGNATURE_REVIEW = {}


def _text_write_mode(mode):
    if isinstance(mode, ast.IfExp):
        return _text_write_mode(mode.body) or _text_write_mode(mode.orelse)
    if not isinstance(mode, ast.Constant) or not isinstance(mode.value, str):
        return False
    flags = set(mode.value)
    return flags <= set("rwax+tb") and "b" not in flags and bool(flags & set("wax+"))


def _argument(call, name, index):
    return next((arg.value for arg in call.keywords if arg.arg == name),
                call.args[index] if len(call.args) > index else None)


def _implicit_text_write(call):
    func = call.func
    name = getattr(func, "attr", getattr(func, "id", ""))
    if name == "write_text":
        newline = _argument(call, "newline", 3)
    else:
        if name in {"fdopen", "NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile"}:
            mode_index = {"NamedTemporaryFile": 0, "TemporaryFile": 0}.get(name, 1)
            newline_index = {"NamedTemporaryFile": 3, "TemporaryFile": 3}.get(name, 4)
        elif name == "open":
            # Builtins and io.open take the path first. Path.open takes the mode first.
            path_first = isinstance(func, ast.Name) or ast.unparse(func.value) in {"io", "builtins"}
            mode_index = int(path_first)
            newline_index = mode_index + 4
        else:
            return False
        if not _text_write_mode(_argument(call, "mode", mode_index)):
            return False
        newline = _argument(call, "newline", newline_index)
    return newline is None or isinstance(newline, ast.Constant) and newline.value is None


def test_text_writes_explicitly_set_newline():
    violations = defaultdict(list)
    for path in sorted(SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, ast.Call) and _implicit_text_write(node):
                violations[path.relative_to(SRC).as_posix()].append(node.lineno)
    unexpected = {
        path: sorted(lines) for path, lines in violations.items()
        if len(lines) > PENDING_SIGNATURE_REVIEW.get(path, 0)
    }
    stale = {
        path: count - len(violations.get(path, ()))
        for path, count in PENDING_SIGNATURE_REVIEW.items()
        if len(violations.get(path, ())) < count
    }
    assert not unexpected, f"Text writes missing an explicit newline (path and lines): {unexpected}"
    assert not stale, f"Shrink the recovery signature exception list by these counts: {stale}"
