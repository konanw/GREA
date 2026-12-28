"""Write each kind of Unity asset to a file anybody can open. One function per kind; ``WRITERS`` maps the class to it.

A writer gets the ``Job`` of its bundle, the object and its row of the inventory, and returns the facts for the index. It raises ``Skip`` for
something that has nothing to export and anything else for damage; the caller records both and goes on.
"""
import array
import json
import re
import sys

from grea.kernel import unity_texture_data
from grea.recovery.scene3d import build_glb
from grea.recovery.unity import unity_controller_facts, unity_layered_pictures, unity_materials, unity_mesh
from grea.recovery.unity.unity_asset_survey import font_bytes, sound_bytes, text_bytes
from grea.recovery.unity.unity_image_files import decode, save
from grea.recovery.unity.unity_inventory import pointer_key
from grea.recovery.unity.unity_object_tree import number

_NUMBERS = re.compile(r"\[\n\s+-?\d[\d.eE+-]*(?:,\n\s+-?\d[\d.eE+-]*)*\n\s+\]")
HIGHEST = 32766  # what a terrain height of the full scale is stored as


MOST_DRAWINGS = 200  # renderers of one mesh that are looked at; a stone or a tree may have thousands


class Skip(Exception):
    """There is nothing to export; the message is a short code for the report."""


def write_bytes(job, path, data):
    target = job.output / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def write_document(job, path, document):
    text = json.dumps(document, ensure_ascii=False, indent=1, allow_nan=False)
    # A vector belongs on one line. A line break never stands inside a JSON string, so only real lists are found.
    write_bytes(job, path, (_NUMBERS.sub(lambda found: re.sub(r"\s+", " ", found[0]).replace("[ ", "[").replace(" ]", "]"), text) + "\n").encode("utf-8"))


def _texture(job, reader, path):
    texture = reader.read()
    if not texture.m_Width or not texture.m_Height:
        raise Skip("empty")
    image = decode(texture) if int(texture.m_TextureFormat) not in unity_layered_pictures.REAL else None
    row = dict(width=texture.m_Width, height=texture.m_Height)
    if image is None:
        tree = reader.read_typetree()
        data = unity_layered_pictures.pixel_bytes(reader, tree)
        image, values = unity_layered_pictures.picture(data, tree["m_Width"], tree["m_Height"], int(tree["m_TextureFormat"]), reader, True)
        if values:
            row["values"] = path.removesuffix(".png") + ".npy"
            write_bytes(job, row["values"], values)
    save(image, job.output / path)
    return row


def _layers(job, reader, path):
    tree = reader.read_typetree()
    if not tree["m_Width"] or not tree["m_Height"]:
        raise Skip("empty")
    folder, files, values = path.removesuffix(".json"), [], []
    for name, image, numbers in unity_layered_pictures.layers(reader, tree):
        save(image, job.output / f"{folder}/{name}.png")
        files.append(f"{folder}/{name}.png")
        if numbers:
            write_bytes(job, f"{folder}/{name}.npy", numbers)
            values.append(f"{folder}/{name}.npy")
    document = dict(name=tree["m_Name"], kind=reader.type.name, width=tree["m_Width"], height=tree["m_Height"], layers=files, **({"values": values} if values else {}))
    write_document(job, path, document)
    return dict(width=tree["m_Width"], height=tree["m_Height"], layers=len(files), uses=files)


