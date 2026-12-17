"""Project proven private stack slots and managed interior addresses as lvalues."""

from dataclasses import dataclass
import re

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from .closed_values import closed_value
from .layout import ByReference, ClosedReference, Gap, WIDTH
from .player_aggregates import use_record
from .stack_fragments import preserved_slots
from .stack_records import RecordWriteback, stack_member, stack_record


@dataclass(frozen=True)
class StackAddress:
    offset: int
    epoch: int


def address_step(lower, op, args, regs, frame, *, loop=False):
    from .lowering import ManagedAddress, Value, read_reg, reg_key
    from .scalar_addressing import RebasedAddress

    if op not in ("add", "orr") or len(args) != 3 or not re.fullmatch(r"x(?:[12]?\d|30)", args[0]):
        return False
    dest, source, displacement = args
    if not displacement.startswith("#") or not re.fullmatch(r"x(?:[12]?\d|30)", source):
        return False
    offset = int(displacement[1:], 0)
    if loop:
        # Recompute a direct instance lvalue from the current iteration's
        # snapshot. Do not infer loop-carried stack, static or byref addresses.
        raw = regs.get(reg_key(source))
        if op != "add" or not raw or not isinstance(raw.kind, int) or not lower.layout.is_ref(raw.kind):
            return False
        check_loop_field(lower.layout, raw, offset)
        lower.features.add("loop-field-address")
    if op == "orr":
        raw = regs.get(reg_key(source))
        if raw is None or not isinstance(raw.kind, StackAddress):
            return False
        # Entry SP and every frame adjustment are 16-byte aligned. Only
        # zero bits within that known nibble can turn ORR into addition.
        if not 0 < offset < 16 or offset & raw.kind.offset:
            raise Gap("unproven private stack address mask")
    base = read_reg(regs, source)
    if (isinstance(base.kind, RebasedAddress) and isinstance(base.kind.base.kind, int)
            and lower.layout.is_ref(base.kind.base.kind)):
        # A pre-indexed load already displaced the original receiver.
        # Re-resolve the final field on that snapshot, even across calls.
        value = field_address(lower, base.kind.base, base.kind.offset + offset)
        lower.features.add("rebased-instance-field")
    elif isinstance(base.kind, StackAddress):
        at = base.kind.offset + offset
        if base.kind.epoch != frame.stack_epoch or not frame.sp <= at < 0:
            raise Gap("unproven displaced private stack address")
        value = Value(StackAddress(at, frame.stack_epoch), "", 64)
        lower.features.add("displaced-stack-address")
    elif isinstance(base.kind, ClosedReference) and lower.layout.is_ref(base.kind):
        from .receiver_fields import closed_fields

        if not base.nonnull or not base.text or offset not in closed_fields(lower.layout, base.kind, through=offset):
            raise Gap("unproven closed receiver address")
        # Keep the instantiation. closed_access must rebind the final
        # displacement and validate its register bank and access width.
        value = Value(RebasedAddress(base, offset), "", 64)
        lower.features.add("closed-receiver-address")
    elif base.kind == "static-storage" and lower.global_memory is not None:
        # Keep the original class and slot. The final operation must still
        # check its own displacement, width and write permissions.
        lower.global_memory.checked_field(base, offset, frame.initialized, read=True)
        value = Value(RebasedAddress(base, offset), "", 64)
        lower.features.add("displaced-static-address")
    elif isinstance(base.kind, ManagedAddress) and offset == 0:
        value = base
    elif isinstance(base.kind, ManagedAddress) or isinstance(base.kind, int) and (
            base.receiver or lower.layout.is_ref(base.kind)):
        value = field_address(lower, base, offset)
    else:
        return False
    regs[reg_key(dest)] = value
    return True


def check_loop_field(layout, base, offset):
    from .packed_fields import instance_leaves
    from .record_lanes import leaf_width

    if not base.text or not (base.receiver or base.nonnull):
        raise Gap("unproven non-null loop field address")
    field = layout.field_map(base.kind).get(offset)
    size = leaf_width(layout, field.kind) if field else None
    if not size or offset % size:
        raise Gap("unproven loop field address")
    leaves = instance_leaves(layout, base.kind, offset, offset + size)
    if len(leaves) != 1 or leaves[0].path != (field,):
        raise Gap("loop field address overlaps another slot")


