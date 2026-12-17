"""Weaker loop input proposals. Only the next complete walk can use them."""

from dataclasses import replace

from .layout import ClosedReference, Gap
from .lowering import Value, read_reg, unsigned


def symbolic_address(value, frame):
    """Keep only addresses whose identity can be checked without a numeric phi."""
    from .address_arguments import StackAddress
    from .lowering import ManagedAddress

    if value.width != 64 or value.high_unknown or value.defined_low:
        return False
    if isinstance(value.kind, StackAddress):
        return value.kind.epoch == frame.stack_epoch and frame.sp <= value.kind.offset < 0
    if isinstance(value.kind, ManagedAddress):
        return value.kind.field_origin is None and value.text.startswith("@") and value.text[1:].isidentifier()
    return (not value.text and value.address is not None
            and value.kind in ("literal-address", "method-spec", "metadata-slot", "metadata-class"))


def common_class(layout, left, right):
    """Use the nearest equal registered class including closed arguments."""
    from .registered_fields import reference_ancestry

    if not all(isinstance(kind, (int, ClosedReference)) and layout.is_ref(kind)
               for kind in (left, right)) or not hasattr(layout, "signature_registration"):
        return None
    ancestors = {right, *(base for _, base in reference_ancestry(layout, right))}
    if left in ancestors:
        return left
    return next((base for _, base in reference_ancestry(layout, left) if base in ancestors), None)


def zero_entry(lower, head, key, value):
    """Try a nullable reference only on a fresh walk from a full X zero."""
    if (value is None or not key.startswith("g") or value.kind != "ulong" or value.width != 64
            or value.immediate != 0 or value.high_unknown or value.defined_low):
        return value
    kinds = {action[1] for at, register, action in lower.loop_register_facts
             if at == head and register == key and isinstance(action, tuple) and action[0] == "reference"}
    if len(kinds) == 1:
        kind = kinds.pop()
        if lower.layout.is_ref(kind):
            lower.features.add("nullable-loop-reference")
            # The initializer is null, the local itself need not stay null.
            return Value(kind, "null", 64)
    return value


def suggest_reference(lower, local, kind):
    """A consumer suggests a type. It cannot authorize a cast on this walk."""
    if local.kind == "ulong" and local.width == 64 and lower.layout.is_ref(kind):
        origin = getattr(lower, "loop_zero_inputs", {}).get(local.text)
        if origin:
            lower.loop_register_candidates.add((*origin, ("reference", kind)))


def propose(lower, head, key, local, value):
    if not value:
        return
    suggest_reference(lower, local, value.kind)
    if (local.kind == "uint" and value.width == local.width == 32 and
            value.defined_low in (8, 16) and not value.aggregate_mask):
        lower.loop_register_candidates.add((head, key, ("low", value.defined_low)))
    if (local.kind == value.kind == "string" and local.width == value.width == 64
            and value.text and not value.defined_low and local.literal_slot != value.literal_slot):
        # A string accumulator may start as a literal. Subsequent values
        # have the same managed type but not the identity of that slot.
        lower.loop_register_candidates.add((head, key, "mixed-string"))
    if (local.literal_slot is not None or value.literal_slot is not None or local.width != 64
            or not lower.layout.is_ref(local.kind) or value.width != 64 or value.defined_low):
        return
    if value.kind != local.kind:
        base = common_class(lower.layout, local.kind, value.kind)
        if base is not None and base != local.kind:
            lower.loop_register_candidates.add((head, key, ("base", base)))
    if local.nonnull and not (value.nonnull or value.receiver):
        lower.loop_register_candidates.add((head, key, "nullable"))


def widen_reference(lower, head, key, value):
    if value.kind == "string" and (head, key, "mixed-string") in lower.loop_register_facts:
        # Use the same fresh, negative identity as a conditional string.
        # A different literal or another local cannot prove reference equality.
        lower.features.add("loop-string-phi")
        return replace(value, literal_slot=-(lower.locals + 1), nonnull=False)
    for at, register, proposal in lower.loop_register_facts:
        if at == head and register == key and isinstance(proposal, tuple) and proposal[0] == "base":
            base = common_class(lower.layout, value.kind, proposal[1])
            if base is None or value.literal_slot is not None:
                raise Gap("unstable loop-carried reference")
            value = replace(value, kind=base, text=lower.convert(value, base))
            lower.features.add("loop-reference-base")
    return value


def narrow_word(lower, head, key, value):
    bits = min([value.defined_low or 32, *(size for size in (8, 16)
                                        if (head, key, ("low", size)) in lower.loop_register_facts)])
    if bits == 32 or value.width != 32 or value.aggregate_mask or not key.startswith("g"):
        return None
    text = low_bits(value, bits)
    lower.features.add("loop-partial-word")
    # The local's numeric representation cannot prove any additional bits.
    return Value("uint", text, 32, defined_low=bits, high_unknown=True)


def low_bits(value, bits):
    if (not value or value.width != 32 or value.aggregate_mask or not value.covers((1 << bits) - 1)
            or value.kind not in ("bool", "byte", "sbyte", "short", "ushort", "char", "int", "uint")):
        raise Gap("unstable loop-carried register width")
    word = unsigned(replace(value, defined_low=0), 32)
    return f"({word} & {(1 << bits) - 1}u)"


def spill_bits(lower, local, value):
    """A private store can change banks but must define the entire same slot."""
    from .player_blocks_support import scalar_field_bitcast

    if not value or value.defined_low or value.width != local.width or value.high_unknown:
        return value
    if local.kind in ("float", "double") and value.kind in ("uint", "int", "ulong", "long"):
        return scalar_field_bitcast(lower, value, local.width // 8, True)
    if local.kind in ("uint", "ulong") and value.kind in ("float", "double"):
        return lower.bitcast(value, "w0" if local.width == 32 else "x0")
    return value


def scalar_lane(key, local, value):
    if local.kind == "float" and value and value.kind == "double" and not value.defined_low:
        # Discard D's upper word only where all reads are re-proven on S.
        return read_reg({key: value}, "s" + key[1:])
    return value
