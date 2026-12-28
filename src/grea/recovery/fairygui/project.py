"""Write the planned conversion as a Unity project, and let the Unity Editor build the Prefabs from it."""

import os
import shutil
import subprocess
import uuid
from pathlib import Path

from PIL import Image

from grea.kernel.errors import fail
from grea.kernel.io import load, read, write_json
from grea.kernel.unity_version import PROJECT_VERSION_TEXT, UGUI_VERSION, require_project

from ..layout.standard import ROOTS, UNITY_TYPES
from .pictures import atlas_picture, cut
from .plan import CONTENT, pascal, planned, summary

HERE = Path(__file__).parent / "unity"
CONVERSION = ROOTS["unity"]["conversion"]
SCRIPTS = ROOTS["unity"]["scripts"] + "/Presentation/Common/Views"
# Looked for in this order when no font file is given: the text stays a system font and nothing is copied.
SYSTEM_FONTS = ["PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC", "Arial"]


def identity(text):
    return uuid.uuid5(uuid.NAMESPACE_URL, "grea-interface/" + text).hex


def picture_meta(guid, size, border=(0, 0, 0, 0), sprite=True, smooth=True):
    """Import settings of one picture; borders count from the left, bottom, right and top."""
    limit = next((value for value in (2048, 4096, 8192) if max(size) <= value), 16384)
    return (f"fileFormatVersion: 2\nguid: {guid}\nTextureImporter:\n  serializedVersion: 13\n  mipmaps:\n    mipMapMode: 0\n    enableMipMap: 0\n    sRGBTexture: 1\n"
            f"  isReadable: 0\n  textureFormat: 1\n  maxTextureSize: {limit}\n  textureSettings:\n    serializedVersion: 2\n    filterMode: {int(smooth)}\n    aniso: 1\n    mipBias: 0\n"
            f"    wrapU: 1\n    wrapV: 1\n    wrapW: 1\n  nPOTScale: 0\n  lightmap: 0\n  compressionQuality: 50\n  spriteMode: {int(sprite)}\n  spriteExtrude: 1\n  spriteMeshType: 0\n"
            f"  alignment: 0\n  spritePivot: {{x: 0.5, y: 0.5}}\n  spritePixelsToUnits: 100\n  spriteBorder: {{x: {border[0]}, y: {border[1]}, z: {border[2]}, w: {border[3]}}}\n"
            f"  spriteGenerateFallbackPhysicsShape: 0\n  alphaUsage: 1\n  alphaIsTransparency: 1\n  textureType: {8 if sprite else 0}\n  textureShape: 1\n"
            f"  platformSettings:\n  - serializedVersion: 4\n    buildTarget: DefaultTexturePlatform\n    maxTextureSize: {limit}\n    resizeAlgorithm: 0\n    textureFormat: -1\n"
            f"    textureCompression: 0\n    compressionQuality: 50\n    crunchedCompression: 0\n    allowsAlphaSplitting: 0\n    overridden: 0\n")


def _text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def _mirrored(image, flip):
    if flip in ("horizontal", "both"):
        image = image.transpose(Image.FLIP_LEFT_RIGHT)
    if flip in ("vertical", "both"):
        image = image.transpose(Image.FLIP_TOP_BOTTOM)
    return image


def _piece(builder, package, item):
    found = builder.source.packages[package]
    sprite = found.package.sprites[item]
    atlas = found.package.by_id.get(sprite["atlas"], {})
    return cut(atlas_picture(builder.atlas(found, sprite["atlas"]), found.alphas.get(sprite["atlas"])), sprite, atlas.get("size"))