def field_address(lower, base, offset):
    from .array_elements import array_lvalue
    from .lowering import ManagedAddress, Value

    if (slot := array_lvalue(lower, base, offset)) is not None:
        return slot

    if isinstance(base.kind, ManagedAddress):
        owner, mode = base.kind.element, base.kind.mode
        if lower.layout.is_ref(owner):
            raise Gap("byref access outside its referent")
        if mode in ("out", "result"):
            raise Gap("unproven interior address of unassigned output")
    else:
        owner, mode = base.kind, "ref"
        if not (base.receiver or base.nonnull):
            raise Gap("unproven non-null field address")
    if not isinstance(owner, int) or offset < 0:
        raise Gap("unproven managed field address")
    prefix = base.text
    try:
        path = storage_path(lower, owner, offset)
    except Gap as gap:
        if str(gap) != "field layout or field type" or not lower.layout.is_ref(owner):
            raise
        from .packed_fields import instance_leaves
        from .record_lanes import leaf_width
        from .registered_fields import inherited_field

        path, edges = inherited_field(lower, owner, offset)
        field = path[0]
        size = leaf_width(lower.layout, field.kind)
        if (len(path) != 1 or not size or offset % size
                or any(lower.layout.types[child]["flags"] & 0x18 == 0x10 for child, _ in edges)):
            raise Gap("unproven managed field address")
        leaves = instance_leaves(lower.layout, field.owner, offset, offset + size)
        if len(leaves) != 1 or leaves[0].path != path:
            raise Gap("managed field address overlaps another slot")
        lower.receiver_bases.update(edges)
        lower.features.add("inherited-instance-field")
        prefix = f"(({lower.layout.type_name(field.owner)})({prefix}))"
    lower.fields.update(path)
    lower.features.add("managed-field-address")
    name = prefix + "".join(".@" + field.name for field in path)
    # Only an exact instance address retains the containing object. A ref
    # parameter supplies no proof about storage beyond its own referent.
    kind = path[-1].kind
    origin = (base, offset) if isinstance(base.kind, int) else None
    return Value(ManagedAddress(kind, mode, origin), name, 64)


def storage_path(lower, owner, offset):
    """Accept an exact slot start with a known type and non-overlapping storage."""
    from .player_aggregates import field_path

    layout = lower.layout
    if layout.bits[owner] & 1:
        layout.value_record(owner)
    elif offset < 16:
        raise Gap("unproven managed field address")
    fields = layout.field_map(owner)
    field = fields.get(offset)
    path = (field,)
    if field is None or field.kind is None:
        path = field_path(lower, owner, offset)
    kind = path[-1].kind
    if isinstance(kind, int) and not layout.is_ref(kind):
        if layout.bits[kind] & 2:
            size = WIDTH[layout.scalar(kind)]
        else:
            size = layout.value_record(kind).size
    elif layout.is_ref(kind):
        size = 8
    elif kind in WIDTH:
        size = WIDTH[kind]
    else:
        raise Gap("unproven managed field address")
    if any(offset < other < offset + size for other in fields):
        raise Gap("managed field address overlaps another slot")
    return path


def address_offsets(lower, element):
    if closed_value(lower.layout, element) or isinstance(element, int) and lower.layout.bits[element] & 3 == 1:
        record = lower.layout.value_record(element)
        use_record(lower, record)
        return tuple(leaf.offset for leaf in record.leaves)
    return (0,)


