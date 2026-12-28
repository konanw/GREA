"""Read LayaAir meshes and write them for the Unity importer, in Unity's left-handed space.

LayaAir mirrors the X axis on export and counts texture rows from the top. Mirroring back turns positions, normals and
bind poses into the original ones; the triangle order was never changed.
"""

import struct

from grea.kernel.errors import fail

from .chunks import Chunks

PLAIN = ("LAYAMODEL:05", "LAYAMODEL:0501")
PACKED = ("LAYAMODEL:COMPRESSION_05", "LAYAMODEL:COMPRESSION_0501")
WITH_BOUNDS = ("LAYAMODEL:0501", "LAYAMODEL:COMPRESSION_0501")
# Element -> (struct code of a plain file, struct code of a packed file, how a packed value is read back).
ELEMENTS = {
    "POSITION": ("3f", "3e", None), "NORMAL": ("3f", "3B", "signed"), "COLOR": ("4f", "4B", "unit"), "UV": ("2f", "2e", None), "UV1": ("2f", "2e", None),
    "BLENDWEIGHT": ("4f", "4B", "unit"), "BLENDINDICES": ("4B", "4B", None), "TANGENT": ("4f", "4B", "signed"),
}


def read(data, name=""):
    """dict(vertices={element: [tuples]}, count, parts=[index lists], bones=[(name, 16 floats)], tangents) of one mesh."""
    chunks = Chunks(data, name)
    if chunks.version not in PLAIN + PACKED:
        fail("LAYA_MESH_VERSION", name, f"Unsupported mesh version {chunks.version}")
    packed = chunks.version in PACKED
    vertices, count, indices, bones, parts = {}, 0, [], [], []
    for block in chunks.names():
        if block == "MESH":
            vertices, count, indices, bones = _mesh(chunks, packed)
        elif block == "SUBMESH":
            parts.append(_part(chunks))
        else:
            fail("LAYA_FILE", name, f"Unknown block {block}")
    triangles = _resolve(vertices, indices, parts, bool(bones))
    return dict(vertices=vertices, count=len(vertices["POSITION"]), parts=triangles, bones=bones, tangents="TANGENT" in vertices)


def _mesh(chunks, packed):
    chunks.string()
    vertices, count = {}, 0
    for _ in range(chunks.take("h")):
        offset, rows = chunks.take("II")
        elements = chunks.string().split(",")
        unknown = [element for element in elements if element not in ELEMENTS]
        if unknown:
            fail("LAYA_MESH_ELEMENT", chunks.name, f"Unknown vertex elements: {', '.join(unknown)}")
        layout = [struct.Struct("<" + ELEMENTS[element][int(packed)]) for element in elements]
        stride = sum(item.size for item in layout)
        area = chunks.part(offset, rows * stride)
        start = 0
        for element, item in zip(elements, layout):
            read_back = ELEMENTS[element][2] if packed else None
            values = [item.unpack_from(area, row * stride + start) for row in range(rows)]
            if read_back == "signed":
                values = [tuple(value / 127.5 - 1 for value in row) for row in values]
            elif read_back == "unit":
                values = [tuple(value / 255 for value in row) for row in values]
            vertices.setdefault(element, []).extend(values)
            start += item.size
        count += rows
    offset, size = chunks.take("II")
    code = "I" if count > 65535 else "H"
    indices = list(memoryview(bytes(chunks.part(offset, size))).cast(code))
    if chunks.version in WITH_BOUNDS:
        chunks.take("6f")
    names = [chunks.string() for _ in range(chunks.take("H"))]
    offset, size = chunks.take("II")
    poses = list(memoryview(bytes(chunks.part(offset, size))).cast("f"))
    return vertices, count, indices, [(name, poses[index * 16:index * 16 + 16]) for index, name in enumerate(names)]


def _part(chunks):
    chunks.take("h")
    start, count = chunks.take("II")
    draws = []
    for _ in range(chunks.take("H")):
        first, length, offset, size = chunks.take("4I")
        draws.append((first, length, list(memoryview(bytes(chunks.part(offset, size))).cast("H"))))
    return dict(start=start, count=count, draws=draws)


def _resolve(vertices, indices, parts, skinned):
    """Index lists per part. A draw numbers its bones on its own: give every vertex the numbers of the whole mesh."""
    if not skinned or "BLENDINDICES" not in vertices:
        return [indices[part["start"]:part["start"] + part["count"]] for part in parts]
    owner, source = {}, vertices["BLENDINDICES"][:]
    for part in parts:
        for first, length, local in part["draws"]:
            key = tuple(local)
            for place in range(first, first + length):
                vertex = indices[place]
                if owner.setdefault(vertex, key) != key:  # shared by two draws: each needs its own copy
                    for values in vertices.values():
                        values.append(values[vertex])
                    source.append(source[vertex])
                    vertex = indices[place] = len(source) - 1
                    owner[vertex] = key
                vertices["BLENDINDICES"][vertex] = tuple(local[bone] if bone < len(local) else 0 for bone in source[vertex])
    return [indices[part["start"]:part["start"] + part["count"]] for part in parts]


def mirrored(matrix):
    """A column-major matrix with the X axis mirrored on both sides."""
    return [-value if (index % 4 == 0) != (index // 4 == 0) else value for index, value in enumerate(matrix)]


def packed(mesh):
    """The bytes that ``WorldImporter`` reads: counts, streams, parts, then bones."""
    vertices, out = mesh["vertices"], bytearray()
    present = [int(element in vertices) for element in ("NORMAL", "COLOR", "UV", "UV1", "BLENDWEIGHT")]
    out += struct.pack("<I5BB", mesh["count"], *present, int(mesh["tangents"]))

    def stream(code, rows):
        item = struct.Struct("<" + code)
        for row in rows:
            out.extend(item.pack(*row))

    stream("3f", ((-x, y, z) for x, y, z in vertices["POSITION"]))
    if present[0]:
        stream("3f", ((-x, y, z) for x, y, z in vertices["NORMAL"]))
    if present[1]:
        stream("4f", vertices["COLOR"])
    for element, there in (("UV", present[2]), ("UV1", present[3])):
        if there:
            stream("2f", ((u, 1 - v) for u, v in vertices[element]))
    if present[4]:
        stream("4f", vertices["BLENDWEIGHT"])
        stream("4B", vertices["BLENDINDICES"])
    out += struct.pack("<H", len(mesh["parts"]))
    for part in mesh["parts"]:
        out += struct.pack(f"<I{len(part)}I", len(part), *part)
    out += struct.pack("<H", len(mesh["bones"]))
    for _, pose in mesh["bones"]:
        out += struct.pack("<16f", *mirrored(pose))
    return bytes(out)
