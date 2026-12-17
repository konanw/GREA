"""Prove unboxed record intervals inside registered class storage."""

from .closed_values import closed_value
from .layout import Gap
from .record_lanes import leaf_width


def static_extent(layout, kind):
    width = leaf_width(layout, kind)
    if width is None and isinstance(kind, int) and layout.bits[kind] & 3 == 1:
        return layout.value_record(kind).size
    if width is None and closed_value(layout, kind):
        # The inflated layout is only needed to exclude overlap with a
        # following field. Do not treat an open TypeDef size as its extent.
        try:
            return layout.value_record(kind).size
        except Gap:
            return None
    return width


def static_record(layout, field):
    kind = field.kind
    if not isinstance(kind, int) or layout.bits[kind] & 3 != 1:
        return None
    record = layout.value_record(kind)
    if (record.register_layout and not layout.bits[kind] & 0x10000 and not field.offset % 8
            and record.leaves[0].kind in ("nint", "nuint")):
        if record.size == 8 and len(record.leaves) == 1:
            return record
        if (record.size == 16 and len(record.leaves) == 2 and record.leaves[1].offset == 8
                and record.leaves[1].kind in ("int", "uint")):
            return record
    if any(layout.is_ref(leaf.kind) or leaf.kind in ("nint", "nuint")
           or (field.offset + leaf.offset) % leaf.size for leaf in record.leaves):
        raise Gap("unsupported registered static field storage")
    return record


def access_static_record(lower, field, record, target, offset, op, reg, regs, lines, own_initializer):
    from .lowering import ManagedAddress, Value, storage_width
    from .player_aggregates import record_storage, use_record

    relative = offset - field.offset
    width = 16 if reg.startswith("q") else storage_width(op, reg)
    if record.leaves[0].kind in ("nint", "nuint"):
        if record.size == 16:
            store_masked_pair(lower, record, target, relative, op, reg, regs, lines, own_initializer)
            use_record(lower, record)
            lower.features.add("static-record-storage")
            return
        # Only an exact native integer declared in the metadata. No
        # cross-bank transfer, partial bits or managed address conversion.
        if relative or op not in ("ldr", "str", "ldur", "stur") or not reg.startswith("x"):
            raise Gap("static field access width or bank")
        lower.features.add("static-native-integer-member")
    # static_field already checked class initialization for initonly reads.
    # Never split an external access to mutable shared storage.
    if width == 16 and not own_initializer:
        _, attrs = lower.layout.descriptor(lower.layout.fields[field.index]["typeIndex"])
        if not op.startswith("ld") or not attrs & 0x20:
            raise Gap("unproven vector memory transfer")
    elif not own_initializer and field.owner not in lower.global_memory.eager and not any(
            leaf.offset == relative and leaf.size == width for leaf in record.leaves):
        _, attrs = lower.layout.descriptor(lower.layout.fields[field.index]["typeIndex"])
        if (not op.startswith("ld") or not attrs & 0x20 or width not in (4, 8)
                or offset % width or relative + width > record.size or sum(
                    leaf.size for leaf in record.leaves
                    if relative <= leaf.offset and leaf.offset + leaf.size <= relative + width) != width):
            raise Gap("static field access width or bank")
        lower.features.add("static-readonly-packed-load")
    receiver = Value(ManagedAddress(field.kind, "ref"), target, 64)
    record_storage(lower, op, reg, receiver, relative, regs, lines, set())
    # Project every member for the heap snapshot, including untouched siblings.
    use_record(lower, record)
    lower.features.add("static-record-storage")


def store_masked_pair(lower, record, target, relative, op, reg, regs, lines, own_initializer):
    """The upper 32 bits of a stack copy must be exactly the record's tail padding."""
    from .lowering import reg_key
    from .player_aggregates import unpack_word

    vector = regs.get(reg_key(reg))
    if (not own_initializer or relative or op not in ("str", "stur") or not reg.startswith("q")
            or not vector or vector.kind not in ("vector-stack", "vector-private")
            or vector.width != 128 or len(vector.parts) != 2):
        raise Gap("unsupported registered static field storage")
    low, high = vector.parts
    first, second = record.leaves
    if (low.kind != first.kind or low.width != 64 or low.defined_low or low.reference_lane
            or high.kind != "ulong" or high.width != 64 or high.reference_lane
            or high.defined_low != 32 or high.aggregate_mask):
        raise Gap("unproven static record word masks")
    value = unpack_word(lower, high, second, 8, storage=True)
    lines.append(f"{first.access(target)} = {lower.convert(low, first.kind)};")
    lines.append(f"{second.access(target)} = {value};")
    lower.features.add("static-masked-stack-copy")
