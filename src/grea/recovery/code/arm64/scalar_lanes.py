"""Bit-preserving permutations of proven SIMD words in the scalar lowerer."""

import re

from .float_lanes import float_lanes
from .layout import Gap
from .lowering import Value, read_reg, unsigned
from .player_blocks_support import scalar_field_bitcast, scalar_movi
from .simd_numeric import lanes, simd_numeric, write_lanes


def vector_words(regs, key):
    value = regs.get(key)
    if not value or value.kind not in ("vector-bits", "simd-immediate") or len(value.parts) != 2:
        raise Gap("unproven SIMD source words")
    return [unsigned(part, 64) for part in value.parts]


def permute_words(lower, op, args, regs):
    shape = "16b" if op == "ext" else "4s"
    if len(args) != (4 if op == "ext" else 3) or not all(
            re.fullmatch(r"v\d+\." + shape, arg) for arg in args[:3]):
        return None
    first = vector_words(regs, args[1].split(".")[0])
    if op == "ext":
        offset = int(args[3][1:], 0)
        if not 0 <= offset < 16:
            raise Gap("invalid SIMD byte extraction offset")
        if not offset:
            return first
        # EXT consumes only the first offset bytes of its second register.
        second = (lanes(lower, regs, args[2].split(".")[0] + ".8b", "8b") if offset <= 8
                  else vector_words(regs, args[2].split(".")[0]))
        start, shift = divmod(offset * 8, 64)
        words = (first + second)[start:]
        if not shift:
            return words[:2]
        return [f"((({words[i]}) >> {shift}) | (({words[i + 1]}) << {64 - shift}))" for i in (0, 1)]
    second = vector_words(regs, args[2].split(".")[0])
    shift = 32 if op == "uzp2" else 0
    return [f"(((ulong)(uint)(({a}) >> {shift})) | (({b}) << {32 - shift} & 0xffffffff00000000UL))"
            for a, b in (first, second)]


def scalar_lanes(lower, op, args, regs, lines):
    # The 2S/4S float-lane rules decline other shapes before any effect.
    # Leave those to the general SIMD rules below.
    if op in ("fmov", "mov", "fadd", "fsub", "fmul") and float_lanes(lower, op, args, regs, lines):
        return True
    if (op in ("bic", "mvni") and len(args) in (2, 3) and args[1].startswith("#")
            and re.fullmatch(r"v\d+\.(?:4h|8h|2s|4s)", args[0])):
        key, mask = scalar_movi(", ".join(args))
        shape = "8b" if mask.width == 64 else "16b"
        inverted = (~mask.immediate) & ((1 << 64) - 1)
        if op == "mvni":
            words = [f"{inverted}UL"] * (mask.width // 64)
        else:
            words = [f"(({word}) & {inverted}UL)" for word in lanes(lower, regs, key + "." + shape, shape)]
        write_lanes(lower, regs, lines, key, shape, words)
        return True
    if op not in ("dup", "rev64", "ext", "uzp1", "uzp2"):
        return simd_numeric(lower, op, args, regs, lines)
    key = args[0].split(".")[0]
    if op in ("ext", "uzp1", "uzp2"):
        words = permute_words(lower, op, args, regs)
        if words is None:
            return False
    elif op == "dup" and re.fullmatch(r"v\d+\.2d", args[0]) and re.fullmatch(r"x(?:\d+|zr)", args[1]):
        words = [unsigned(read_reg(regs, args[1]), 64)] * 2
    elif (re.fullmatch(r"v\d+\.2s", args[0])
          or op == "dup" and re.fullmatch(r"v\d+\.4s", args[0])):
        source = args[1]
        if op == "rev64" and re.fullmatch(r"v\d+\.2s", source):
            bits = lower.bitcast(read_reg(regs, "d" + source[1:-3]), "x0").text
            text = f"((({bits}) << 32) | (({bits}) >> 32))"
        elif op == "dup":
            if re.fullmatch(r"w(?:\d+|zr)", source):
                low = unsigned(read_reg(regs, source), 32)
            elif re.fullmatch(r"v\d+\.s\[0\]", source):
                value = regs.get(source.split(".")[0])
                if value and value.kind == "double":
                    low = f"(uint)({lower.bitcast(value, 'x0').text})"
                else:
                    low = lower.bitcast(read_reg(regs, "s" + source[1:-5]), "w0").text
            else:
                return False
            text = f"((ulong)({low}) * 0x100000001UL)"
        else:
            return False
        if args[0].endswith(".4s"):
            part = lower.local_if_long(Value("ulong", text, 64), lines)
            regs[key] = Value("vector-bits", "", 128, parts=(part, part))
            return True
        val = scalar_field_bitcast(lower, Value("ulong", text, 64), 8, True)
        regs[key] = lower.local_if_long(val, lines)
        return True
    else:
        return False
    parts = tuple(lower.local_if_long(Value("ulong", word, 64), lines) for word in words)
    regs[key] = Value("vector-bits", "", 128, parts=parts)
    return True
