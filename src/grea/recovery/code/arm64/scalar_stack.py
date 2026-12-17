"""AAPCS64 scalar argument slots and private byte/halfword spills."""

from dataclasses import replace
import re

from .layout import ByReference, Gap, WIDTH
from .lowering import Value, integer, read_reg, reg_key, reg_width, storage_width, unsigned
from .player_aggregates import abi_registers, record_initializer, use_record
from .stack_records import member_slot, stack_member

_NARROW = re.compile(r"([wx](?:\d+|zr)), \[sp(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]")


def spill_value(lower, regs, reg):
    """A D spill after a scalar S result writes eight bytes but may define only four."""
    value = regs.get(reg_key(reg))
    if (lower is not None and reg.startswith("d") and value is not None
            and value.kind == "float" and value.width == 32):
        bits = lower.bitcast(value, "w0")
        lower.features.add("scalar-lane-spill")
        return Value("ulong", f"(ulong)({bits.text})", 64, defined_low=0 if value.cleared_upper_lane else 32)
    return read_reg(regs, reg)


def floating_slot(lower, slots, address, size):
    """Read only the S/D bytes, even if the store included another lane or padding."""
    from .player_blocks_support import scalar_field_bitcast
    from .stack_fragments import assembled_member

    value = slots.get((address, size))
    if value is not None and value.kind == ("float" if size == 4 else "double"):
        return value
    bits = assembled_member(slots, address, size)
    if bits is not None:
        return scalar_field_bitcast(lower, bits, size, True)
    return None


def scalar_stack_load(frame, address, size, reg, *, lower=None):
    """Read one exact spill or assemble contiguous little-endian scalar members."""
    slots = frame.incoming if address >= 0 else frame.slots
    if lower is not None and reg[0] in "sd" and (address >= 0 or frame.sp <= address <= -size):
        if (lane := floating_slot(lower, slots, address, size)) is not None:
            return replace(lane, cleared_upper_lane=size == 4)
    if (address, size) in slots:
        value = frame.load_slot(address, size)
        # A private record writeback can leave a typed S/D member. LDR
        # and LDP into general registers read its bits, not a float operand.
        if (lower is not None and address < 0 and reg[0] in "wx" and value
                and value.kind in ("float", "double") and value.width == size * 8
                and not value.defined_low and not value.high_unknown):
            lower.features.add("stack-float-bits")
            return lower.bitcast(value, reg)
        return value
    if address < 0 and not frame.sp <= address <= -size:
        raise Gap("stack access outside private frame")
    if (address, 16) in frame.slots:
        lane = frame.load_slot(address, 16)
        if lane is not None and lane.width == size * 8 and reg[0] in "sd":
            return lane
        raise Gap("unproven vector stack lanes")
    if reg.startswith("w") and address < 0:
        from .stack_fragments import assembled_member

        if (word := assembled_member(slots, address, size)) is not None:
            return word
    parts, filled, mask, booleans = [], 0, 0, 0
    kind = "ulong" if size == 8 else "uint"
    while filled < size:
        width = next((n for n in (4, 2, 1) if (address + filled, n) in slots), None)
        value = slots.get((address + filled, width))
        if (value is None or value.receiver or width + filled > size or value.width < width * 8
                or value.defined_low and value.defined_low < width * 8):
            if address >= 0:
                raise Gap("stack access outside private frame")
            # A final unaligned Q store can straddle a previous pair of
            # zero spills. Reconstruct X/Q lanes only from complete bits.
            if size == 8 and reg.startswith("x"):
                from .stack_fragments import assembled_member

                if (word := assembled_member(slots, address, size)) is not None:
                    return word
            raise Gap("uninitialized or overlapping stack slot")
        cast = {4: "uint", 2: "ushort", 1: "byte"}[width]
        bits = (f"System.BitConverter.SingleToInt32Bits({value.text})" if value.kind == "float"
                else unsigned(replace(value, defined_low=0), 32))
        parts.append(f"(({kind})({cast})({bits}) << {filled * 8})")
        mask |= ((1 << (8 * width)) - 1) << (filled * 8)
        if value.kind == "bool" or value.one_bit:
            booleans |= 1 << (filled * 8)
        filled += width
        if reg[0] in "wx" and value.tail_padding:
            # An ABI record may have another field above an internal gap.
            # Keep those bits, but never expose the intervening padding.
            filled = min(size, filled + value.tail_padding)
    text = "(" + " | ".join(parts) + ")"
    if reg[0] in "sd":
        signed, floating, func = (("long", "double", "Int64BitsToDouble") if size == 8 else
                                  ("int", "float", "Int32BitsToSingle"))
        return Value(floating, f"System.BitConverter.{func}(({signed}){text})", size * 8)
    low = (mask ^ (mask + 1)).bit_length() - 1
    return Value(kind, text, size * 8, defined_low=low if low < size * 8 else 0,
                 aggregate_mask=mask if mask >> low else 0, boolean_bytes=booleans)


