"""Bind IL2CPP v29 calls to exact targets or proven open vtable slots."""

from dataclasses import dataclass

from .delegate_dispatch import DelegatePart, delegate_load, invoke_delegate
from .interface_dispatch import InterfaceClass, InterfaceEntry, invoke_interface
from .layout import ClosedReference, Gap, method_name
from .lowering import Value, read_reg, reg_key
from .player_aggregates import abi_record
from .scalar_stack import parameter_location
from .scalar_eh import call_supported
from .rgctx_dispatch import Context, context_load, invoke_context
from .registered_fields import class_ancestry, reference_ancestry


VTABLE_OFFSET = 0x138
ENTRY_WIDTH = 16


@dataclass(frozen=True)
class ObjectClass:
    kind: int | str
    reference: str
    receiver: Value | None = None


@dataclass(frozen=True)
class VirtualEntry:
    receiver: ObjectClass
    slot: int
    context: bool


def join_virtual_pair(register, left, right, common):
    """Carry a slot across a receiver phi only when both edges prove the pair."""
    receiver = common["g0"]
    if not register.startswith("x") or register == "xzr" or not isinstance(receiver.kind, int):
        return
    key = reg_key(register)
    if key not in left or key not in right:
        return
    for value in (left["g0"], right["g0"], receiver):
        if (value.kind != receiver.kind or not value.text or not (value.nonnull or value.receiver)
                or value.width != 64 or value.known_null or value.high_unknown or value.defined_low):
            return
    slot = left[key].kind
    if not isinstance(slot, VirtualEntry) or slot.context:
        return
    contexts = {f"g{i}" for i in range(1, 8)}
    for edge in (left, right):
        value = edge["g0"]
        table = ObjectClass(value.kind, value.text, value)
        if edge[key] != Value(VirtualEntry(table, slot.slot, False), "", 64):
            return
        expected = Value(VirtualEntry(table, slot.slot, True), "", 64)
        contexts = {k for k in contexts if edge.get(k) == expected}
    # invoke() still has to rebind the slot and locate the hidden argument
    # at the register prescribed by the declared signature.
    if contexts:
        table = ObjectClass(receiver.kind, receiver.text, receiver)
        common[key] = Value(VirtualEntry(table, slot.slot, False), "", 64)
        for context in contexts:
            common[context] = Value(VirtualEntry(table, slot.slot, True), "", 64)


def object_parent(layout, child):
    """Only a registered ELEMENT_TYPE_OBJECT parent can bridge to the root TypeDef."""
    index = layout.types[child].get("parentTypeIndex", -1)
    try:
        parent = layout.kind(index) if index >= 0 else None
    except Gap:
        parent = None
    if parent != "object":
        raise Gap("virtual target declaring class is outside the receiver ancestry")
    return object_root(layout)


def object_root(layout):
    root = layout.signature_registration.object_type
    definition = layout.types[root]
    if (not layout.is_ref(root) or definition["flags"] & 0x20 or definition["genericContainerIndex"] >= 0
            or definition["parentTypeIndex"] >= 0):
        raise Gap("unproven System.Object root class")
    return root


def object_slot(layout, slot):
    """ELEMENT_TYPE_OBJECT has a known root slot, never a known override."""
    root = object_root(layout)
    target = layout.signature_registration.virtual_method(root, slot)
    if (target["declaringType"] != root or target["flags"] & 0x470 != 0x40
            or target["genericContainerIndex"] >= 0 or layout.types[root]["flags"] & 0x100
            or layout.method_address(target) not in layout.elf.extents):
        raise Gap("unproven System.Object virtual slot")
    return root, target


def string_override(layout, slot):
    """Rebind the sealed primitive to an ABI-identical occupant of a root slot."""
    root, base = object_slot(layout, slot)
    owners = [i for i, name in layout.names.items() if name == ("System", "String")
              and layout.assembly[i] == layout.assembly[root]]
    if len(owners) != 1:
        raise Gap("unproven System.String identity")
    owner, = owners
    cls = layout.types[owner]
    if (cls["flags"] & 0x1a0 != 0x100 or cls["genericContainerIndex"] >= 0
            or layout.descriptor(cls["byvalTypeIndex"]) != (owner, 0x0e0000)
            or not layout.is_ref(owner) or object_parent(layout, owner) != root):
        raise Gap("unproven System.String ancestry")
    actual = layout.signature_registration.virtual_method(owner, slot)

    def signature(method):
        return (layout.signature_kind(method["returnTypeIndex"]),
                tuple(k for k, _ in layout.parameters(method, layout.signature_kind)))

    address = layout.method_address(actual)
    if (actual != base and (actual["declaringType"] != owner or actual["flags"] & 0x550 != 0x40
                            or actual["genericContainerIndex"] >= 0 or signature(actual) != signature(base))
            or address not in layout.elf.extents):
        raise Gap("unproven System.String virtual override")
    return address


