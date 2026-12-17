"""Resolve one wide instance access to complete, consecutive registered fields."""

from .closed_values import closed_value
from .layout import Gap
from .padded_words import inside_record, padded_transfer
from .player_aggregates import RecordLeaf, transfer_record_words
from .record_lanes import leaf_width, resolve_reference_field
from .registered_fields import instance_size


def instance_leaves(layout, owner, offset, end):
    if not layout.is_ref(owner):
        record = layout.value_record(owner)
        if offset < 0 or end > record.size:
            raise Gap("packed field access outside registered instance")
        return [leaf for leaf in record.leaves if offset <= leaf.offset < end]

    size = instance_size(layout, owner)
    if offset < 16 or end > size:
        raise Gap("packed field access outside registered instance")
    fields = layout.field_map(owner)
    leaves = []
    # Include the containing field when the first lane is inside a nested value.
    start = max(at for at in fields if at <= offset)
    for at, field in fields.items():
        if at >= start:
            continue
        if not field or at < 16:
            raise Gap("ambiguous preceding instance field")
        kind = resolve_reference_field(layout, field, include_values=True).kind
        width = leaf_width(layout, kind)
        if closed_value(layout, kind):
            width = layout.value_record(kind).size
        if width is None and isinstance(kind, int):
            width = instance_size(layout, kind) - 16
        if kind is None:
            # ELEMENT_TYPE_I/U occupy one native word on ARM64. Prove
            # their extent only, without projecting or reading the pointer.
            _, flags = layout.descriptor(layout.fields[field.index]["typeIndex"])
            if not flags & 0x7F000000 and flags >> 16 & 255 in (0x18, 0x19):
                width = 8
        if not width or width < 0 or at + width > start:
            raise Gap("unproven preceding field extent")
    for at in sorted(at for at in fields if start <= at < end):
        field = fields[at]
        if field is not None and field.kind is None:
            field = resolve_reference_field(layout, field, include_values=True)
        if field is None or field.kind is None:
            raise Gap("ambiguous packed field storage")
        width = leaf_width(layout, field.kind)
        if width is not None:
            leaves.append(RecordLeaf(at, (field,), width))
        else:
            record = layout.value_record(field.kind)
            if at + record.size > size or any(at < other < at + record.size for other in fields):
                raise Gap("overlapping packed value fields")
            leaves.extend(RecordLeaf(at + leaf.offset, (field, *leaf.path), leaf.size)
                          for leaf in record.leaves if offset <= at + leaf.offset < end)
    return leaves


def field_transfer_base(lower, receiver, offset, width):
    """A displaced field pointer still identifies its original live instance."""
    address = receiver.kind
    size = leaf_width(lower.layout, address.element)
    if size is None:
        size = lower.layout.value_record(address.element).size
    if 0 <= offset <= size - width:
        return receiver, offset
    base, start = address.field_origin
    if offset:
        # Paired accesses lower one register at a time. Rebind the second
        # register independently, never extending a standalone ref/out.
        at = start + offset
        fields = lower.layout.field_map(base.kind)
        if offset < 0 or address.mode != "ref" or not fields.get(start):
            raise Gap("byref access outside its referent")
        leaves = instance_leaves(lower.layout, base.kind, at, at + width)
        if not leaves or leaves[0].offset != at or leaves[-1].offset + leaves[-1].size > at + width:
            raise Gap("adjacent field access includes a partial member")
        lower.features.add("adjacent-field-address")
    return base, start + offset


def packed_instance(lower, op, reg, base, owner, offset, width, regs, lines, *, live):
    layout = lower.layout
    end = offset + width
    leaves = instance_leaves(layout, owner, offset, end)
    if (sum(leaf.size for leaf in leaves) < width and inside_record(layout, owner, offset, end, leaves)
            and padded_transfer(lower, op, reg, base, offset, width, leaves, regs, lines, live=live)):
        return
    cursor = offset
    for leaf in leaves:
        if cursor != leaf.offset:
            raise Gap("packed field access includes padding or overlap")
        cursor += leaf.size
    if cursor != end or len(leaves) < 2:
        raise Gap("packed field access includes padding or a partial field")
    if not live and any(layout.is_ref(leaf.kind) for leaf in leaves):
        raise Gap("unproven non-null receiver for managed reference lane")
    transfer_record_words(lower, op, reg, base, offset, width, leaves, regs, lines)
    lower.fields.update(field for leaf in leaves for field in leaf.path)
    lower.features.add("packed-instance-fields")


def vector_literal(lower, op, reg, receiver, offset, regs):
    """Both halves must be file-backed, immutable and free of relocation bytes."""
    from .lowering import Value, integer, reg_key

    if op not in ("ldr", "ldur") or receiver.kind != "literal-address" or receiver.address is None:
        return False
    address = receiver.address + offset
    words = [lower.layout.elf.scalar_data(address + i, 8) for i in (0, 8)]
    if None in words:
        raise Gap("vector literal outside immutable data")
    regs[reg_key(reg)] = Value("vector-bits", "", 128, parts=tuple(integer(word, 64) for word in words))
    lower.features.add("read-only-vector-literal")
    return True


def packed_static(memory, storage, offset, width, op, reg, regs, lines, initialized):
    """Join only ordinary adjacent scalars, validating each individual static access."""
    lower = memory.lower
    read = op.startswith("ld")
    end = offset + width
    at, leaves = offset, []
    # Keep the original width diagnostic when there is no second member.
    _, members = memory.index.static_layout(storage.address)
    if not any(offset < start < end for start, _, _ in members):
        raise Gap("static field access width or bank")
    while at < end:
        field, _, own = memory.checked_field(storage, at, initialized, read=read)
        size = leaf_width(lower.layout, field.kind)
        if (not size or field.offset != at or at % size or at + size > end
                or lower.layout.is_ref(field.kind) or field.kind in ("nint", "nuint")):
            raise Gap("packed static access requires complete aligned scalar fields")
        leaves.append(RecordLeaf(at, (field,), size))
        at += size
    base = lower.layout.type_name(storage.address)
    transfer_record_words(lower, op, reg, base, offset, width, leaves, regs, lines)
    for leaf in leaves[1:]:
        memory.record_static_field(storage, leaf.path[0], own)
    lower.features.add("packed-static-fields")