def _cut_out(job, reader, tree):
    """The picture of a sprite as the game shows it, or None when it has no texture.

    UnityPy cuts it out and turns it upright, but it hands the texture to a native decoder as it is, so that is checked first."""
    file, place = reader.assets_file, tree["m_RD"]
    atlas = job.open(file, tree.get("m_SpriteAtlas"))
    if atlas:
        packed = atlas.read_typetree()
        file, place = atlas.assets_file, next(value for key, value in packed["m_RenderDataMap"] if key == tree["m_RenderDataKey"])
    textures = [job.open(file, place[name]) for name in ("texture", "alphaTexture") if place.get(name) and place[name]["m_PathID"]]
    if not textures:
        return None
    for texture in textures:
        if texture is None:
            raise ValueError("its texture is not in the source")
        found = texture.read()
        problem = unity_texture_data.problem(found.get_image_data(), found.m_Width, found.m_Height, int(found.m_TextureFormat))
        if problem:
            raise ValueError(problem)
    reader.assets_file._cache.clear()  # it remembers textures by their id alone, which two files may share
    image = reader.read().image
    return image if image.mode in ("L", "RGB", "RGBA") else image.convert("RGBA")


def _sprite(job, reader, path):
    tree = reader.read_typetree()
    convert = job.tree(reader.assets_file)
    rect = tree["m_Rect"]
    document = dict(name=tree["m_Name"], texture=convert.reference(tree["m_RD"]["texture"]), atlas=convert.reference(tree["m_SpriteAtlas"]) if "m_SpriteAtlas" in tree else None,
                    rect=[number(rect[key]) for key in ("x", "y", "width", "height")], pivot=convert.value(tree.get("m_Pivot", {"x": 0.5, "y": 0.5})),
                    border=convert.value(tree["m_Border"]), pixelsPerUnit=number(tree["m_PixelsToUnits"]))
    picture = path.removesuffix(".json") + ".png"
    try:
        image = _cut_out(job, reader, tree)
        document["image"], size = image and picture, (None, None)
        if image:
            save(image, job.output / picture)
            convert.uses.add(picture)
            size = image.size
    except Exception as error:  # noqa: BLE001 - where the sprite lies in its texture is still known
        document["image"], size = None, (None, None)
        document["note"] = f"the picture could not be cut out: {type(error).__name__}: {str(error)[:120]}"
        job.problem("Sprite", "picture", tree["m_Name"], document["note"])
    write_document(job, path, document)
    return dict(width=size[0], height=size[1], **job.found(convert))


def _fields(job, reader, path):
    """Every field, for what has no better form."""
    convert = job.tree(reader.assets_file)
    tree = reader.read_typetree()
    document = dict(name=tree.get("m_Name", ""), type=reader.type.name, fields=convert.fields(tree, without=("m_Name", "m_PackedSpriteNamesToIndex")))
    write_document(job, path, document)
    return job.found(convert)


def _data(job, reader, path):
    """A ``MonoBehaviour`` on no object: the settings and tables a game keeps as assets."""
    convert = job.tree(reader.assets_file)
    tree = reader.read_typetree()
    script = job.script(reader.assets_file, tree.get("m_Script"))
    write_document(job, path, dict(name=tree.get("m_Name", ""), script=script, fields=convert.fields(tree, without=("m_Name", "m_Script", "m_Enabled"))))
    return dict(script=script, **job.found(convert))


def _parts(job, reader, count):
    """How each of ``count`` sub-meshes is coloured by the renderer that draws the mesh, how many renderers do, and where one of them has a bone.

    A mesh drawn more than once is one object in several colours, or a variant of a character. Games also put an empty material on a prefab
    and give it the real one later, so a renderer whose material has a picture that is in the source counts first; then the one in the bundle of the mesh, one in
    the same directory, and the first by name."""
    drawings = job.inventory.drawings(job.key(reader))
    folder = job.bundle.rpartition("/")[0]
    if not drawings:
        return [None] * count, 0, None

    def pictured(row):
        return any(part and part["texture"] for part in (_part(job, row[0], key) for key in row[2] if key))

    near = sorted(drawings, key=lambda row: (row[0] != job.bundle, row[0].rpartition("/")[0] != folder, not any(row[2]), row[0], row[1]))
    source, _, keys, _ = next((row for row in near[:MOST_DRAWINGS] if pictured(row)), near[0])
    return [_part(job, source, keys[i]) if i < len(keys) and keys[i] else None for i in range(count)], len(drawings), next((row[3] for row in near if row[3]), None)


