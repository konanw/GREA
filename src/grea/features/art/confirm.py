"""What a person decided on the comparison page, bound to the files and the pictures they saw."""

from datetime import datetime, timezone
from pathlib import Path

from grea import __version__
from grea.contracts.art import INVENTORY
from grea.contracts.art_replacement import (COMPARE, COMPARE_DOCUMENT, CONFIRMATIONS, CONFIRMATIONS_DOCUMENT, REVIEW, REVIEW_DOCUMENT)
from grea.kernel.errors import fail
from grea.kernel.io import read as read_bytes, sha

from .library import read_document

NAME = "confirmations.json"


def read(path):
    """{id: decision} of a confirmations file."""
    path = Path(path)
    document = read_document(path / NAME if path.is_dir() else path, CONFIRMATIONS, CONFIRMATIONS_DOCUMENT, "ART_CONFIRMATIONS")
    return {row["id"]: row for row in document["items"]}


def holds(row, root):
    """Whether a confirmation still stands: every file is the picture that was replaced or the one that was accepted."""
    return all((root / file["path"]).is_file() and sha((root / file["path"]).read_bytes()) in (file["sha256"], row["replacement"]) for file in row["files"])


def create(compare_path, review_path, previous=None):
    compare_path = Path(compare_path)
    compare_path = compare_path / "compare.json" if compare_path.is_dir() else compare_path
    document = read_document(compare_path, COMPARE, COMPARE_DOCUMENT, "ART_COMPARE")
    digest = sha(read_bytes(compare_path))
    review = read_document(Path(review_path), REVIEW, REVIEW_DOCUMENT, "ART_REVIEW")
    if review["compareSha256"] != digest:
        fail("ART_REVIEW_STALE", review_path, "这份选择是在另一次对照上做的。打开这次的 index.html 重新选择并导出。")
    folder = compare_path.parent
    for row in document["interfaces"]:
        for side in ("before", "after"):
            if side in row and sha((folder / row[side]["path"]).read_bytes()) != row[side]["sha256"]:
                fail("ART_COMPARE_CHANGED", row[side]["path"], "对照截图后来被改过，不能作为确认的依据。重新运行 art compare。")
    items, shots = {row["id"]: row for row in document["items"]}, {row["prefab"]: row for row in document["interfaces"] if row["status"] == "ok"}
    passed, returned, done = {}, {}, set()
    for row in review["rows"]:
        key = row.get("prefab") or row.get("item")
        if ("prefab" in row) == ("item" in row) or key in done or key not in (shots if "prefab" in row else items):
            fail("ART_REVIEW_ROW", key or "rows", "选择里有这次对照之外的行，或同一行出现了两次。")
        done.add(key)
        held = shots[key]["items"] if "prefab" in row else [key]
        if row["verdict"] == "return":
            if not row.get("reason"):
                fail("ART_REVIEW_REASON", key, "退回要写原因，出图的人要看。")
            if set(row.get("items", ())) - set(held):
                fail("ART_REVIEW_ROW", key, "退回的图片不在这个界面里。")
            for ident in row.get("items") or held:
                returned.setdefault(ident, []).append(row["reason"])
        # Whoever names the wrong pictures of an interface has accepted its others.
        for ident in held if row["verdict"] == "pass" or row.get("items") else ():
            if ident not in row.get("items", ()) and ("item" in row or key in items[ident]["shown"]):
                evidence = dict(prefab=key, before=shots[key]["before"]["sha256"], after=shots[key]["after"]["sha256"]) if "prefab" in row else dict(
                    before=items[ident]["files"][0]["sha256"], after=items[ident]["replacement"])
                passed.setdefault(ident, []).append(evidence)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result = read(previous) if previous else {}
    for ident, item in items.items():
        # One place where it is wrong outweighs any number where it looks right.
        if ident not in returned and ident not in passed:
            continue
        result[ident] = dict(id=ident, state="returned" if ident in returned else "confirmed", replacement=item["replacement"], files=item["files"],
                             confirmedBy=review["confirmedBy"], confirmedUtc=now, compareSha256=digest, evidence=passed.get(ident, []), provenance=item["provenance"],
                             **({"source": item["source"]} if "source" in item else {}), **({"reasons": returned[ident]} if ident in returned else {}))
    states = {ident: result[ident]["state"] if ident in passed or ident in returned else "pending" for ident in items}
    counts = {name: list(states.values()).count(name) for name in ("confirmed", "returned", "pending")}
    return (dict(contract=CONFIRMATIONS, greaVersion=__version__, generatedUtc=now, inventoryContract=INVENTORY, items=sorted(result.values(), key=lambda row: row["id"])),
            counts, [ident for ident, state in states.items() if state == "pending"])
