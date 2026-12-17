"""Recognize a private IL2CPP enum box at a direct core-library call."""

from .address_arguments import StackAddress
from .layout import Gap, WIDTH
from .open_closure import Boundary


def enum_signature(layout, method, address, slot):
    from .runtime_boxing import box_payload

    owner = method["declaringType"]
    if (layout.names[owner] != ("System", "Enum") or layout.assembly[owner] != "mscorlib"
            or not layout.is_ref(owner) or method["flags"] & 0x410
            or method["genericContainerIndex"] >= 0 or layout.types[owner]["genericContainerIndex"] >= 0
            or layout.method_address(method) != address or address not in layout.elf.extents):
        return None
    expected = {"ToString": ("string", ()), "CompareTo": ("int", ("object",)), "Equals": ("bool", ("object",))}
    result = layout.signature_kind(method["returnTypeIndex"])
    parameters = tuple(k for k, _ in layout.parameters(method, layout.signature_kind))
    if expected.get(method["name"]) != (result, parameters):
        return None
    layout.elf.offset(address, 4, executable=True)
    actual, tag, index = layout.globals.direct_slot(slot)
    if tag != 1 or actual != slot:
        return None
    kind, scalar = box_payload(layout, index)
    if (not isinstance(kind, int) or layout.bits[kind] & 3 != 3
            or layout.types[kind]["parentTypeIndex"] < 0
            or layout.kind(layout.types[kind]["parentTypeIndex"]) != owner):
        return None
    return kind, result, tuple((k, f"arg{i}") for i, k in enumerate((scalar, *parameters)))


def emit_enum_receiver(lower, target, pc, address, regs, lines, frame):
    from .scalar_eh import check_escape

    source = regs.get("g0")
    if (frame is None or source is None or not isinstance(source.kind, StackAddress)
            or source.kind.epoch != frame.stack_epoch or source.width != 64
            or source.defined_low or source.high_unknown):
        return False
    at = source.kind.offset
    klass = frame.slots.get((at, 8))
    marker = frame.slots.get((at + 8, 8))
    if (at % 8 or at < frame.sp or not klass or klass.kind != "metadata-class"
            or klass.literal_slot is None or klass.literal_slot not in frame.initialized
            or not marker or marker.immediate != (1 << 64) - 1 or marker.defined_low or marker.high_unknown):
        return False
    signature = enum_signature(lower.layout, target, address, klass.literal_slot)
    if signature is None:
        return False
    kind, result, params = signature
    scalar = params[0][0]
    size = WIDTH[scalar]
    bits = frame.slots.get((at + 16, size))
    context = regs.get(f"g{len(params)}")
    if (klass.address != kind or at + 16 + size > 0 or bits is None or bits.kind not in WIDTH
            or bits.kind in ("float", "double", "object", "string") or bits.receiver
            or not bits.covers((1 << (8 * size)) - 1)
            or context is None or context.immediate != 0 or context.high_unknown or context.defined_low):
        return False
    if lower.receiver_forms.setdefault(pc, ("enum", kind)) != ("enum", kind):
        raise Gap("mixed direct receiver forms at one call site")
    check_escape(lower, pc, "stack enum call has a native exception landing pad")
    # Reconstruct a fresh receiver at the host from the exact enum identity
    # and underlying bits. Never publish the native stack address.
    boundary = Boundary(target["index"], stack_enum=kind)
    args = [lower.convert(bits, scalar)]
    args.extend(lower.call_arguments(params[1:], regs, 1, frame=frame, lines=lines))
    call = f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join(args)})"
    lower.call_result(result, call, regs, lines)
    for key in ((at, 8), (at + 8, 8), (at + 16, size)):
        del frame.slots[key]
    lower.types.add(kind)
    lower.open_specs[boundary] = result, params
    lower.call_bindings.append(dict(pc=pc, target=address, method=target["index"], metadataSlot=klass.literal_slot,
                                    dispatch="stack-enum", stackEnum=kind, stackOffset=at - frame.sp,
                                    openBoundary=boundary.key))
    lower.features.add("stack-enum-receiver")
    return True
