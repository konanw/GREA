"""The same interfaces with the old and the new pictures, side by side, for a person to accept.

A copy of the project is photographed, gets the checked pictures, and is photographed again in one Editor session.
Interfaces that share a replaced picture are included without asking, so a shared button is judged everywhere it shows.
"""

import json
import shutil
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from grea import __version__
from grea.contracts.art_replacement import CHECK, CHECK_DOCUMENT, COMPARE
from grea.features.analyze import ui_candidates
from grea.features.analyze.prefab_shots import SCRIPT as SHOTS_SCRIPT, TARGET as SHOTS_TARGET, clone
from grea.kernel import unity_prefab_refs as refs
from grea.kernel.errors import fail
from grea.kernel.image_similarity import colour_change
from grea.kernel.io import read, sha, write_json
from grea.kernel.unity_version import require_project

from . import replace
from .library import read_document

SIZE = (750, 1334)
SAMPLE = (375, 667)
SEEN = 0.0001  # less than this of an interface changed: the picture does not show in the still


def read_check(path):
    path = Path(path)
    path = path / "check.json" if path.is_dir() else path
    return path.resolve(), read_document(path, CHECK, CHECK_DOCUMENT, "ART_CHECK")


def interfaces(root, items):
    """{Prefab path: ids of the replaced pictures it shows}, nested Prefabs included, for Prefabs that are interfaces."""
    index = refs.guid_index(root, ("Assets", "Packages"))
    owner = {file["guid"]: item["id"] for item in items for file in item["files"]}
    facts = {path: refs.read_prefab(root / path) for path in sorted(index.values()) if path.endswith(".prefab") and path.startswith("Assets/") and (root / path).is_file()}
    direct = {path: {owner[guid] for guid in row["pictures"] if guid in owner} for path, row in facts.items()}
    below = {path: [index[guid] for guid in row["nested"] if index.get(guid) in facts] for path, row in facts.items()}

    def shown(path):
        found, pending, seen = set(), [path], set()
        while pending:
            at = pending.pop()
            if at not in seen:
                seen.add(at)
                found |= direct[at]
                pending += below[at]
        return found

    return {path: ids for path, row in facts.items() if row["rect"] and (ids := shown(path))}


def choose(found, requested, limit):
    """(paths to photograph, number left out): the requested ones first, then enough to show every picture, then the rest
    by how many replaced pictures they hold."""
    for path in requested:
        if path not in found:
            fail("ART_INTERFACE", path, "这个 Prefab 没有用到这批图片，或不是界面。")
    ranked = sorted((path for path in found if path not in requested), key=lambda path: (-len(found[path]), path))
    chosen, seen = list(requested), set().union(*(found[path] for path in requested))
    for path in ranked:
        if found[path] - seen:
            chosen.append(path)
            seen |= found[path]
    chosen += [path for path in ranked if path not in chosen]
    return chosen[:limit], max(0, len(chosen) - limit)


def _shots(folder, count):
    path = folder / "shots.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line] if path.is_file() else []
    found = {row["index"]: row for row in rows}
    return [found.get(index, dict(status="failed", error="Unity 没有渲染到这里")) for index in range(count)]