def _part(job, source, key):
    facts = job.inventory.fact(key, source)
    if facts is None:
        return None
    owner = job.inventory.holder(key[0], source)

    def shader():
        found = facts["shader"] and job.inventory.fact(tuple(facts["shader"]), owner)
        return found["tags"] if found else None

    mode = unity_materials.alpha_mode_of(facts["signs"], shader) or "OPAQUE"
    texture = facts.get("texture") and job.inventory.object(tuple(facts["texture"]), owner)
    return dict(material=facts["name"], alphaMode=mode, alphaCutoff=facts["cutoff"] if mode == "MASK" else None, tiling=facts.get("tiling"),
                texture=texture[2] if texture and texture[0] == "Texture2D" else None, source=job.inventory.object(key, source))


def _mesh(job, reader, path):
    mesh = reader.read()
    lines = any(int(part.topology) in (3, 4, 5) for part in mesh.m_SubMeshes)
    decoded = unity_mesh.decode_drawing(mesh) if lines else unity_mesh.decode_mesh(mesh)
    if decoded is None:
        raise Skip("noVertices")  # often what is left of a mesh that was merged into another one
    parts, drawings, bone = _parts(job, reader, len(decoded["submeshes"]))
    materials, slots, uses = [], [], set()
    for part in parts:
        slots.append(len(materials) if part else None)
        if part:
            materials.append(unity_materials.writer_spec(part, "../" * path.count("/")))
            uses |= {part["texture"], part["source"] and part["source"][2]} - {None}
    entry = (unity_mesh.drawing_entry if lines else unity_mesh.static_entry)(mesh.m_Name or "mesh", decoded, slots)
    if not entry["indices"]:
        raise Skip("noTriangles")
    entry["matrix"] = unity_mesh.stand(mesh.m_BindPose, bone)
    write_bytes(job, path, build_glb(dict(name=mesh.m_Name, nodes=[], roots=[], meshes=[entry], materials=materials, animations=[])))
    points, stands = entry["positions"], entry["matrix"]
    if stands:
        points = [[sum(stands[4 * k + i] * row[k] for k in range(3)) + stands[12 + i] for i in range(3)] for row in points]
    return dict(vertices=len(points), triangles=sum(row[1] for row in entry["primitives"] if len(row) < 4 or row[3] == 4) // 3,
                size=[number(max(row[i] for row in points) - min(row[i] for row in points)) for i in range(3)],
                bones=len(mesh.m_BindPose or []), pose="prefab" if stands else None, drawnBy=drawings, uses=sorted(uses))


def _terrain(job, reader, path):
    from PIL import Image

    tree = reader.read_typetree()
    heights, scale = tree["m_Heightmap"], tree["m_Heightmap"]["m_Scale"]
    side = heights.get("m_Resolution") or heights["m_Width"]
    values = heights["m_Heights"]
    rows = len(values) // side
    if rows < 2 or side < 2 or rows * side != len(values):
        raise ValueError(f"{len(values)} heights do not make rows of {side}")
    points = [[-x * scale["x"], values[z * side + x] / HIGHEST * scale["y"], z * scale["z"]] for z in range(rows) for x in range(side)]
    uvs = [[x / (side - 1), 1 - z / (rows - 1)] for z in range(rows) for x in range(side)]
    # Seen from above, counter-clockwise after the X axis was mirrored.
    faces = [corner for z in range(rows - 1) for at in range(z * side, z * side + side - 1)
             for corner in (at, at + 1, at + side, at + 1, at + side + 1, at + side)]
    name = tree["m_Name"] or "terrain"
    mesh = dict(name=name, positions=points, uvs=uvs, indices=faces, primitives=[(0, len(faces), None)])
    write_bytes(job, path, build_glb(dict(name=name, nodes=[], roots=[], meshes=[mesh], materials=[], animations=[])))
    pixels = array.array("H", (min(max(value, 0) * 2, 65535) for z in reversed(range(rows)) for value in values[z * side:(z + 1) * side]))
    if sys.byteorder != "little":
        pixels.byteswap()
    base = path.removesuffix(".glb")
    save(Image.frombytes("I;16", (side, rows), pixels.tobytes()), job.output / f"{base}-heights.png")
    convert = job.tree(reader.assets_file)
    write_document(job, f"{base}.json", dict(
        name=name, model=path, heights=f"{base}-heights.png", samples=[side, rows], spacing=[number(scale["x"]), number(scale["z"])], height=number(scale["y"]),
        note="heights: 16 bits, 65532 is the full height, far edge on top", layers=convert.value(tree["m_SplatDatabase"]), details=convert.value(tree.get("m_DetailDatabase"))))
    return dict(vertices=len(points), triangles=len(faces) // 3, size=[number((side - 1) * scale["x"]), number(max(row[1] for row in points)), number((rows - 1) * scale["z"])],
                **job.found(convert, f"{base}.json", f"{base}-heights.png"))


