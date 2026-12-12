"""Read a little-endian prefix of a single registered integer field."""

from .lowering import Value, reg_key, reg_width

_INTEGRAL = frozenset({"byte", "sbyte", "short", "ushort", "char", "int", "uint", "long", "ulong"})
_PREFIX = {
    1: ("byte", "sbyte"), 2: ("ushort", "short"), 4: ("uint", "int"),
}


def field_prefix(lower, op, reg, kind, target, regs, lines, width):
    if not op.startswith("ld") or kind not in _INTEGRAL or reg[0] not in "wx" or width not in _PREFIX:
        return False
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    signed = op.startswith("ldrs")
    result_width = reg_width(reg)
    result_kind = ("int" if result_width == 32 else "long") if signed else "uint"
    lines.append(f"var {name} = ({result_kind})(({_PREFIX[width][signed]})({target}));")
    regs[reg_key(reg)] = Value(result_kind, name, result_width)
    lower.features.add("integer-field-prefix")
    return True