def create(args, output, editor):
    started = time.monotonic()
    check_path, check = read_check(args.check)
    root = Path(args.project or check["project"]["path"]).resolve()
    if not (root / "Assets").is_dir():
        fail("ART_PROJECT", root, "找不到工程。工程移动过时用 --project 指定。")
    require_project(root)
    contract = replace.contract_of(args.contract)
    accepted = [item for item in check["items"] if item["verdict"] == "accepted"]
    if not accepted:
        fail("ART_NOTHING_ACCEPTED", check_path, "这次检查没有通过的图片，没有可以对照的。")
    found = interfaces(root, accepted)
    chosen, left = choose(found, args.interface or [], args.limit)
    bundles = replace.prepare(check, check_path.parent, root, contract, output)
    copy = output / "project"
    clone(root, copy)
    copied = time.monotonic()
    try:
        replace.companions(copy, "GreaArtBatch.cs", "GreaArtCompare.cs")
        (copy / SHOTS_TARGET).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SHOTS_SCRIPT, copy / SHOTS_TARGET)
        reference, match = ui_candidates.reference_resolution(root)
        reference = reference or list(SIZE)
        canvas = dict(size=list(SIZE), reference=[round(value) for value in reference], match=0.5 if match is None else match)
        (output / "receipts").mkdir()
        write_json(output / "job.json", dict(action="apply", bundles=[str(path) for path in bundles], reports=str(output / "receipts")))
        for side in ("before", "after"):
            (output / side).mkdir()
            write_json(output / f"{side}.json", dict(output=str(output / side), width=SIZE[0], height=SIZE[1], referenceWidth=reference[0], referenceHeight=reference[1],
                                                     match=canvas["match"], prefabs=chosen))
        code, problem = replace.run_editor(copy, editor, "GreaArtTools.GreaArtCompare.Run", output / "editor.log", args.timeout or 1800 + 6 * len(chosen),
                                           greaArtJob=output / "job.json", greaArtBefore=output / "before.json", greaArtAfter=output / "after.json")
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    if code != 0:
        fail("ART_COMPARE_EDITOR", output / "editor.log", f"对照没有完成：{problem}")
    rendered = time.monotonic()
    rows, shown, follow = [], defaultdict(list), []
    for path, old, new in zip(chosen, _shots(output / "before", len(chosen)), _shots(output / "after", len(chosen))):
        row = dict(prefab=path, requested=path in (args.interface or ()), items=sorted(found[path]), status="ok")
        broken = next((shot for shot in (old, new) if shot.get("status") != "ok"), None)
        if broken:
            row.update(status="failed", error=str(broken.get("error") or "没有渲染出来")[:1000])
        else:
            for side, shot in (("before", old), ("after", new)):
                name = f"{side}/{shot['image']}"
                row[side] = dict(path=name, sha256=sha((output / name).read_bytes()))
            with Image.open(output / row["before"]["path"]) as one, Image.open(output / row["after"]["path"]) as two:
                changed, mean = colour_change(one, two, SAMPLE)
            row.update(changed=round(changed, 4), mean=round(mean, 2))
            if changed >= SEEN:
                for ident in row["items"]:
                    shown[ident].append(path)
        rows.append(row)
    rows.sort(key=lambda row: (row["status"] != "ok", not row["requested"], -row.get("changed", 0), row["prefab"]))
    (output / "items").mkdir()
    items = []
    for item in accepted:
        old, new = f"items/{item['id']}-before.png", f"items/{item['id']}-after.png"
        shutil.copyfile(root / item["files"][0]["path"], output / old)
        shutil.copyfile(check_path.parent / item["picked"]["path"], output / new)
        items.append(dict(id=item["id"], files=item["files"], replacement=item["picked"]["sha256"], provenance=item["provenance"], purpose=item.get("purpose", ""),
                          source=dict(sha256=item["picked"]["source"]["sha256"]), shown=shown[item["id"]], before=old, after=new,
                          notes=[value["message"] for value in item.get("findings", ())]))
    if left:
        follow.append(dict(code="ART_COMPARE_LIMIT", count=left, message="还有界面用到这批图片，因为 --limit 没有截图。每张图至少出现在一个已截的界面里，除非数量已满。"))
    if broken := [row["prefab"] for row in rows if row["status"] != "ok"]:
        follow.append(dict(code="ART_COMPARE_FAILED", count=len(broken), details=broken[:20], message="这些界面没有渲染出来。"))
    if hidden := [item["id"] for item in items if not item["shown"]]:
        follow.append(dict(code="ART_COMPARE_NOT_SHOWN", count=len(hidden), details=hidden[:20],
                           message="这些图在静态截图里看不到变化，可能是动态加载或默认隐藏。在页面上直接看图确认，并在游戏里再看一次。"))
    ok = sum(row["status"] == "ok" for row in rows)
    for name in ("job.json", "before.json", "after.json"):
        (output / name).unlink()
    return dict(contract=COMPARE, greaVersion=__version__, status="not_checked" if chosen and not ok else "partial" if broken else "ok",
                generatedUtc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                check=dict(path=str(check_path), sha256=sha(read(check_path)), batch=check["batch"]), canvas=canvas, interfaces=rows, items=items, followUps=follow,
                limitations=["截图是编辑器里的静态画面：动画、粒子、Spine 和运行时才填的内容不在图里，需要在游戏里再看。"],
                timings=dict(copySeconds=round(copied - started, 1), editorSeconds=round(rendered - copied, 1), totalSeconds=round(time.monotonic() - started, 1)))