def stack_argument(lower, address, kind, frame, lines, stack_temps):
    if (closed_value(lower.layout, kind.element)
            or isinstance(kind.element, int) and lower.layout.bits[kind.element] & 3 == 1):
        return stack_record(lower, kind.element, kind.direction, address, frame, lines, stack_temps)
    reference = lower.layout.is_ref(kind.element)
    scalar = lower.layout.scalar(kind.element)
    size = 8 if reference else WIDTH.get(scalar)
    at = address.offset
    legal_sizes = (1, 2, 4, 8)
    if (address.epoch != frame.stack_epoch or size not in legal_sizes
            or at % size or not frame.sp <= at <= -size):
        raise Gap("unproven private stack argument")
    key = (at, size)
    if key in stack_temps:
        raise Gap("unproven aliased stack argument")
    if any(slot[0] < at + size and at < sum(slot) for slot in stack_temps):
        raise Gap("overlapping private stack argument")
    previous = frame.slots.get(key)
    for slot, spill in frame.slots.items():
        if slot == key or slot[0] >= at + size or at >= sum(slot):
            continue
        # One X spill can initialize two disjoint W locations. The original
        # slot remains intact until all arguments have been bound.
        from .stack_fragments import fragment

        # An out double may reuse two dead W spills. No old value is
        # consumed, and stack_temps above still excludes live arguments.
        if (kind.direction == "out" and scalar == "double" and slot[1] == 4
                and at <= slot[0] <= at + 4 and fragment(spill, 0, 4) is not None):
            continue
        if (size != 4 or slot[1] != 8 or slot[0] % 4 or reference
                or scalar not in ("int", "uint", "float")
                or (previous := fragment(spill, at - slot[0], size)) is None):
            raise Gap("overlapping private stack argument")
        if scalar == "float":
            previous = lower.bitcast(previous, "s0")
        lower.features.add("split-stack-argument")
    if reference:
        if previous is None or (previous.immediate != 0 and previous.kind != kind.element):
            # The loop scratch pass may have discarded a null initialization
            # because another arm explicitly spills to this same out slot.
            # Suggest its declared type only. A fresh walk must prove the
            # entry is null or that exact reference, and recheck every latch.
            if previous is None and kind.direction == "out":
                for slots in lower.loop_spill_candidates.values():
                    if slots.get(key) == "ulong":
                        slots[key] = kind.element
            raise Gap("unproven private reference slot")
    elif previous is not None and (previous.kind not in WIDTH or lower.layout.is_ref(previous.kind)):
        raise Gap("private stack argument overlaps a non-scalar spill")
    if kind.direction != "out" and previous is None:
        raise Gap("unassigned private stack argument")
    if kind.direction != "out" and size < 4 and previous.kind != scalar and scalar == "bool":
        if previous.immediate is None and not previous.one_bit:
            raise Gap("unproven boolean value")
        if previous.immediate is not None:
            from .lowering import integer

            previous = integer(previous.immediate & 255, 32)
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    initializer = "" if kind.direction == "out" else " = " + lower.convert(previous, kind.element)
    lines.append(f"{lower.layout.type_name(kind.element)} {name}{initializer};")
    stack_temps[key] = lower.unbox(kind.element, name)
    lower.features.add("private-stack-call-" + kind.direction)
    return name


def private_parameter(lower, value):
    """Only an entire AAPCS64 caller copy corresponds to a writable C# parameter."""
    return any(value.kind.element == kind and value.text == "@" + name for kind, name in lower.params)


def address_argument(lower, value, kind, frame, lines, stack_temps):
    from .lowering import ManagedAddress, Value
    from .scalar_addressing import RebasedAddress

    address = value.kind
    if isinstance(kind, ByReference):
        if isinstance(address, RebasedAddress):
            if address.base.kind == "static-storage" and frame is not None:
                value = lower.global_memory.field_argument(address.base, address.offset, frame.initialized)
            else:
                value = field_address(lower, address.base, address.offset)
            address = value.kind
        if (value.receiver and value.text == "this" and isinstance(address, int)
                and address == kind.element and lower.layout.bits[address] & 3 == 1
                and kind.direction != "out"):
            value = Value(ManagedAddress(address, "ref"), "this", 64)
            address = value.kind
        if (isinstance(address, ManagedAddress) and address.mode in ("ref", "in")
                and address.element != kind.element):
            from .receiver_storage import first_member

            value = first_member(lower, value, kind.element, readonly=kind.direction == "in")
            address = value.kind
        if (isinstance(address, ManagedAddress) and address.field_origin
                and address.element != kind.element and closed_value(lower.layout, kind.element)):
            # At offset zero a closed field and its first leaf share an
            # address. Recover the whole record only for its exact ref type.
            base, offset = address.field_origin
            from .player_aggregates import field_path

            path = field_path(lower, base.kind, offset)
            if (len(path) > 1 and path[0].offset == offset and path[0].kind == kind.element
                    and lower.layout.is_ref(base.kind)):
                address = ManagedAddress(kind.element, address.mode)
                value = Value(address, base.text + ".@" + path[0].name, 64)
        if isinstance(address, StackAddress) and frame is not None:
            name = stack_argument(lower, address, kind, frame, lines, stack_temps)
        else:
            if (frame is None or not isinstance(address, ManagedAddress) or address.element != kind.element
                    or address.mode == "result"
                    or kind.direction != "in" and address.mode == "in"):
                raise Gap("unproven address argument at call")
            if address.mode == "byval" and kind.direction != "in":
                if kind.direction != "ref" or not private_parameter(lower, value):
                    raise Gap("unproven address argument at call")
                lower.features.add("mutable-indirect-parameter")
            keys = {(value.text, at) for at in address_offsets(lower, kind.element)}
            if kind.direction != "out" and address.mode == "out" and not keys <= frame.writes:
                raise Gap("read of unassigned out parameter at call")
            name = value.text
        lower.features.add("managed-call-" + kind.direction)
        return f"{kind.direction} {name}"
    if isinstance(address, StackAddress) and frame is not None:
        return indirect_stack_value(lower, address, kind, frame, stack_temps)
    if isinstance(address, ManagedAddress) and address.element == kind and address.mode == "byval":
        lower.features.add("forwarded-indirect-value-argument")
        return value.text
    raise Gap("unproven address argument at call")