def dispatch_ancestry(layout, owner, target, slot):
    declaring = target["declaringType"]
    if declaring == owner:
        return []
    edges = []
    for child, parent in tuple(class_ancestry(layout, owner)):
        edges.append((child, parent))
        if parent == declaring:
            return edges
    # The object descriptor is a primitive in signatures. For an inherited
    # slot we need its actual declaring class and the same registered method.
    last = edges[-1][1] if edges else owner
    root = object_parent(layout, last)
    if root != declaring or layout.signature_registration.virtual_method(root, slot)["index"] != target["index"]:
        raise Gap("virtual target declaring class is outside the receiver ancestry")
    return [*edges, (last, root)]


def virtual_target(layout, owner, slot, *, opened):
    """Resolve an ordinary slot or a MethodSpec on a proven closed base."""
    registration = layout.signature_registration
    try:
        return registration.virtual_method(owner, slot), None, None
    except Gap as gap:
        if not opened or str(gap) != "unproven virtual method identity":
            raise
        word = registration.virtual_word(owner, slot)
        if word >> 29 != 6 or not word & 1:
            raise
    spec = (word & 0x1fffffff) >> 1
    mid, instance, arguments = registration.specification(spec)
    method = layout.methods[mid]
    if (instance < 0 or arguments != -1 or method["slot"] != slot or method["flags"] & 0x450 != 0x40
            or method["genericContainerIndex"] >= 0):
        raise Gap("unproven virtual MethodSpec slot")
    base = registration.method_class(spec)
    if (not isinstance(base, ClosedReference)
            or not any(parent == base for _, parent in reference_ancestry(layout, owner))):
        raise Gap("virtual MethodSpec differs from the registered closed base")
    address = registration.generic_addresses.get(spec)
    if spec not in registration.generic_addresses:
        addresses = registration.implementations(mid)
        if len(addresses) == 1:
            address, = addresses
    if not address or address not in layout.elf.extents:
        raise Gap("virtual MethodSpec lacks a unique registered entry")
    registration.generic_call(spec, address)
    return method, spec, address


