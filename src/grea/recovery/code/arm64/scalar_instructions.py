"""Exact word operations for the scalar ARM64 lowerer."""

from dataclasses import replace
import re

from .layout import Gap
from .lowering import Value, integer, operand, read_reg, reg_width, unsigned


def masked_register(regs, reg, width, mask):
    """Read only the bits which reach the result."""
    if not mask:
        return integer(0, width).text
    # A W read can observe the low half even when an incoming X has
    # unspecified high bits. Preserve the original operation's result width.
    source = "w" + reg[1:] if width == 64 and mask <= 0xffffffff else reg
    value = read_reg(regs, source)
    if value.defined_low and not value.covers(mask):
        raise Gap("unspecified argument extension")
    return unsigned(replace(value, defined_low=0), width)


def shift_count(regs, reg, width):
    """LSLV, LSRV, ASRV and RORV consume only five or six low bits."""
    mask = width - 1
    text = masked_register(regs, "w" + reg[1:], 32, mask)
    return Value("uint", f"({text} & {mask}u)", 32)


def partial_word(op, left, right, width):
    """Compute a representative word without claiming its unspecified bits.

    None of these operations carries information from high bits to low bits.
    An AND with a bounded mask can additionally prove all upper bits zero.
    """
    from .player_blocks_support import scalar_is_one_bit

    low = min(left.defined_low or width, right.defined_low or width)
    if op == "and" and any(scalar_is_one_bit(v) or v.immediate is not None and v.immediate < 1 << low
                           for v in (left, right)):
        low = width
    a, b = (unsigned(replace(v, defined_low=0), width) for v in (left, right))
    symbol = {"add": "+", "sub": "-", "mul": "*", "and": "&", "orr": "|", "eor": "^", "bic": "& ~", "orn": "| ~"}[op]
    text = f"({a} {symbol} {b})"
    # A canonical boolean byte stays canonical under boolean logic, even
    # though a subsequent full-register comparison still needs an extension.
    canonical = [v.kind == "bool" or scalar_is_one_bit(v) or low == 8 and v.boolean_bytes & 1
                 for v in (left, right)]
    if low >= 8 and (op == "and" and any(canonical) or op == "bic" and canonical[0]
                     or op in ("orr", "eor") and all(canonical)):
        return Value("bool", f"(({text} & 1u) != 0)", width, defined_low=low if low < width else 0)
    return Value("uint" if width == 32 else "ulong", text, width, defined_low=low if low < width else 0)


def masked_immediate(op, args, regs):
    """A narrow mask or sufficiently large left shift ignores incoming X high bits."""
    if (op == "lsr" and len(args) == 3 and args[0].startswith("x") and args[1].startswith("x")
            and args[2].startswith("#") and (value := read_reg(regs, args[1])).aggregate_mask):
        amount = int(args[2][1:], 0)
        if 0 < amount < 64 and value.covers(((1 << 64) - 1) ^ ((1 << amount) - 1)):
            return Value("ulong", f"({value.text} >> {amount})", 64)
    if len(args) != 3 or op not in ("and", "orr", "lsl") or not args[2].startswith("#"):
        return None
    dest, source, immediate = args
    if not dest.startswith("x") or not source.startswith("x"):
        return None
    number = int(immediate[1:], 0)
    if op == "lsl" and 32 <= number < 64:
        result = shifted_register(regs, source, "lsl " + immediate, 64)
        length = regs.get("g" + source[1:])
        if number == 32 and length and length.length_of:
            return replace(result, length_tail=(length.length_of, 0, 32))
        return result
    if op == "orr" and 0xffffffff00000000 <= number < 1 << 64:
        text = masked_register(regs, source, 64, number ^ 0xffffffffffffffff)
        return Value("ulong", f"({text} | {number}UL)", 64)
    if op == "and" and 0 < number <= 0xffffffff:
        value = read_reg(regs, "w" + source[1:])
        # AND preserves each canonical byte independently. A canonical low
        # byte says nothing about adjacent fields or the rest of the word.
        booleans = value.boolean_bytes | int(value.kind == "bool")
        if value.defined_low and not value.covers(number):
            # The X mask discards the high word but may leave unspecified
            # bits within W. A later narrow consumer can still use its prefix.
            bits = unsigned(replace(value, defined_low=0), 64)
            return Value("ulong", f"({bits} & {number}UL)", 64, defined_low=value.defined_low,
                         boolean_bytes=booleans, aggregate_mask=value.aggregate_mask)
        text = masked_register(regs, source, 64, number)
        return Value("ulong", f"({text} & {number}UL)", 64, one_bit=number == 1, ext32=True, boolean_bytes=booleans,
                     word_max=number if number < 1 << 31 else None)
    return None


