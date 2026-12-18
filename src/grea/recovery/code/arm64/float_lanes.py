"""Project single-precision lanes only where the source register defines them."""

from dataclasses import replace
import re
import struct

from .layout import Gap
from .lowering import Value, integer, read_reg, reg_key, unsigned
from .player_blocks_support import scalar_field_bitcast

_LANE = re.compile(r"(v\d+)\.s\[([0-3])\]")
_PAIR = re.compile(r"(v\d+)\.2s")
# Each lane follows the A64 NaN rules (NativeFloat.F*), not those of the host CPU.
_BINARY = {"fadd": "Fadd", "fsub": "Fsub", "fmul": "Fmul"}


def single_lane(lower, regs, key, index):
    value = regs.get(key)
    if value is None:
        raise Gap("unbound register")
    if value.kind == "float":
        if index == 0:
            return value
        if index == 1 and value.cleared_upper_lane:
            return Value("float", "0.0f", 32)
    if value.kind == "double" and index < 2:
        word = lower.bitcast(value, "x0")
    elif value.kind in ("simd-immediate", "vector-bits") and value.width == 128 and len(value.parts) == 2:
        word = value.parts[index // 2]
    elif value.kind == "simd-immediate" and index < 2:
        word = integer(value.immediate, 64)
    else:
        raise Gap("unproven single-precision SIMD lane")
    bits = Value("uint", f"(uint)(({unsigned(word, 64)}) >> {32 * (index % 2)})", 32)
    return scalar_field_bitcast(lower, bits, 4, True)


def float_lanes(lower, op, args, regs, lines):
    if op == "fmov" and len(args) == 2 and (dest := re.fullmatch(r"(v\d+)\.([24])s", args[0])):
        if not re.fullmatch(r"#-?\d+(?:\.\d+)?", args[1]):
            return False
        # A64 modified immediates have four fraction bits and exponent -3..4.
        number = float(args[1][1:])
        if not any(abs(number) * 2**(4 - exponent) in range(16, 32) for exponent in range(-3, 5)):
            raise Gap("invalid vector floating immediate")
        bits, = struct.unpack("<I", struct.pack("<f", number))
        word = integer(bits | bits << 32, 64)
        width = int(dest[2]) * 32
        regs[dest[1]] = Value("simd-immediate", "", width, word.immediate, parts=(word, word) if width == 128 else ())
        return True
    if op == "mov" and len(args) == 2 and re.fullmatch(r"s\d+", args[0]) and (source := _LANE.fullmatch(args[1])):
        lane = single_lane(lower, regs, source[1], int(source[2]))
        regs["v" + args[0][1:]] = replace(lane, cleared_upper_lane=True)
        return True
    if op == "mov" and len(args) == 2 and re.fullmatch(r"w\d+", args[0]) and (source := _LANE.fullmatch(args[1])):
        lane = single_lane(lower, regs, source[1], int(source[2]))
        regs[reg_key(args[0])] = lower.local_if_long(lower.bitcast(lane, "w0"), lines)
        return True
    if op == "mov" and len(args) == 2 and (dest := _LANE.fullmatch(args[0])) and dest[2] == "1":
        # INS preserves lane zero. Only publish the low D word: the source
        # of the old upper half may have been an incoming scalar argument.
        if source := _LANE.fullmatch(args[1]):
            lane = single_lane(lower, regs, source[1], int(source[2]))
            high = lower.bitcast(lane, "w0")
        elif re.fullmatch(r"w(?:\d+|zr)", args[1]):
            high = read_reg(regs, args[1])
        else:
            return False
        low = lower.bitcast(single_lane(lower, regs, dest[1], 0), "w0")
        word = Value("ulong", f"((ulong)({low.text}) | ((ulong)({unsigned(high, 32)}) << 32))", 64)
        regs[dest[1]] = lower.local_if_long(scalar_field_bitcast(lower, word, 8, True), lines)
        return True
    if op not in _BINARY or len(args) != 3 or not (dest := _PAIR.fullmatch(args[0])):
        return False
    left, right = map(_PAIR.fullmatch, args[1:])
    indexed = _LANE.fullmatch(args[2]) if op == "fmul" else None
    if not left or not (right or indexed):
        return False
    name = _BINARY[op]
    lower.fp_ops.add(("float", name))
    parts = []
    for i in range(2):
        a = single_lane(lower, regs, left[1], i)
        b = (single_lane(lower, regs, indexed[1], int(indexed[2])) if indexed
             else single_lane(lower, regs, right[1], i))
        lower.locals += 1
        temp = f"{lower.local_prefix}{lower.locals}"
        lines.append(f"var {temp} = NativeFloat.{name}({a.text}, {b.text});")
        parts.append(f"(ulong)(uint)System.BitConverter.SingleToInt32Bits({temp})")
    # The 64-bit vector form clears bits 127:64. Repack the low word
    # after reading both sources, including when the destination aliases one.
    word = Value("ulong", f"({parts[0]} | ({parts[1]} << 32))", 64)
    regs[dest[1]] = Value("vector-bits", "", 128, parts=(word, integer(0, 64)))
    return True
