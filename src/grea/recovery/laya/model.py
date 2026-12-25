"""Decode a LayaAir ``LAYAMODEL`` binary mesh and write it as glTF-binary (``.glb``).

The layout is taken from the public MIT LayaAir sources
(``layabox/LayaAir``: ``src/layaAir/laya/d3/loaders/LoadModelV05.ts`` and
``utils/Byte.ts``). Everything is little-endian; strings are a ``uint16`` byte
length followed by UTF-8.

File shape (versions ``LAYAMODEL:05`` and ``LAYAMODEL:0501``)::

    uint16 len + "LAYAMODEL:05.."         header string
    uint32 dataOffset, uint32 dataSize    DATA
    uint16 blockCount                     BLOCK
      blockCount * (uint32 start, uint32 length)   block table (start absolute)
    uint32 stringsOffset (from dataOffset), uint16 stringCount    STRINGS
      read stringCount strings at dataOffset + stringsOffset

Each block begins with ``uint16 nameIndex`` into the string table, naming it
``MESH`` or ``SUBMESH``. A ``MESH`` block carries the vertex buffers and the index
buffer:

    uint16 nameIndex                      the mesh name (string index)
    int16  vbCount
      vbCount * (uint32 vbStart (from dataOffset), uint32 vertexCount,
                 uint16 declIndex (a "POSITION,NORMAL,UV,.." string))
    uint32 ibStart (from dataOffset), uint32 ibLength

The index element width is **not** stored: more than 65535 vertices means
``uint32`` indices, otherwise ``uint16`` (count = ibLength / width). Version
``0501`` then stores six float32 of the bounding box (min xyz, max xyz) followed
by ``uint16 boneCount`` and that many ``uint16`` bone-name string indices.

Only POSITION/NORMAL/UV geometry is read; SUBMESH material ranges and skin
weights are left for a later pass. ``COMPRESSION_05``/``COMPRESSION_0501``
variants pack their vertices field by field (half floats and the like); they are
recognised and reported as unsupported rather than mis-decoded.
"""

import struct

# Uncompressed attribute sizes in bytes, by their declared slot. POSITION/NORMAL/
# UV and friends are float32; BLENDINDICES is four uint8 (4 bytes, not 16).
ATTRIBUTE_BYTES = {
    "POSITION": 12,
    "NORMAL": 12,
    "TANGENT": 16,
    "COLOR": 16,
    "UV": 8,
    "UV0": 8,
    "UV1": 8,
    "UV2": 8,
    "UV3": 8,
    "BLENDWEIGHT": 16,
    "BLENDWEIGHT0": 16,
    "BLENDINDICES": 4,
    "BLENDINDICES0": 4,
}

_GLB_MAGIC = 0x46546C67
_GLB_JSON = 0x4E4F534A
_GLB_BIN = 0x004E4942
_ARRAY_BUFFER = 34962
_ELEMENT_ARRAY_BUFFER = 34963
_FLOAT = 5126
_UNSIGNED_SHORT = 5123
_UNSIGNED_INT = 5125
_TRIANGLES = 4


class LayaModelError(ValueError):
    """The bytes claim to be a LAYAMODEL mesh but could not be decoded."""


class LayaUnsupported(ValueError):
    """A recognised LAYAMODEL variant this adapter does not decode yet."""


class _Reader:
    """A little-endian cursor that refuses to read past the end of the buffer."""

    __slots__ = ("data", "size")

    def __init__(self, data):
        self.data = data
        self.size = len(data)

    def _check(self, offset, length):
        if offset < 0 or offset + length > self.size:
            raise LayaModelError(f"read of {length} byte(s) at {offset} is out of range ({self.size})")

    def u8(self, offset):
        self._check(offset, 1)
        return self.data[offset]

    def u16(self, offset):
        self._check(offset, 2)
        return struct.unpack_from("<H", self.data, offset)[0]

    def i16(self, offset):
        self._check(offset, 2)
        return struct.unpack_from("<h", self.data, offset)[0]

    def u32(self, offset):
        self._check(offset, 4)
        return struct.unpack_from("<I", self.data, offset)[0]

    def f32(self, offset):
        self._check(offset, 4)
        return struct.unpack_from("<f", self.data, offset)[0]

    def string(self, offset):
        length = self.u16(offset)
        self._check(offset + 2, length)
        text = self.data[offset + 2 : offset + 2 + length].decode("utf-8", "replace")
        return text, offset + 2 + length


