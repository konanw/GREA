"""Tell whether two builds delivered the same bytes, and otherwise where they differ and what may explain it."""

from pathlib import Path

from grea.kernel.io import load, read, sha
from grea.kernel.output_limits import MANIFEST_BYTES, MANIFEST_NODES

from . import mobile
from .artifact import data_entries, read_manifest

LIMIT = 50


def entry_digests(path):
    if path.suffix in (".apk", ".aab"):
        return mobile.entry_digests(path)
    rows = data_entries(path)
    if rows is None:
        return None
    result = {}
    with path.open("rb") as stream:
        for name, offset, size in rows:
            stream.seek(offset)
            result[name] = sha(stream.read(size))
    return result


def changed(left, right):
    """Names whose value differs or exists on one side only."""
    return sorted(name for name in left.keys() | right.keys() if left.get(name) != right.get(name))


def inputs(build, manifest):
    path = Path(build) / "inputs.json"
    if not path.is_file():
        return None
    raw = read(path, max_bytes=MANIFEST_BYTES)
    rows = load(raw, max_nodes=MANIFEST_NODES)["files"]
    return {row["path"]: row["sha256"] for row in rows} if len(rows) == manifest["source"]["inputFiles"] else None


def compare(left, right):
    (a, left_root), (b, right_root) = read_manifest(left), read_manifest(right)
    identical = a["artifact"]["contentSha256"] == b["artifact"]["contentSha256"]
    before, after = ({row["path"]: row["sha256"] for row in manifest["files"]} for manifest in (a, b))
    files = []
    for name in changed(before, after):
        row = dict(path=name, change="added" if name not in before else "removed" if name not in after else "modified")
        if row["change"] == "modified" and name.endswith((".data", ".apk", ".aab")):
            first, second = entry_digests(left_root / name), entry_digests(right_root / name)
            if first is not None and second is not None:
                row["entries"] = changed(first, second)
        files.append(row)
    settings = [f"{group}.{name}" for group in ("tools", "parameters") for name in changed(a[group], b[group])]
    sources, targets = inputs(left, a), inputs(right, b)
    names = [] if sources is None or targets is None else changed(sources, targets)
    same_inputs = a["source"]["inputsSha256"] == b["source"]["inputsSha256"]
    return dict(identical=identical, left=a["artifact"]["contentSha256"], right=b["artifact"]["contentSha256"],
                files=files[:LIMIT], fileCount=len(files), sameInputs=same_inputs, inputs=names[:LIMIT], inputCount=len(names),
                settings=settings)
