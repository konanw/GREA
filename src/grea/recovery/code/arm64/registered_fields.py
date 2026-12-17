"""Resolve inherited instance storage from concrete registered class ancestry."""

import struct

from .layout import ClosedReference, Gap, WIDTH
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


def reference_ancestry(layout, owner):
    """Walk registered class parents, substituting each closed generic context."""
    registration = layout.signature_registration
    seen = set()
    while True:
        tid = owner.definition if isinstance(owner, ClosedReference) else owner
        seen.add(tid)
        entry = layout.types[tid]
        index = entry.get("parentTypeIndex", -1)
        if index < 0 or entry["flags"] & 0x20:
            return
        try:
            if isinstance(owner, ClosedReference):
                parent = registration.generic_type(index, owner)
            elif entry["genericContainerIndex"] < 0:
                parent = registration.parent(owner)
            else:
                return
        except Gap:
            return
        if not isinstance(parent, (int, ClosedReference)) or not layout.is_ref(parent):
            return
        base = parent.definition if isinstance(parent, ClosedReference) else parent
        if base in seen or layout.types[base]["flags"] & 0x20:
            return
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
        if isinstance(owner, ClosedReference):
            owner = owner.definition
        names.update(field.name for field in fields_by_owner.get(owner, ()))
    return names


def field_parent(layout, owner):
    """Bind a base declaration using the same parameter labels as the C# projection."""
    index = layout.types[owner].get("parentTypeIndex", -1)
    if index < 0:
        return None
    try:
        return layout.kind(index)
    except Gap:
        registration = layout.signature_registration
        if layout.types[owner]["genericContainerIndex"] < 0:
            return registration.parent(owner)
        _, parameters = registration.generic_parameters(owner)
        context = ClosedReference(owner, tuple(f"T{i}" for i in range(len(parameters))))
        return registration.generic_type(index, context)


def field_ancestry(layout, owner):
    """Keep generic base declarations, but never interpret open field offsets."""
    seen = {owner}
    while True:
        try:
            parent = field_parent(layout, owner)
        except Gap:
            return
        tid = parent.definition if isinstance(parent, ClosedReference) else parent
        if not isinstance(tid, int) or not layout.is_ref(parent) or layout.types[tid]["flags"] & 0x20:
            return
        if tid in seen:
            raise Gap("cyclic registered class ancestry")
        seen.add(tid)
        yield owner, parent
        owner = tid


def check_derived_storage(layout, child, end):
    size = instance_size(layout, child)
    generic = layout.types[child]["genericContainerIndex"] >= 0
    # The open TypeDef has zero size / offset placeholders. A reference
    # subclass preserves its concrete base prefix, even after inflation.
    # No placeholder can prove a field declared by this generic class.
    if generic and layout.types[child]["flags"] & 0x18 == 0x10:
        raise Gap("explicit layout may alias fields")
    if size < end and not (generic and size == 0):
        raise Gap("inherited field exceeds registered instance")
    if any(field.offset < end and not (generic and field.offset == 0)
           for field in layout.instance_fields(child)):
        raise Gap("inherited field may overlap a derived field")


def inherited_field(lowerer, owner, offset, access_width=0):
    path, edges, _ = inherited_storage(lowerer, owner, offset, access_width)
    return path, edges


def inherited_storage(lowerer, owner, offset, access_width):
    """Bind a field and the base declarations needed to access its storage."""
    layout = lowerer.layout
    if layout.is_ref(owner) and 0 <= offset < 16:
        raise Gap("field layout or field type (object header)")
    if offset in layout.field_map(owner):
        raise Gap("field layout or field type (ambiguous or unsupported declared field)")
    if not layout.is_ref(owner) or offset < 16:
        raise Gap("field layout or field type (no registered field at offset)")
    edges = []
    for child, parent in tuple(field_ancestry(layout, owner)):
        edges.append((child, parent))
        if isinstance(parent, ClosedReference):
            continue
        fields = layout.field_map(parent)
        if offset not in fields:
            # A nested member can begin inside the enclosing base field.
            # Validate that entire registered field before projecting it.
            start = max((at for at in fields if at < offset), default=None)
            outer = fields.get(start)
            if (not outer or not isinstance(outer.kind, int) or layout.bits[outer.kind] & 3 != 1
                    or layout.types[parent]["genericContainerIndex"] >= 0):
                continue
            record = layout.value_record(outer.kind)
            if not record.register_layout or not any(start + leaf.offset == offset for leaf in record.leaves):
                continue
            from .packed_fields import instance_leaves

            instance_leaves(layout, parent, start, start + record.size)
            for child, _ in edges:
                check_derived_storage(layout, child, start + record.size)
        path = field_path(lowerer, parent, offset)
        kind = layout.scalar(path[-1].kind)
        width = 8 if layout.is_ref(kind) else WIDTH.get(kind)
        if width is None or offset + max(access_width, width) > instance_size(layout, parent):
            raise Gap("inherited field exceeds registered instance")
        for child, _ in edges:
            check_derived_storage(layout, child, offset + max(access_width, width))
        if any(isinstance(base, ClosedReference) for _, base in edges):
            lowerer.features.add("inherited-through-generic-base")
        return path, edges, parent
    if access_width and any(isinstance(base, ClosedReference) for _, base in edges):
        try:
            declaring, field = layout.instance_layouts.field(owner, offset=offset)
            width = 8 if layout.is_ref(field.kind) else WIDTH[layout.scalar(field.kind)]
            if access_width != width:
                raise Gap("inflated field access width")
            for n, (_, parent) in enumerate(edges):
                if isinstance(parent, ClosedReference) and parent.definition == field.owner:
                    lowerer.features.update(("inherited-through-generic-base", "inflated-base-field"))
                    return (field,), edges[:n + 1], declaring
        except Gap as error:
            raise Gap(f"field layout or field type ({error})") from error
    if any(isinstance(base, ClosedReference) for _, base in edges):
        raise Gap("field layout or field type (no matching slot or inflated base offsets)")
    raise Gap("field layout or field type (no registered field at offset)")
