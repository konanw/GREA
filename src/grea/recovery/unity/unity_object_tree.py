"""Unity objects as plain JSON: every serialized field, with references written as something a reader can follow.

A reference becomes ``{"ref": path of the exported file, "type", "name"}``. One to an object of the same prefab or scene becomes
``{"node": path of the node, "type"}``. One that cannot be followed says why: ``{"missing": ...}`` when its bundle is not in the source,
``{"builtin": ...}`` for what comes with the engine, ``{"unexported": ...}`` for an object that has no file of its own.

Values stay as the engine has them, left-handed and with Y up. Vectors, quaternions and colours become lists in the order x, y, z,
w or r, g, b, a. Bytes are given by their number only.
"""
import math
import struct

from grea.recovery.unity.unity_inventory import pointer_key

BUILTIN = ("unity default resources", "unity_builtin_extra", "unity editor resources")
# Editor leftovers, and what the node tree already says.
LEFT_OUT = {"m_ObjectHideFlags", "m_CorrespondingSourceObject", "m_PrefabInstance", "m_PrefabAsset", "m_PrefabInternal",
            "m_PrefabParentObject", "m_EditorHideFlags", "m_EditorClassIdentifier", "m_GameObject", "m_Father", "m_Children", "m_RootOrder"}
_VECTORS = {frozenset("xy"): "xy", frozenset("xyz"): "xyz", frozenset("xyzw"): "xyzw", frozenset("rgba"): "rgba"}
LONGEST_LIST = 200_000


def number(value):
    """A stored 32-bit float without the digits its 64-bit form adds; infinities and NaN, which JSON has not, as text."""
    if not math.isfinite(value):
        return "nan" if value != value else "inf" if value > 0 else "-inf"
    try:
        single = struct.pack("<f", value)
    except OverflowError:
        return value
    if struct.unpack("<f", single)[0] != value:
        return value  # a double
    for digits in (6, 7, 8, 9):
        short = float(f"{value:.{digits}g}")
        if struct.pack("<f", short) == single:
            return short
    return value


class Tree:
    """Converts the fields of objects in one serialized file.

    ``inventory`` finds exported assets, ``nodes`` maps the path ids of the file's own GameObjects and components to
    ``(node path, class name)``. ``uses`` collects every file referred to, ``missing`` counts what could not be followed.
    """

    def __init__(self, inventory, bundle, file, nodes=None):
        self._inventory, self._bundle, self._file = inventory, bundle, file
        self.nodes = nodes or {}
        self.uses, self.missing, self.cut = set(), {}, 0

    def reference(self, pointer):
        key = pointer_key(self._file, pointer)
        if key is None:
            return None
        if not pointer["m_FileID"] and key[1] in self.nodes:
            path, kind = self.nodes[key[1]]
            return {"node": path, "type": kind}
        if key[0] in BUILTIN or key[0].startswith("library/"):
            return {"builtin": key[0], "id": key[1]}
        found = self._inventory.object(key, self._bundle)
        if found and found[2]:
            self.uses.add(found[2])
            return {"ref": found[2], "type": found[0], "name": found[1]}
        if found or self._inventory.holder(key[0], self._bundle):
            return {"unexported": found[0] if found else "object", "id": key[1], "file": key[0]}
        name = key[0] or "a file that is not listed"
        self.missing[name] = self.missing.get(name, 0) + 1
        return {"missing": key[0], "id": key[1]}

    def value(self, value):
        if isinstance(value, dict):
            names = frozenset(value)
            if names == {"m_FileID", "m_PathID"}:
                return self.reference(value)
            if names in _VECTORS:
                return [self.value(value[name]) for name in _VECTORS[names]]
            return {name: self.value(item) for name, item in value.items()}
        if isinstance(value, (list, tuple)):
            if len(value) > LONGEST_LIST:
                self.cut += 1
                return [self.value(item) for item in value[:LONGEST_LIST]] + [{"cut": len(value)}]
            return [self.value(item) for item in value]
        if isinstance(value, (bytes, bytearray, memoryview)):
            return {"bytes": len(value)}
        if isinstance(value, float):
            return number(value)
        if isinstance(value, str):
            return value.encode("utf-8", "replace").decode("utf-8")  # a lone surrogate cannot be written
        return value

    def fields(self, tree, without=()):
        """The fields of one object, its editor leftovers left out."""
        return {name: self.value(value) for name, value in tree.items() if name not in LEFT_OUT and name not in without}
