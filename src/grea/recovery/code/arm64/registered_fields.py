"""Resolve inherited instance storage from concrete registered class ancestry."""

import struct

from .layout import Gap, WIDTH
from .player_aggregates import field_path


def class_ancestry(layout, owner):
    """Yield concrete base TypeDefs, stopping at the first unprojectable parent."""
    seen = {owner}
    while True:
        index = layout.types[owner].get("parentTypeIndex", -1)
        if index < 0:
            return
        try:
            parent = layout.kind(index)
        except Gap:
            return
        if not isinstance(parent, int) or not layout.is_ref(parent) or layout.types[parent]["flags"] & 0x20:
            return
        if parent in seen:
            raise Gap("cyclic registered class ancestry")
        seen.add(parent)
        yield owner, parent
        owner = parent


def instance_size(layout, owner):
    address = layout.elf.pointer(layout.size_ptrs + owner * 8)
    if not address:
        raise Gap("unregistered class instance size")
    return struct.unpack_from("<I", layout.elf.data, layout.elf.offset(address, 4))[0]


def inherited_names(owner, bases, fields_by_owner):
    names = set()
    while owner in bases:
        owner = bases[owner]
        names.update(field.name for field in fields_by_owner.get(owner, ()))
    return names


def inherited_field(lowerer, owner, offset):
    """Bind a field and the base declarations needed to access its storage."""
    layout = lowerer.layout
    if not layout.is_ref(owner) or offset < 16 or offset in layout.field_map(owner):
        raise Gap("field layout or field type")
    edges = []
    for child, parent in tuple(class_ancestry(layout, owner)):
        edges.append((child, parent))
        fields = layout.field_map(parent)
        if offset not in fields:
            continue
        path = field_path(lowerer, parent, offset)
        kind = layout.scalar(path[-1].kind)
        width = 8 if layout.is_ref(kind) else WIDTH.get(kind)
        if width is None or offset + width > instance_size(layout, parent):
            raise Gap("inherited field exceeds registered instance")
        for child, _ in edges:
            if instance_size(layout, child) < offset + width:
                raise Gap("inherited field exceeds registered instance")
            if any(field.offset < offset + width for field in layout.instance_fields(child)):
                raise Gap("inherited field may overlap a derived field")
        return path, edges
    raise Gap("field layout or field type")