def shifted_register(regs, reg, shift, width):
    match = re.fullmatch(r"(lsl|lsr|asr|ror) #(0x[0-9a-f]+|\d+)", shift)
    if not match:
        return None
    direction, amount = match[1], int(match[2], 0)
    if reg[0] != ("w" if width == 32 else "x") or not 0 <= amount < width:
        raise Gap("invalid shifted register operand")
    if direction == "lsl" and amount:
        word = masked_register(regs, reg, width, (1 << (width - amount)) - 1)
        return Value("uint" if width == 32 else "ulong", f"({word} << {amount})", width)
    value = read_reg(regs, reg)
    word = unsigned(value, width)
    kind = "uint" if width == 32 else "ulong"
    if amount == 0:
        return Value(kind, word, width, immediate=value.immediate)
    if direction == "asr":
        signed = "int" if width == 32 else "long"
        text = f"({kind})(({signed})({word}) >> {amount})"
    elif direction == "ror":
        text = f"(({word} >> {amount}) | ({word} << {width - amount}))"
    else:
        symbol = "<<" if direction == "lsl" else ">>"
        text = f"({word} {symbol} {amount})"
    return Value(kind, text, width)


def wide_product(op, args, regs):
    high = op.endswith("h")
    add = op.endswith("addl")
    if (len(args) != (4 if add else 3) or not args[0].startswith("x")
            or any(r[0] != ("x" if high else "w") for r in args[1:3])
            or add and args[3][0] != "x"):
        raise Gap("invalid wide multiply operands")
    signed = op.startswith("s")
    a, b = (unsigned(read_reg(regs, r), 64 if high else 32) for r in args[1:3])
    if not high:
        cast = "(long)(int)" if signed else "(ulong)"
        product = f"(ulong)({cast}({a}) * {cast}({b}))"
        if add:
            product = f"({product} + ({unsigned(read_reg(regs, args[3]), 64)}))"
        return Value("ulong", product, 64)
    # Base 2^32 limbs. Each mixed product plus the preceding carry fits
    # in 64 bits. Correct the unsigned high half for each negative factor.
    al, bl = f"((ulong)(uint)({a}))", f"((ulong)(uint)({b}))"
    ah, bh = f"(({a}) >> 32)", f"(({b}) >> 32)"
    mid = f"({ah} * {bl} + (({al} * {bl}) >> 32))"
    text = f"{ah} * {bh} + ({mid} >> 32) + (({al} * {bh} + (uint){mid}) >> 32)"
    if signed:
        text += f" - ((({a}) >> 63) * ({b})) - ((({b}) >> 63) * ({a}))"
    return Value("ulong", f"({text})", 64)


def reverse_halfword(args, following, regs):
    """REV Wt,Ws then LSR Wd,Wt,#16 discards all input bits above bit 15."""
    _, op, text = following
    if op != "lsr" or len(args) != 2 or not all(re.fullmatch(r"w\d+", r) for r in args):
        return None
    match = re.fullmatch(r"(w\d+), (w\d+), #(?:16|0x10)", text)
    if not match or match[2] != args[0] or read_reg(regs, args[1]).defined_low != 16:
        return None
    word = masked_register(regs, args[1], 32, 0xffff)
    return match[1], Value("uint", f"((({word} & 255u) << 8) | (({word} >> 8) & 255u))", 32)


