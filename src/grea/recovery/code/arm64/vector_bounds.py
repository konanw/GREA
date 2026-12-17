"""Unsigned upper bounds for the W1 consumed by v29 Array::New."""

from dataclasses import replace

INT_MAX = 0x7fffffff


def bound(value):
    """Only consider a fully defined low word. An X extension alone proves no sign."""
    if value.defined_low or value.receiver or value.width not in (32, 64):
        return None
    if value.immediate is not None:
        return value.immediate & 0xffffffff
    if value.word_max is not None:
        return value.word_max
    if value.length_of or value.at_most_length or value.below:
        return INT_MAX
    if value.one_bit or value.kind == "bool":
        return 1
    if value.kind in ("byte", "ushort", "char"):
        return 255 if value.kind == "byte" else 65535
    return value.max_unsigned


def compared_bound(flags, condition, taken):
    """Return the exact compared snapshot and its inclusive bound on one edge."""
    if not flags or len(flags) != 3 or flags[2] != 32:
        return None, None
    value, limit, _ = flags
    if value.kind not in ("int", "uint", "byte", "ushort", "char") or value.defined_low or limit.immediate is None:
        return None, None
    n = limit.immediate
    if not taken:
        condition = {"lt": "ge", "le": "gt", "hi": "ls", "hs": "lo", "cs": "lo",
                     "ne": "eq", "mi": "pl"}.get(condition)
    if condition in ("gt", "ge") and 0 <= n <= INT_MAX or condition == "pl" and n == 0:
        return value, INT_MAX
    if condition in ("eq", "ls") and 0 <= n <= INT_MAX:
        return value, n
    if condition in ("lo", "cc") and 1 <= n <= INT_MAX + 1:
        return value, n - 1
    return None, None


def refine(op, args, flags, taken, fallthrough):
    if op in ("tbz", "tbnz") and args[0].startswith("w") and int(args[1][1:], 0) == 31:
        regs = taken if op == "tbz" else fallthrough
        key = "g" + args[0][1:]
        value = regs.get(key)
        if value and value.kind in ("int", "uint") and not value.defined_low and value.width == 32:
            regs[key] = with_bound(value, INT_MAX)
    elif op in ("cbz", "cbnz") and args[0].startswith("x"):
        regs = taken if op == "cbz" else fallthrough
        key = "g" + args[0][1:]
        value = regs.get(key)
        if (value and value.kind in ("long", "ulong") and value.width == 64
                and not value.defined_low and not value.high_unknown):
            regs[key] = with_bound(value, 0)
    elif op.startswith("b."):
        for edge, regs in ((True, taken), (False, fallthrough)):
            source, maximum = compared_bound(flags, op[2:], edge)
            if source is not None:
                for key, value in regs.items():
                    if value is source:
                        regs[key] = with_bound(value, maximum)


def with_bound(value, maximum):
    current = bound(value)
    if maximum is None or maximum > INT_MAX or current is not None and current <= maximum:
        return value
    return replace(value, word_max=maximum)


def merged_bound(left, right, flags=None, condition=None):
    bounds = []
    for taken, value in ((True, left), (False, right)):
        source, maximum = compared_bound(flags, condition, taken)
        if value is source:
            value = with_bound(value, maximum)
        n = bound(value)
        if n is None or n > INT_MAX:
            return None
        bounds.append(n)
    return max(bounds)


def arithmetic_bound(op, left, right, width):
    if op == "and" and right.immediate is not None:
        return right.immediate & 0xffffffff
    if width != 32:
        return None
    a, b = bound(left), bound(right)
    if op == "lsr" and right.immediate is not None and 0 < b < 32:
        return (a if a is not None else 0xffffffff) >> b
    if a is None or b is None:
        return None
    if op == "add":
        return a + b
    if op == "mul":
        return a * b
    if op == "lsl" and b < 32:
        return a << b
    if op == "asr" and a <= INT_MAX and right.immediate is not None and b < 32:
        return a >> b
    return None
