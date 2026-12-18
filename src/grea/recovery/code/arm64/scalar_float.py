"""Scalar AArch64 floating-point operations under the default FPCR."""

import re

from .layout import Gap
from .lowering import Value, read_reg, reg_key, reg_width, unsigned


_TO_INTEGER = {"fcvtzs", "fcvtzu", "fcvtps", "fcvtpu", "fcvtms", "fcvtmu"}
_UNARY = {"fabs", "fneg", "fsqrt", "frintm", "frintp"}
_ARITHMETIC = {"fadd": "+", "fsub": "-", "fmul": "*", "fdiv": "/"}
_BINARY = {"fmin", "fmax", "fminnm", "fmaxnm", "fabd", "fnmul"}
_OPERATIONS = _TO_INTEGER | _UNARY | _BINARY | {"scvtf", "ucvtf", "fcvt"}


def fixed_scale(rest, width):
    if not rest:
        return 0
    if len(rest) != 1 or not re.fullmatch(r"#(?:0x[0-9a-f]+|[0-9]+)", rest[0]):
        raise Gap("invalid fixed point conversion scale")
    scale = int(rest[0][1:], 0)
    if not 1 <= scale <= width:
        raise Gap("invalid fixed point conversion scale")
    return scale


def integer_to_float(lower, op, bits, width, kind, rest):
    word = "int" if width == 32 else "long"
    if op == "ucvtf":
        word = "u" + word
    expression = f"({kind})({word})({bits})"
    if (word, kind) == ("ulong", "float"):
        # x64 .NET converts ulong to float through double and so rounds twice.
        lower.fp_ops.add(("float", "UlongToSingle"))
        expression = f"NativeFloat.UlongToSingle((ulong)({bits}))"
    scale = fixed_scale(rest, width)
    if not scale:
        return expression
    # The exponent stays in the normal range even for 1 / 2**64.
    # Round the integer once at the destination precision, then scale exactly.
    suffix = "f" if kind == "float" else "d"
    return f"({expression} / {1 << scale}.0{suffix})"


def scalar_float(lower, op, args, regs, lines):
    if op not in _OPERATIONS or not re.fullmatch(r"[sdwx]\d+", args[0]):
        return False
    dest, source, *rest = args
    width = reg_width(dest)
    kind = "float" if width == 32 else "double"
    stored = regs.get(reg_key(source))
    if (op in ("scvtf", "ucvtf") and source.startswith("d") and stored is not None
            and stored.kind == "float" and stored.cleared_upper_lane):
        low = lower.bitcast(stored, "w0")
        a = Value("ulong", f"(ulong)({low.text})", 64)
    else:
        a = read_reg(regs, source)
    if op in ("scvtf", "ucvtf"):
        if dest[0] not in "sd":
            raise Gap("unsupported scaled integer to float conversion")
        if a.kind in ("float", "double"):
            if width != a.width:
                raise Gap("integer lane width mismatch")
            a = lower.bitcast(a, "w0" if width == 32 else "x0")
        expression = integer_to_float(lower, op, unsigned(a, a.width), a.width, kind, rest)
    elif op in _TO_INTEGER:
        if a.kind not in ("float", "double") or len(rest) > 1:
            raise Gap("invalid floating conversion source")
        # Scaling by a power of two is exact before saturation. Promote S to
        # double first to avoid losing a finite intermediate in the S format.
        scale = int(rest[0][1:], 0) if rest else 0
        if not 0 <= scale <= width or rest and op[4] != "z":
            raise Gap("invalid fixed point conversion scale")
        number = f"((double)({a.text}) * {1 << scale}.0)" if scale else a.text
        if op[4] in "mp":
            rounding = "Floor" if op[4] == "m" else "Ceiling"
            number = f"System.Math.{rounding}({number})"
        word = "int" if width == 32 else "long"
        if op[-1] == "u":
            word = "u" + word
        name = "To" + word.capitalize()
        lower.fp_ops.add(("double", name))
        expression = f"NativeFloat.{name}({number})"
        if dest[0] in "sd":
            expression = lower.bitcast(Value(word, expression, width), dest).text
        else:
            kind = word
    elif op == "fcvt":
        if rest or dest[0] not in "sd" or a.kind not in ("float", "double") or a.width == width:
            raise Gap("unsupported scalar floating conversion")
        name = "Narrow" if width == 32 else "Widen"
        lower.fp_ops.add((a.kind, name))
        expression = f"NativeFloat.{name}({a.text})"
    else:
        if dest[0] not in "sd" or a.kind != kind or len(rest) != int(op in _BINARY):
            raise Gap("non-scalar floating operands")
        operands = [a.text]
        if rest:
            b = read_reg(regs, rest[0])
            if b.kind != kind:
                raise Gap("floating operand width mismatch")
            operands.append(b.text)
        name = op.capitalize()
        lower.fp_ops.add((kind, name))
        expression = f"NativeFloat.{name}({', '.join(operands)})"
    lower.locals += 1
    local = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"var {local} = {expression};")
    regs[reg_key(dest)] = Value(kind, local, width, cleared_upper_lane=dest.startswith("s"))
    lower.features.add("scalar-" + op)
    return True


