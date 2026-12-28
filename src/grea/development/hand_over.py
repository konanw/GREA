"""Bring files that Git ignores from the working copy in which they were made to the one that takes over the code.

Pictures, models and generated scenes often stay out of Git, so a merge brings the code that uses them and not the files.
Copying by hand forgets some, brings half-finished ones, or brings a .meta whose GUID already belongs to another file.
Nothing is written before everything was checked, and what is replaced is kept."""
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess

from grea.kernel.errors import fail
from grea.kernel.io import new_output, safe, sha, write_json

CONTRACT = "grea-hand-over/1"
GUID = re.compile(rb"^guid: ([0-9a-f]{32})\s*$", re.M)
SHOWN = 50
# Made anew by every program that needs it; taking it along only breaks the other copy.
NEVER = {"library", "temp", "obj", "logs", "node_modules", "__pycache__", ".git", "usersettings"}


def _git(root, *arguments, ok=(0,)):
    done = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, timeout=120)
    if done.returncode not in ok:
        fail("HAND_OVER_GIT", root, done.stderr.decode("utf-8", "replace").strip()[-600:] or "Git failed")
    return done


def _top(path):
    path = safe(path)
    if not path.is_dir():
        fail("HAND_OVER_COPY", path, "Name the folder of a working copy")
    return safe(_git(path, "rev-parse", "--show-toplevel").stdout.decode("utf-8").strip())


def _names(raw):
    return [name.decode("utf-8", "surrogateescape") for name in raw.split(b"\0") if name]


def _files(root, paths):
    """Ignored files below the paths, with the .meta of each and of the folders that hold them."""
    found = set(_names(_git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", *paths).stdout))
    ignored = set(found)
    for name in found:
        for part in (PurePosixPath(name), *PurePosixPath(name).parents):
            if (root / f"{part}.meta").is_file():
                ignored.add(f"{part}.meta")
    tracked = set(_names(_git(root, "ls-files", "-z").stdout))
    return sorted(name for name in ignored - tracked if not NEVER & {part.casefold() for part in PurePosixPath(name).parts})


def _metas(root):
    """{GUID: file} of a Unity project, without what Unity made itself."""
    found = {}
    for name in _names(_git(root, "ls-files", "-z", "--cached", "--others", "--", "*.meta").stdout):
        path = root / name
        if path.is_file() and not NEVER & {part.casefold() for part in PurePosixPath(name).parts} and (match := GUID.search(path.read_bytes())):
            found[match[1].decode()] = name
    return found


def _merged(source, target):
    """The code first: files whose code is missing here cannot be used, and the next merge may bring others."""
    commit = _git(source, "rev-parse", "HEAD").stdout.decode().strip()
    done = _git(target, "merge-base", "--is-ancestor", commit, "HEAD", ok=(0, 1, 128))
    if done.returncode:
        fail("HAND_OVER_NOT_MERGED", commit[:12], "The commit of the other working copy is not part of this one. Merge the code first, then bring the files")
    open_ = _names(_git(source, "status", "--porcelain", "-z", "--untracked-files=no").stdout)
    if open_:
        fail("HAND_OVER_UNCOMMITTED", source, f"{len(open_)} changes of the other working copy are not committed, for example {open_[0][3:]}")
    return commit


def hand_over(source, target, paths, output, *, apply=False, replace=False):
    source, target = _top(source), _top(target)
    if source == target:
        fail("HAND_OVER_COPY", source, "Both are the same working copy")
    for path in paths:
        if PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts or path.startswith(":"):
            fail("HAND_OVER_PATH", path, "Name paths inside of the working copy, for example Assets/Art/Town")
    commit = _merged(source, target)
    names, empty = _files(source, paths), [path for path in paths if not _files(source, [path])]
    if empty:
        fail("HAND_OVER_NOTHING", empty[0], "The other working copy has no ignored file there. Files that Git keeps come with a merge")
    guids, rows, problems = _metas(target), [], []
    tracked = set(_names(_git(target, "ls-files", "-z").stdout))
    for name in names:
        path = source / name
        if path.is_symlink() or any(parent.is_symlink() for parent in (target / name).parents if parent.is_relative_to(target)):
            problems.append(dict(code="LINK", path=name, message="Links are not followed"))
            continue
        raw, ours = path.read_bytes(), target / name
        state = "new" if not ours.is_file() else "same" if ours.read_bytes() == raw else "differs"
        rows.append(dict(path=name, sha256=sha(raw), bytes=len(raw), state=state))
        if name in tracked:
            problems.append(dict(code="KEPT_BY_GIT", path=name, message="Here Git keeps this file; bring it with a merge"))
        if name.endswith(".meta") and (match := GUID.search(raw)):
            other = guids.get(match[1].decode())
            if other and other != name and not (source / other).is_file():
                problems.append(dict(code="GUID_MOVED", path=name, message=f"Here {other} has this GUID. Delete it together with its file if it was renamed"))
            elif other and other != name:
                problems.append(dict(code="GUID_TWICE", path=name, message=f"{other} has the same GUID"))
            if ours.is_file() and (mine := GUID.search(ours.read_bytes())) and mine[1] != match[1]:
                problems.append(dict(code="GUID_CHANGED", path=name, message="Here the file has another GUID; everything that refers to it would lose it"))
    taken = {tuple(PurePosixPath(path).parts) for path in paths}
    extra = [name for name in _files(target, paths) if name not in set(names) and any(PurePosixPath(name).parts[:len(part)] == part for part in taken)]
    counts = {state: sum(row["state"] == state for row in rows) for state in ("new", "differs", "same")}
    result = dict(contract=CONTRACT, source=str(source), target=str(target), commit=commit, paths=list(paths), counts=counts, bytes=sum(row["bytes"] for row in rows if row["state"] != "same"),
                  problems=problems, onlyHere=extra[:SHOWN], onlyHereCount=len(extra), applied=False)
    output = new_output(output, [source, target])
    if problems:
        status = "needs_action"
    elif not apply:
        status = "ok"
    elif counts["differs"] and not replace:
        problems.append(dict(code="DIFFERS", path=next(row["path"] for row in rows if row["state"] == "differs"),
                             message=f"{counts['differs']} files are already here with other content. Look at the list, then add --replace"))
        status = "needs_action"
    else:
        _copy(source, target, [row for row in rows if row["state"] != "same"], output)
        result["applied"], status = True, "ok"
    write_json(output / "hand-over.json", dict(result, files=rows))
    return dict(result, status=status, problems=problems[:SHOWN], problemCount=len(problems), differs=[row["path"] for row in rows if row["state"] == "differs"][:SHOWN], report=str(output / "hand-over.json"))


def _copy(source, target, rows, output):
    """All or none: what was there is put back when something goes wrong on the way."""
    done = []
    try:
        for row in rows:
            old, new, kept = source / row["path"], target / row["path"], output / "before" / row["path"]
            if new.is_file():
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(new, kept)
            new.parent.mkdir(parents=True, exist_ok=True)
            done.append((new, kept))
            shutil.copy2(old, new)
            if sha(new.read_bytes()) != row["sha256"]:
                fail("HAND_OVER_CHANGED", row["path"], "The file changed while it was copied; stop what is still working in the other copy")
    except BaseException:
        for new, kept in reversed(done):
            if kept.is_file():
                shutil.copy2(kept, new)
            else:
                new.unlink(missing_ok=True)
        raise
