"""Materialize record arguments only from disjoint, live private stack storage."""

from dataclasses import dataclass, replace

from .layout import Gap, WIDTH
from .player_aggregates import unpack_word, use_record
from .stack_fragments import assembled_member


@dataclass(frozen=True)
class RecordWriteback:
    slots: tuple


def member_slot(lower, leaf, name, record):
    value = lower.unbox(leaf.kind, leaf.access(name))
    following = next((item.offset for item in record.leaves if item.offset > leaf.offset), record.size)
    padding = following - leaf.offset - leaf.size
    return replace(value, reference_lane=lower.layout.is_ref(leaf.kind), tail_padding=padding)


def stack_member(lower, frame, at, leaf):
    """Prove every byte of a declared member before converting its representation."""
    from .lowering import integer

    position = at + leaf.offset
    for (start, width), value in frame.slots.items():
        if (value is None or value.receiver and not lower.layout.is_ref(value.kind) or width > 8 or value.width < width * 8
                or not start <= position <= start + width - leaf.size):
            continue
        shift = (position - start) * 8
        if not value.covers(((1 << (8 * leaf.size)) - 1) << shift):
            break
        if lower.layout.is_ref(leaf.kind):
            if value.kind == leaf.kind or value.immediate == 0:
                return lower.convert(value, leaf.kind)
        elif value.kind in WIDTH and not lower.layout.is_ref(value.kind):
            if not shift and value.kind == leaf.kind:
                return lower.convert(value, leaf.kind)
            if leaf.kind == "bool":
                if value.immediate is not None:
                    return lower.convert(integer((value.immediate >> shift) & 255, 32), "bool")
                if value.boolean_bytes & (1 << shift):
                    return unpack_word(lower, value, leaf, start - at, storage=True)
                if not shift:
                    return lower.convert(value, "bool")
                break
            if value.kind in ("float", "double"):
                value = lower.bitcast(value, "w0" if width == 4 else "x0")
            return unpack_word(lower, value, leaf, start - at, storage=True)
    value = assembled_member(frame.slots, position, leaf.size)
    if value is not None:
        if lower.layout.is_ref(leaf.kind):
            if value.immediate == 0 and position % 8 == 0:
                return "null"
        else:
            return unpack_word(lower, value, leaf, leaf.offset, storage=True)
    raise Gap("unproven private stack argument")


def private_record_layout(layout, kind, record):
    """Private storage needs registered offsets, never a by-value register ABI."""
    if record.register_layout:
        return True
    if (not isinstance(kind, int) or layout.types[kind]["flags"] & 0x18
            or layout.bits[kind] & 0x10403 != 0x401):
        return False
    # Auto-layout may reorder fields. The unboxed offsets are authoritative
    # only on this image. Bind all members by name on the managed side.
    end = 0
    for leaf in record.leaves:
        if (leaf.offset != (end + leaf.size - 1) & -leaf.size
                or any(layout.types[f.owner]["flags"] & 0x10 or layout.bits[f.owner] & 0x10400 != 0x400
                       for f in leaf.path)):
            return False
        end = leaf.offset + leaf.size
    return record.size == (end + record.alignment - 1) & -record.alignment


def stack_record(lower, kind, direction, address, frame, lines, stack_temps):
    record = lower.layout.value_record(kind)
    at, end = address.offset, address.offset + record.size
    if (address.epoch != frame.stack_epoch or at < frame.sp or end > 0 or at % record.alignment
            or not private_record_layout(lower.layout, kind, record)):
        raise Gap("unproven private stack argument")
    if any(pos < end and at < pos + n for pos, n in stack_temps):
        raise Gap("overlapping private stack argument")
    for (pos, n), value in frame.slots.items():
        if pos < end and at < pos + n:
            if (pos < at or pos + n > end or value is None
                    or value.receiver and not lower.layout.is_ref(value.kind)
                    or value.kind not in WIDTH and not lower.layout.is_ref(value.kind)):
                raise Gap("overlapping private stack argument")
    use_record(lower, record)
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    initializer = "" if direction == "out" else " = default"
    lines.append(f"{lower.layout.type_name(kind)} {name}{initializer};")
    slots = []
    for leaf in record.leaves:
        target = leaf.access(name)
        if direction != "out" or lower.layout.is_ref(leaf.kind):
            initial = stack_member(lower, frame, at, leaf)
            if direction != "out":
                lines.append(f"{target} = {initial};")
        slots.append((at + leaf.offset, leaf.size, member_slot(lower, leaf, name, record)))
    # Reserve the whole interval until all address and stack arguments have
    # been checked. A subsequent call creates a new local, preserving snapshots.
    stack_temps[at, record.size] = RecordWriteback(tuple(slots))
    lower.features.add("private-stack-record-" + direction)
    return name


def nested_ref_pair(lower, params, regs, gp, frame, lines, temporaries):
    """Bind two ref arguments to one local when one is a registered subrecord of the other."""
    from .address_arguments import StackAddress
    from .layout import ByReference
    from .lowering import ManagedAddress, Value

    if (frame is None or gp > 6 or len(params) != 2 or any(
            not isinstance(kind, ByReference) or kind.direction != "ref"
            or not isinstance(kind.element, int) or lower.layout.bits[kind.element] & 3 != 1
            for kind, _ in params)):
        return regs
    keys = (f"g{gp}", f"g{gp + 1}")
    if any(key not in regs or not isinstance(regs[key].kind, StackAddress) or regs[key].width != 64
           or regs[key].kind.epoch != frame.stack_epoch for key in keys):
        return regs
    for outer, inner in ((0, 1), (1, 0)):
        address = regs[keys[outer]].kind
        offset = regs[keys[inner]].kind.offset - address.offset
        kind, nested = params[outer][0].element, params[inner][0].element
        if offset < 0 or kind == nested:
            continue
        record = lower.layout.value_record(kind)
        member = next((leaf.path[0] for leaf in record.leaves
                       if leaf.path[0].offset == offset and leaf.path[0].kind == nested), None)
        if member is None:
            continue
        # stack_record checks the complete interval against every existing
        # reservation, and publishes both views in a single writeback.
        name = stack_record(lower, kind, "ref", address, frame, lines, temporaries)
        bound = regs.copy()
        bound[keys[outer]] = Value(ManagedAddress(kind, "ref"), name, 64)
        bound[keys[inner]] = Value(ManagedAddress(nested, "ref"), f"{name}.@{member.name}", 64)
        lower.features.add("nested-private-ref")
        return bound
    return regs
