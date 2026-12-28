"""Draw a FairyGUI source with the official runtime and put it beside the converted Prefabs.

The official Unity runtime is not part of GREA: the user names a local copy. Everything happens in a copy of the converted
project, because the result of a conversion holds no FairyGUI code. The pictures are measured here, without Unity."""

import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean, median

from PIL import Image, ImageChops, ImageDraw, ImageFont

from grea.kernel.errors import fail
from grea.kernel.io import load, read, write_json
from grea.kernel.unity_version import require_project

from .find import references
from .pictures import PictureProblem, atlas_picture
from .project import CONVERSION, HERE, SYSTEM_FONTS
from .xml_reader import XmlPackage

RUNTIME_HOME = "https://github.com/fairygui/FairyGUI-unity"
RUNNER = "Assets/GreaCompare/InterfaceCompare.cs"
RUNTIME = "Assets/FairyGUI"
FOLDER = "Comparison"
METHOD = "Grea.InterfaceCompareStart.Run"
MAP = "Analysis/Mappings/interface-map.json"
PAGES = 8  # further pages of one view that are photographed
# What the runtime uses of Unity beyond the modules of a converted project.
MODULES = ("assetbundle", "jsonserialize", "particlesystem", "physics", "physics2d", "screencapture", "terrain", "tilemap", "unitywebrequest", "unitywebrequestaudio",
           "unitywebrequesttexture", "video")
# A pixel differs when one channel is further off than this; smaller steps are the smoothing of edges. It is drawn when it is not the background.
DIFFERENT, DRAWN = 48, 8

# The official Unity runtime only knows the atlases that the publisher for Unity writes: a turned picture lies counterclockwise and its
# record holds the area in the atlas. Publishers for Cocos lay it clockwise and record the size of the upright picture. Read by the
# unchanged runtime, every turned picture of such a source is cut from the wrong area and stands on its head, so a correct conversion
# would be reported as wrong. NTexture cuts the area; NTexture and NGraphics turn the coordinates back; UIPackage swaps width and
# height of a picture without a trimmed border, which would squash it.
CLOCKWISE = {
    "Scripts/Core/NTexture.cs": (
        ("            _root = root;\n            this.rotated = rotated;\n",
         "            _root = root;\n            this.rotated = rotated;\n            if (rotated) region = new Rect(region.x, region.y, region.height, region.width);\n"),
        ("m.y = yMin + m.x - xMin;\n                    m.x = xMin + yMax - tmp;", "m.y = yMin + uvRect.xMax - m.x;\n                    m.x = xMin + tmp - yMin;")),
    "Scripts/Core/NGraphics.cs": (
        ("vec.y = yMin + vec.x - xMin;", "vec.y = yMin + _texture.uvRect.xMax - vec.x;"),
        ("vec.x = xMin + yMax - tmp;", "vec.x = xMin + tmp - yMin;")),
    "Scripts/UI/UIPackage.cs": (
        ("sprite.originalSize.x = sprite.rect.height;\n                    sprite.originalSize.y = sprite.rect.width;",
         "sprite.originalSize.x = sprite.rect.width;\n                    sprite.originalSize.y = sprite.rect.height;"),),
}


def find_runtime(path):
    """The folder with Scripts and Resources of a copy of FairyGUI-unity: its root, or the folder itself."""
    if not path:
        fail("FAIRYGUI_RUNTIME", "--runtime", f"The official Unity runtime of FairyGUI draws the source and does not come with GREA. Get it from {RUNTIME_HOME} "
             "and name the local folder with --runtime", "blocked")
    path = Path(path)
    for folder in (path, path / "Assets"):
        if all((folder / part).exists() for part in ("Resources", *CLOCKWISE)):
            return folder
    fail("FAIRYGUI_RUNTIME", str(path), f"No FairyGUI-unity here: expected Scripts/UI/UIPackage.cs and Resources, in the folder or below Assets. See {RUNTIME_HOME}", "blocked")


def turned_clockwise(text, name):
    """The source text of a runtime file, changed for atlases whose turned pictures lie clockwise."""
    text = text.replace("\r\n", "\n")
    for old, new in CLOCKWISE[name]:
        if text.count(old) != 1:
            fail("FAIRYGUI_RUNTIME_VERSION", name, "This version of the runtime cannot be adapted to atlases whose turned pictures lie clockwise. "
                 "Use the version named in the reference on FairyGUI packages", "blocked")
        text = text.replace(old, new)
    return text