def _sound(job, reader, path):
    clip = reader.read()
    if not path.endswith(".wav"):
        write_bytes(job, path, sound_bytes(reader, reader.read_typetree()))  # stored as a file of its own
    else:
        samples = list(clip.samples.values())
        if not samples:
            raise Skip("noSamples")
        for i, data in enumerate(samples):
            write_bytes(job, path if not i else f"{path.removesuffix('.wav')}@{i + 1}.wav", data)
    return dict(seconds=number(clip.m_Length or 0.0), channels=clip.m_Channels, frequency=clip.m_Frequency)


def _video(job, reader, path):
    from UnityPy.helpers.ResourceReader import get_resource_data

    tree = reader.read_typetree()
    place = tree["m_ExternalResources"]
    data = bytes(get_resource_data(place["m_Source"], reader.assets_file, place["m_Offset"], place["m_Size"]))
    if len(data) != place["m_Size"] or not data:
        raise ValueError(f"{len(data)} of {place['m_Size']} bytes are there")
    write_bytes(job, path, data)
    return dict(width=tree["Width"], height=tree["Height"], frames=tree.get("m_FrameCount"))


def _text(job, reader, path):
    data = text_bytes(reader.read_typetree())
    write_bytes(job, path, data)
    return dict(bytes=len(data))


def _font(job, reader, path):
    tree = reader.read_typetree()
    data = font_bytes(tree)
    if data:
        write_bytes(job, path, data)
        return dict(bytes=len(data))
    glyphs = tree.get("m_CharacterRects") or []
    if not glyphs:
        raise Skip("systemFont")  # only names of fonts the device is expected to have
    convert = job.tree(reader.assets_file)
    write_document(job, path, dict(name=tree["m_Name"], material=convert.reference(tree["m_DefaultMaterial"]), texture=convert.reference(tree["m_Texture"]),
                                   lineSpacing=number(tree["m_LineSpacing"]), note="uv is the place in the texture, from its lower left corner",
                                   glyphs=[dict(char=chr(item["index"]), uv=convert.value(item["uv"]), rect=convert.value(item["vert"]), advance=number(item["advance"]))
                                           for item in glyphs]))
    return dict(glyphs=len(glyphs), **job.found(convert))


