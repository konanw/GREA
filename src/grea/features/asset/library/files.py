"""What one file of an asset directory says about itself. Only headers are read, so that a million files take minutes."""
import json
import re
import struct
import wave
from urllib.parse import unquote

EXTENSIONS = {
    "image": "png jpg jpeg webp tga bmp gif tif tiff ktx ktx2 dds hdr exr astc psd", "model": "glb gltf obj fbx dae stl ply", "audio": "wav ogg mp3 flac m4a aac opus",
    "video": "mp4 webm mov avi mkv", "font": "ttf otf woff woff2 ttc", "text": "txt csv tsv xml html htm lua js ts cs md yaml yml ini bytes shader glsl hlsl",
    "data": "json jsonl", "spine": "skel atlas"}
KIND_OF = {"." + extension: kind for kind, names in EXTENSIONS.items() for extension in names.split()}
# How the classes of an engine and the ``kind`` of an exported document are called here.
CLASSES = {
    "Texture2D": "image", "Cubemap": "image", "Texture2DArray": "image", "Texture3D": "image", "CubemapArray": "image", "Sprite": "sprite", "Mesh": "model", "TerrainData": "model",
    "Animation": "animation", "AnimationClip": "clip", "AudioClip": "audio", "VideoClip": "video", "Material": "material", "Shader": "shader", "TextAsset": "text", "Font": "font",
    "MonoBehaviour": "data", "Scene": "scene", "Prefab": "prefab", "AnimatorController": "controller", "AnimatorOverrideController": "controller"}
MOST_CLIPS = 2000
JSON_LIMIT = 256 * 1024 ** 2


def _document(path):
    """The glTF document of a .glb or .gltf file."""
    with path.open("rb") as stream:
        if path.suffix.lower() == ".gltf":
            return json.loads(stream.read(JSON_LIMIT))
        head = stream.read(20)
        if len(head) < 20 or head[:4] != b"glTF" or struct.unpack("<I", head[16:])[0] != 0x4E4F534A:
            raise ValueError("not a .glb file")
        length = struct.unpack("<I", head[12:16])[0]
        if 20 + length > path.stat().st_size or length > JSON_LIMIT:
            raise ValueError("the file is cut off")
        return json.loads(stream.read(length))


def _model(path):
    document = _document(path)
    accessors = document.get("accessors", ())
    points, triangles, clips = {}, 0, []
    for mesh in document.get("meshes", ()):
        for part in mesh["primitives"]:
            place = part["attributes"].get("POSITION")
            count = accessors[place]["count"] if place is not None else 0
            points[place] = count
            if part.get("mode", 4) == 4:
                triangles += (accessors[part["indices"]]["count"] if "indices" in part else count) // 3
    for clip in document.get("animations", ())[:MOST_CLIPS]:
        ends = [accessors[sampler["input"]].get("max", [0])[0] for sampler in clip.get("samplers", ())]
        clips.append([clip.get("name") or "", round(max(ends, default=0), 4)])
    uses = [unquote(item["uri"]) for item in (*document.get("images", ()), *document.get("buffers", ())) if "uri" in item and not item["uri"].startswith("data:")]
    embedded = sum("bufferView" in item or item.get("uri", "").startswith("data:") for item in document.get("images", ()))
    return dict(kind="animation" if clips else "model", vertices=sum(points.values()), triangles=triangles, clips=clips, uses=uses,
                bones=max((len(skin["joints"]) for skin in document.get("skins", ())), default=0),
                textures=embedded + sum("uri" in item and not item["uri"].startswith("data:") for item in document.get("images", ())),
                seconds=max((clip[1] for clip in clips), default=None))


def _picture(path):
    from PIL import Image

    with Image.open(path) as image:
        return dict(width=image.width, height=image.height)


def _sound(path):
    with wave.open(str(path), "rb") as sound:
        return dict(seconds=round(sound.getnframes() / sound.getframerate(), 4))


def _atlas(path):
    """The pictures an atlas of Spine names, one per page."""
    pages = re.findall(r"(?m)^(?:\ufeff)?([^:\n\r]+\.(?:png|jpg|webp))\s*$", path.read_text(encoding="utf-8", errors="replace"))
    return dict(uses=list(dict.fromkeys(pages)))


_READERS = {".glb": _model, ".gltf": _model, ".wav": _sound, ".atlas": _atlas,
            **{"." + name: _picture for name in "png jpg jpeg webp tga bmp gif tif tiff dds psd".split()}}


def facts(path):
    """What can be told from the file alone. A file that is not what its name says keeps the kind of its name and gets a ``problem``."""
    suffix = path.suffix.lower()
    found = dict(kind=KIND_OF.get(suffix, "other"))
    reader = _READERS.get(suffix)
    if reader:
        try:
            found.update(reader(path))
        except Exception as error:  # noqa: BLE001 - one damaged file must not end the index of all others
            found["problem"] = f"{type(error).__name__}: {str(error)[:200]}"
    return found
