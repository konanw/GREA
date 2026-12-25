"""Export binary Spine skeletons as JSON of their own version, with the parts of their atlas and a picture of the setup pose."""

import argparse
import json
import os
import re
from collections import Counter

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome

REPORT = "spine-export.json"
ATLASES = (".atlas", ".atlas.txt", ".atlas.bytes")
PAGES = (".png", ".jpg", ".jpeg", ".webp", ".tga", ".bmp")
MAX_FILE = 256 * 1024**2
SHOWN = 20


def _json_skeleton(path):
    with path.open("rb") as stream:
        start = stream.read(4096)
    return re.search(rb'"skeleton"\s*:\s*\{', start) is not None and b'"spine"' in start


def _stem(path):
    from .spine_official import source_stem

    return source_stem(path) or (path.stem if path.suffix.lower() == ".json" else None)


def _safe(name):
    return "/".join(re.sub(r'[\\:*?"<>|\x00-\x1f]', "_", part).strip(" .") or "_" for part in name.split("/") if part not in ("", ".", ".."))


class _Files:
    """The files of the source by name, for skeletons whose atlas or pages lie elsewhere."""

    def __init__(self, root):
        self.all = []
        for folder, below, names in os.walk(root):
            below.sort()
            self.all += [type(root)(folder) / name for name in sorted(names)]
        self.by_name = {}
        for path in self.all:
            self.by_name.setdefault(path.name.casefold(), []).append(path)

    def find(self, folder, names):
        """The first of ``names`` in ``folder``; failing that, the only file of that name anywhere."""
        for name in names:
            found = self.by_name.get(name.casefold(), ())
            here = [path for path in found if path.parent == folder] or (found if len(found) == 1 else [])
            if here:
                return here[0]
        return None


def _parts(files, atlas_path, target, write):
    """``({name: picture}, number of parts, problems)`` of an atlas; the parts are written below ``target``."""
    from PIL import Image

    from grea.recovery.assets.spine_format import atlas as atlases
    from grea.recovery.assets.spine_format.binary38 import SpineFormatError

    pictures, taken, problems = {}, set(), []
    for page in atlases.read(atlas_path.read_text(encoding="utf-8-sig", errors="replace")):
        stem = page["name"].rsplit("/", 1)[-1]
        base = stem.rsplit(".", 1)[0]
        path = files.find(atlas_path.parent, [stem, *(base + suffix for suffix in PAGES)])
        if path is None:
            problems.append(dict(part=page["name"], reason="the picture of the page is not in the source"))
            continue
        try:
            with Image.open(path) as opened:
                sheet = opened.convert("RGBA")
        except (OSError, ValueError) as error:
            problems.append(dict(part=page["name"], reason=f"the picture of the page cannot be read: {type(error).__name__}"))
            continue
        for region in page["regions"]:
            name = region["name"] if region["index"] < 0 else f"{region['name']}_{region['index']}"
            try:
                picture = atlases.cut(sheet, region, page["size"])
            except (SpineFormatError, ValueError) as error:
                problems.append(dict(part=name, reason=str(error)))
                continue
            pictures.setdefault(region["name"], picture)
            pictures[name] = picture
            if write:
                own, number = _safe(name), 2
                while own.casefold() in taken:
                    own, number = f"{_safe(name)}-{number}", number + 1
                taken.add(own.casefold())
                file = target / (own + ".png")
                file.parent.mkdir(parents=True, exist_ok=True)
                picture.save(file)
    return pictures, len(taken) if write else len(pictures), problems


def _one(files, source, relative, output, stem, args):
    from grea.recovery.assets.spine_format import binary, picture

    raw = source.read_bytes()
    row = dict(path=relative.as_posix())
    folder = output / relative.parent
    binary_source = source.suffix.lower() != ".json"
    document = binary.read(raw) if binary_source else json.loads(raw.decode("utf-8-sig"))
    row["version"] = str(document["skeleton"].get("spine"))
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (stem + ".json")
    target.write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8", newline="\n")
    animations = document.get("animations") or {}
    row.update(output=target.relative_to(output).as_posix(), bones=len(document.get("bones") or ()), slots=len(document.get("slots") or ()),
               animations={name: round(binary.seconds(animation), 4) for name, animation in animations.items()}, problems=[])
    if args.no_parts and args.no_preview:
        return row
    atlas_path = files.find(source.parent, [_stem(source) + suffix for suffix in ATLASES])
    if atlas_path is None:
        row["problems"].append(dict(part=_stem(source) + ".atlas", reason="the atlas is not in the source"))
        return row
    parts, count, row["problems"] = _parts(files, atlas_path, folder / (stem + ".parts"), not args.no_parts)
    row["parts"] = count
    if not args.no_preview:
        image, missing = picture.draw(document, parts.get)
        row["problems"] += [dict(part=name, reason="the setup pose uses a part the atlas does not have") for name in sorted(set(missing))]
        if image is not None:
            image.save(folder / (stem + ".preview.png"))
            row["preview"] = (relative.parent / (stem + ".preview.png")).as_posix()
        elif not missing:
            row["nothingInSetupPose"] = True  # its animations bring the parts in
    return row