def _material(job, reader, path):
    tree = reader.read_typetree()
    convert = job.tree(reader.assets_file)
    saved = tree["m_SavedProperties"]
    key = pointer_key(reader.assets_file, tree["m_Shader"])
    shader = key and job.inventory.fact(key, job.bundle)
    keywords = tree.get("m_ValidKeywords") or tree.get("m_ShaderKeywords") or []
    textures = {}
    for name, item in saved["m_TexEnvs"]:
        found = convert.reference(item["m_Texture"])
        if found:
            textures[name] = dict(texture=found, scale=convert.value(item["m_Scale"]), offset=convert.value(item["m_Offset"]))
    write_document(job, path, dict(
        name=tree["m_Name"], shader={**(convert.reference(tree["m_Shader"]) or {}), "name": shader and shader["name"]}, renderQueue=tree["m_CustomRenderQueue"],
        keywords=keywords.split() if isinstance(keywords, str) else list(keywords), tags=dict(tree.get("stringTagMap") or []), textures=textures,
        numbers={name: convert.value(value) for name, value in [*saved["m_Floats"], *(saved.get("m_Ints") or [])]},
        colors={name: convert.value(value) for name, value in saved["m_Colors"]}))
    return dict(shader=shader and shader["name"], textures=len(textures), **job.found(convert))


def _shader(job, reader, path):
    document = unity_controller_facts.shader(reader.read_typetree())
    write_document(job, path, document)
    return dict(title=document["name"], properties=len(document.get("properties", ())))


def _controller(job, reader, path):
    convert = job.tree(reader.assets_file)
    document = (unity_controller_facts.controller if reader.type.name == "AnimatorController" else unity_controller_facts.override)(reader.read_typetree(), convert.reference)
    write_document(job, path, document)
    return dict(states=sum(len(layer["states"]) for layer in document.get("layers", ())), clips=len(document["clips"]), **job.found(convert))


def _clip(job, reader, path):
    """The facts of a clip. Its movement is exported with a skeleton, see the ``motion`` the finished document gets."""
    tree = reader.read_typetree()
    muscle = tree.get("m_MuscleClip") or {}
    legacy = bool(tree.get("m_Legacy"))
    if legacy:
        curves = {name: len(tree.get(f"m_{field}Curves") or ()) for name, field in (
            ("rotation", "Rotation"), ("compressedRotation", "CompressedRotation"), ("euler", "Euler"), ("position", "Position"), ("scale", "Scale"),
            ("number", "Float"), ("object", "PPtr"))}
        ends = [key["time"] for field in ("Rotation", "Euler", "Position", "Scale", "Float") for row in tree.get(f"m_{field}Curves") or () for key in row["curve"]["m_Curve"][-1:]]
        seconds = max(ends, default=0.0)
    else:
        bindings = tree["m_ClipBindingConstant"]["genericBindings"]
        curves = dict(transform=sum(1 for item in bindings if item["typeID"] == 4), other=sum(1 for item in bindings if item["typeID"] != 4))
        seconds = muscle["m_StopTime"] - muscle["m_StartTime"]
    events = [dict(time=number(item["time"]), function=item["functionName"], text=item.get("data", ""), number=number(item.get("floatParameter", 0.0)),
                   integer=item.get("intParameter", 0)) for item in tree.get("m_Events") or ()]
    document = dict(name=tree["m_Name"], seconds=number(seconds), fps=number(tree["m_SampleRate"]), loop=tree.get("m_WrapMode") == 2 if legacy else bool(muscle.get("m_LoopTime")),
                    legacy=legacy, curves={name: count for name, count in curves.items() if count}, events=events, motion=None)
    write_document(job, path, document)
    return dict(seconds=document["seconds"], fps=document["fps"], loop=document["loop"], events=len(events))


WRITERS = {
    "Texture2D": _texture, "Cubemap": _layers, "CubemapArray": _layers, "Texture2DArray": _layers, "Texture3D": _layers, "Sprite": _sprite, "SpriteAtlas": _fields,
    "Mesh": _mesh, "TerrainData": _terrain, "AudioClip": _sound, "VideoClip": _video, "TextAsset": _text, "Font": _font, "Material": _material, "Shader": _shader,
    "AnimationClip": _clip, "AnimatorController": _controller, "AnimatorOverrideController": _controller, "MonoBehaviour": _data,
}