def read_header(data):
    """Parse the shared LayaAir container header (model, animation, hierarchy).

    Returns ``(reader, version, data_offset, block_starts, strings, cursor)``
    where ``cursor`` sits just past the strings descriptor. Every ``LAYA*`` binary
    begins this way; strings are read from ``data_offset + stringsOffset``.
    """
    reader = _Reader(data)
    version, cursor = reader.string(0)
    data_offset = reader.u32(cursor)
    cursor += 8  # dataOffset (read) + dataSize (validated by later reads)
    block_count = reader.u16(cursor)
    cursor += 2
    block_starts = [reader.u32(cursor + index * 8) for index in range(block_count)]
    cursor += block_count * 8
    strings_offset = reader.u32(cursor)
    string_count = reader.u16(cursor + 4)
    cursor += 6
    string_cursor = data_offset + strings_offset
    strings = []
    for _ in range(string_count):
        text, string_cursor = reader.string(string_cursor)
        strings.append(text)
    return reader, version, data_offset, block_starts, strings, cursor


def parse_model(data):
    """Decode the first MESH block of a LAYAMODEL buffer into readable geometry.

    Returns a dict with ``version``, ``name``, ``declaration`` (the attribute
    string), ``stride``, ``vertexCount``, ``indexCount``, ``triangleCount``,
    ``positions``/``normals``/``uvs`` (lists of tuples), ``attributes`` (every
    declared attribute keyed by name), ``indices``, ``submeshes`` (per-block draw
    segments with bone maps), ``bones``, ``bind`` (inverse-bind matrices) and
    ``bounds`` (``{"min": [..], "max": [..]}`` or ``None``).

    Raises ``LayaUnsupported`` for the compressed variants and ``LayaModelError``
    for anything that does not match the layout.
    """
    reader, version, data_offset, block_starts, strings, _cursor = read_header(data)
    if not version.startswith("LAYAMODEL"):
        raise LayaModelError(f"not a LAYAMODEL buffer: {version!r}")
    if "COMPRESSION" in version:
        raise LayaUnsupported(f"compressed mesh variant {version!r} is not decoded")

    def name_of(index):
        if not 0 <= index < len(strings):
            raise LayaModelError(f"string index {index} is out of range ({len(strings)})")
        return strings[index]

    mesh, submeshes = None, []
    for block_start in block_starts:
        position = block_start
        kind = name_of(reader.u16(position))
        position += 2
        if kind == "MESH":
            mesh = _parse_mesh(reader, position, data_offset, version, name_of)
        elif kind == "SUBMESH":
            submeshes.append(_parse_submesh(reader, position, data_offset))
        elif kind == "UVSIZE":
            continue  # only the texture width/height; irrelevant to geometry
        else:
            raise LayaModelError(f"unknown LAYAMODEL block {kind!r}")
    if mesh is None:
        raise LayaModelError("no MESH block in the LAYAMODEL buffer")
    mesh["submeshes"] = submeshes
    return mesh