def indirect_stack_value(lower, address, kind, frame, stack_temps):
    """Rebuild only the declared fields. Padding never supplies a missing bit."""
    from .player_aggregates import record_initializer

    record = lower.layout.value_record(kind)
    at = address.offset
    end = at + record.size
    if (address.epoch != frame.stack_epoch or at % record.alignment or at < frame.sp or end > 0
            or record.hfa or record.size <= 16 or not record.register_layout):
        raise Gap("unproven private indirect argument")
    if any(slot[0] < end and at < sum(slot) for slot in stack_temps):
        raise Gap("overlapping private indirect argument")
    try:
        expressions = [stack_member(lower, frame, at, leaf) for leaf in record.leaves]
    except Gap as gap:
        if str(gap) == "unproven private stack argument":
            raise Gap("unproven private indirect argument word") from gap
        raise
    # The callee may overwrite the caller-provided copy. Reserve its whole
    # interval against other arguments and invalidate the slots on return.
    stack_temps[at, record.size] = None
    lower.features.add("private-stack-indirect-argument")
    use_record(lower, record)
    return record_initializer(lower, kind, record, expressions)


def finish_address_call(lower, params, values, frame, stack_temps):
    from .lowering import ManagedAddress

    if frame is None:
        return
    # Forwarding the same private copy as a value and a reference would
    # introduce an extra C# copy and hide writes through the native alias.
    for (kind, _), value in zip(params, values, strict=True):
        if (not isinstance(kind, ByReference) and value is not None
                and isinstance(value.kind, ManagedAddress) and value.kind.mode == "byval"
                and values.count(value) > 1):
            raise Gap("overlapping indirect value argument")
        if isinstance(kind, ByReference) and kind.direction == "out" and isinstance(value.kind, ManagedAddress):
            frame.writes.update((value.text, at) for at in address_offsets(lower, kind.element))
    for (at, size), value in stack_temps.items():
        if isinstance(value, RecordWriteback):
            # Padding is not a field and cannot retain an old spill.
            frame.slots = preserved_slots(frame.slots, at, at + size)
            for slot in value.slots:
                frame.store_slot(*slot)
        elif value is None:
            frame.slots = preserved_slots(frame.slots, at, at + size)
        else:
            frame.store_slot(at, size, value)


