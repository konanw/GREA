"""Make generated files again in a temporary copy and compare them with the ones in the project."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from grea.kernel.errors import fail

RUN_AGAIN = "Run the generator in the project and commit its result. Do not merge generated files by hand."


def _match(root, patterns):
    found = {}
    for pattern in patterns:
        if Path(pattern).is_absolute() or ".." in Path(pattern).parts:
            fail("MERGE_CHECK_CONFIG", pattern, "Expected a path below root")
        for path in root.glob(pattern):
            if path.is_file():
                found[path.relative_to(root).as_posix()] = path
    return found


def _content(path):
    """Bytes to compare. Git may check text out with other line endings than the generator writes."""
    raw = path.read_bytes()
    return raw if b"\0" in raw else raw.replace(b"\r\n", b"\n")


def _first_difference(old, new):
    if b"\0" in old or b"\0" in new:
        return None
    before, after = old.split(b"\n"), new.split(b"\n")
    return next((index for index, (a, b) in enumerate(zip(before, after), 1) if a != b), min(len(before), len(after)) + 1)


def _name(path, project):
    path = path.resolve()
    return path.relative_to(project).as_posix() if path.is_relative_to(project) else os.path.relpath(path, project).replace("\\", "/")


def compare(item, root, project, edited, counts):
    """Problems of one generated group. With ``edited``, only when one of its files or inputs changed."""
    kept, inputs = _match(root, item["files"]), _match(root, item["inputs"])
    if not inputs:
        fail("MERGE_CHECK_CONFIG", f"generated.{item['id']}.inputs", "No file matches")
    if edited is not None and not edited & {path.resolve() for path in (*kept.values(), *inputs.values())} \
            and not any(path.is_relative_to(root) and _covers(path.relative_to(root).as_posix(), item) for path in edited):
        counts["generatorsUnchanged"] += 1
        return []
    before = {name: _content(path) for name, path in kept.items()}

    def problem(rule, name, line, reason, fix=RUN_AGAIN):
        return dict(rule=rule, file=_name(root / name, project), line=line, reason=reason, fix=fix, generated=item["id"])

    with tempfile.TemporaryDirectory(prefix="grea-merge-check-", ignore_cleanup_errors=True) as folder:
        copy = Path(folder).resolve() / "copy"
        for name, path in inputs.items():
            target = copy / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        program = shutil.which(item["command"][0], path=None) or item["command"][0]
        try:
            done = subprocess.run([program, *item["command"][1:]], cwd=copy, stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=item.get("timeoutSeconds", 600))
            said = (done.stderr or done.stdout).decode("utf-8", "replace").strip().splitlines()
            error = None if done.returncode == 0 else f"exit code {done.returncode}{': ' + said[-1][:300] if said else ''}"
        except (OSError, subprocess.TimeoutExpired) as failure:
            error = str(failure)[:300]
        place = next(iter(sorted(kept)), item["files"][0])
        if error:
            return [problem("generator-failed", place, None, f"The generator {item['id']} did not finish: {error}",
                            "Run it by hand to see the full message, and check that inputs lists every file it reads.")]
        after = {name: _content(path) for name, path in _match(copy, item["files"]).items()}
    if not after:
        return [problem("generator-failed", place, None, f"The generator {item['id']} wrote none of its files in the temporary copy",
                        "It must write below its working folder, not to a fixed path.")]
    if {name: _content(path) for name, path in _match(root, item["files"]).items()} != before:
        return [problem("generator-failed", place, None, f"The generator {item['id']} changed the project itself instead of the temporary copy",
                        "Check the files with Git, then make the command write below its working folder.")]
    counts["generatedFiles"] += len(after)
    found = [problem("generated-differs", name, None, "The generator makes this file, but it is not in the project") for name in sorted(after.keys() - before.keys())]
    found += [problem("generated-differs", name, None, "The generator no longer makes this file") for name in sorted(before.keys() - after.keys())]
    return found + [problem("generated-differs", name, _first_difference(before[name], after[name]), "The file differs from what the generator makes now")
                    for name in sorted(before.keys() & after.keys()) if before[name] != after[name]]


def _covers(name, item):
    """Whether a file that no longer exists belonged to this group."""
    path = Path(name)
    return any(path.match(pattern) or name == pattern or "**" in pattern and name.startswith(pattern.split("**")[0])
               for pattern in (*item["files"], *item["inputs"]))