def place_runtime(runtime, project, clockwise):
    """Copy the runtime into the copy of the project."""
    for part in ("Scripts", "Resources"):
        shutil.copytree(runtime / part, project / RUNTIME / part)
    for name in CLOCKWISE if clockwise else ():
        target = project / RUNTIME / name
        target.write_text(turned_clockwise(target.read_text(encoding="utf-8-sig"), name), encoding="utf-8", newline="\n")
    manifest = load(read(project / "Packages/manifest.json"))
    manifest["dependencies"].update({f"com.unity.modules.{name}": "1.0.0" for name in MODULES})
    write_json(project / "Packages/manifest.json", manifest)


def needed(source, start):
    """The packages in ``start`` and all that they use, as far as the source holds them."""
    found, waiting = {}, sorted(start)
    while waiting:
        if (package := waiting.pop()) in found or package not in source.packages:
            continue
        found[package] = home = source.packages[package]
        waiting += [entry["id"] for entry in getattr(home.package, "dependencies", ())] + [other for other, _, _ in references(home) if other]
    return found


def direction(packages):
    """Whether the turned pictures lie clockwise. One runtime can only read one direction."""
    turns = {}
    for found in packages.values():
        for sprite in found.package.sprites.values():
            if sprite["rotated"]:
                turns.setdefault(sprite["turn"], set()).add(found.package.name)
    if len(turns) > 1:
        fail("FAIRYGUI_MIXED_ATLASES", ", ".join(sorted(turns["clockwise"])), "These packages turn their pictures the other way than the rest. Compare them on their own with --package", "blocked")
    return "clockwise" in turns


def _fonts(project):
    """The fonts the Prefabs were built with, from the plan of the conversion. Without the plan: the font of the system."""
    plan = project / CONVERSION / "interface-plan.json"
    if not plan.is_file():
        return [dict(name="", asset="", families=SYSTEM_FONTS)]
    fonts = load(read(plan, max_bytes=256 * 1024**2))["fonts"]
    return [dict(name=font["key"].partition(":")[2], asset=font.get("source") or "", families=font["families"]) for font in fonts if font.get("source") or font["key"] == "default"]


def prepare(source, project, runtime, chosen=None):
    """Make the copy of the project ready for the Editor. Returns the views to draw, those that cannot be drawn, and the direction of turned pictures."""
    rows = load(read(project / MAP, max_bytes=64 * 1024**2))["prefabs"]
    views, skipped = [], []
    for row in rows:
        package = row["source"][5:13]
        if chosen is not None and package not in chosen:
            continue
        view = dict(source=row["source"], package=row["package"], component=row["name"], prefab=row["path"])
        if package not in source.packages:
            skipped.append(dict(view, reason="The package is not in the source"))
        elif isinstance(source.packages[package].package, XmlPackage):
            skipped.append(dict(view, reason="The official runtime does not read XML packages of early editors"))
        else:
            views.append(view)
    if not views:
        fail("FAIRYGUI_NOTHING_TO_COMPARE", str(project / MAP), skipped[0]["reason"] if skipped else "The project holds no Prefab of these packages", "blocked")
    packages = {name: found for name, found in needed(source, {view["source"][5:13] for view in views}).items() if not isinstance(found.package, XmlPackage)}
    clockwise = direction(packages)
    place_runtime(runtime, project, clockwise)
    folder = project / FOLDER
    (folder / "pictures").mkdir(parents=True)
    for name, found in packages.items():
        (folder / "packages" / name).mkdir(parents=True)
        (folder / "packages" / f"{name}.bytes").write_bytes(found.package.data)
        for item in found.package.items:
            if item["kind"] == "atlas" and (file := found.files.get(item["id"])):
                try:
                    picture = atlas_picture(file, found.alphas.get(item["id"]))
                except (PictureProblem, OSError):
                    continue  # Its pictures are missing on both sides; inspect-fairygui names the file.
                if item.get("size") and all(item["size"]) and tuple(item["size"]) != picture.size:
                    picture = picture.resize(tuple(item["size"]), Image.LANCZOS)
                picture.save(folder / "packages" / name / (Path(item["file"]).stem + ".png"))
    write_json(folder / "job.json", dict(views=[dict(source=view["source"], path=view["prefab"]) for view in views], fonts=_fonts(project), pages=PAGES))
    script = project / RUNNER
    script.parent.mkdir(parents=True)
    shutil.copyfile(HERE / "Compare/InterfaceCompare.cs", script)
    return views, skipped, clockwise


