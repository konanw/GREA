"""Lower proven SIMD lanes as little-endian words, with one rounding per FP operation."""

import re

from .layout import Gap
from .lowering import Value, integer, read_reg, reg_key, unsigned
from .player_blocks_support import scalar_field_bitcast
from .scalar_float import _ARITHMETIC, fixed_scale, integer_to_float


def lanes(lower, regs, operand, shape):
    """Read exactly the requested words. An incoming S does not define the full D."""
    if not re.fullmatch(r"v\d+\." + shape, operand):
        raise Gap("mismatched SIMD operand arrangement")
    value = regs.get(operand.split(".")[0])
    if value is None:
        raise Gap("unbound register")
    wide = shape in ("4s", "2d", "16b")
    if value.kind in ("vector-bits", "simd-immediate") and value.width == 128 and len(value.parts) == 2:
        words = [unsigned(part, 64) for part in value.parts[:2 if wide else 1]]
    elif not wide and value.kind == "double":
        words = [lower.bitcast(value, "x0").text]
    elif not wide and value.kind == "float" and value.cleared_upper_lane:
        words = [f"(ulong)({lower.bitcast(value, 'w0').text})"]
    elif not wide and value.kind == "simd-immediate" and value.width == 64:
        words = [integer(value.immediate, 64).text]
    else:
        raise Gap("incomplete SIMD lane source")
    if shape in ("2d", "8b", "16b"):
        return words
    if shape == "4h":
        return [f"(ushort)(({words[0]}) >> {shift})" for shift in range(0, 64, 16)]
    return [f"(uint)(({word}) >> {shift})" for word in words for shift in (0, 32)]


def write_lanes(lower, regs, lines, dest, shape, bits):
    if shape == "4h":
        bits = ["(" + " | ".join(f"((ulong)(ushort)({x}) << {i * 16})" for i, x in enumerate(bits)) + ")"]
    elif shape in ("2s", "4s"):
        bits = [f"((ulong)(uint)({lo}) | ((ulong)(uint)({hi}) << 32))"
                for lo, hi in zip(bits[::2], bits[1::2], strict=True)]
    words = [lower.local_if_long(Value("ulong", word, 64), lines) for word in bits]
    if shape in ("2s", "4h", "8b"):
        words.append(integer(0, 64))  # A 64-bit SIMD write clears Q[127:64].
    regs[dest.split(".")[0]] = Value("vector-bits", "", 128, parts=tuple(words))


