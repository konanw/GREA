"""Convert Spine 3.8 binary or JSON skeleton data to Spine 4.3 JSON without the Spine editor (clean room).

Spine 4.3 is GREA's Spine standard; ``--target-version 4.2.x`` still writes 4.2 JSON.
The readers (``binary38``, ``json38``) and the writers (``json42``, ``json43``)
were implemented only from Esoteric Software's public data format documentation and
by structural comparison with data exported by licensed Spine 4.2 and 4.3 editors.
The Spine Runtimes source code was not read, copied or adapted.

References:
- https://esotericsoftware.com/spine-binary-format (3.8 revision:
  https://web.archive.org/web/20200628193159/http://esotericsoftware.com/spine-binary-format)
- https://esotericsoftware.com/spine-json-format

This is a data format conversion only.  Using the output with a Spine runtime is
still governed by the Spine Runtimes License (each user who integrates the
runtime needs their own Spine editor license); converting data does not change it.
"""

import argparse
import hashlib
import json
import time
from collections import Counter
from pathlib import Path

from grea.recovery.assets.spine_format.binary38 import SpineFormatError, read_skeleton
from grea.recovery.assets.spine_format import json38 as spine_json38, json42 as spine_json42, json43 as spine_json43
from .spine_official import STANDARD_VERSION, discover, source_stem

RECEIPT = "spine-upgrade.json"


def skeleton_stem(path):
    """Binary skeletons, and JSON files the caller names explicitly (a directory holds other JSON too)."""
    return source_stem(path) or (path.stem if path.suffix == ".json" else None)


def inventory(skeleton):
    counts = Counter()
    for skin in skeleton["skins"]:
        for entries in skin["attachments"].values():
            for a in entries.values():
                counts["attachment:" + a["type"]] += 1
    for anim in skeleton["animations"]:
        for key in ("slots", "bones", "path"):
            for t in anim[key]:
                counts[f"timeline:{key}:{t['type']}"] += 1
        for key in ("ik", "transform", "deform", "drawOrder", "events"):
            if anim[key]:
                counts["timeline:" + key] += len(anim[key])
    for key in ("ik", "transform", "path", "events"):
        if skeleton[key]:
            counts["constraint:" + key if key != "events" else "events"] += len(skeleton[key])
    return counts


def upgrade(args):
    writers = {"4.3.": spine_json43.convert, "4.2.": spine_json42.convert}
    convert = next((w for prefix, w in writers.items() if args.target_version.startswith(prefix)), None)
    if convert is None:
        raise ValueError("--target-version must be a 4.3 version such as " + STANDARD_VERSION + " (or 4.2.x)")
    source_root = Path(args.input).resolve()
    output = Path(args.output).resolve()
    root_dir = source_root if source_root.is_dir() else source_root.parent
    if output == root_dir or output.is_relative_to(root_dir) or root_dir.is_relative_to(output):
        raise ValueError("Output directory must be outside the input directory")
    items = discover(source_root, args.list, skeleton_stem)
    output.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    rows, totals = [], Counter()
    for rel_dir, stem, source in items:
        rel = (rel_dir / source.name).as_posix()
        target = output / rel_dir / (stem + ".json")
        raw = source.read_bytes()
        row = dict(path=rel, sourceSha256=hashlib.sha256(raw).hexdigest())
        try:
            skeleton = (spine_json38.read_skeleton(json.loads(raw)) if source.suffix == ".json"
                        else read_skeleton(raw))
            data = convert(skeleton, args.target_version)
        except (SpineFormatError, ValueError, KeyError, IndexError) as error:
            row.update(status="failed", reason=f"{type(error).__name__}: {error}")
            rows.append(row)
            continue
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        counts = inventory(skeleton)
        totals.update(counts)
        row.update(status="ok", output=str(target), sourceVersion=skeleton["skeleton"]["spine"],
                   outputSha256=hashlib.sha256(text.encode("utf-8")).hexdigest(), counts=dict(counts))
        rows.append(row)
    failed = [r for r in rows if r["status"] != "ok"]
    receipt = dict(schemaVersion=1, operation="asset.spine-upgrade",
                   converter="grea clean-room 3.8 to " + args.target_version[:3] + " JSON",
                   targetVersion=args.target_version, input=str(source_root), output=str(output),
                   sources=len(items), converted=len(rows) - len(failed), failed=len(failed),
                   seconds=round(time.monotonic() - started, 2), totals=dict(sorted(totals.items())),
                   failures=[dict(path=r["path"], reason=r["reason"]) for r in failed], files=rows,
                   limitations=["Data format conversion only; runtime license terms are unchanged.",
                                "Influence order inside weighted vertices and triangle order follow the source data."])
    report = output / RECEIPT
    report.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return dict(status="ok" if not failed else "partial", report=str(report), sources=len(items),
                converted=receipt["converted"], failed=len(failed), native="not_run")


def build_parser():
    p = argparse.ArgumentParser(description="Convert Spine 3.8 skeletons to Spine 4.3 JSON (no editor needed)")
    p.add_argument("--input", required=True, help="Source .skel/.skel.bytes/.json file, or a directory searched for .skel/.skel.bytes")
    p.add_argument("--output", required=True, help="Output directory for <relative path>/<name>.json")
    p.add_argument("--format", choices=("json",), default="json", help="Output format (JSON)")
    p.add_argument("--list", help="UTF-8 file of source paths (.json allowed) relative to --input to convert instead of a full scan")
    p.add_argument("--target-version", default=STANDARD_VERSION,
                   help="Value written to skeleton.spine: a 4.3 version (GREA standard) or 4.2.x; runtimes check major.minor")
    return p


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result

    return Command("asset", "spine-upgrade", (), build_parser(), {"command": "asset", "action": "spine-upgrade"},
                   "Convert Spine 3.8 binary or JSON skeleton data to Spine 4.3 JSON with the clean-room converter.",
                   structured(lambda args: development_result(args, operation=upgrade)))