def float_helper(kind, name):
    """Emit only required NativeFloat overloads, each behind the existing rounding barrier."""
    if name == "UlongToSingle":
        # Below 2**53 the double is exact, so the float conversion rounds once. Above it,
        # keep 53 bits and fold the dropped low bits into a sticky bit (round to odd):
        # the double is then exact too and still tells the float rounding about them.
        return [
            "internal static float UlongToSingle(ulong x)",
            "{",
            "    if (x < 0x20000000000000UL) return (float)(double)(long)x;",
            "    return (float)((double)(long)((x >> 11) | ((x & 0x7ffUL) != 0 ? 1UL : 0UL)) * 2048.0);",
            "}",
        ]
    if name.startswith("To"):
        word = name[2:].lower()
        limit = 1 << ((32 if "int" in word else 64) - int(not word.startswith("u")))
        low = "0" if word.startswith("u") else f"-{limit}.0"
        return [
            f"internal static {word} {name}(double x)",
            "{",
            "    if (double.IsNaN(x)) return 0;",
            f"    if (x <= {low}) return {word}.MinValue;",
            f"    if (x >= {limit}.0) return {word}.MaxValue;",
            f"    return ({word})x;",
            "}",
        ]
    single = kind == "float"
    bits = "SingleToInt32Bits" if single else "DoubleToInt64Bits"
    value = "Int32BitsToSingle" if single else "Int64BitsToDouble"
    math = "System.MathF" if single else "System.Math"
    quiet = "0x400000" if single else "0x8000000000000L"
    default = "0x7fc00000" if single else "0x7ff8000000000000L"
    signed = "int" if single else "long"
    op = name.lower()
    if op not in _UNARY | _BINARY | set(_ARITHMETIC) and name not in ("Narrow", "Widen"):
        raise ValueError(f"Unknown NativeFloat helper: {name}")
    result = {"Narrow": "float", "Widen": "double"}.get(name, kind)
    params = f"{kind} x" + (f", {kind} y" if op in _BINARY or op in _ARITHMETIC else "")
    lines = [f"internal static {result} {name}({params})", "{",
             f"    var a = System.BitConverter.{bits}(x);"]
    convert = f"System.BitConverter.{value}"
    if op in ("fabs", "fneg"):
        mask = f"& {signed}.MaxValue" if op == "fabs" else f"^ {signed}.MinValue"
        lines.append(f"    return {convert}(a {mask});")
    elif name in ("Widen", "Narrow"):
        # Preserve sign and the most significant payload bits, quieting sNaN.
        if single:
            nan = "Int64BitsToDouble(((long)(a & int.MinValue) << 32) | ((long)(a & 0x7fffff) << 29) | 0x7ff8000000000000L)"
        else:
            nan = "Int32BitsToSingle((int)((a >> 32) & int.MinValue) | (int)((a >> 29) & 0x7fffff) | 0x7fc00000)"
        lines += [f"    if ({kind}.IsNaN(x)) return System.BitConverter.{nan};", f"    return ({result})x;"]
    elif op in _UNARY:
        lines.append(f"    if ({kind}.IsNaN(x)) return {convert}(a | {quiet});")
        if op == "fsqrt":
            lines.append(f"    if (x < 0) return {convert}({default});")
        function = {"fsqrt": "Sqrt", "frintm": "Floor", "frintp": "Ceiling"}[op]
        lines.append(f"    return {math}.{function}(x);")
    else:
        lines += [f"    var b = System.BitConverter.{bits}(y);",
                  f"    bool nx = {kind}.IsNaN(x), ny = {kind}.IsNaN(y);"]
        # ARM gives a signaling NaN priority over a quiet NaN, then picks
        # the first operand. Numeric min/max ignore only a lone quiet NaN.
        if op.endswith("nm"):
            lines += [f"    if (nx && !ny && (a & {quiet}) != 0) return y;",
                      f"    if (ny && !nx && (b & {quiet}) != 0) return x;"]
        lines += ["    if (nx || ny)", "    {",
                  f"        var nan = (nx && ((a & {quiet}) == 0 || !ny || (b & {quiet}) != 0) ? a : b) | {quiet};"]
        mask = {"fabd": f" & {signed}.MaxValue", "fnmul": f" ^ {signed}.MinValue"}.get(op, "")
        lines += [f"        return {convert}(nan{mask});", "    }"]
        if op in _ARITHMETIC or op in ("fabd", "fnmul"):
            symbol = _ARITHMETIC.get(op, "-" if op == "fabd" else "*")
            lines += [f"    var z = x {symbol} y;",
                      f"    return {convert}(({kind}.IsNaN(z) ? {default} : System.BitConverter.{bits}(z)){mask});"]
        else:
            order, sign = ("<", "|") if op.startswith("fmin") else (">", "&")
            lines += [f"    if (x == y) return {convert}(a {sign} b);", f"    return x {order} y ? x : y;"]
    return lines + ["}"]