def draw(editor, project, seconds):
    """Let the Editor take the pictures in the background. Returns the exit code, or None when the time was up."""
    require_project(project, fail)
    log = project / FOLDER / "editor.log"
    # A graphics device is needed, so no -nographics. Nothing is shown on the desktop.
    child = subprocess.Popen([str(editor), "-batchmode", "-projectPath", str(project), "-executeMethod", METHOD, "-logFile", str(log)], cwd=project,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        return child.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return None
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                child.kill()


# Measuring --------------------------------------------------------------------------------------------------------------

def _strongest(image):
    red, green, blue = image.split()
    return ImageChops.lighter(ImageChops.lighter(red, green), blue)


def _above(image, level):
    return sum(image.histogram()[level + 1:])


def difference(source, converted, background):
    """(pixels that differ, pixels that either side draws) of two RGB pictures of one size."""
    empty = Image.new("RGB", source.size, background)
    drawn = ImageChops.lighter(_strongest(ImageChops.difference(source, empty)), _strongest(ImageChops.difference(converted, empty)))
    return _above(_strongest(ImageChops.difference(source, converted)), DIFFERENT), _above(drawn, DRAWN)


def _open(path):
    with Image.open(path) as image:
        return image.convert("RGB")


def measure(folder, views):
    """(rows from the largest difference to the smallest, views that failed)."""
    lines = (folder / "rows.jsonl").read_text(encoding="utf-8").splitlines() if (folder / "rows.jsonl").is_file() else []
    taken = []
    for line in lines:
        try:
            taken.append(json.loads(line))
        except ValueError:
            break  # The Editor was stopped in the middle of a line.
    failed = [dict(views[row["view"]], size=row["size"], reason=row["error"]) for row in taken if row["error"]]
    taken = [row for row in taken if not row["error"]]
    if not taken:
        return [], failed
    background = _open(folder / "pictures/background.png").getpixel((0, 0))

    def one(row):
        names = [f"pictures/{row['id']}-{side}.png" for side in ("source", "converted")]
        different, drawn = difference(*(_open(folder / name) for name in names), background)
        view = dict(views[row["view"]], size=row["size"], pixels=[row["width"], row["height"]], cropped=row["cropped"])
        if row["controller"] >= 0:
            view["state"] = dict(controller=row["controllerName"] or str(row["controller"]), page=row["pageName"] or str(row["page"]))
        # A view that draws nothing on either side proves nothing, so it does not count as alike.
        return dict(view, share=round(different / drawn, 4) if drawn else None, different=different, drawn=drawn, pictures=names)

    with ThreadPoolExecutor(8) as pool:
        rows = list(pool.map(one, taken))
    return sorted(rows, key=lambda row: (row["share"] is None, -(row["share"] or 0), -row["different"], row["pictures"][0])), failed


def statistics(rows):
    shares = [row["share"] for row in rows if row["share"] is not None]
    if not shares:
        return dict(pictures=0)
    return dict(pictures=len(shares), mean=round(mean(shares), 4), median=round(median(shares), 4), largest=max(shares),
                **{name: sum(share < limit for share in shares) for name, limit in (("below1Percent", .01), ("below3Percent", .03), ("below10Percent", .1))})


def summary(rows):
    """The numbers for views at their own size, for stretched ones, and for their other pages."""
    return dict(own=statistics([row for row in rows if row["size"] == "own" and "state" not in row]), stretched=statistics([row for row in rows if row["size"] == "stretched"]),
                pages=statistics([row for row in rows if "state" in row]))


def contact_sheet(folder, rows, target, width=1500, tile=340):
    """The source at the left and the conversion at the right, for each row in the given order."""
    font, head, cells = ImageFont.load_default(size=13), 18, []
    for number, row in enumerate(rows, 1):
        pair = [_open(folder / name) for name in row["pictures"]]
        scale = min(1, tile / max(pair[0].size))
        pair = [image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS) for image in pair]
        # The built-in font has no Chinese; the number leads to the name in the report.
        label = f"{number}  {row['share'] or 0:.1%}" + (f"  {row['component']}" if (row["component"] or "").isascii() else "")
        cell = Image.new("RGB", (max(pair[0].width * 2 + 6, round(font.getlength(label)) + 4), pair[0].height + head))
        cell.paste(pair[0], (0, head))
        cell.paste(pair[1], (pair[0].width + 6, head))
        ImageDraw.Draw(cell).text((2, 1), label, fill="#ffff00", font=font)
        cells.append(cell)
    places, left, top, high = [], 0, 0, 0
    for cell in cells:
        if left and left + cell.width > width:
            left, top, high = 0, top + high + 8, 0
        places.append((left, top))
        left, high = left + cell.width + 8, max(high, cell.height)
    sheet = Image.new("RGB", (width, top + high), "#282828")
    for cell, place in zip(cells, places):
        sheet.paste(cell, place)
    sheet.save(target)
