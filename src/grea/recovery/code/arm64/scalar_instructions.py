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
    if value.defined_low and mask.bit_length() > value.defined_low:
        raise Gap("unspecified argument extension")
    return unsigned(replace(value, defined_low=0), width)


def shifted_register(regs, reg, shift, width):
    match = re.fullmatch(r"(lsl|lsr|asr|ror) #(0x[0-9a-f]+|\d+)", shift)
    if not match:
        return None
    direction, amount = match[1], int(match[2], 0)
    if reg[0] != ("w" if width == 32 else "x") or not 0 <= amount < width:
        raise Gap("invalid shifted register operand")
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


def scalar_word_result(op, args, regs):
    """Return a typed result, leaving the caller to bind the destination."""
    if op not in {"bfi", "bfxil", "ubfx", "rev", "rev16", "rev32", "mvn", "neg",
                  "bic", "orn", "ror", "madd", "msub", "udiv", "sdiv"}:
        return None
    dest = args[0]
    if not re.fullmatch(r"[wx](?:\d+|zr)", dest):
        return None
    width = reg_width(dest)
    kind = "uint" if width == 32 else "ulong"
    signed = "int" if width == 32 else "long"
    full = (1 << width) - 1
    feature = op
    if op in ("bfi", "bfxil", "ubfx") and len(args) == 4 and all(x.startswith("#") for x in args[2:]):
        start, count = (int(x[1:], 0) for x in args[2:])
        if not (0 <= start < width and 1 <= count <= width - start):
            raise Gap("invalid bitfield range")
        low = (1 << count) - 1
        at = start if op == "bfi" else 0
        source_shift = 0 if op == "bfi" else start
        field = masked_register(regs, args[1], width, low << source_shift)
        part = f"((({field}) >> {source_shift}) & {integer(low, width).text})"
        if op == "ubfx":
            text = part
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
    elif op in ("mvn", "neg", "bic", "orn", "ror", "madd", "msub", "udiv", "sdiv"):
        arity = 2 if op in ("mvn", "neg") else 4 if op in ("madd", "msub") else 3
        if len(args) not in (arity, arity + 1):
            return None
        if len(args) == arity + 1 and op not in ("mvn", "neg", "bic", "orn"):
            return None
        values = []
        for i, arg in enumerate(args[1:arity], 1):
            if not (re.fullmatch(dest[0] + r"(?:\d+|zr)", arg) or op == "ror" and i == 2 and arg.startswith("#")):
                return None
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
        elif op in ("bic", "orn"):
            symbol = "&" if op == "bic" else "|"
            text = f"(({a}) {symbol} ~({b}))"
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
    first = unsigned(read_reg(regs, first), width)
    if op in ("cinc", "cneg", "cinv"):
        changed = first
    else:
        changed = unsigned(read_reg(regs, args[2]), width)
    changed = {"inc": f"({changed} + {one})", "neg": f"({zero} - {changed})",
               "inv": f"~({changed})"}[op[-3:]]
    yes, no = (changed, first) if len(args) == 3 else (first, changed)
    return Value(kind, f"({test} ? {yes} : {no})", width)


def flag_arithmetic(op, args, regs):
    """Compute wrapping ADD/SUB and retain their exact condition inputs."""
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
             else shifted_register(regs, operands[1], operands[2], width))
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
