"""AAPCS64 scalar argument slots and private byte/halfword spills."""

from dataclasses import replace
import re

from .layout import ByReference, Gap, WIDTH
from .lowering import Value, read_reg, reg_key, reg_width, storage_width, unsigned
from .player_aggregates import abi_registers

_NARROW = re.compile(r"([wx](?:\d+|zr)), \[sp(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]")


def narrow_stack_access(frame, op, text, regs):
    match = _NARROW.fullmatch(text)
    if not match:
        raise Gap("unsupported narrow stack access")
    reg, displacement = match.groups()
    width, size = reg_width(reg), storage_width(op, reg)
    address = frame.sp + int(displacement or "0", 0)
    if op.startswith("st"):
        source = read_reg(regs, reg)
        if source.defined_low and source.defined_low < size * 8:
            raise Gap("unspecified narrow stack store bits")
        frame.store_slot(address, size, source)
        return
    value = frame.load_slot(address, size)
    if value is None or value.defined_low and value.defined_low < size * 8:
        raise Gap("unproven narrow stack load")
    bits = unsigned(replace(value, defined_low=0), width)
    narrow = {1: ("byte", "sbyte"), 2: ("ushort", "short"), 4: ("uint", "int")}[size]
    signed = op.startswith("ldrs")
    kind = ("int" if width == 32 else "long") if signed else "uint"
    regs[reg_key(reg)] = Value(kind, f"({kind})(({narrow[signed]})({bits}))", width)


def parameter_location(lower, kind, gp, fp, record, offset):
    try:
        names, gp, fp = abi_registers(lower, kind, gp, fp, record)
    except Gap as gap:
        if str(gap) != "stack argument" or record or isinstance(kind, ByReference):
            raise
        return (), gp, fp, offset, offset + 8
    return names, gp, fp, None, offset


def stack_argument_value(lower, frame, slot, kind):
    primitive = lower.layout.scalar(kind)
    size = 8 if lower.layout.is_ref(primitive) else WIDTH[primitive]
    if not frame.sp <= slot <= -8:
        raise Gap("stack argument crosses the call frame")
    if size >= 4:
        legal = (size, 8) if size == 4 and primitive != "float" else (size,)
    else:
        legal = (size, 4, 8)
    for width in legal:
        val = frame.slots.get((slot, width))
        if val is None:
            continue
        if width == 8 and size < 8:
            if val.kind not in WIDTH or lower.layout.is_ref(val.kind) or val.kind in ("float", "double"):
                continue
            val = read_reg({"g0": val}, "w0")
        if size < 4 and val.defined_low and val.defined_low < size * 8:
            continue
        return replace(val, defined_low=0) if size < 4 else val
    raise Gap("unproven outgoing stack argument")
