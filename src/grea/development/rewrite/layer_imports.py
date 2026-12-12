"""Compile-diagnosed engine import cleanup before layer classification."""
from pathlib import PurePosixPath

from grea.kernel.io import sha


def common_edits(standalone, editor):
    """Only propose spans proven unused in both successful compilation profiles."""
    profiles = []
    for result in (standalone, editor):
        if not result["assemblies"] or not all(row["success"] for row in result["assemblies"]):
            raise ValueError("Both input compilations must succeed before removing imports")
        rows = {}
        for assembly in result["assemblies"]:
            for file in assembly["imports"]:
                path = PurePosixPath(file["path"])
                if path.parts[:1] == ("Assets",) and ".." not in path.parts and path.suffix == ".cs":
                    rows[file["path"]] = file
        profiles.append(rows)
    left, right = profiles
    for path in sorted(left.keys() & right.keys()):
        source, other = left[path], right[path]
        if source["sha256"] != other["sha256"]:
            raise ValueError(f"Compiler profiles read different source bytes for {path}")
        edits = [edit for edit in source["edits"] if edit in other["edits"]]
        if edits:
            yield dict(path=path, sha256=source["sha256"], edits=edits)


def apply_edits(content, row):
    if sha(content) != row["sha256"]:
        raise ValueError(f'Source no longer matches the compilation input: {row["path"]}')
    boundary = len(content)
    for edit in reversed(row["edits"]):
        start, end = edit["start"], edit["end"]
        if not 0 <= start < end <= boundary or b"\n" in content[start:end] or b"\r" in content[start:end]:
            raise ValueError(f'Invalid import edit in {row["path"]}')
        content = content[:start] + content[end:]
        boundary = start
    return content