def _parse_mesh(reader, position, data_offset, version, name_of):
    mesh_name = name_of(reader.u16(position))
    position += 2
    vb_count = reader.i16(position)
    position += 2
    if vb_count < 1:
        raise LayaModelError(f"mesh declares {vb_count} vertex buffers")

    vb_start = vertex_count = 0
    declaration = ""
    for _ in range(vb_count):
        vb_start = data_offset + reader.u32(position)
        vertex_count = reader.u32(position + 4)
        declaration = name_of(reader.u16(position + 8))
        position += 10

    attribute_names = declaration.split(",")
    stride = sum(ATTRIBUTE_BYTES.get(name, 0) for name in attribute_names)
    if stride == 0:
        raise LayaModelError(f"vertex declaration {declaration!r} has no known attributes")
    offsets, running = {}, 0
    for name in attribute_names:
        offsets.setdefault(name, running)
        running += ATTRIBUTE_BYTES.get(name, 0)

    index_start = data_offset + reader.u32(position)
    index_bytes = reader.u32(position + 4)
    position += 8
    use_uint32 = vertex_count > 65535
    index_width = 4 if use_uint32 else 2
    if index_bytes % index_width:
        raise LayaModelError(f"index buffer of {index_bytes} bytes is not a multiple of {index_width}")
    index_count = index_bytes // index_width

    attributes = _read_vertices(reader, vb_start, vertex_count, stride, offsets, attribute_names)
    indices = _read_indices(reader, index_start, index_count, vertex_count, use_uint32)

    bounds = None
    if version.endswith("0501"):
        bounds = {
            "min": [round(reader.f32(position + i * 4), 6) for i in range(3)],
            "max": [round(reader.f32(position + 12 + i * 4), 6) for i in range(3)],
        }
        position += 24
    bone_count = reader.u16(position)
    position += 2
    bones = []
    for _ in range(bone_count):
        bones.append(name_of(reader.u16(position)))
        position += 2
    bind = _read_bind(reader, position, data_offset)

    uvs = attributes.get("UV") or attributes.get("UV0") or []
    return {
        "version": version,
        "name": mesh_name,
        "declaration": declaration,
        "stride": stride,
        "vertexCount": vertex_count,
        "indexCount": index_count,
        "triangleCount": index_count // 3,
        "positions": attributes.get("POSITION", []),
        "normals": attributes.get("NORMAL", []),
        "uvs": uvs,
        "attributes": attributes,
        "indices": indices,
        "bones": bones,
        "bind": bind,
        "bounds": bounds,
    }


