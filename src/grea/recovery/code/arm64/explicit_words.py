"""Explicit integral unions whose byte aliases exactly tile one registered word."""

from .layout import WIDTH
from .registered_fields import instance_size


def explicit_word(layout, owner):
    t = layout.types[owner]
    if (t["flags"] & 0x18 != 0x10 or layout.bits[owner] & 0x10403 != 0x401
            or t["genericContainerIndex"] >= 0):
        return None
    fields = layout.instance_fields(owner)
    if len(fields) not in (2, 5, 9) or t.get("fieldCount") != len(fields):
        return None
    words = [f for f in fields if f.kind in ("int", "uint", "long", "ulong")]
    if len(words) != 1 or words[0].offset or len({f.name for f in fields}) != len(fields):
        return None
    size = WIDTH[words[0].kind]
    if len(fields) not in (2, size + 1) or instance_size(layout, owner) != size + 16:
        return None
    if len(fields) == 2:
        view = next(f for f in fields if f != words[0])
        kind = view.kind
        if (view.offset or not isinstance(kind, int) or layout.bits[kind] & 0x10403 != 0x401
                or layout.types[kind]["flags"] & 0x18 != 8 or layout.types[kind]["genericContainerIndex"] >= 0
                or instance_size(layout, kind) != size + 16):
            return None
        fields = layout.instance_fields(kind)
        # Sequential projection emits fields by metadata index.
        if (len(fields) != size or len({f.name for f in fields}) != size
                or [f.offset for f in sorted(fields, key=lambda f: f.index)] != list(range(size))):
            return None
    if sorted(f.offset for f in fields if f.kind in ("byte", "sbyte")) != list(range(size)):
        return None
    return words[0]
