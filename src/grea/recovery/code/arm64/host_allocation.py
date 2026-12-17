"""Bind a fresh engine object to a host constructor before it becomes observable."""

import re

from .layout import WIDTH


def engine_instance(layout, owner):
    """Only a concrete, non-finalizable chain ending at the registered engine root."""
    from .runtime_allocations import declared_methods

    seen = set()
    current = owner
    while isinstance(current, int) and current not in seen:
        seen.add(current)
        definition = layout.types[current]
        if (not layout.is_ref(current) or definition["genericContainerIndex"] >= 0
                or definition["flags"] & 0x1020 or layout.bits[current] & 4
                or current != owner and definition["flags"] & 0x100
                or current == owner and (definition["flags"] & 0x80 or layout.bits[current] & 8)
                or any(m["name"] == "Finalize" or current == owner and m["name"] == ".cctor"
                       for m in declared_methods(layout, current))):
            return False
        parent = layout.signature_registration.parent(current)
        if (layout.assembly[current], *layout.names[current]) == ("UnityEngine.CoreModule", "UnityEngine", "Object"):
            return current != owner and parent == "object"
        current = parent
    return False


def integer_argument(layout, kind):
    """A registered scalar enum occupies one GP argument, like its payload."""
    if isinstance(kind, int) and layout.bits[kind] & 3 == 3:
        return layout.scalar(kind) in ("byte", "sbyte", "short", "ushort", "int", "uint", "long", "ulong")
    return layout.is_ref(kind) or kind in WIDTH and kind not in ("float", "double")


def host_constructor(lower, pc, klass):
    """The host must attach its native state to the exact allocated proxy in the direct .ctor."""
    layout, owner = lower.layout, klass.address
    if (not getattr(lower.bindings, "open_closure", False) or klass.kind != "metadata-class"
            or not engine_instance(layout, owner) or lower.code[lower.pc[pc]][1] != "bl"
            or klass.literal_slot is None or layout.globals.direct_slot(klass.literal_slot) != (
                klass.literal_slot, 1, layout.types[owner]["byvalTypeIndex"])):
        return None
    # No intervening stores, calls or changes to X0.
    # The ordinary lowerer checks all loads and arguments. Require a zero
    # hidden MethodInfo at the registered integer argument position.
    zero = set()
    start = lower.pc[pc] + 1
    for site, op, text in lower.code[start:start + 24]:
        if op == "bl":
            target = int(text[1:], 0)
            ctor = lower.targets.get(target)
            if (not ctor or target in lower.noops or ctor["declaringType"] != owner or ctor["name"] != ".ctor"
                    or ctor["flags"] & 0x1c10 != 0x1800 or ctor["genericContainerIndex"] >= 0
                    or layout.method_address(ctor) != target or layout.kind(ctor["returnTypeIndex"]) != "void"):
                return None
            params = tuple(k for k, _ in layout.parameters(ctor, layout.signature_kind))
            if len(params) > 6 or len(params) + 1 not in zero or not all(integer_argument(layout, k) for k in params):
                return None
            return dict(typeIndex=owner, hostCtorPc=site, hostConstructor=ctor["index"])
        if op == "cbz" and text.startswith("x0, #"):
            continue
        if op in ("fmov", "fcmp") and text.startswith(("s", "d")):
            continue
        if op == "ldp" and (pair := re.fullmatch(r"[wx]([1-9]\d*), [wx]([1-9]\d*), \[sp(?:, #[\da-fx]+)?\]", text)):
            zero.difference_update(map(int, pair.groups()))
            continue
        dest, _, source = text.partition(", ")
        if not re.fullmatch(r"[xw][1-9]\d*", dest):
            return None
        number = int(dest[1:])
        zero.discard(number)
        if op == "mov" and source in ("xzr", "wzr", "#0"):
            zero.add(number)
        elif op == "mov" and re.fullmatch(r"(?:[xw]\d+|#-?[\da-fx]+)", source):
            # Copies may save the new reference. Constructor fusion below
            # rejects even indirect uses of it as an explicit argument.
            continue
        elif op in ("adrp", "and", "bic", "fcvtzs", "csel"):
            # No further writes: ordinary lowering proves the operand types
            # and fusion still requires a single effect-free interval.
            continue
        elif op != "ldr" or not re.fullmatch(r"\[(?:x[1-9]\d*|sp)(?:, #[\da-fx]+)?\]", source):
            return None
    return None


def host_constructors_bound(item, candidates):
    """Require the matching host boundary even if an ordinary body is also available."""
    for allocation in item.call_bindings:
        if "hostCtorPc" not in allocation:
            continue
        ctor = allocation["hostConstructor"]
        from .open_closure import Boundary

        boundary = Boundary(ctor, host_constructor=True)
        if boundary in getattr(item, "open_specs", {}) and any(
                call.get("pc") == allocation["hostCtorPc"] and call.get("method") == ctor
                and call.get("allocationPc") == allocation["pc"] and call.get("openBoundary") == boundary.key
                for call in item.call_bindings):
            continue
        if (ctor in candidates or ctor not in item.calls or not any(
                call.get("pc") == allocation["hostCtorPc"] and call.get("constructor") == ctor
                and call.get("allocationPc") == allocation["pc"] and call.get("method") == ctor
                for call in item.call_bindings)):
            return False
    return True


def emit_host_constructor(lower, pc, target, receiver, arguments, regs, lines):
    """Keep the allocated proxy and route only this constructor site to the host."""
    from .layout import Gap
    from .open_closure import Boundary
    from .scalar_eh import check_escape

    mid = target["index"]
    if not any(a.get("pc") == receiver.allocation and a.get("hostCtorPc") == pc
               and a.get("hostConstructor") == mid for a in lower.call_bindings):
        return False
    context = regs.get(f"g{1 + len(arguments)}")
    if (context is None or context.immediate != 0 or context.high_unknown or context.defined_low
            or any(b.get("pc") == pc and "unusedArguments" in b for b in lower.call_bindings)):
        raise Gap("unproven host constructor inputs")
    check_escape(lower, pc, "host constructor has a native exception landing pad")
    boundary = Boundary(mid, host_constructor=True)
    kinds = (receiver.kind, *(k for k, _ in lower.layout.parameters(target, lower.signature_kind)))
    lower.open_specs[boundary] = "void", tuple((k, f"arg{i}") for i, k in enumerate(kinds))
    args = ", ".join([receiver.text, *arguments])
    lines.append(f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({args});")
    lower.call_bindings.append(dict(pc=pc, target=lower.layout.method_address(target), method=mid,
                                    constructor=mid, allocationPc=receiver.allocation,
                                    dispatch="host-constructor", openBoundary=boundary.key))
    return True
