"""The working tree of an acceptance run: what steps changed in it, how they left it, and what they made."""

from fnmatch import fnmatchcase
import hashlib
import os
from pathlib import Path
import shutil

from grea.kernel.io import load, read, write_json

from .merge_gate import changed_files, git

LEFT = "left.json"


def private(tree, name):
    """A file of ours next to the index of this working tree, where it is never part of the tree."""
    return Path(tree) / git(tree, "rev-parse", "--git-path", name)


def head(tree):
    return git(tree, "rev-parse", "HEAD")


def changes(tree, generated=()):
    """Files that differ from the commit: those the steps may write, and all others. Ignored files are not looked at."""
    names = changed_files(tree)
    own = [name for name in names if any(fnmatchcase(name, glob) for glob in generated)]
    return own, [name for name in names if name not in own]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _state(tree, names):
    return {name: digest(tree / name) if (tree / name).is_file() else None for name in names}


def _copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _keep(tree, state, folder):
    for name, value in state.items():
        if value:
            _copy(tree / name, folder / "files" / name)
    write_json(folder / LEFT, state)


def leave(tree, generated, folder):
    """Keep the generated files as a step left them, so that a later step can start from exactly there."""
    _keep(tree, _state(tree, changes(tree, generated)[0]), folder)


def put_back(tree, generated, folder, aside):
    """Give the generated files the content that the earlier step in ``folder`` left, or that of the commit for None.

    What was there before goes to ``aside`` first; nothing is lost.
    """
    names = changes(tree, generated)[0]
    now = _state(tree, names)
    wanted = load(read(folder / LEFT)) if folder else {}
    if now == wanted:
        return False
    if now:
        _keep(tree, now, aside)
    for name in names:
        if name in wanted:
            continue
        if git(tree, "ls-tree", "--name-only", "HEAD", "--", name):
            git(tree, "checkout", "HEAD", "--", name)
        else:
            git(tree, "rm", "--cached", "--quiet", "--ignore-unmatch", "--", name)
            (tree / name).unlink(missing_ok=True)
    for name, value in wanted.items():
        if value:
            _copy(folder / "files" / name, tree / name)
        else:
            (tree / name).unlink(missing_ok=True)
    return True


def product(path):
    """Identity of a file or folder a step made: a digest of names, links, execute bits and content."""
    path = Path(path)
    rows = [path] if path.is_file() else sorted(row for row in path.rglob("*") if row.is_symlink() or row.is_file())
    if not rows:
        return None
    total, size, newest = hashlib.sha256(), 0, 0
    for row in rows:
        name = row.relative_to(path).as_posix()
        if row.is_symlink():
            mark = "link " + os.readlink(row)
        else:
            info = row.stat()
            size, newest = size + info.st_size, max(newest, info.st_mtime)
            mark = f"{'x' if info.st_mode & 0o100 and os.name != 'nt' else '-'} {digest(row)}"
        total.update(f"{name}\0{mark}\n".encode())
    return dict(path=str(path), sha256=total.hexdigest(), bytes=size, writtenAt=newest)