def _parse_submesh(reader, position, data_offset):
    """Read one SUBMESH block's draw segments: (indexStart, indexCount, boneMap)."""
    position += 10  # submesh name index and reserved fields, unused here
    segment_count = reader.u16(position)
    position += 2
    segments = []
    for _ in range(segment_count):
        start = reader.u32(position)
        length = reader.u32(position + 4)
        bone_offset = reader.u32(position + 8)
        bone_bytes = reader.u32(position + 12)
        position += 16
        bone_map = [reader.u16(data_offset + bone_offset + i * 2) for i in range(bone_bytes // 2)]
        segments.append((start, length, bone_map))
    return segments


def _read_bind(reader, position, data_offset):
    """Read the inverse-bind matrices (16 float32 each) that follow the bone names."""
    bind_start = data_offset + reader.u32(position)
    bind_bytes = reader.u32(position + 4)
    if bind_bytes % 64:
        raise LayaModelError(f"bind buffer of {bind_bytes} bytes is not a multiple of 64")
    matrices = []
    for index in range(bind_bytes // 64):
        base = bind_start + index * 64
        matrices.append(tuple(reader.f32(base + i * 4) for i in range(16)))
    return matrices


def _read_vertices(reader, vb_start, vertex_count, stride, offsets, attribute_names):
    """Read every declared attribute into lists of component tuples, keyed by name."""
    attributes = {name: [] for name in attribute_names}
    skinned = ("BLENDINDICES", "BLENDINDICES0")
    for index in range(vertex_count):
        base = vb_start + index * stride
        for name in attribute_names:
            at = base + offsets[name]
            if name in skinned:
                attributes[name].append(tuple(reader.u8(at + i) for i in range(4)))
            else:
                count = ATTRIBUTE_BYTES[name] // 4
                attributes[name].append(tuple(reader.f32(at + i * 4) for i in range(count)))
    return attributes


def _read_indices(reader, index_start, index_count, vertex_count, use_uint32):
    indices = []
    for index in range(index_count):
        if use_uint32:
            value = reader.u32(index_start + index * 4)
        else:
            value = reader.u16(index_start + index * 2)
        if value >= vertex_count:
            raise LayaModelError(f"index {value} exceeds vertex count {vertex_count}")
        indices.append(value)
    return indices


def _minmax(rows, components):
    low = [min(row[i] for row in rows) for i in range(components)]
    high = [max(row[i] for row in rows) for i in range(components)]
    return low, high


def write_glb(mesh):
    """Serialise a ``parse_model`` result into glTF-binary bytes (single mesh).

    POSITION is required; NORMAL and TEXCOORD_0 are written when present and
    complete. Texture coordinates are written exactly as the mesh stores them:
    LayaAir already uses glTF's top-left UV origin, so the V axis is not flipped
    (flipping it misaligns the textures, confirmed by rendering real materials).
    """
    positions, indices = mesh["positions"], mesh["indices"]
    if not positions:
        raise LayaModelError("mesh has no POSITION attribute to export")
    if not indices:
        raise LayaModelError("mesh has no indices to export")
    normals = mesh["normals"] if len(mesh["normals"]) == len(positions) else None
    uvs = mesh["uvs"] if len(mesh["uvs"]) == len(positions) else None

    buffer = bytearray()
    views, accessors = [], []

    def add_view(payload, target):
        start = len(buffer)
        buffer.extend(payload)
        while len(buffer) % 4:
            buffer.append(0)
        views.append({"buffer": 0, "byteOffset": start, "byteLength": len(payload), "target": target})
        return len(views) - 1

    low, high = _minmax(positions, 3)
    accessors.append({
        "bufferView": add_view(b"".join(struct.pack("<3f", *row) for row in positions), _ARRAY_BUFFER),
        "componentType": _FLOAT, "count": len(positions), "type": "VEC3", "min": low, "max": high,
    })
    attributes = {"POSITION": len(accessors) - 1}
    if normals:
        accessors.append({
            "bufferView": add_view(b"".join(struct.pack("<3f", *row) for row in normals), _ARRAY_BUFFER),
            "componentType": _FLOAT, "count": len(normals), "type": "VEC3",
        })
        attributes["NORMAL"] = len(accessors) - 1
    if uvs:
        accessors.append({
            "bufferView": add_view(
                b"".join(struct.pack("<2f", u, v) for (u, v) in uvs), _ARRAY_BUFFER
            ),
            "componentType": _FLOAT, "count": len(uvs), "type": "VEC2",
        })
        attributes["TEXCOORD_0"] = len(accessors) - 1

    use_uint32 = len(positions) > 65535
    index_payload = b"".join(struct.pack("<I" if use_uint32 else "<H", value) for value in indices)
    accessors.append({
        "bufferView": add_view(index_payload, _ELEMENT_ARRAY_BUFFER),
        "componentType": _UNSIGNED_INT if use_uint32 else _UNSIGNED_SHORT,
        "count": len(indices), "type": "SCALAR",
    })

    document = {
        "asset": {"version": "2.0", "generator": "GREA LayaAir adapter"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": mesh.get("name") or "mesh"}],
        "meshes": [{"primitives": [{"attributes": attributes, "indices": len(accessors) - 1, "mode": _TRIANGLES}]}],
        "buffers": [{"byteLength": len(buffer)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    import json

    json_bytes = json.dumps(document, ensure_ascii=False).encode("utf-8")
    while len(json_bytes) % 4:
        json_bytes += b" "
    while len(buffer) % 4:
        buffer.append(0)
    total = 12 + 8 + len(json_bytes) + 8 + len(buffer)
    glb = bytearray()
    glb += struct.pack("<III", _GLB_MAGIC, 2, total)
    glb += struct.pack("<II", len(json_bytes), _GLB_JSON) + json_bytes
    glb += struct.pack("<II", len(buffer), _GLB_BIN) + bytes(buffer)
    return bytes(glb)
