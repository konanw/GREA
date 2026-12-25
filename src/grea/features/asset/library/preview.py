"""Pictures of chosen assets: images as they are, models drawn by Blender when it is there."""
import json
import os
import shutil
import subprocess
from pathlib import Path

from grea.features.asset import image_contact_sheet
from grea.kernel.io import write_json

MOST = 40
SIDE = 384
THROUGH = 4  # files that stand for a prefab or a material
PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".tga", ".bmp", ".gif", ".tif", ".tiff", ".dds", ".psd"}
MODELS = {".glb", ".gltf"}
_PLACES = ("/Applications/Blender.app/Contents/MacOS/Blender", "/opt/homebrew/bin/blender")
NO_RENDERER = "Models are not drawn: Blender was not found. Install it and give its path with --renderer; everything else works without it."


def renderer(given=None):
    """The Blender to use, or None. Nothing is installed for a preview."""
    if given:
        return str(given) if Path(given).is_file() else shutil.which(str(given))
    from grea import registry

    state = registry.presence(registry.tool("blender"))
    if state["state"] == "detected" and state.get("executable"):
        return state["executable"]
    return shutil.which("blender") or next((place for place in _PLACES if Path(place).is_file()), None)


def _stand_ins(index, row):
    """The files to show for an asset, as rows of the index: itself, or what it uses."""
    if Path(row["path"]).suffix.lower() in PICTURES | MODELS:
        return [row]
    if row["kind"] in ("sprite", "image"):  # a document that names its picture, or its layers
        try:
            document = json.loads(index.file(row["path"]).read_text(encoding="utf-8"))
            named = [document.get("image"), *(document.get("layers") or ())]
        except (ValueError, OSError, AttributeError):
            named = []
        base = _base(index, row["path"], named)
        found = [index.rows("SELECT * FROM assets WHERE path=?", (base + name,)) for name in named if isinstance(name, str)]
        if any(found):
            return [rows[0] for rows in found if rows][:6]
    used = index.rows("SELECT assets.* FROM links JOIN assets ON assets.path=links.target WHERE links.asset=? ORDER BY triangles DESC, width*height DESC", (row["id"],))
    return [other for other in used if Path(other["path"]).suffix.lower() in PICTURES | MODELS][:THROUGH]


def _base(index, path, named):
    """The directory an export document counts its paths from: the export may lie below the indexed directory."""
    folder = path.rpartition("/")[0]
    first = next((name for name in named if isinstance(name, str)), None)
    while first and folder:
        if (index.root / folder / first).is_file():
            return folder + "/"
        folder = folder.rpartition("/")[0]
    return ""


def _picture(file, target):
    from PIL import Image

    with Image.open(file) as image:
        image.draft("RGB", (SIDE * 2, SIDE * 2))
        size = image.size
        small = image if image.mode in ("RGB", "RGBA") else image.convert("RGBA")
        small.thumbnail((SIDE, SIDE), Image.Resampling.LANCZOS)
        small.save(target)
    return size


