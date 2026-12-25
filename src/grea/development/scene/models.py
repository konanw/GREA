"""Triangles, bones and materials of mesh files, read without Unity.

A Unity mesh asset states its index counts. FBX, OBJ and glTF files are counted as Unity imports them: a polygon of n
corners becomes n - 2 triangles. A file that cannot be counted says so; it never counts as zero."""
import json
from pathlib import Path
import re
import struct
import zlib

FBX_MAGIC = b"Kaydara FBX Binary  \x00\x1a\x00"
MODELS = {".fbx", ".obj", ".gltf", ".glb"}
UNREAD = {".blend", ".max", ".ma", ".mb", ".dae", ".3ds", ".dxf", ".c4d", ".skp"}
# Meshes that come with Unity: file ID in "unity default resources", name and triangles.
BUILT_IN = {10202: ("Cube", 12), 10206: ("Cylinder", 80), 10207: ("Sphere", 768), 10208: ("Capsule", 832), 10209: ("Plane", 200), 10210: ("Quad", 2)}
LEVEL = re.compile(r"_LOD(\d+)$", re.I)
SUBMESH = re.compile(r"^    indexCount: (\d+)\n    topology: (\d+)", re.M)
LEVELS = re.compile(r"^\s+m_NumLevels: (\d+)|^\s+m_LodCount: (\d+)", re.M)
# Triangles made of so many indices: triangles, quads; lines and points draw no surface.
TOPOLOGY = {0: lambda count: count // 3, 1: lambda count: max(0, count - 2), 2: lambda count: count // 2}


class Uncounted(ValueError):
    """Why a mesh cannot be counted."""


def mesh_asset(body):
    """(triangles of each part, has simpler versions of itself) of the body of a Mesh object in a text asset."""
    parts = SUBMESH.findall(body)
    if not parts:
        raise Uncounted("the mesh has no parts")
    levels = LEVELS.search(body)
    return [TOPOLOGY.get(int(kind), lambda count: 0)(int(count)) for count, kind in parts], bool(levels and int(levels[1] or levels[2]) > 1)


# ---------- FBX ----------

class _Fbx:
    def __init__(self, data):
        self.data = data
        self.wide = struct.unpack_from("<I", data, 23)[0] >= 7500
        self.head = struct.Struct("<QQQB" if self.wide else "<IIIB")

    def children(self, start, end):
        """(name, start of the properties, number of properties, start of the children, end) of every node in a range."""
        while start + self.head.size <= end:
            stop, count, length, name = self.head.unpack_from(self.data, start)
            if not stop:
                return
            if not start < stop <= len(self.data):
                raise Uncounted("the FBX file is damaged")
            at = start + self.head.size
            yield self.data[at:at + name].decode("ascii", "replace"), at + name, count, at + name + length, stop
            start = stop

    def values(self, at, count, most=3):
        """The first few plain properties of a node; an array is given as (kind, length, packed, bytes)."""
        found = []
        for _ in range(min(count, most)):
            kind = chr(self.data[at])
            at += 1
            if kind in "SR":
                size = struct.unpack_from("<I", self.data, at)[0]
                found.append(self.data[at + 4:at + 4 + size])
                at += 4 + size
            elif kind in "fdlib":
                length, packed, size = struct.unpack_from("<III", self.data, at)
                size = size if packed else length * {"f": 4, "d": 8, "l": 8, "i": 4, "b": 1}[kind]
                found.append((kind, length, packed, self.data[at + 12:at + 12 + size]))
                at += 12 + size
            else:
                form = {"Y": "<h", "C": "<b", "I": "<i", "F": "<f", "D": "<d", "L": "<q"}.get(kind)
                if form is None:
                    raise Uncounted("the FBX file holds an unknown kind of value")
                found.append(struct.unpack_from(form, self.data, at)[0])
                at += struct.calcsize(form)
        return found


def _name(value):
    return value.split(b"\x00\x01")[0].decode("utf-8", "replace") if isinstance(value, bytes) else ""


def _polygons(kind, length, packed, raw):
    if kind != "i":
        raise Uncounted("the FBX file stores its polygons in an unknown way")
    corners = struct.unpack(f"<{length}i", zlib.decompress(raw) if packed else raw)
    return length - 2 * sum(corner < 0 for corner in corners)  # the last corner of a polygon is negative


def _fbx(path):
    data = path.read_bytes()
    if not data.startswith(FBX_MAGIC):
        raise Uncounted("the FBX file is written as text; only the usual binary form is read")
    file, shapes, objects, links = _Fbx(data), {}, {}, []
    for name, at, count, inner, stop in file.children(27, len(data)):
        if name == "Objects":
            for kind, place, amount, below, end in file.children(inner, stop):
                if kind not in ("Geometry", "Model", "Material", "Deformer"):
                    continue
                ident, title, sort = (file.values(place, amount) + [b"", b""])[:3]
                objects[ident] = (kind, _name(title), sort)
                if kind == "Geometry" and sort == b"Mesh":
                    shapes[ident] = 0
                    for part, spot, many, _, _ in file.children(below, end):
                        if part == "PolygonVertexIndex":
                            shapes[ident] = _polygons(*file.values(spot, many)[0])
        elif name == "Connections":
            for _, place, amount, _, _ in file.children(inner, stop):
                links.append(tuple(file.values(place, amount)[1:3]))
    above, parents, found = {}, {}, []
    for child, parent in links:
        above.setdefault(parent, []).append(child)
        if objects.get(child, ("",))[0] == "Model" and objects.get(parent, ("",))[0] in ("", "Model"):
            parents[child] = parent
    tops = [ident for ident, row in objects.items() if row[0] == "Model" and parents.get(ident) not in objects]

    def place_of(ident):
        names = []
        while ident in objects:
            names.append(objects[ident][1])
            ident = parents.get(ident)
        return names[::-1]
    for ident, (kind, title, _) in objects.items():
        if kind != "Model":
            continue
        below = above.get(ident, ())
        for shape in (child for child in below if child in shapes):
            skins = [child for child in above.get(shape, ()) if objects.get(child, ("",))[0] == "Deformer" and objects[child][2] == b"Skin"]
            found.append(dict(name=title, path=place_of(ident), alone=len(tops) == 1, triangles=shapes[shape], bones=sum(len(above.get(skin, ())) for skin in skins),
                              materials=[objects[child][1] for child in below if objects.get(child, ("",))[0] == "Material"] or [None]))
    return found


# ---------- OBJ and glTF ----------

def _obj(path):
    """Unity makes one mesh of every group ("g") and calls what stands before the first one "default"; objects ("o") are not told apart."""
    found, now, library = {}, "default", False
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            word, _, rest = line.strip().partition(" ")
            row = found.setdefault(now, dict(name=now, triangles=0, bones=0, materials=[]))
            if word == "g":
                now = rest.strip() or "default"
            elif word == "f":
                row["triangles"] += max(0, len(rest.split()) - 2)
            elif word == "usemtl" and library and rest.strip() not in row["materials"]:
                row["materials"].append(rest.strip())
            library = library or word == "mtllib"
    return [dict(row, materials=row["materials"] or [None]) for row in found.values() if row["triangles"]]


def _gltf(path):
    with path.open("rb") as stream:
        if path.suffix.lower() == ".gltf":
            document = json.loads(stream.read())
        else:
            head = stream.read(20)
            if len(head) < 20 or head[:4] != b"glTF" or head[16:] != b"JSON":
                raise Uncounted("this is no .glb file")
            document = json.loads(stream.read(struct.unpack("<I", head[12:16])[0]))
    accessors, found = document.get("accessors", ()), []
    titles = [material.get("name") or f"material {index}" for index, material in enumerate(document.get("materials", ()))]
    for node in document.get("nodes", ()):
        if "mesh" not in node:
            continue
        mesh, triangles, materials = document["meshes"][node["mesh"]], 0, []
        for part in mesh["primitives"]:
            count = accessors[part["indices"] if "indices" in part else part["attributes"]["POSITION"]]["count"]
            triangles += {4: count // 3, 5: max(0, count - 2), 6: max(0, count - 2)}.get(part.get("mode", 4), 0)
            materials.append(titles[part["material"]] if "material" in part else None)
        found.append(dict(name=node.get("name") or mesh.get("name") or "node", triangles=triangles, materials=materials,
                          bones=len(document["skins"][node["skin"]]["joints"]) if "skin" in node else 0))
    return found


def read(path):
    """The objects with a mesh in a model file: [{name, path, alone, triangles, bones, materials, level}].

    ``path`` is the names from the top of the file down to the object, ``alone`` tells that the file has a single top object,
    ``level`` is the number of a simpler version (0 is the full one), or None for an object that has none."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in MODELS:
        raise Uncounted(f"{suffix or 'this'} files are not read")
    try:
        found = {".fbx": _fbx, ".obj": _obj}.get(suffix, _gltf)(path)
    except (struct.error, zlib.error, json.JSONDecodeError, UnicodeError, KeyError, IndexError, TypeError, OSError) as error:
        raise Uncounted(f"the file is damaged or of an unknown kind ({type(error).__name__})") from error
    marks = [LEVEL.search(row["name"]) for row in found]
    return [{"path": [row["name"]], "alone": False, **row, "level": int(mark[1]) if mark else None} for row, mark in zip(found, marks)]