def _export(args):
    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.assets.spine_format.binary38 import SpineFormatError

    given = safe(args.source)
    root = given.parent if given.is_file() else given
    if not given.exists():
        fail("SPINE_SOURCE", str(given), "Expected a skeleton file or a directory", "blocked")
    files = _Files(root)
    sources = [given] if given.is_file() else [path for path in files.all if _stem(path) and not path.is_symlink() and (path.suffix.lower() != ".json" or _json_skeleton(path))]
    sources = [path for path in sources if _stem(path)]
    if not sources:
        fail("SPINE_SOURCE", str(given), "There is no .skel, .skel.bytes or Spine .json file here", "blocked")
    output = new_output(args.output, [given])
    rows, seen = [], {}
    for source in sources:
        relative = source.relative_to(root)
        stem = _stem(source)
        key = (relative.parent.as_posix().casefold(), stem.casefold())
        if key in seen:  # the same skeleton as .skel and .json, or .skel and .skel.bytes
            stem = f"{stem}{source.name[len(stem):].replace('.', '-')}"
        seen[key] = source
        try:
            if source.stat().st_size > MAX_FILE:
                raise SpineFormatError("the file is too large")
            rows.append(_one(files, source, relative, output, stem, args))
        except (SpineFormatError, ValueError, KeyError, TypeError, IndexError, AttributeError, OSError) as error:
            rows.append(dict(path=relative.as_posix(), failed=f"{type(error).__name__}: {str(error)[:300]}"))
    failed = [row for row in rows if "failed" in row]
    incomplete = [row for row in rows if row.get("problems")]
    counts = dict(skeletons=len(rows), exported=len(rows) - len(failed), failed=len(failed), withProblems=len(incomplete), animations=sum(len(row.get("animations", ())) for row in rows),
                  parts=sum(row.get("parts", 0) for row in rows), previews=sum("preview" in row for row in rows), nothingInSetupPose=sum("nothingInSetupPose" in row for row in rows))
    versions = Counter(".".join(row["version"].split(".")[:2]) for row in rows if "version" in row)
    status = "ok" if not failed and not incomplete else "partial"
    write_json(output / REPORT, dict(schemaVersion=1, operation="asset.export-spine", status=status, counts=counts, versions=dict(versions), files=rows,
                                     limitations=["Data format only; using it with a Spine runtime still needs a Spine licence.",
                                                  "The preview shows the setup pose without constraints, clipping and blend modes."]))
    result = dict(status=status, counts=counts, versions=dict(versions), report=str(output / REPORT), failed=failed[:SHOWN],
                  incomplete=[dict(path=row["path"], problems=row["problems"][:5]) for row in incomplete[:SHOWN]])
    return result, 0 if status == "ok" else 1


def command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="A .skel, .skel.bytes or Spine .json file, or a directory that is searched for them; it is only read")
    parser.add_argument("--output", required=True, help="New directory for the JSON files, parts, previews and spine-export.json")
    parser.add_argument("--no-parts", action="store_true", help="Do not write the single parts of the atlases")
    parser.add_argument("--no-preview", action="store_true", help="Do not draw the setup pose")
    command_help(
        parser,
        inputs=("Binary skeletons of Spine 3.6, 3.8, 4.1 and 4.2, or JSON of any version. The atlas has the name of the skeleton and ends in .atlas, .atlas.txt or .atlas.bytes; it and "
                "its pages are looked up beside the skeleton, then by a name that exists only once in the source.",),
        effects=("Writes <name>.json in the version of the source; nothing is converted. <name>.parts/ holds the parts of the atlas, upright and with their transparent border; "
                 "<name>.preview.png shows the setup pose with the first skin.",
                 "A binary file only counts as read when the reader arrives exactly at its end."),
        conditions=("Exit code 0: everything was exported; 1: a skeleton failed, or an atlas, page or part is missing, see failed and incomplete; 3: there is no skeleton in the source.",
                    "The preview leaves out constraints, clipping and blend modes; it is no proof of how a game looks. Spine data and runtimes stay under Spine's own licence."),
        next_steps=("To use a 3.8 skeleton in a new project, convert it with asset spine-upgrade.",),
    )
    return Command("asset", "export-spine", (), parser, {}, "Export Spine skeletons to JSON of their own version, with the single parts of the atlas and a picture of the setup pose.",
                   outcome(_export))