def _draw(program, jobs, folder, seconds):
    """``{job number: (reason or None, names of the parts that lie too far away to be drawn)}``."""
    script = Path(__file__).with_name("RenderModels.py.txt")
    listed = folder / "render-jobs.json"
    write_json(listed, jobs)
    reasons, away, output = {}, {}, ""
    try:
        done = subprocess.run([program, "-b", "--factory-startup", "-P", str(script), "--", str(listed)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=seconds,
                              cwd=folder, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        output = done.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as error:
        output = (error.stdout or b"").decode("utf-8", "replace")
        reasons = dict.fromkeys((job["number"] for job in jobs), f"Blender did not finish within {seconds} s")
    except OSError as error:
        reasons = dict.fromkeys((job["number"] for job in jobs), f"Blender could not be started: {error}")
    for line in output.splitlines():
        if line.startswith("GREA "):
            row = json.loads(line[5:])
            reasons[row["number"]], away[row["number"]] = row["reason"], row["farAway"]
    (folder / "render.log").write_text(output, encoding="utf-8", newline="\n")
    return {job["number"]: (reasons.get(job["number"], "Blender ended before it drew this model") or _empty(job["pictures"]), away.get(job["number"], [])) for job in jobs}


def _empty(pictures):
    """Why finished pictures show nothing, or None."""
    from PIL import Image

    for picture in pictures:
        if not Path(picture).is_file():
            return "Blender wrote no picture"
        with Image.open(picture) as image:
            if image.getchannel("A").getbbox() is None:
                return "The picture is empty: nothing of it is visible"
    return None


def preview(index, names, output, program=None, clip=None, seconds=300):
    """Draw the assets and put all pictures on one sheet. Returns what is shown and what is not, with the reason."""
    items = output / "items"
    items.mkdir()
    rows, jobs, cells, shown = [index.asset(name) for name in dict.fromkeys(map(str, names))], [], [], []
    for row in rows:
        entry = dict(id=row["id"], path=row["path"], kind=row["kind"], pictures=[], notShown=[])
        shown.append(entry)
        parts = _stand_ins(index, row)
        if not parts:
            entry["notShown"].append(dict(path=row["path"], reason="There is no picture or model in it, nor in what it uses"))
        for number, part in enumerate(parts):
            label = f"{row['id']}-{number + 1}" if len(parts) > 1 or part["id"] != row["id"] else str(row["id"])
            file = index.file(part["path"])
            if file.suffix.lower() in PICTURES:
                target = items / f"{label}.png"
                try:
                    _picture(file, target)
                    entry["pictures"].append(dict(label=label, file=str(target), of=part["path"]))
                    cells.append((label, target))
                except Exception as error:  # noqa: BLE001 - the other assets are still shown
                    entry["notShown"].append(dict(path=part["path"], reason=f"{type(error).__name__}: {str(error)[:200]}"))
                continue
            wanted = clip if part["id"] == row["id"] else row["name"] if row["kind"] == "clip" else None
            wanted = wanted or next((found["name"] for found in index.rows("SELECT name FROM clips WHERE asset=? LIMIT 1", (part["id"],))), None)
            views = [(f"{label}{letter}", items / f"{label}{letter}.png") for letter in ("abc" if wanted else "ab")]
            jobs.append(dict(number=len(jobs), file=str(file), clip=wanted, size=SIDE, pictures=[str(target) for _, target in views], entry=entry, part=part["path"], views=views))
    program = renderer(program) if jobs else None
    plain = [{key: job[key] for key in ("number", "file", "clip", "size", "pictures")} for job in jobs]
    reasons = _draw(program, plain, output, seconds) if program else {job["number"]: (NO_RENDERER, []) for job in jobs}
    for job in jobs:
        reason, away = reasons[job["number"]]
        if reason:
            job["entry"]["notShown"].append(dict(path=job["part"], reason=reason))
            continue
        if away:
            job["entry"]["farAway"] = away
        job["entry"]["pictures"] += [dict(label=label, file=str(target), of=job["part"], **(dict(clip=job["clip"]) if job["clip"] else {})) for label, target in job["views"]]
        cells += job["views"]
    sheet = None
    if cells:
        write_json(output / "cells.json", dict(schema_version=1, images=[dict(id=label, path=target.relative_to(output).as_posix()) for label, target in cells[:128]]))
        image_contact_sheet.create(output / "cells.json", output / "sheet", columns=min(6, max(1, round(len(cells) ** 0.5))), cell_size=(256, 256))
        sheet = str(output / "sheet" / "sheet.png")
    missing = sum(bool(entry["notShown"]) for entry in shown)
    return dict(sheet=sheet, assets=shown, notShown=missing, renderer=program, rendererMissing=bool(jobs) and program is None,
                views="a and b are the front and the back of a model; a, b and c are three moments of a clip.", index=index.freshness(rows))
