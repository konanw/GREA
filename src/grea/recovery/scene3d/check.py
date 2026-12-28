"""Check a glTF-binary file without a viewer: is it whole, do its parts refer to what is there, are its pictures there.

Only the structure is checked. That a model looks right, or that its indices stay below its vertex count, is not.
"""
import json
import struct
from pathlib import Path
from urllib.parse import unquote

SIZES = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
PARTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
JSON, BINARY = 0x4E4F534A, 0x004E4942


class GlbError(ValueError):
    """The file is no readable .glb."""


def _open(path):
    """``(document, size of the binary chunk)``; of the binary only its size is read."""
    size = path.stat().st_size
    with path.open("rb") as stream:
        head = stream.read(20)
        if len(head) < 20 or head[:4] != b"glTF":
            raise GlbError("not a .glb file")
        version, total, length, kind = struct.unpack("<4I", head[4:])
        if version != 2 or kind != JSON:
            raise GlbError("not a glTF 2.0 container")
        if total != size:
            raise GlbError("the header says %d bytes, the file has %d" % (total, size))
        if 20 + length > size:
            raise GlbError("the JSON chunk runs past the file")
        try:
            document = json.loads(stream.read(length))
        except ValueError as error:
            raise GlbError("the JSON chunk cannot be read: %s" % str(error)[:100]) from error
        tail = stream.read(8)
    if not isinstance(document, dict):
        raise GlbError("the JSON chunk holds no document")
    if not tail:
        return document, 0
    if len(tail) < 8 or struct.unpack("<2I", tail)[1] != BINARY or 28 + length + struct.unpack("<2I", tail)[0] > size:
        raise GlbError("the binary chunk is damaged")
    return document, struct.unpack("<2I", tail)[0]


def _references(document):
    """``(what, index, list it points into)`` for every index in the document."""
    for i, node in enumerate(document.get("nodes", ())):
        for key, target in (("mesh", "meshes"), ("skin", "skins")):
            if key in node:
                yield "node %d %s" % (i, key), node[key], target
        for child in node.get("children", ()):
            yield "node %d child" % i, child, "nodes"
    for i, scene in enumerate(document.get("scenes", ())):
        for node in scene.get("nodes", ()):
            yield "scene %d node" % i, node, "nodes"
    for i, mesh in enumerate(document.get("meshes", ())):
        for part in mesh["primitives"]:
            for name, accessor in part["attributes"].items():
                yield "mesh %d %s" % (i, name), accessor, "accessors"
            for key, target in (("indices", "accessors"), ("material", "materials")):
                if key in part:
                    yield "mesh %d %s" % (i, key), part[key], target
    for i, skin in enumerate(document.get("skins", ())):
        for joint in skin["joints"]:
            yield "skin %d joint" % i, joint, "nodes"
        if "inverseBindMatrices" in skin:
            yield "skin %d matrices" % i, skin["inverseBindMatrices"], "accessors"
    for i, animation in enumerate(document.get("animations", ())):
        for sampler in animation["samplers"]:
            yield "animation %d input" % i, sampler["input"], "accessors"
            yield "animation %d output" % i, sampler["output"], "accessors"
        for channel in animation["channels"]:
            if "node" in channel["target"]:
                yield "animation %d target" % i, channel["target"]["node"], "nodes"
    for i, material in enumerate(document.get("materials", ())):
        for texture in (material.get("pbrMetallicRoughness", {}).get("baseColorTexture"), material.get("normalTexture"),
                        material.get("emissiveTexture"), material.get("occlusionTexture")):
            if texture:
                yield "material %d texture" % i, texture["index"], "textures"
    for i, texture in enumerate(document.get("textures", ())):
        if "source" in texture:
            yield "texture %d image" % i, texture["source"], "images"


def _accessor_problems(document, binary):
    views = document.get("bufferViews", ())
    for i, view in enumerate(views):
        if view.get("buffer", 0) == 0 and "uri" not in document["buffers"][0] and (
                view.get("byteOffset", 0) + view["byteLength"] > binary):
            yield "buffer view %d runs past the data" % i
    for i, accessor in enumerate(document.get("accessors", ())):
        if "bufferView" not in accessor:
            continue
        if not 0 <= accessor["bufferView"] < len(views):
            yield "accessor %d points at buffer view %d of %d" % (i, accessor["bufferView"], len(views))
            continue
        view = views[accessor["bufferView"]]
        width = SIZES[accessor["componentType"]] * PARTS[accessor["type"]]
        step = view.get("byteStride") or width
        if accessor["count"] and accessor.get("byteOffset", 0) + step * (accessor["count"] - 1) + width > view["byteLength"]:
            yield "accessor %d runs past its buffer view" % i


def check_glb(path):
    """``dict(problems, missingImages, images, meshes, skins, animations, vertices)`` of one file.

    ``problems`` are faults of the file itself; ``missingImages`` are pictures it refers to that are not there.
    """
    path = Path(path)
    result = dict(problems=[], missingImages=[], images=0, meshes=0, skins=0, animations=0, vertices=0)
    try:
        document, binary = _open(path)
        problems = ["%s points at %d of %d" % (what, index, len(document.get(target, ())))
                    for what, index, target in _references(document) if not 0 <= index < len(document.get(target, ()))]
        problems += _accessor_problems(document, binary)
        accessors = document.get("accessors", ())
        for part in (part for mesh in document.get("meshes", ()) for part in mesh["primitives"]):
            position = part["attributes"].get("POSITION", -1)
            result["vertices"] += accessors[position]["count"] if 0 <= position < len(accessors) else 0
        pictures = [image["uri"] for image in document.get("images", ()) if not image.get("uri", "data:").startswith("data:")]
    except GlbError as error:
        return dict(result, problems=[str(error)])
    except (KeyError, IndexError, TypeError, AttributeError, OSError) as error:
        return dict(result, problems=["the document is malformed: %s: %s" % (type(error).__name__, str(error)[:100])])
    missing = sorted({uri for uri in pictures if "://" in uri or not (path.parent / unquote(uri)).is_file()})
    return dict(result, problems=problems, missingImages=missing, images=len(document.get("images", ())),
                meshes=len(document.get("meshes", ())), skins=len(document.get("skins", ())),
                animations=len(document.get("animations", ())))
