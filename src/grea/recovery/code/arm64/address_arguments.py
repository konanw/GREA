"""Project proven private stack slots and managed interior addresses as lvalues."""

from dataclasses import dataclass
import re

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from .layout import ByReference, Gap, WIDTH
from .player_aggregates import use_record


@dataclass(frozen=True)
class StackAddress:
    offset: int
    epoch: int


def address_step(lower, op, args, regs):
    from .lowering import ManagedAddress, Value, read_reg, reg_key

    if op != "add" or len(args) != 3 or not re.fullmatch(r"x(?:[12]?\d|30)", args[0]):
        return False
    dest, source, displacement = args
    if not displacement.startswith("#") or not re.fullmatch(r"x(?:[12]?\d|30)", source):
        return False
    offset = int(displacement[1:], 0)
    base = read_reg(regs, source)
    if isinstance(base.kind, ManagedAddress) and offset == 0:
        value = base
    elif isinstance(base.kind, ManagedAddress) or isinstance(base.kind, int) and (
            base.receiver or lower.layout.is_ref(base.kind)):
        value = field_address(lower, base, offset)
    else:
        return False
    regs[reg_key(dest)] = value
    return True


def field_address(lower, base, offset):
    from .lowering import ManagedAddress, Value

    if isinstance(base.kind, ManagedAddress):
        owner, mode = base.kind.element, base.kind.mode
        if mode in ("out", "result"):
            raise Gap("unproven interior address of unassigned output")
    else:
        owner, mode = base.kind, "ref"
        if not (base.receiver or base.nonnull):
            raise Gap("unproven non-null field address")
    if not isinstance(owner, int) or offset < 0:
        raise Gap("unproven managed field address")
    path = storage_path(lower, owner, offset)
    lower.fields.update(path)
    lower.features.add("managed-field-address")
    name = base.text + "".join(".@" + field.name for field in path)
    return Value(ManagedAddress(path[-1].kind, mode), name, 64)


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
    if isinstance(element, int):
        record = lower.layout.value_record(element)
        use_record(lower, record)
        return tuple(leaf.offset for leaf in record.leaves)
    return (0,)


def stack_argument(lower, address, kind, frame, lines, stack_temps):
    from .lowering import Value

    size = WIDTH.get(kind.element)
    at = address.offset
    if (address.epoch != frame.stack_epoch or size not in (4, 8) or lower.layout.is_ref(kind.element)
            or at % size or not frame.sp <= at <= -size):
        raise Gap("unproven private stack argument")
    key = (at, size)
    if key in stack_temps:
        raise Gap("unproven aliased stack argument")
    if any(slot != key and slot[0] < at + size and at < sum(slot) for slot in (*frame.slots, *stack_temps)):
        raise Gap("overlapping private stack argument")
    previous = frame.slots.get(key)
    if previous is not None and (previous.kind not in WIDTH or lower.layout.is_ref(previous.kind)):
        raise Gap("private stack argument overlaps a non-scalar spill")
    if kind.direction != "out" and previous is None:
        raise Gap("unassigned private stack argument")
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    initializer = "" if kind.direction == "out" else " = " + lower.convert(previous, kind.element)
    lines.append(f"{lower.layout.type_name(kind.element)} {name}{initializer};")
    stack_temps[key] = Value(kind.element, name, size * 8)
    lower.features.add("private-stack-call-" + kind.direction)
    return name


def address_argument(lower, value, kind, frame, lines, stack_temps):
    from .lowering import ManagedAddress

    address = value.kind
    if isinstance(kind, ByReference):
        if isinstance(address, StackAddress) and frame is not None:
            name = stack_argument(lower, address, kind, frame, lines, stack_temps)
        else:
            if (frame is None or not isinstance(address, ManagedAddress) or address.element != kind.element
                    or address.mode == "result"
                    or kind.direction != "in" and address.mode in ("byval", "in")):
                raise Gap("unproven address argument at call")
            keys = {(value.text, at) for at in address_offsets(lower, kind.element)}
            if kind.direction != "out" and address.mode == "out" and not keys <= frame.writes:
                raise Gap("read of unassigned out parameter at call")
            name = value.text
        lower.features.add("managed-call-" + kind.direction)
        return f"{kind.direction} {name}"
    if isinstance(address, ManagedAddress) and address.element == kind and address.mode == "byval":
        lower.features.add("forwarded-indirect-value-argument")
        return value.text
    raise Gap("unproven address argument at call")


def finish_address_call(lower, params, values, frame, stack_temps):
    from .lowering import ManagedAddress

    if frame is None:
        return
    for (kind, _), value in zip(params, values, strict=True):
        if isinstance(kind, ByReference) and kind.direction == "out" and isinstance(value.kind, ManagedAddress):
            frame.writes.update((value.text, at) for at in address_offsets(lower, kind.element))
    frame.slots.update(stack_temps)


def value_receiver(lower, target, address, value):
    """Bind a struct lvalue or adapt a readonly one-load scalar receiver."""
    from .lowering import ManagedAddress

    owner = target["declaringType"]
    if lower.layout.bits[owner] & 3 != 1:
        return None
    if not isinstance(value.kind, ManagedAddress):
        if not value.receiver or not isinstance(value.kind, int) or lower.layout.bits[value.kind] & 3 != 1:
            return None
        value = field_address(lower, value, 0)
    if value.kind.mode != "ref":
        raise Gap("unproven value-type call receiver")
    if value.kind.element == owner:
        lower.features.add("addressed-value-receiver")
        return value.text
    payload = lower.layout.payload(owner)
    if not payload or payload.kind != value.kind.element or not readonly_scalar_leaf(lower.layout.elf, address):
        raise Gap("unproven scalar value-type receiver")
    lower.fields.add(payload)
    lower.features.add("addressed-scalar-receiver")
    return f"(new {lower.layout.type_name(owner)} {{ @{payload.name} = {value.text} }})"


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
