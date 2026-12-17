"""Proofs for distinct GP values on forward edges."""

from .layout import ClosedReference, Gap
from .loop_values import common_class
from .lowering import Value, integer
from .reference_projection import definition
from .registered_fields import reference_ancestry


def common_reference(layout, a, b):
    if a == b:
        return a
    if "object" in (a, b):
        return "object"
    base = common_class(layout, a, b)
    if base is not None:
        return base
    if not all(isinstance(k, (int, ClosedReference)) for k in (a, b)) or not hasattr(layout, "signature_registration"):
        return None

    def interfaces(kind):
        if layout.types[definition(kind)]["flags"] & 0x20:
            yield kind
        for owner in (kind, *(parent for _, parent in reference_ancestry(layout, kind))):
            if layout.types[definition(owner)].get("interfacesCount"):
                yield from layout.signature_registration.interfaces(owner)

    shared = set(interfaces(a)).intersection(interfaces(b))
    return next(iter(shared)) if len(shared) == 1 else None


def reference_phi(lower, a, b, name):
    """Null needs no cast. Both other inputs must project to the same declaration."""
    layout = lower.layout
    if any(v.defined_low or v.high_unknown or not v.text or v.width != 64 for v in (a, b)):
        return None
    if not layout.is_ref(a.kind) and not layout.is_ref(b.kind):
        return None
    for v in (a, b):
        if not layout.is_ref(v.kind) and v != integer(0, 64):
            return None
        if v.literal_slot is not None and v.kind != "string":
            return None
    null_a = a.known_null or a.immediate == 0
    null_b = b.known_null or b.immediate == 0
    try:
        if null_a and layout.is_ref(b.kind):
            kind = b.kind
        elif null_b:
            kind = a.kind
        else:
            kind = common_reference(layout, a.kind, b.kind)
        if kind is None:
            return None
        left = "null" if null_a else lower.convert(a, kind)
        right = "null" if null_b else lower.convert(b, kind)
    except Gap:
        return None
    # Even equal literal text from two native slots does not establish
    # reference identity. As for CSEL, only copies of this local may alias it.
    literal = any(v.literal_slot is not None for v in (a, b))
    nonnull = all(v.receiver or v.nonnull for v in (a, b)) and not (null_a or null_b)
    return Value(kind, name, 64, nonnull=nonnull, known_null=null_a and null_b,
                 literal_slot=-(lower.locals + 1) if literal else None), left, right
