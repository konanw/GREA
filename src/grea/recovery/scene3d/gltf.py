"""Assemble glTF-binary (``.glb``) with meshes, materials, skins and animations.

A small pure-Python builder (no numpy): accessors are packed from plain lists with
``struct``. It is deliberately engine-neutral so the mesh / animation channel
writing can be shared by any engine adapter.
"""

import json
import struct

FLOAT = 5126
UNSIGNED_SHORT = 5123
UNSIGNED_INT = 5125
ARRAY_BUFFER = 34962
ELEMENT_ARRAY_BUFFER = 34963

_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
TEXTURE_TRANSFORM = "KHR_texture_transform"
_GLB_MAGIC = b"glTF"
_GLB_JSON = 0x4E4F534A
_GLB_BIN = 0x004E4942


def _pack(values, type_, component_type):
    count = _COMPONENTS[type_]
    if type_ == "SCALAR":
        code = {FLOAT: "<f", UNSIGNED_SHORT: "<H", UNSIGNED_INT: "<I"}[component_type]
        return b"".join(struct.pack(code, v) for v in values)
    letter = {FLOAT: "f", UNSIGNED_SHORT: "H", UNSIGNED_INT: "I"}[component_type]
    code = f"<{count}{letter}"
    return b"".join(struct.pack(code, *row) for row in values)


class GlbBuilder:
    """Accumulate glTF nodes/meshes/accessors and emit one .glb buffer."""

    def __init__(self, generator="GREA scene3d"):
        self._doc = {
            "asset": {"version": "2.0", "generator": generator},
            "scene": 0,
            "scenes": [{"nodes": []}],
            "nodes": [],
            "meshes": [],
            "accessors": [],
            "bufferViews": [],
        }
        self._buffer = bytearray()
        self._materials = {}
        self._images = {}

    def accessor(self, values, type_, component_type, target=None, minmax=False):
        values = list(values)
        if type_ == "SCALAR":
            values = [(v,) if not isinstance(v, (tuple, list)) else v for v in values]
            payload = _pack([v[0] for v in values], "SCALAR", component_type)
        else:
            payload = _pack(values, type_, component_type)
        while len(self._buffer) % 4:
            self._buffer.append(0)
        view = {"buffer": 0, "byteOffset": len(self._buffer), "byteLength": len(payload)}
        if target is not None:
            view["target"] = target
        self._buffer.extend(payload)
        self._doc["bufferViews"].append(view)
        accessor = {
            "bufferView": len(self._doc["bufferViews"]) - 1,
            "componentType": component_type,
            "count": len(values),
            "type": type_,
        }
        if minmax and values:
            components = _COMPONENTS[type_]
            columns = [[row[i] for row in values] for i in range(components)]
            accessor["min"] = [min(col) for col in columns]
            accessor["max"] = [max(col) for col in columns]
        self._doc["accessors"].append(accessor)
        return len(self._doc["accessors"]) - 1

    def node(self, *, root=False, **fields):
        self._doc["nodes"].append({k: v for k, v in fields.items() if v is not None})
        index = len(self._doc["nodes"]) - 1
        if root:
            self._doc["scenes"][0]["nodes"].append(index)
        return index

    def node_count(self):
        return len(self._doc["nodes"])

    def set_node(self, index, **fields):
        self._doc["nodes"][index].update({k: v for k, v in fields.items() if v is not None})

    def add_child(self, parent, child):
        self._doc["nodes"][parent].setdefault("children", []).append(child)

    def material(self, spec):
        """spec = (name, image_uri_or_None, alpha_mode_or_None[, texture_transform_or_None[, alpha_cutoff_or_None]]);
        returns a material index.

        ``texture_transform`` is ``(offset_u, offset_v, scale_u, scale_v)`` in glTF texture space. It belongs to the
        material, not to the mesh, because parts of one mesh share their UVs and may be tiled differently.
        ``alpha_cutoff`` only counts for ``MASK``; without one a viewer uses 0.5.
        """
        if spec in self._materials:
            return self._materials[spec]
        name, uri, alpha, transform, cutoff = (*spec, None, None)[:5]
        material = {
            "name": name,
            "doubleSided": True,
            "pbrMetallicRoughness": {"metallicFactor": 0, "roughnessFactor": 0.9},
        }
        if alpha:
            material["alphaMode"] = alpha
            if alpha == "MASK" and cutoff is not None:
                material["alphaCutoff"] = cutoff
        if uri:
            if uri not in self._images:
                self._doc.setdefault("images", []).append({"uri": uri})
                self._doc.setdefault("textures", []).append({"source": len(self._doc["images"]) - 1})
                self._images[uri] = len(self._doc["textures"]) - 1
            texture = material["pbrMetallicRoughness"]["baseColorTexture"] = {"index": self._images[uri]}
            if transform:
                texture["extensions"] = {TEXTURE_TRANSFORM: {"offset": list(transform[:2]), "scale": list(transform[2:])}}
                self._doc["extensionsUsed"] = [TEXTURE_TRANSFORM]
        self._doc.setdefault("materials", []).append(material)
        index = len(self._doc["materials"]) - 1
        self._materials[spec] = index
        return index

    def mesh(self, name, primitives):
        self._doc["meshes"].append({"name": name, "primitives": primitives})
        return len(self._doc["meshes"]) - 1

    def skin(self, joints, inverse_bind_accessor):
        self._doc.setdefault("skins", []).append(
            {"joints": joints, "inverseBindMatrices": inverse_bind_accessor}
        )
        return len(self._doc["skins"]) - 1

    def animation(self, name, samplers, channels):
        self._doc.setdefault("animations", []).append(
            {"name": name, "samplers": samplers, "channels": channels}
        )
        return len(self._doc["animations"]) - 1

    def to_bytes(self):
        while len(self._buffer) % 4:
            self._buffer.append(0)
        self._doc["buffers"] = [{"byteLength": len(self._buffer)}]
        document = {k: v for k, v in self._doc.items() if v != []}
        text = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        text += b" " * (-len(text) % 4)
        total = 28 + len(text) + len(self._buffer)
        header = struct.pack("<4sIII", _GLB_MAGIC, 2, total, len(text)) + struct.pack("<I", _GLB_JSON)
        body = struct.pack("<II", len(self._buffer), _GLB_BIN) + bytes(self._buffer)
        return header + text + body