def stack_receiver(lower, owner, address, frame, lines, stack_temps):
    """Materialize a live struct receiver and track its mutable storage after the call."""
    from .lowering import Value

    try:
        field = lower.layout.payload(owner)
    except Gap:
        name = stack_record(lower, owner, "receiver", address, frame, lines, stack_temps)
        lower.features.add("private-stack-value-receiver")
        return name
    if field is None or field.offset != 0 or WIDTH[field.kind] not in (1, 2, 4, 8):
        raise Gap("unproven scalar stack receiver layout")
    size = WIDTH[field.kind]
    key = address.offset, size
    start = address.offset - address.offset % 8
    if (size == 4 and address.offset % 4 == 0 and address.epoch == frame.stack_epoch
            and field.kind in ("int", "uint") and (word := frame.slots.get((start, 8)))
            and word.kind in ("long", "ulong") and word.width == 64 and not word.defined_low
            and not word.high_unknown and not word.receiver and not word.reference_lane):
        from .stack_fragments import fragment

        # Split an exact little-endian X spill. Reserve only the addressed
        # word for writeback, leaving the disjoint word readable.
        frame.store_slot(start, 4, fragment(word, 0, 4))
        frame.store_slot(start + 4, 4, fragment(word, 4, 4))
        lower.features.add("split-stack-receiver")
    previous = frame.slots.get(key)
    if size < 4:
        from .stack_fragments import fragment

        # STRB/STRH define only the stored bytes, regardless of W's extension.
        previous = fragment(previous, 0, size)
        lower.features.add("narrow-stack-receiver")
    if previous is None:
        # A loop's scratch walk can discard an initialized receiver before
        # its first use. Propose just that slot and reprove every backedge.
        for head, candidates in lower.loop_spill_candidates.items():
            if key in candidates:
                lower.loop_slot_candidates.setdefault(head, {})[key] = candidates[key]
    if (address.epoch != frame.stack_epoch or address.offset % size
            or not frame.sp <= address.offset <= -size or previous is None
            or previous.width != max(32, size * 8) or previous.kind not in WIDTH
            or lower.layout.is_ref(previous.kind) or previous.defined_low):
        raise Gap("unproven scalar stack receiver storage")
    if previous.kind != field.kind and {previous.kind, field.kind} & {"float", "double"}:
        from .player_blocks_support import scalar_field_bitcast

        integers = ("int", "uint") if size == 4 else ("long", "ulong")
        if (previous.kind not in integers or field.kind != ("float" if size == 4 else "double")
                or previous.receiver or previous.reference_lane or lower.layout.bits[owner] & 0x10000):
            raise Gap("unproven scalar stack receiver storage")
        previous = scalar_field_bitcast(lower, previous, size, True)
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"var {name} = {lower.convert(previous, owner)};")
    # Include the receiver in the same overlap checks as ref/out and outgoing
    # stack arguments. Earlier register copies still denote the original bits.
    stack_temps[key] = Value(field.kind, f"{name}.@{field.name}", max(32, size * 8))
    lower.features.add("private-stack-value-receiver")
    return name


def readonly_record_getter(lower, target, address, record):
    """A by-value argument may supply x0 only to a nonescaping field reader."""
    from .image import RuntimeFunctions
    from .player_aggregates import abi_record, abi_registers

    if (not record.register_layout or target["name"] == ".ctor"
            or tuple(lower.layout.parameters(target, lower.signature_kind))):
        return False
    from .receiver_storage import computed_getter

    code = RuntimeFunctions(lower.layout.elf).instructions(address, limit=20)
    if len(code) < 2 or code[-1] != ("ret", ""):
        return False
    result = lower.signature_kind(target["returnTypeIndex"])
    if result == "void" or isinstance(result, ByReference):
        return False
    if computed_getter(code, record, result):
        return True
    aggregate = abi_record(lower, result)
    if aggregate and not aggregate.hfa:
        return False
    names, _, _ = abi_registers(lower, result, 0, 0, aggregate)
    kind = aggregate.hfa if aggregate else lower.layout.scalar(result)
    width = WIDTH.get(kind)
    if width not in (4, 8) or lower.layout.is_ref(kind):
        return False
    member_kind = kind if aggregate else result
    members = {(leaf.offset, leaf.size, leaf.kind) for leaf in record.leaves}
    for op, args in code[:-1]:
        load = re.fullmatch(r"([wxsd]\d+)(?:, ([sd]\d+))?, \[x0(?:, #(0x[0-9a-f]+|\d+))?\]", args)
        if not load or op != ("ldp" if load[2] else "ldr"):
            return False
        offset = int(load[3] or "0", 0)
        for dest in filter(None, load.group(1, 2)):
            if not names or dest != names.pop(0) or (offset, width, member_kind) not in members:
                return False
            offset += width
    return not names