def scalar_word_result(op, args, regs):
    """Return a typed result, leaving the caller to bind the destination."""
    if op in ("smull", "umull", "smaddl", "umaddl", "smulh", "umulh") and args[0].startswith("x"):
        return wide_product(op, args, regs), op
    if op not in {"bfi", "bfxil", "ubfx", "sbfx", "sbfiz", "ubfiz", "extr", "rev", "rev16", "rev32", "mvn", "neg",
                  "bic", "orn", "eon", "ror", "madd", "msub", "udiv", "sdiv"}:
        return None
    dest = args[0]
    if not re.fullmatch(r"[wx](?:\d+|zr)", dest):
        return None
    width = reg_width(dest)
    kind = "uint" if width == 32 else "ulong"
    signed = "int" if width == 32 else "long"
    full = (1 << width) - 1
    feature = op
    if op == "extr" and len(args) == 4 and args[3].startswith("#"):
        shift = int(args[3][1:], 0)
        if not 0 <= shift < width:
            raise Gap("invalid extract shift")
        low = masked_register(regs, args[2], width, full << shift & full)
        text = f"(({low}) >> {shift})"
        if shift:
            high = masked_register(regs, args[1], width, (1 << shift) - 1)
            text = f"({text} | (({high}) << {width - shift}))"
    elif op in ("bfi", "bfxil", "ubfx", "sbfx", "ubfiz", "sbfiz") and len(args) == 4 and all(x.startswith("#") for x in args[2:]):
        start, count = (int(x[1:], 0) for x in args[2:])
        if not (0 <= start < width and 1 <= count <= width - start):
            raise Gap("invalid bitfield range")
        low = (1 << count) - 1
        insert = op in ("bfi", "ubfiz", "sbfiz")
        at = start if insert else 0
        source_shift = 0 if insert else start
        field = masked_register(regs, args[1], width, low << source_shift)
        part = f"((({field}) >> {source_shift}) & {integer(low, width).text})"
        if op == "ubfx":
            return Value(kind, part, width, one_bit=count == 1, word_max=low if count <= 31 else None), feature
        if op in ("sbfx", "sbfiz"):
            # Move the field sign bit to the top, then arithmetic-shift back.
            text = f"({kind})(({signed})({part} << {width - count}) >> {width - count - at})"
        elif op == "ubfiz":
            text = f"({part} << {at})" if at else part
        else:
            keep = full ^ (low << at)
            old = masked_register(regs, dest, width, keep)
            text = f"((({old}) & {integer(keep, width).text}) | ({part} << {at}))"
    elif op in ("rev", "rev16", "rev32") and len(args) == 2:
        group = {"rev": width, "rev16": 16, "rev32": 32}[op]
        source = unsigned(read_reg(regs, args[1]), width)
        terms = []
        for byte in range(width // 8):
            within = byte % (group // 8)
            target = byte + group // 8 - 1 - 2 * within
            terms.append(f"(((({source}) >> {8 * byte}) & {integer(255, width).text}) << {8 * target})")
        text = "(" + " | ".join(terms) + ")"
    elif op in ("mvn", "neg", "bic", "orn", "eon", "ror", "madd", "msub", "udiv", "sdiv"):
        arity = 2 if op in ("mvn", "neg") else 4 if op in ("madd", "msub") else 3
        if len(args) not in (arity, arity + 1):
            return None
        if len(args) == arity + 1 and op not in ("mvn", "neg", "bic", "orn", "eon"):
            return None
        if op in ("mvn", "bic", "orn") and len(args) == arity:
            right = read_reg(regs, args[-1])
            left = integer(-1, width) if op == "mvn" else read_reg(regs, args[1])
            if left.defined_low or right.defined_low:
                return partial_word("bic" if op == "mvn" else op, left, right, width), feature
        values = []
        for i, arg in enumerate(args[1:arity], 1):
            if not (re.fullmatch(dest[0] + r"(?:\d+|zr)", arg) or op == "ror" and i == 2 and arg.startswith("#")):
                return None
            if op == "ror" and i == 2 and not arg.startswith("#"):
                values.append(shift_count(regs, arg, width).text)
                continue
            value = (shifted_register(regs, arg, args[-1], width)
                     if len(args) > arity and i == arity - 1 else operand(regs, arg, width))
            if value is None:
                return None
            values.append(unsigned(value, width))
        a, *rest = values
        b = rest[0] if rest else None
        if op == "mvn":
            text = f"~({a})"
        elif op == "neg":
            text = f"({integer(0, width).text} - ({a}))"
        elif op in ("bic", "orn", "eon"):
            symbol = {"bic": "&", "orn": "|", "eon": "^"}[op]
            text = f"(({a}) {symbol} ~({b}))"
            if op == "bic":
                from .player_blocks_support import scalar_is_one_bit

                if scalar_is_one_bit(read_reg(regs, args[1])):
                    return Value(kind, text, width, one_bit=True), feature
        elif op == "ror":
            text = f"((({a}) >> (int)({b})) | (({a}) << -(int)({b})))"
        elif op in ("madd", "msub"):
            c = rest[1]
            text = f"(({c}) {'+' if op == 'madd' else '-'} (({a}) * ({b})))"
        elif op == "udiv":
            zero = integer(0, width).text
            text = f"(({b}) == {zero} ? {zero} : ({a}) / ({b}))"
        else:
            a, b = f"(({signed})({a}))", f"(({signed})({b}))"
            text = f"({kind})({b} == 0 ? 0 : {b} == -1 && {a} == {signed}.MinValue ? {a} : {a} / {b})"
    else:
        return None
    return Value(kind, text, width), feature


def conditional_word(op, args, regs, test):
    """Select the unchanged first word or apply the alias's operation."""
    dest, first = args[:2]
    width = reg_width(dest)
    kind = "uint" if width == 32 else "ulong"
    zero, one = (integer(i, width).text for i in (0, 1))
    if op == "csetm":
        return Value(kind, f"({test} ? {integer(-1, width).text} : {zero})", width)
    operand_value = read_reg(regs, first)
    first = unsigned(operand_value, width)
    if op in ("cinc", "cneg", "cinv"):
        changed = first
    else:
        changed = unsigned(read_reg(regs, args[2]), width)
    changed = {"inc": f"({changed} + {one})", "neg": f"({zero} - {changed})",
               "inv": f"~({changed})"}[op[-3:]]
    yes, no = (changed, first) if len(args) == 3 else (first, changed)
    small = (op == "cinc" and width == 64 and operand_value.immediate is not None
             and operand_value.immediate < 0xffffffff)
    return Value(kind, f"({test} ? {yes} : {no})", width, ext32=small, induced_index=small)


def arithmetic_operand(regs, text, modifier, width):
    """The add/sub family has distinct immediate, shifted and extended encodings."""
    from .player_blocks_support import scalar_extension

    if text.startswith("#"):
        if modifier not in ("lsl #12", "lsl #0xc") or not 0 <= int(text[1:], 0) < 4096:
            raise Gap("invalid shifted arithmetic immediate")
        return integer(int(text[1:], 0) << 12, width)
    shifted = shifted_register(regs, text, modifier, width)
    if shifted is not None:
        return shifted
    extended = scalar_extension(regs, text, modifier, width)
    if width == 64 and modifier == "uxtw":
        extended = replace(extended, length_of=read_reg(regs, text).length_of)
    return extended


def conditional_compare(op, args, regs, flags, layout):
    from .player_blocks_support import scalar_condition

    if flags is None:
        raise Gap("unbound conditional comparison flags")
    left, right, fallback, cond = args
    a = read_reg(regs, left)
    b = operand(regs, right, a.width)
    nzcv = int(fallback[1:], 0)
    if (not 0 <= nzcv < 16 or b.width != a.width
            or (op == "fccmp") != (a.kind in ("float", "double"))):
        raise Gap("invalid conditional comparison operands")
    # A conditional result cannot prove a simple bound or a non-null branch.
    return a, b, a.width, scalar_condition(flags, cond, layout), nzcv


def constant_condition(nzcv, cond):
    n, z, c, v = (bool(nzcv & mask) for mask in (8, 4, 2, 1))
    return {
        "eq": z, "ne": not z, "mi": n, "pl": not n, "vs": v, "vc": not v,
        "hs": c, "cs": c, "lo": not c, "cc": not c, "hi": c and not z, "ls": not c or z,
        "ge": n == v, "lt": n != v, "gt": not z and n == v, "le": z or n != v,
        "al": True, "nv": True,
    }[cond]


def flag_arithmetic(op, args, regs):
    """Compute wrapping ADD/SUB and retain their exact condition inputs."""
    if op == "negs":
        op, args = "subs", [args[0], args[0][0] + "zr", *args[1:]]
    if op not in ("adds", "subs", "cmn"):
        return None
    operands = args if op == "cmn" else args[1:]
    if len(operands) not in (2, 3) or not re.fullmatch(r"[wx](?:\d+|zr)", operands[0]):
        return None
    width = reg_width(operands[0])
    if op != "cmn" and (not re.fullmatch(r"[wx](?:\d+|zr)", args[0]) or reg_width(args[0]) != width):
        return None
    left = read_reg(regs, operands[0])
    right = (operand(regs, operands[1], width) if len(operands) == 2
             else arithmetic_operand(regs, operands[1], operands[2], width))
    if right is None:
        return None
    a, b = unsigned(left, width), unsigned(right, width)
    add = op != "subs"
    result = Value("uint" if width == 32 else "ulong", f"(({a}) {'+' if add else '-'} ({b}))", width)
    return result, (left, right, width, "add-flags" if add else "sub-flags")


def integer_condition(flags, cond):
    """Compute N/Z/C/V from fixed-width integer addition or subtraction."""
    left, right, width, op = flags
    cond = {"hs": "cs", "lo": "cc"}.get(cond, cond)
    a, b = unsigned(left, width), unsigned(right, width)
    add = op == "add-flags"
    result = f"unchecked(({a}) {'+' if add else '-'} ({b}))"
    sign = integer(1 << (width - 1), width).text
    negative = f"(({result} & {sign}) != 0)"
    zero = f"({result} == 0)"
    carry = f"({result} < ({a}))" if add else f"(({a}) >= ({b}))"
    overflow = f"(({'~' if add else ''}(({a}) ^ ({b})) & (({a}) ^ {result}) & {sign}) != 0)"
    return {
        "eq": zero, "ne": f"!{zero}", "mi": negative, "pl": f"!{negative}",
        "cs": carry, "cc": f"!{carry}", "vs": overflow, "vc": f"!{overflow}",
        "hi": f"({carry} && !{zero})", "ls": f"(!{carry} || {zero})",
        "ge": f"({negative} == {overflow})", "lt": f"({negative} != {overflow})",
        "gt": f"(!{zero} && {negative} == {overflow})", "le": f"({zero} || {negative} != {overflow})",
        "al": "true", "nv": "true",
    }.get(cond)