def vector_stack_access(frame, op, address, regs, key):
    """Split complete Q transfers into the same two words consumed by AAPCS64 calls."""
    if not frame.sp <= address <= -16 and (op.startswith("st") or address < 0):
        raise Gap("vector stack access outside private frame")
    if op.startswith("st"):
        value = regs.get(key)
        if value is None or value.kind in ("float", "double"):
            # The slot covers *all* 16 bytes, even when only S/D is known.
            # Any overlapping store invalidates this proof as a whole. An
            # opaque spill kills old slots and restores no usable register.
            frame.store_slot(address, 16, value)
            return
        if value.width != 128:
            raise Gap("unproven full vector spill")
        if value.kind == "simd-immediate":
            words = (integer(value.immediate, 64),) * 2
        elif value.kind in ("vector-bits", "vector-refs", "vector-stack", "vector-private") and len(value.parts) == 2:
            if any(word.reference_lane for word in value.parts) and address % 8:
                raise Gap("unproven vector stack lanes")
            words = value.parts
        else:
            raise Gap("unsupported vector spill representation")
        for at, word in zip((address, address + 8), words, strict=True):
            frame.store_slot(at, 8, word)
    else:
        if (address, 16) in frame.slots:
            lane = frame.load_slot(address, 16)
            if lane is None:
                regs.pop(key, None)
            else:
                regs[key] = lane
            return
        low = frame.slots.get((address, 8))
        if (address < 0 and low is not None and low.kind == "ulong" and low.width == 64
                and low.defined_low == 32 and not low.aggregate_mask and not low.reference_lane
                and not low.receiver and (address + 8, 8) not in frame.slots):
            # Q reload after a D spill of S. Only lane zero is known.
            # In particular a subsequent INS must define lane one before
            # a .2s consumer can use it. Never infer zero from an absent spill.
            bits = read_reg({"g0": low}, "w0")
            regs[key] = Value("float", f"System.BitConverter.Int32BitsToSingle((int)({bits.text}))", 32)
            return
        words = tuple(scalar_stack_load(frame, at, 8, "x") for at in (address, address + 8))
        if any(v is None or not (v.reference_lane or v.kind in ("long", "ulong", "nint", "nuint"))
               or v.width != 64 or v.reference_lane and v.defined_low for v in words):
            raise Gap("unproven vector stack lanes")
        references = any(v.reference_lane for v in words)
        if references and address % 8:
            raise Gap("unproven vector stack lanes")
        # Masked words may be copied back to private storage, never permuted or
        # interpreted as floating lanes. Member extraction rechecks defined bits.
        kind = "vector-refs" if references else "vector-bits"
        if any(v.defined_low for v in words):
            kind = "vector-private" if address < 0 else "vector-stack"
        regs[key] = Value(kind, "", 128, parts=words)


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
    value = None
    if frame.sp <= address <= -size and (address, size) not in frame.slots:
        from .stack_fragments import fragment

        # A byte or halfword may lie inside a wider scalar spill. Require
        # one live slot covering the entire range, including its last bit.
        value = next((fragment(spill, address - at, size)
                      for (at, n), spill in frame.slots.items()
                      if at <= address <= at + n - size and spill is not None
                      and n <= 8 and spill.width >= n * 8 and not spill.high_unknown), None)
    if value is None:
        value = frame.load_slot(address, size)
    if value is None or value.defined_low and value.defined_low < size * 8:
        raise Gap("unproven narrow stack load")
    bits = unsigned(replace(value, defined_low=0), width)
    narrow = {1: ("byte", "sbyte"), 2: ("ushort", "short"), 4: ("uint", "int")}[size]
    signed = op.startswith("ldrs")
    kind = ("int" if width == 32 else "long") if signed else "uint"
    canonical = value.kind == "bool" or value.one_bit or value.immediate in (0, 1)
    regs[reg_key(reg)] = Value(kind, f"({kind})(({narrow[signed]})({bits}))", width, one_bit=canonical)


def parameter_location(lower, kind, gp, fp, record, offset):
    try:
        names, gp, fp = abi_registers(lower, kind, gp, fp, record)
    except Gap as gap:
        if str(gap) != "stack argument":
            raise
        if isinstance(kind, ByReference) or record and not record.hfa and record.size > 16:
            # The ABI transports the address, not the referent.
            return (), 8, fp, offset, offset + 8
        if record:
            if record.hfa:
                fp = 8
            else:
                gp = 8
            return (), gp, fp, offset, offset + ((record.size + 7) & -8)
        return (), gp, fp, offset, offset + 8
    return names, gp, fp, None, offset


def incoming_record(lower, frame, slot, record, expression):
    use_record(lower, record)
    for leaf in record.leaves:
        frame.incoming[slot + leaf.offset, leaf.size] = member_slot(lower, leaf, expression, record)
    lower.features.add("incoming-stack-argument")


def outgoing_record(lower, frame, slot, kind, record):
    if not frame.sp <= slot <= -record.size:
        raise Gap("stack argument crosses the call frame")
    use_record(lower, record)
    expressions = [stack_member(lower, frame, slot, leaf) for leaf in record.leaves]
    return record_initializer(lower, kind, record, expressions)


def stack_argument_value(lower, frame, slot, kind):
    primitive = lower.layout.scalar(kind)
    size = 8 if lower.layout.is_ref(primitive) else WIDTH[primitive]
    if not frame.sp <= slot <= -8:
        raise Gap("stack argument crosses the call frame")
    if primitive in ("float", "double"):
        value = floating_slot(lower, frame.slots, slot, size)
        if value is None:
            raise Gap("unproven outgoing stack argument")
        return value
    if size >= 4:
        legal = (size, 8) if size == 4 else (size,)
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