def _pictures(builder, plan, out):
    for row in plan["sprites"]:
        image = _piece(builder, row["package"], row["item"])
        if row.get("canvas"):
            whole = Image.new("RGBA", tuple(row["canvas"]))
            # A frame was cut at its own border; its place in the animation is kept with the frame.
            sprite = builder.source.packages[row["package"]].package.sprites[row["item"]]
            offset = row["offset"] if tuple(sprite["size"]) != tuple(row["canvas"]) else [0, 0]
            whole.paste(image, tuple(offset))
            image = whole
        image = _mirrored(image, row["flip"])
        target = out / row["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        image.save(target)
        _text(target.with_name(target.name + ".meta"), picture_meta(identity(f"{row['package']}/{row['item']}/{row['flip']}/{row['path']}"), image.size, row["border"], smooth=row["smooth"]))


def sheet(images, gap=2):
    """Pack pictures of different sizes row by row. Returns the sheet and the place of each picture from the top left."""
    order = sorted(range(len(images)), key=lambda index: (-images[index].size[1], -images[index].size[0], index))
    area = sum((image.size[0] + gap) * (image.size[1] + gap) for image in images)
    width = max([64, *(image.size[0] + 2 * gap for image in images)])
    while width * width < area:
        width *= 2
    places, left, top, high = {}, gap, gap, 0
    for index in order:
        across, down = images[index].size
        if left + across + gap > width:
            left, top, high = gap, top + high + gap, 0
        places[index] = (left, top)
        left, high = left + across + gap, max(high, down)
    whole = Image.new("RGBA", (width, top + high + gap))
    for index, place in places.items():
        whole.paste(images[index], place)
    return whole, [places[index] for index in range(len(images))]


def _picture_fonts(builder, plan, out):
    for font in plan["pictureFonts"]:
        pieces, images = {}, []
        for glyph in font["glyphs"]:
            if glyph["piece"] not in pieces:
                pieces[glyph["piece"]] = _piece(builder, font["package"], glyph["piece"])
            image = pieces[glyph["piece"]]
            if glyph["area"]:
                left, top, width, height = glyph["area"]
                image = image.crop((left, top, left + width, top + height))
            elif image.size != tuple(glyph["size"]):
                image = image.resize(tuple(glyph["size"]), Image.LANCZOS)
            images.append(image if min(image.size) > 0 else Image.new("RGBA", (1, 1)))
        whole, places = sheet(images)
        target = out / font["texture"]
        target.parent.mkdir(parents=True, exist_ok=True)
        whole.save(target)
        _text(target.with_name(target.name + ".meta"), picture_meta(identity(f"{font['key']}/{font['texture']}"), whole.size, sprite=False))
        font["glyphs"] = [dict(char=glyph["char"], rect=[left, whole.size[1] - top - image.size[1], *image.size], left=glyph["left"], up=glyph["up"], advance=glyph["advance"])
                          for glyph, image, (left, top) in zip(font["glyphs"], images, places)]


def write(source, out, packages=None, fonts=None):
    """Create the project folder. ``fonts`` maps the font names of the source ("" for the default) to font files."""
    fonts = fonts or {}
    builder, plan = planned(source, packages, {name: path for name, path in fonts.items() if name})
    if not plan["prefabs"] and not plan["sprites"]:
        fail("FAIRYGUI_NOTHING_TO_CONVERT", str(source.files.root), "The chosen packages hold no component and no picture", "blocked")
    _pictures(builder, plan, out)
    _picture_fonts(builder, plan, out)
    for font in plan["fonts"]:
        name = font["key"].partition(":")[2]
        font["families"] = SYSTEM_FONTS
        if given := fonts.get(name):
            given = Path(given)
            font["source"] = "/".join((CONTENT, UNITY_TYPES["font"], "UI", pascal(given.stem) + given.suffix.lower()))
            target = out / font["source"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(given, target)
    for sound in plan["sounds"]:
        target = out / sound["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(sound["file"], target)
    plan["sounds"] = [dict(path=sound["path"]) for sound in plan["sounds"]]
    for script in sorted((HERE / "Views").glob("*.cs")):
        _text(out / SCRIPTS / script.name, script.read_text(encoding="utf-8"))
        _text(out / SCRIPTS / (script.name + ".meta"), f"fileFormatVersion: 2\nguid: {identity('script/' + script.name)}\n")
    if plan["gray"]:
        _text(out / CONTENT / UNITY_TYPES["shader"] / "UI/Grayscale.shader", (HERE / "Grayscale.shader").read_text(encoding="utf-8"))
    _text(out / CONVERSION / "InterfaceImporter.cs", (HERE / "Editor/InterfaceImporter.cs").read_text(encoding="utf-8"))
    _text(out / "ProjectSettings/ProjectVersion.txt", PROJECT_VERSION_TEXT)
    # Force Text and Sprite Atlas V2, so that everything made here can be compared and packed.
    _text(out / "ProjectSettings/EditorSettings.asset", "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!159 &1\nEditorSettings:\n  m_ObjectHideFlags: 0\n  serializedVersion: 15\n"
          "  m_SerializationMode: 2\n  m_DefaultBehaviorMode: 1\n  m_SpritePackerMode: 5\n")
    modules = {f"com.unity.modules.{name}": "1.0.0" for name in ("animation", "audio", "imageconversion", "imgui", "ui", "uielements")}
    write_json(out / "Packages/manifest.json", dict(dependencies={"com.unity.2d.sprite": "1.0.0", "com.unity.ugui": UGUI_VERSION, **modules}))
    # The glyph rows of the plan are for this module only; Unity reads the finished sheet.
    write_json(out / CONVERSION / "interface-plan.json", {**plan, "sprites": [dict(path=row["path"]) for row in plan["sprites"]],
                                                         "pictureFonts": [{name: value for name, value in font.items() if name not in ("use", "package")} for font in plan["pictureFonts"]]})
    gaps = summary(builder.gaps)
    mapping = [dict(source=f"ui://{view.found.package.id}{view.item['id']}", package=view.found.package.name, name=view.item["name"], path=view.path) for view in builder.prefabs]
    write_json(out / "Analysis/Mappings/interface-map.json", dict(
        prefabs=mapping, sprites=[dict(source=f"ui://{row['package']}{row['item']}", flip=row["flip"], path=row["path"]) for row in builder.pictures.values() if row]))
    write_json(out / "Analysis/interface-gaps.json", dict(schemaVersion=1, summary=gaps, gaps=builder.gaps, fontsWithoutFile=builder.font_names if "" not in fonts else {}))
    counts = dict(packages=len({view.found.package.id for view in builder.prefabs}), prefabs=len(plan["prefabs"]), nodes=sum(len(prefab["nodes"]) for prefab in plan["prefabs"]), sprites=len(plan["sprites"]),
                  animations=sum(len(prefab["motions"]) for prefab in plan["prefabs"]) + len(plan["clips"]), pictureFonts=len(plan["pictureFonts"]), textMaterials=len(plan["materials"]),
                  sounds=len(plan["sounds"]), gaps=len(builder.gaps))
    return dict(counts=counts, gaps=gaps, defaultFont="given" if "" in fonts else "system")


def _run(editor, project, method, seconds):
    """One run of the Editor in the background, without a window. Without a method it only imports the files."""
    require_project(project, fail)
    log = project / "Logs" / ((method or "Open").rpartition(".")[2] + ".log")
    log.parent.mkdir(parents=True, exist_ok=True)
    command = [str(editor), "-batchmode", "-nographics", "-projectPath", str(project), *(("-executeMethod", method) if method else ("-quit",)), "-logFile", str(log)]
    child = subprocess.Popen(command, cwd=project, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=dict(os.environ))
    try:
        return child.wait(timeout=seconds), log
    except subprocess.TimeoutExpired:
        fail("UNITY_IMPORT_TIMEOUT", str(log), f"The Editor was stopped after {seconds} seconds")
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                child.kill()


def build(project, editor, seconds=3600):
    """Import the project, then open every Prefab again in a second run and look for lost references."""
    results = {}
    for name, method, report in (("import", "Grea.InterfaceImporter.ImportBatch", "interface-import.json"), ("verification", "Grea.InterfaceImporter.VerifyBatch", "interface-verification.json")):
        path = project / "Analysis/Readback" / report
        code, log = _run(editor, project, method, seconds)
        if not path.is_file():
            fail("UNITY_IMPORT_FAILED", str(log), f"The Editor ended with code {code} and left no result; see the log")
        results[name] = load(read(path, max_bytes=64 * 1024**2))
        if results[name]["status"] == "failed":
            fail("UNITY_IMPORT_FAILED", str(path), "; ".join(problem["message"] for problem in results[name]["problems"][:3]) or f"See {log}")
    return results
