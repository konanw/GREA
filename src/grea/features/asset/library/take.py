"""Copy chosen assets out of the indexed directory, with everything they refer to and a record of where they came from."""
import shutil

from grea.common import hash_file
from grea.contracts.asset_library import SOURCES
from grea.kernel import asset_sources
from grea.kernel.errors import fail
from grea.kernel.io import safe, write_json

MOST = 20000


def _with_uses(index, names):
    """``({path: row of the index}, chosen paths, [(user, missing path)])``; what an asset uses is followed to the end."""
    found, missing = {}, []
    queue = [index.asset(name) for name in dict.fromkeys(map(str, names))]
    chosen = {row["path"] for row in queue}
    while queue:
        row = queue.pop()
        if row["path"] in found:
            continue
        found[row["path"]] = row
        if len(found) > MOST:
            fail("ASSET_TAKE_LIMIT", row["path"], f"These assets refer to more than {MOST} files; take fewer at a time", "blocked")
        for link in index.rows("SELECT target FROM links WHERE asset=?", (row["id"],)):
            other = index.rows("SELECT * FROM assets JOIN texts ON asset=id WHERE path=?", (link["target"],))
            if other:
                queue += other
            else:
                missing.append(dict(file=row["path"], missing=link["target"]))
    return found, chosen, missing


def take(index, names, output):
    """Copy into ``output``, a new directory or one that was filled this way before. Paths stay as they are below the indexed directory, so that
    references between the files still hold. A file with other content is never replaced."""
    output = safe(output)
    root = index.root.resolve()
    if output == root or output.is_relative_to(root) or root.is_relative_to(output):
        fail("ASSET_TAKE_OUTPUT", str(output), "Take assets into a directory outside of the indexed one", "blocked")
    record = output / asset_sources.RECORD
    before = {row["file"]: row for row in asset_sources.read(record)["files"]} if record.is_file() else {}
    if output.exists() and not record.is_file() and any(output.iterdir()):
        fail("ASSET_TAKE_OUTPUT", str(output), "This directory has other files and no record of taken assets; name a new one", "blocked")
    found, chosen, missing = _with_uses(index, names)
    rows, copies = dict(before), []
    for path, row in sorted(found.items()):
        file = index.file(path)
        identity = hash_file(file)["sha256"]
        target = output / path
        if target.exists() and hash_file(target)["sha256"] != identity:
            fail("ASSET_TAKE_CONFLICT", str(target), "This file is there already with other content; nothing was copied. Take into another directory", "blocked")
        if not target.exists():
            copies.append((file, target))
        earlier = before.get(path, {})
        rows[path] = dict(file=path, sha256=identity, origin=path, package=row["package"], originalPath=row["original"],
                          reason="selected" if path in chosen or earlier.get("reason") == "selected" else "used",
                          # Without a rule for it, what a person wrote into the record since then is kept.
                          provenance=index.config.provenance(row["text"]) or earlier.get("provenance", {}))
    for file, target in copies:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, target)
    write_json(record, dict(contract=SOURCES, files=[rows[path] for path in sorted(rows)]))
    lacking = [dict(file=path, missing=absent) for path in sorted(found) if (absent := asset_sources.lacking(rows[path]["provenance"]))]
    restrictions = sorted({text for path in found for text in rows[path]["provenance"].get("restrictions", ())})
    return dict(status="ok" if not lacking and not missing else "incomplete", output=str(output), record=str(record), files=len(found), copied=len(copies), selected=sorted(chosen),
                bytes=sum(row["bytes"] for row in found.values()), withoutSource=len(lacking), lacking=lacking[:20], missingFiles=missing[:20], missingFileCount=len(missing),
                restrictions=restrictions, index=index.freshness(found.values()))