def value_receiver(lower, target, address, value, frame, lines, stack_temps, *, pc):
    """Bind a struct lvalue or adapt a readonly one-load scalar receiver."""
    from .lowering import ManagedAddress
    from .scalar_addressing import RebasedAddress

    from .receiver_storage import first_member, writable_receiver

    owner = target["declaringType"]
    if lower.layout.bits[owner] & 3 != 1:
        return None
    value = writable_receiver(lower, value, owner, frame)
    rebased = isinstance(value.kind, RebasedAddress)
    if rebased:
        value = field_address(lower, value.kind.base, value.kind.offset)
    if isinstance(value.kind, StackAddress):
        return stack_receiver(lower, owner, value.kind, frame, lines, stack_temps)
    if not isinstance(value.kind, ManagedAddress):
        if not value.receiver or not isinstance(value.kind, int) or lower.layout.bits[value.kind] & 3 != 1:
            return None
        value = field_address(lower, value, 0)
    value = first_member(lower, value, owner)
    if value.kind.mode == "byval" and value.kind.element == owner:
        record = lower.layout.value_record(owner)
        if readonly_record_getter(lower, target, address, record):
            lower.features.add("readonly-value-receiver")
        elif (getattr(lower.bindings, "open_closure", False) and private_parameter(lower, value)
              and record.register_layout and not record.hfa and record.size > 16
              and target["name"] != ".ctor" and lower.code[lower.pc[pc]][1] == "bl"
              and all(kind in WIDTH for kind, _ in lower.layout.parameters(target, lower.signature_kind))):
            # The complete caller-owned AAPCS64 copy is the C# parameter.
            # No other indirect argument may alias that copy.
            lower.features.add("mutable-indirect-parameter")
        else:
            raise Gap("unproven value-type call receiver")
        use_record(lower, record)
        return value.text
    if value.kind.mode == "result" and value == lower.indirect_result:
        from .indirect_result import result_constructor

        if result_constructor(lower, target, address, frame):
            lower.features.add("indirect-result-constructor")
            return value.text
    if value.kind.mode != "ref":
        raise Gap("unproven value-type call receiver")
    if value.kind.element == owner:
        use_record(lower, lower.layout.value_record(owner))
        lower.features.add("addressed-value-receiver")
        return value.text
    payload = lower.layout.payload(owner)
    if not payload or payload.kind != value.kind.element or not readonly_scalar_leaf(lower.layout.elf, address):
        raise Gap("unproven scalar value-type receiver")
    if rebased:
        if not proven_receiver_copy(lower.layout.elf, address, WIDTH[payload.kind]):
            raise Gap("unproven rebased receiver read")
        lower.call_bindings.append(dict(pc=pc, target=address, method=target["index"],
                                        receiverCopy=payload.index))
    lower.fields.add(payload)
    lower.features.add("addressed-scalar-receiver")
    return f"(new {lower.layout.type_name(owner)} {{ @{payload.name} = {value.text} }})"


def proven_receiver_copy(image, address, width):
    """Recheck the copied slot width and prevent use of the original pointer."""
    from .image import RuntimeFunctions
    from .lowering import storage_width
    from .unused_receiver import overwritten_before_read

    if not readonly_scalar_leaf(image, address):
        return False
    code = RuntimeFunctions(image).instructions(address)
    op, args = code[0]
    dest = args.split(", ")[0]
    return (storage_width(op, dest) == width and code[-1] == ("ret", "")
            and (dest in ("x0", "w0") or overwritten_before_read(code[1:], address + 4)))


def readonly_scalar_leaf(image, address):
    extent = image.extents.get(address)
    if extent is None or not 8 <= extent[1] <= 128:
        return False
    start, length = extent
    code = list(Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(image.data[start:start + length], address))
    if (len(code) * 4 != length or code[0][2] not in ("ldr", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw")
            or not re.fullmatch(r"[wxsd]\d+, \[x0\]", code[0][3])):
        return False
    # The generated callee still has to pass ordinary closure checks. Here we
    # prove its receiver is read exactly once and cannot be written or escape.
    pure = {"ret", "mov", "movk", "cmp", "cmn", "tst", "cset", "csel", "add", "sub", "and", "orr",
            "eor", "lsl", "lsr", "asr", "sxtb", "sxth", "sxtw", "uxtb", "uxth", "nop"}
    return all(op in pure or (op.startswith("b.") and pc < int(operands[1:], 0) < address + length)
               for pc, _, op, operands in code[1:])
