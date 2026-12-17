"""Read little-endian slices of a single registered integer field."""

from .layout import WIDTH
from .lowering import Value, reg_key, reg_width

_INTEGRAL = frozenset({"byte", "sbyte", "short", "ushort", "char", "int", "uint", "long", "ulong"})
_PREFIX = {
    1: ("byte", "sbyte"), 2: ("ushort", "short"), 4: ("uint", "int"),
}


def interior_integer_load(lower, op, reg, receiver, offset, width, regs, lines):
    """Only an unambiguous, complete integer slot can supply an interior slice."""
    from .packed_fields import instance_leaves

    layout = lower.layout
    if (not op.startswith("ld") or reg[0] not in "wx" or width not in _PREFIX
            or not (receiver.receiver or receiver.nonnull) or not hasattr(layout, "size_ptrs")):
        return False
    fields = layout.field_map(receiver.kind)
    start = max((at for at in fields if at <= offset), default=None)
    field = fields.get(start)
    if field is None or start == offset:
        return False
    enum = isinstance(field.kind, int) and layout.bits[field.kind] & 2
    kind = layout.scalar(field.kind) if enum else field.kind
    if kind not in _INTEGRAL or offset + width > start + WIDTH[kind]:
        return False
    leaves = instance_leaves(layout, receiver.kind, start, start + WIDTH[kind])
    if len(leaves) != 1 or leaves[0].path != (field,):
        return False
    target = f"((ulong)({leaves[0].access(receiver.text)}) >> {8 * (offset - start)})"
    if not field_prefix(lower, op, reg, kind, target, regs, lines, width):
        return False
    lower.fields.add(field)
    lower.features.update(("field-read", "integer-field-slice"))
    return True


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