def floating(lower, bits, kind):
    width = 32 if kind == "float" else 64
    raw = Value("uint" if width == 32 else "ulong", bits, width)
    return scalar_field_bitcast(lower, raw, width // 8, True).text


def fp_call(lower, op, kind, *values):
    lower.fp_ops.add((kind, op))
    return f"NativeFloat.{op}({', '.join(values)})"


def vector_float(lower, op, args, regs, shape):
    dest, source, *rest = args
    kind = "double" if shape == "2d" else "float"
    width = 64 if kind == "double" else 32
    if op in ("fcvtl", "fcvtn"):
        wide = op == "fcvtl"
        if shape != ("2d" if wide else "2s") or rest:
            raise Gap("unsupported SIMD conversion arrangement")
        values = lanes(lower, regs, source, "2s" if wide else "2d")
        original = "float" if wide else "double"
        results = [fp_call(lower, "Widen" if wide else "Narrow", original, floating(lower, x, original))
                   for x in values]
    else:
        values = lanes(lower, regs, source, shape)
        if op in ("scvtf", "ucvtf"):
            results = [integer_to_float(lower, op, x, width, kind, rest) for x in values]
        elif op in ("fcvtzs", "fcvtzu"):
            scale = fixed_scale(rest, width)
            word = "int" if width == 32 else "long"
            helper = "To" + ("u" + word if op == "fcvtzu" else word).capitalize()
            return [f"(u{word})" + fp_call(
                lower, helper, "double", f"((double)({floating(lower, x, kind)}) * {1 << scale}.0)")
                for x in values]
        elif op in ("fabs", "fneg", "fsqrt") and not rest:
            results = [fp_call(lower, op.capitalize(), kind, floating(lower, x, kind)) for x in values]
        elif len(rest) == 1:
            if op == "fmul" and re.fullmatch(r"v\d+\.s\[0\]", rest[0]) and kind == "float":
                right = [read_reg(regs, "s" + rest[0][1:-5]).text] * len(values)
            else:
                right = [floating(lower, y, kind) for y in lanes(lower, regs, rest[0], shape)]
            results = [fp_call(lower, op.capitalize(), kind, floating(lower, x, kind), y)
                       for x, y in zip(values, right, strict=True)]
        else:
            raise Gap("invalid SIMD floating operands")
    return [lower.bitcast(Value(kind, text, width), "x0" if width == 64 else "w0").text for text in results]


_FLOAT = set(_ARITHMETIC) | {"scvtf", "ucvtf", "fcvtl", "fcvtn", "fcvtzs", "fcvtzu", "fabs", "fneg", "fsqrt", "fabd"}


def simd_numeric(lower, op, args, regs, lines):
    if op == "faddp" and len(args) == 2 and re.fullmatch(r"[sd]\d+", args[0]):
        single = args[0].startswith("s")
        kind = "float" if single else "double"
        pair = lanes(lower, regs, args[1], "2s" if single else "2d")
        text = fp_call(lower, "Fadd", kind, *(floating(lower, x, kind) for x in pair))
        result = Value(kind, text, 32 if single else 64, cleared_upper_lane=single)
        regs[reg_key(args[0])] = lower.local_if_long(result, lines)
        return True
    if op == "addv" and len(args) == 2 and re.fullmatch(r"s\d+", args[0]):
        total = " + ".join(lanes(lower, regs, args[1], "4s"))
        raw = Value("uint", f"({total})", 32)
        value = scalar_field_bitcast(lower, raw, 4, True)
        regs[reg_key(args[0])] = lower.local_if_long(Value("float", value.text, 32, cleared_upper_lane=True), lines)
        return True
    if op == "mov" and len(args) == 2 and re.fullmatch(r"s\d+", args[0]):
        match = re.fullmatch(r"(v\d+)\.s\[([1-3])\]", args[1])
        if match:
            shape = "2s" if match[2] == "1" else "4s"
            bits = lanes(lower, regs, match[1] + "." + shape, shape)[int(match[2])]
            value = Value("float", floating(lower, bits, "float"), 32, cleared_upper_lane=True)
            regs[reg_key(args[0])] = lower.local_if_long(value, lines)
            return True
    if len(args) < 2 or not args[0].startswith("v"):
        return False
    if op in _FLOAT and re.fullmatch(r"v\d+\.(2s|4s|2d)", args[0]):
        shape = args[0][-2:]
        bits = vector_float(lower, op, args, regs, shape)
    elif re.fullmatch(r"v\d+\.(2s|4s|2d|4h|8b|16b)", args[0]):
        shape = args[0].split(".")[1]
        bits = integer_lanes(lower, op, args, regs, shape)
        if bits is None:
            return False
    else:
        return False
    write_lanes(lower, regs, lines, args[0], shape, bits)
    return True


def unsigned_shift(value, amount, width):
    # USHL uses only a signed low byte. C# masks shift counts, ARM does not.
    count = f"(sbyte)({amount})"
    zero = "0UL" if width == 64 else "0u"
    return (f"({count} >= {width} || {count} <= -{width} ? {zero} : "
            f"{count} < 0 ? ({value}) >> -{count} : ({value}) << {count})")


def integer_lanes(lower, op, args, regs, shape):
    dest, source, *rest = args
    if op in ("ushll", "umull") and shape in ("4s", "2d") and len(rest) == 1:
        original, word, width = ("4h", "uint", 16) if shape == "4s" else ("2s", "ulong", 32)
        values = lanes(lower, regs, source, original)
        if op == "ushll":
            shift = int(rest[0].removeprefix("#"), 0)
            if not 0 <= shift < width:
                raise Gap("invalid widening shift")
            return [f"(({word})({x}) << {shift})" for x in values]
        right = lanes(lower, regs, rest[0], original)
        return [f"(({word})({x}) * ({word})({y}))" for x, y in zip(values, right, strict=True)]
    if op == "xtn" and shape in ("4h", "2s") and not rest:
        return lanes(lower, regs, source, "4s" if shape == "4h" else "2d")
    if shape in ("8b", "16b") and op in ("and", "orr", "eor", "bsl") and len(rest) == 1:
        a, b = (lanes(lower, regs, arg, shape) for arg in (source, rest[0]))
        if op == "bsl":
            mask = lanes(lower, regs, dest, shape)
            return [f"((({m}) & ({x})) | (~({m}) & ({y})))" for m, x, y in zip(mask, a, b, strict=True)]
        symbol = {"and": "&", "orr": "|", "eor": "^"}[op]
        return [f"(({x}) {symbol} ({y}))" for x, y in zip(a, b, strict=True)]
    if shape not in ("2s", "4s", "2d"):
        return None
    wide = shape == "2d"
    if op == "neg" and not rest:
        zero = "0UL" if wide else "0u"
        return [f"({zero} - ({x}))" for x in lanes(lower, regs, source, shape)]
    if len(rest) != 1 or op not in ("ushl", "cmtst", "mul", "zip1", "zip2", "fcmgt", "fcmeq"):
        return None
    a = lanes(lower, regs, source, shape)
    if op in ("fcmeq", "fcmgt") and rest[0] in ("#0.0", "#0.00000000"):
        b = ["0UL" if wide else "0u"] * len(a)
    else:
        b = lanes(lower, regs, rest[0], shape)
    pairs = list(zip(a, b, strict=True))
    if op in ("zip1", "zip2"):
        start = 0 if op == "zip1" else len(a) // 2
        return [x for pair in pairs[start:start + len(a) // 2] for x in pair]
    if op == "ushl":
        return [unsigned_shift(x, y, 64 if wide else 32) for x, y in pairs]
    if op == "mul":
        return [f"(({x}) * ({y}))" for x, y in pairs]
    if op == "cmtst":
        tests = [f"(({x}) & ({y})) != 0" for x, y in pairs]
    else:
        kind = "double" if wide else "float"
        symbol = ">" if op == "fcmgt" else "=="
        tests = [f"{floating(lower, x, kind)} {symbol} {floating(lower, y, kind)}" for x, y in pairs]
    word = "ulong" if wide else "uint"
    return [f"({test} ? {word}.MaxValue : {word}.MinValue)" for test in tests]
