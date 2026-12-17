"""Pass a possibly null reference unchanged to a registered native instance entry."""

from .layout import Gap, WIDTH
from .open_closure import Boundary


def nullable_signature(layout, method, entry):
    """Keep the hidden context in a register and all inputs in ordinary ABI slots."""
    owner = method["declaringType"]
    if (method["flags"] & 0x410 or method["name"] in (".ctor", ".cctor")
            or method["genericContainerIndex"] >= 0 or layout.types[owner]["genericContainerIndex"] >= 0
            or layout.types[owner]["flags"] & 0x20 or not layout.is_ref(owner)
            or layout.method_address(method) != entry or entry not in layout.elf.extents):
        return None
    layout.elf.offset(entry, 4, executable=True)
    result = layout.signature_kind(method["returnTypeIndex"])
    kinds = (owner, *(kind for kind, _ in layout.parameters(method, layout.signature_kind)))
    if any(k not in WIDTH and not layout.is_ref(k) for k in kinds):
        return None
    if result != "void" and result not in WIDTH and not layout.is_ref(result):
        return None
    fp = sum(k in ("float", "double") for k in kinds)
    gp = len(kinds) - fp
    if gp >= 8 or fp > 8:
        return None
    return result, tuple((k, f"arg{i}") for i, k in enumerate(kinds)), gp


def emit_nullable_receiver(lower, target, pc, entry, regs, lines, frame):
    from .reference_projection import project_upcast
    from .scalar_eh import check_escape

    value = regs.get("g0")
    if (value is None or value.width != 64 or value.high_unknown or value.defined_low
            or value.receiver or value.nonnull or not value.text
            or not isinstance(value.kind, int) or not lower.layout.is_ref(value.kind)):
        return False
    signature = nullable_signature(lower.layout, target, entry)
    owner = target["declaringType"]
    if signature is None or value.kind != owner and not project_upcast(lower, value.kind, owner):
        return False
    result, params, gp = signature
    context = regs.get(f"g{gp}")
    if (context is None or context.immediate != 0 or context.high_unknown or context.defined_low):
        return False
    if lower.receiver_forms.setdefault(pc, "nullable") != "nullable":
        raise Gap("mixed direct receiver forms at one call site")
    check_escape(lower, pc, "nullable direct call has a native exception landing pad")
    boundary = Boundary(target["index"], nullable_receiver=True)
    args = lower.call_arguments(params, regs, frame=frame, lines=lines)
    call = f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join(args)})"
    lower.call_result(result, call, regs, lines)
    lower.open_specs[boundary] = result, params
    lower.call_bindings.append(dict(pc=pc, target=entry, method=target["index"],
                                    dispatch="open-nullable-receiver", openBoundary=boundary.key))
    lower.features.add("nullable-call-receiver")
    return True
