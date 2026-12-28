"""Make a Unity scene of what web-scene-read wrote, and photograph it from the places from which the page was photographed.

Everything goes into one folder of the project. A record in it says which files were made here, so that reading the page
again replaces them, keeps their identity for whatever refers to them, and does not overwrite what somebody changed."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

from PIL import Image, ImageChops, ImageStat

from grea.contracts.side_by_side import CONTRACT
from grea.contracts.web_scene import IMPORTED, READ
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, new_output, read as read_bytes, safe, sha, write_json
from grea.kernel.unity_version import require_project

from ..adoption import native_lock
from ..native_environment import editor_environment
from ..side_by_side import compare
from ..unity import editor_path

BUILDER = Path(__file__).resolve().parent.parent / "targets/GreaWebSceneBuild.cs"
OVERLAY = "Assets/GreaWebSceneImport"
ASMDEF = b'{"name": "Grea.WebScene.Editor", "includePlatforms": ["Editor"], "autoReferenced": false}\n'
RECORD = "web-scene.json"
SOURCES = ("Textures", "Shaders")  # copied; the rest of the folder is made by the Editor
LARGE = 1024                       # longest side Unity keeps when the page says nothing else
APART = 12                         # levels of 255 by which a view may differ in brightness before a person should look
BLEND = {0: (1, 0), 1: (5, 10), 2: (5, 1), 4: (0, 3)}  # three.js blending: Unity's source and target
TESTS = {0: 1, 1: 8, 2: 2, 3: 4, 4: 3, 5: 7, 6: 5, 7: 6}  # three.js depth functions: Unity's CompareFunction
TESTS_DEFAULT = 4


def _file(name, suffix, taken):
    """A readable file name that is used once, whatever the page called the thing."""
    base = re.sub(r"[^\w-]+", "-", str(name), flags=re.UNICODE).strip("-")[:50] or "part"
    name, count = base, 1
    while name.casefold() in taken:
        count += 1
        name = f"{base}-{count}"
    taken.add(name.casefold())
    return name + suffix


def _job(scene, source, folder, project, name, output):
    """The list that the Editor works through, without anything it would have to decide."""
    taken = {part: set() for part in ("mesh", "material")}
    normals = {row["normalMap"] for row in scene["materials"] if row.get("normalMap", -1) >= 0}
    textures = {row["id"]: row for row in scene["textures"]}
    pictures = [dict(file=row["file"], isColor=row["isColor"], repeats=row["repeats"], hasMips=row["hasMips"], isSharp=row["isSharp"], hasAlpha=row["hasAlpha"], isNormal=row["id"] in normals,
                     isExact=max(row["width"], row["height"]) <= 64, aniso=max(1, min(16, int(row["aniso"]))), most=_power(min(LARGE, max(row["width"], row["height"])))) for row in scene["textures"]]
    pictures += [dict(file=row["metalFile"], isColor=False, repeats=True, hasMips=True, isSharp=False, hasAlpha=True, isNormal=False, isExact=False, aniso=1, most=LARGE)
                 for row in scene["materials"] if row.get("metalFile")]
    if scene["shade"]:
        pictures.append(dict(file="shade.png", isColor=False, repeats=False, hasMips=False, isSharp=False, hasAlpha=False, isNormal=False, isExact=False, aniso=1, most=2048))

    def picture(which):
        return "shade.png" if which == "shade" else textures[which]["file"] if which is not None and which >= 0 else ""

    order = {}
    for node in scene["nodes"]:
        order.setdefault(node["ink"], set()).add(int(node["order"]))
    inks, places = [], {}
    for row in scene["materials"]:
        orders = order.get(row["id"], {0})
        blend = BLEND[row["blend"]] if row["isClear"] or row["blend"] != 1 else (1, 0)
        ink = dict(id=row["id"], kind=row["kind"], file=_file(row["name"], ".mat", taken["material"]), side=row["side"], isClear=row["isClear"], writes=row["writes"] and row["tests"],
                   test=TESTS.get(row["testKind"], TESTS_DEFAULT) if row["tests"] else 8, cutoff=row["cutoff"],
                   queue=max(1, min(4999, (3000 if row["isClear"] else 2450 if row["cutoff"] > 0 else 2000) + max(-400, min(400, min(orders)))))) | {"from": blend[0], "onto": blend[1]}
        if row["kind"] == "standard":
            ink.update(color=row["color"], opacity=row["opacity"], roughness=row["roughness"], metalness=row["metalness"], emissive=row["emissive"], bump=row["bump"][0], repeat=row["repeat"],
                       map=picture(row["map"]), normalMap=picture(row.get("normalMap")), emissiveMap=picture(row.get("emissiveMap")), metalFile=row.get("metalFile", ""))
        else:
            places[row["id"]] = row["places"]
            ink.update(shader=f"page{row['shader']}.shader", values=[dict(name=key, value=value) for key, value in row["values"].items()],
                       textures=[dict(name=f"_Map_{key}", file=picture(value)) for key, value in row["textures"].items()])
        inks.append(ink)
    shapes, meshes, nodes = {row["id"]: row for row in scene["shapes"]}, {}, []
    for node in scene["nodes"]:
        slots = places.get(node["ink"], {})
        key = node["shape"], json.dumps(slots, sort_keys=True)  # Two materials may want the extra data of one mesh in other places
        if key not in meshes:
            row = shapes[node["shape"]]
            meshes[key] = dict(id=len(meshes), file=_file(row["name"], ".asset", taken["mesh"]), count=row["count"], cornerCount=row["cornerCount"], corners=row["corners"], isEndless=row["isEndless"],
                               places=row["places"], placeSlots=[slot + 1 for slot in slots.get("instanceMatrix", [])],
                               parts=[dict(part, slot=slots.get(part["name"], -1) + 1) for part in row["parts"]])
        nodes.append(dict(name=node["name"], group=node.get("group", ""), shape=meshes[key]["id"], ink=node["ink"], p=node["p"], q=node["q"], s=node["s"], casts=node["casts"], receives=node["receives"]))
    lamps = [dict(row, inner=0.0 if row["kind"] != "spot" else row["angle"] * 0.9) for row in scene["lights"]]
    return dict(folder=folder, scene=f"{folder}/{name}.unity", bin=str(source / "meshes.bin"), output=str(output), width=scene["size"][0], height=scene["size"][1], background=scene["background"],
                hasFog=bool(scene["fog"]), fog=scene["fog"] or {}, textures=pictures, shaders=[f"page{at}.shader" for at in range(scene["shaderCount"])], shapes=list(meshes.values()),
                materials=inks, nodes=nodes, lights=lamps, views=[{key: row[key] for key in ("name", "p", "q", "fov", "high", "near", "far")} for row in scene["views"]])


def _power(side):
    return next(size for size in (32, 64, 128, 256, 512, 1024, 2048, 4096) if size >= side)


def _load(source):
    source = safe(source)
    if not (source / "read.json").is_file() or not (source / "scene.json").is_file():
        fail("WEB_SCENE_READ", source, "Name the output folder of grea asset web-scene-read")
    report, scene = load(read_bytes(source / "read.json")), json.loads((source / "scene.json").read_text(encoding="utf-8"))
    if report.get("contract") != READ or scene.get("contract") != READ:
        fail("WEB_SCENE_READ", source, f"Expected {READ}; read the page again with this version")
    if report["problems"]:
        fail("WEB_SCENE_PROBLEMS", source / "read.json", "The page has things that would look different in Unity: " + ", ".join(row["code"] for row in report["problems"])
             + ". Change them on the page and read it again")
    changed = [name for name, digest in report["files"].items() if not (source / name).is_file() or sha((source / name).read_bytes()) != digest]
    if changed:
        fail("WEB_SCENE_READ_CHANGED", source / changed[0], "The files were changed after reading; read the page again")
    return source, scene


def _state(place):
    return {path.relative_to(place).as_posix(): sha(path.read_bytes()) for path in sorted(place.rglob("*")) if path.is_file() and path.suffix != ".meta" and path.name != RECORD}


def _own(place, replace_edited):
    """Whether the folder may be written: it is new, or everything in it was made here and is as it was left."""
    if not place.exists():
        return False
    if not (place / RECORD).is_file():
        fail("WEB_SCENE_TARGET", place, "The folder exists and was not made by this command; choose another --name")
    was, now = load(read_bytes(place / RECORD))["files"], _state(place)
    edited = sorted(name for name in now if was.get(name) != now[name])
    if edited and not replace_edited:
        fail("WEB_SCENE_EDITED", place / edited[0], f"{len(edited)} files were changed or added in Unity since the last import. Move them out of the folder, or let them be replaced with --replace-edited")
    return True


def _prepare(place, scene, source, name):
    """New pictures and shaders over the old ones, whose .meta files stay."""
    for folder in SOURCES:
        (place / folder).mkdir(parents=True, exist_ok=True)
    files = {f"Textures/{path.name}": path.read_bytes() for path in (source / "textures").iterdir()}
    for path in (source / "shaders").iterdir():
        text = path.read_text(encoding="utf-8")
        files[f"Shaders/{path.name}"] = text.replace("@NAME@", f"GREA Web Scene/{name}/{path.stem}").encode()
    for relative, raw in files.items():
        path = place / relative
        if not path.is_file() or path.read_bytes() != raw:
            path.write_bytes(raw)
    return set(files)


def _clear(place, kept):
    """What the page no longer has."""
    for path in sorted(place.rglob("*")):
        relative = path.relative_to(place).as_posix()
        if path.is_file() and path.suffix != ".meta" and relative != RECORD and relative not in kept:
            path.unlink()
            path.with_name(path.name + ".meta").unlink(missing_ok=True)


def _editor(editor, project, job, log, timeout):
    require_project(project)
    arguments = [str(editor), "-batchmode", "-projectPath", str(project), "-executeMethod", "GreaWebSceneBuild.Run", "-logFile", str(log)]  # With graphics: it takes pictures
    process = subprocess.Popen(arguments, cwd=project, env=editor_environment("GREA_DEVELOPMENT_NATIVE_JOB", job), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        fail("WEB_SCENE_TIMEOUT", log, f"Unity did not finish within {timeout} seconds")
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _explain(output, log, code):
    told = json.loads((output / "unity.json").read_text(encoding="utf-8")) if (output / "unity.json").is_file() else None
    if told and told["status"] == "ok" and code == 0:
        return told
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    wrong = next((line.strip() for line in text.splitlines() if ": error CS" in line), "")
    if wrong:
        fail("WEB_SCENE_SCRIPTS_FAILED", log, f"The project does not compile: {wrong[:600]}")
    fail("WEB_SCENE_IMPORT_FAILED", log, f"{told['stage']}: {told['message']}" if told else f"Unity ended with code {code} before it wrote a result")


def _light(path):
    with Image.open(path) as image:
        grey = image.convert("L")
    rows, total, sums = grey.histogram(), grey.width * grey.height, {}
    for share in (0.1, 0.5):
        seen = 0
        for level, count in enumerate(rows):
            seen += count
            if seen >= total * share:
                sums[share] = level
                break
    return sums


def _views(scene, source, output):
    """The page and Unity from the same places: how far apart the middle brightness, the darkest tenth and the single points are."""
    rows = []
    for view in scene["views"]:
        ours = output / f"unity-{view['name']}.png"
        if not ours.is_file():
            continue
        page = source / view["file"]
        one, other = _light(page), _light(ours)
        with Image.open(page) as left, Image.open(ours) as right:
            points = sum(ImageStat.Stat(ImageChops.difference(left.convert("RGB"), right.convert("RGB"))).mean) / 3
        row = dict(name=view["name"], page=str(page), unity=str(ours), middle=other[0.5] - one[0.5], darkestTenth=other[0.1] - one[0.1], points=round(points, 1))
        rows.append(dict(row, look=max(abs(row["middle"]), abs(row["darkestTenth"]), row["points"]) > APART))
    return rows


def build(source, project, output, editor, *, name, folder="Assets/WebScenes", replace_edited=False, timeout=1800):
    source, scene = _load(source)
    if not re.fullmatch(r"[\w-]{1,60}", name):
        fail("WEB_SCENE_NAME", name, "Use letters, digits, - and _")
    project = safe(project)
    require_project(project)  # Before anything is written; again where Unity starts
    parts = Path(folder).parts
    if not parts or parts[0] != "Assets" or ".." in parts or "Editor" in parts:
        fail("WEB_SCENE_TARGET", folder, "Name a folder below Assets, for example Assets/WebScenes")
    native_lock(project)
    editor, folder = editor_path(editor), f"{Path(folder).as_posix()}/{name}"
    place, overlay = safe(project / folder), project / OVERLAY
    if overlay.exists():
        fail("WEB_SCENE_LEFT_OVER", overlay, "An earlier import was cut off. Look at the project, then delete this folder")
    known = _own(place, replace_edited)
    output = new_output(output, [project, source])
    if known:
        shutil.copytree(place, output / "before")
    started = time.monotonic()
    try:
        kept = _prepare(place, scene, source, name)
        job = _job(scene, source, folder, project, name, output)
        kept |= {f"Meshes/{row['file']}" for row in job["shapes"]} | {f"Materials/{row['file']}" for row in job["materials"]} | {f"{name}.unity"}
        _clear(place, kept)
        (output / "job.json").write_bytes(encoded(job))
        (overlay / "Editor").mkdir(parents=True)
        (overlay / "Editor/Grea.WebScene.Editor.asmdef").write_bytes(ASMDEF)
        shutil.copyfile(BUILDER, overlay / "Editor" / BUILDER.name)
        told = _explain(output, output / "editor.log", _editor(editor, project, output / "job.json", output / "editor.log", timeout))
    except BaseException:
        shutil.rmtree(place, ignore_errors=True)
        if known:
            shutil.copytree(output / "before", place)
        else:
            for left in (place, *place.parents):  # Also the folders above it that were made for it
                if left == project / "Assets" or left.is_dir() and any(left.iterdir()):
                    break
                left.rmdir() if left.is_dir() else None
                left.with_name(left.name + ".meta").unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(overlay, ignore_errors=True)
        overlay.with_name(overlay.name + ".meta").unlink(missing_ok=True)
    write_json(place / RECORD, dict(contract=IMPORTED, name=name, files=_state(place)))
    views = _views(scene, source, output)
    page = None
    if views:
        compare(dict(contract=CONTRACT, names=["Web page", "Unity"], pairs=[dict(id=f"view-{at}", title=row["name"], reference=dict(file=row["page"]), candidate=dict(file=row["unity"]))
                                                                            for at, row in enumerate(views, 1)]), output, output / "compare")
        page = str(output / "compare/index.html")
    report = dict(contract=IMPORTED, scene=f"{folder}/{name}.unity", folder=folder, replaced=known, objects=told["objects"], meshes=len(job["shapes"]), materials=len(job["materials"]),
                  shaders=len(job["shaders"]), pipeline=told["pipeline"], colorSpace=told["colorSpace"], graphics=told["graphics"], seconds=round(time.monotonic() - started), views=views, compare=page,
                  notVerified=["Player", "frame rate and memory on a phone"])
    write_json(output / "import.json", report)
    return dict(report, status="partial" if any(row["look"] for row in views) or not views else "ok", report=str(output / "import.json"))
