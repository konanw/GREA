"""An unpacked source directory: its files, packed or plain, and the references between them."""

import json
import posixpath
from pathlib import Path, PurePosixPath

import brotli

from grea.kernel.errors import fail

CHUNKED = (".lm", ".lani")


def _is_text(raw):
    """Packed data may begin with any byte, also with a bracket."""
    try:
        raw.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def content(raw, name):
    """The plain bytes of a file; mini games often keep them packed with Brotli under the same name."""
    if b"LAYA" in raw[:12] if name.lower().endswith(CHUNKED) else _is_text(raw):
        return raw
    try:
        return brotli.decompress(raw)
    except brotli.error:
        return raw


class Source:
    """An unpacked directory. A reference is a path from the file that holds it, as LayaAir exports it, or from this directory."""

    def __init__(self, root):
        self.root = Path(root)
        self.files = {path.relative_to(self.root).as_posix(): path for path in sorted(self.root.rglob("*")) if path.is_file() and not path.is_symlink()}

    def find(self, name):
        return self.files.get(name)

    def read(self, name):
        return content(self.files[name].read_bytes(), name)

    def document(self, name):
        try:
            return json.loads(self.read(name).decode("utf-8-sig"))
        except (ValueError, RecursionError) as error:
            raise ValueError(f"Not a JSON document: {error}") from error

    def resolve(self, owner, name):
        """The file that a reference in ``owner`` means; the reference itself when there is no such file."""
        if not name:
            return ""
        near = posixpath.normpath(posixpath.join(posixpath.dirname(owner), name))
        return next((path for path in (near, posixpath.normpath(name)) if path in self.files), near if name.startswith("..") else name)

    def ending(self, *suffixes):
        return [name for name in self.files if name.lower().endswith(suffixes)]

    def trees(self):
        """The .lh and .ls files that hold a node tree of LayaAir 2.x, and the .ls and .lh files that hold something else."""
        trees, others = [], []
        for name in self.ending(".lh", ".ls"):
            if name.lower().endswith(".lanit.ls"):  # an animation baked into a picture; its mesh reports it
                continue
            try:
                document = self.document(name)
                known = isinstance(document, dict) and isinstance(document.get("data"), dict) and "type" in document["data"]
            except ValueError:
                document, known = None, False
            if known:
                trees.append(name)
            else:
                others.append((name, "newer" if isinstance(document, dict) and "_$ver" in document else "damaged"))
        return trees, others


def required(source, names):
    if not names:
        fail("LAYA_NOT_FOUND", str(source.root), "The source holds no .lh or .ls file to convert", "blocked")
    return names


def stem(name):
    return PurePosixPath(name).stem