def dispatch_load(lowerer, op, reg, base, displacement, regs):
    if op not in ("ldr", "ldur") or not reg.startswith("x"):
        return False
    if context_load(lowerer, reg, base, displacement, regs):
        return True
    if isinstance(base.kind, ObjectClass):
        at = displacement - VTABLE_OFFSET
        if at < 0 or at % ENTRY_WIDTH not in (0, 8):
            raise Gap("unproven object class member access")
        entry = VirtualEntry(base.kind, at // ENTRY_WIDTH, at % ENTRY_WIDTH == 8)
        opened = getattr(lowerer.bindings, "open_closure", False)
        if base.kind.kind == "managed-type" and opened:
            from .type_dispatch import type_slot

            type_slot(lowerer.layout, base.kind.receiver.type_owner, entry.slot)
        elif isinstance(base.kind.kind, int):
            virtual_target(lowerer.layout, base.kind.kind, entry.slot, opened=opened)
        elif opened and base.kind.kind in ("object", "string"):
            object_slot(lowerer.layout, entry.slot)
        else:
            raise Gap("unproven object class member access")
        regs[reg_key(reg)] = Value(entry, "", 64)
        return True
    if (base.kind == "managed-type" and base.type_owner is not None and base.nonnull
            and base.width == 64 and base.text and displacement == 0):
        regs[reg_key(reg)] = Value(ObjectClass(base.kind, base.text, base), "", 64)
        return True
    if delegate_load(lowerer, reg, base, displacement, regs):
        return True
    if (base.kind in ("object", "string") and displacement == 0 and base.nonnull and base.text
            and base.width == 64 and not (base.high_unknown or base.defined_low or base.known_null)
            and (base.kind == "object" or getattr(lowerer.bindings, "open_closure", False))
            and getattr(lowerer.layout, "meta_reg", None) is not None):
        regs[reg_key(reg)] = Value(ObjectClass(base.kind, base.text), "", 64)
        return True
    owner = base.kind.definition if isinstance(base.kind, ClosedReference) else base.kind
    if (displacement != 0 or not isinstance(owner, int) or not lowerer.layout.is_ref(base.kind)
            or not (base.receiver or base.nonnull)
            or getattr(lowerer.layout, "meta_reg", None) is None):
        return False
    definition = lowerer.layout.types[owner]
    # A concrete generic object also has an interface table. Keep the
    # exact receiver for dispatch_contract to prove the declared upcast.
    if definition["flags"] & 0x20 or (isinstance(base.kind, ClosedReference)
                                      and definition.get("interfacesCount") and base.text
                                      and not (base.known_null or base.high_unknown or base.defined_low)):
        if not getattr(lowerer.bindings, "open_closure", False):
            return False
        regs[reg_key(reg)] = Value(InterfaceClass(base), "", 64)
        return True
    if isinstance(base.kind, ClosedReference):
        return False
    regs[reg_key(reg)] = Value(ObjectClass(base.kind, base.text, base), "", 64)
    return True


def pc_relative_entry(prefix, register):
    """Decode an adjacent ADR or ADRP/ADD feeding a register branch."""
    if not prefix or not register.startswith("x") or register == "xzr":
        return None
    _, op, text = prefix[-1]
    args = text.split(", ")
    if op == "adr" and args[0] == register:
        return int(args[1].removeprefix("#"), 0)
    if (op == "add" and len(prefix) >= 2 and len(args) == 3
            and args[0] == register and args[2].startswith("#")):
        _, page, operands = prefix[-2]
        if page == "adrp" and operands.split(", ")[0] == args[1]:
            return int(operands.split("#")[1], 0) + int(args[2][1:], 0)
    return None


def direct_tail(lower, pos, register, regs):
    value = regs.get(reg_key(register))
    if value is None or value.kind != "literal-address":
        return None
    target = pc_relative_entry(lower.code[max(0, pos - 2):pos], register)
    # The decoded pair alone is insufficient: an incoming edge may skip
    # either producer. Require the actual path to prove the same address.
    if (target is None or target != value.address or target in lower.pc
            or lower.targets.get(target) is None or target not in getattr(lower.layout.elf, "extents", ())):
        raise Gap("unproven PC-relative tail target")
    lower.features.add("pc-relative-tail-call")
    return target


def invoke(lowerer, pos, reg, regs, lines, frame):
    value = regs.get(reg_key(reg))
    slot = value.kind if value is not None else None
    if isinstance(slot, InterfaceEntry) and reg.startswith("x"):
        return invoke_interface(lowerer, pos, slot, regs, lines, frame)
    if isinstance(slot, Context) and reg.startswith("x"):
        return invoke_context(lowerer, pos, slot, regs, lines, frame)
    if isinstance(slot, DelegatePart) and reg.startswith("x"):
        return invoke_delegate(lowerer, pos, slot, regs, lines, frame)
    if not isinstance(slot, VirtualEntry) or slot.context or not reg.startswith("x"):
        return False
    layout = lowerer.layout
    if not call_supported(lowerer, pos, regs):
        raise Gap("virtual call covered by native exception handler")
    receiver = read_reg(regs, "x0")
    if (receiver.kind, receiver.text) != (slot.receiver.kind, slot.receiver.reference):
        raise Gap("vtable call receiver differs from its class load")
    if receiver.kind == "managed-type":
        from .type_dispatch import invoke_type

        return invoke_type(lowerer, pos, slot, regs, lines)
    owner = receiver.kind
    opened = getattr(lowerer.bindings, "open_closure", False)
    primitive = owner in ("object", "string")
    if primitive:
        caught = (owner == "object" and receiver.text == getattr(lowerer, "caught_object", None)
                  and lowerer.code[pos][1] == "blr")
        if (not opened or not receiver.nonnull or receiver.width != 64
                or receiver.high_unknown or receiver.defined_low or receiver.known_null):
            raise Gap("unproven System.Object virtual receiver")
        if owner == "string":
            string_override(layout, slot.slot)
        owner, target = object_slot(layout, slot.slot)
        if caught and (target["name"] != "ToString" or target["parameterCount"]
                       or layout.signature_kind(target["returnTypeIndex"]) != "string"):
            raise Gap("unproven exception object virtual slot")
        spec = address = None
    else:
        target, spec, address = virtual_target(layout, owner, slot.slot, opened=opened)
    exact = (spec is None and target["flags"] & 0x450 == 0x40 and target["genericContainerIndex"] < 0
             and (layout.types[owner]["flags"] & 0x100 or target["flags"] & 0x20))
    # Without an exact target the open product may still name the slot. The
    # host supplies the runtime dispatch for the receiver's dynamic type.
    open_dispatch = (not exact and opened
                     and target["flags"] & 0x50 == 0x40 and target["genericContainerIndex"] < 0)
    if not (exact or open_dispatch):
        raise Gap("vtable slot has no proven exact implementation")
    declaring = target["declaringType"]
    if spec is not None:
        signature = lowerer.bindings.shared.signature(address, spec)
        if signature is None or not isinstance(signature.receiver, ClosedReference):
            raise Gap("unproven virtual MethodSpec signature")
        declaring = signature.receiver
        parameters = [(kind, f"arg{i}") for i, kind in enumerate(signature.parameters)]
    else:
        if layout.types[declaring]["genericContainerIndex"] >= 0:
            raise Gap("generic virtual call owner")
        address = layout.method_address(target)
        if exact and address not in layout.elf.extents:
            raise Gap("virtual target has no proven method extent")
        parameters = list(layout.parameters(target, lowerer.signature_kind))
    gp, fp, offset = 1, 0, 0
    for kind, _ in parameters:
        _, gp, fp, _, offset = parameter_location(lowerer, kind, gp, fp, abi_record(lowerer, kind), offset)
    if gp == 8:
        context = frame.slots.get((frame.sp + offset, 8)) if lowerer.code[pos][1] == "blr" else None
    else:
        context = regs.get("g" + str(gp))
    if context != Value(VirtualEntry(slot.receiver, slot.slot, True), "", 64):
        raise Gap("unproven vtable MethodInfo argument")
    # The paired slot and MethodInfo are proven. Use the same frame, alias
    # and normal-return writeback checks as a direct call.
    result = signature.result if spec is not None else lowerer.signature_kind(target["returnTypeIndex"])
    from .indirect_result import reserve_result

    temps = {}
    buffer = reserve_result(lowerer, result, regs, frame, temps)
    arguments = lowerer.call_arguments(parameters, regs, 1, frame=frame, lines=lines,
                                       stack_temps=temps, result_buffer=buffer)
    if gp == 8:
        frame.slots.pop((frame.sp + offset, 8), None)
        lowerer.features.add("stack-vtable-methodinfo")
    expression = receiver.text
    if spec is not None:
        expression = lowerer.reference_upcast(receiver, declaring)
        if expression is None:
            raise Gap("unproven virtual MethodSpec receiver")
    elif declaring != owner:
        lowerer.receiver_bases.update(dispatch_ancestry(layout, owner, target, slot.slot))
        expression = f"(({layout.type_name(declaring)})({expression}))"
    lowerer.types.add(target["declaringType"])
    if open_dispatch:
        from .open_closure import Boundary

        if primitive:
            # The projected root class does not represent every CLR object.
            # Keep this signature distinct from nominal inherited calls.
            declaring = "object"
            lowerer.features.add("caught-object-virtual-call" if caught else "object-virtual-tail-call"
                                 if lowerer.code[pos][1] == "br" else "object-virtual-call")
        boundary = Boundary(target["index"], spec, virtual=True, object_receiver=owner if primitive else None)
        params = ((declaring, "arg0"), *((kind, f"arg{i + 1}") for i, (kind, _) in enumerate(parameters)))
        lowerer.call_result(result, f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}"
                                    f"({', '.join([expression, *arguments])})", regs, lines, result_buffer=buffer)
        lowerer.open_specs[boundary] = (result, params)
        lowerer.features.add("open-vtable-invocation")
        binding = dict(pc=lowerer.code[pos][0], method=target["index"], receiverType=owner, slot=slot.slot,
                       dispatch="open-vtable", openBoundary=boundary.key)
        if primitive:
            binding["objectReceiver"] = owner
            if receiver.kind == "string":
                binding["stringReceiver"] = True
            if caught:
                binding["caughtObject"] = True
        if spec is not None:
            binding["methodSpec"] = spec
        if address in layout.elf.extents:
            binding["target"] = address
        lowerer.call_bindings.append(binding)
        return True
    lowerer.dependencies.add(target["index"])
    lowerer.call_result(result, f"{expression}.{method_name(target)}({', '.join(arguments)})", regs, lines,
                         result_buffer=buffer)
    lowerer.features.add("exact-vtable-invocation")
    lowerer.call_bindings.append(dict(pc=lowerer.code[pos][0], target=address, method=target["index"],
                                      receiverType=owner, slot=slot.slot, dispatch="exact-vtable"))
    return True
