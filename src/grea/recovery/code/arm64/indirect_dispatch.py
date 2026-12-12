"""Bind IL2CPP v29 vtable calls with an immutable dispatch target."""

from dataclasses import dataclass

from .layout import Gap, method_name
from .lowering import Value, read_reg, reg_key
from .player_aggregates import abi_record, abi_registers
from .player_eh import scalar_exception_escapes
from .registered_fields import class_ancestry


VTABLE_OFFSET = 0x138
ENTRY_WIDTH = 16


@dataclass(frozen=True)
class ObjectClass:
    kind: int
    reference: str


@dataclass(frozen=True)
class VirtualEntry:
    receiver: ObjectClass
    slot: int
    context: bool


def dispatch_load(lowerer, op, reg, base, displacement, regs):
    if op not in ("ldr", "ldur") or not reg.startswith("x"):
        return False
    if isinstance(base.kind, ObjectClass):
        at = displacement - VTABLE_OFFSET
        if at < 0 or at % ENTRY_WIDTH not in (0, 8):
            raise Gap("unproven object class member access")
        entry = VirtualEntry(base.kind, at // ENTRY_WIDTH, at % ENTRY_WIDTH == 8)
        lowerer.layout.signature_registration.virtual_method(base.kind.kind, entry.slot)
        regs[reg_key(reg)] = Value(entry, "", 64)
        return True
    if (displacement != 0 or not isinstance(base.kind, int) or not lowerer.layout.is_ref(base.kind)
            or not (base.receiver or base.nonnull) or lowerer.layout.types[base.kind]["flags"] & 0x20
            or getattr(lowerer.layout, "meta_reg", None) is None):
        return False
    regs[reg_key(reg)] = Value(ObjectClass(base.kind, base.text), "", 64)
    return True


def invoke(lowerer, pos, reg, regs, lines):
    value = regs.get(reg_key(reg))
    slot = value.kind if value is not None else None
    if not isinstance(slot, VirtualEntry) or slot.context or not reg.startswith("x"):
        return False
    layout = lowerer.layout
    if not scalar_exception_escapes(layout.elf, lowerer.code, pos):
        raise Gap("virtual call covered by native exception handler")
    receiver = read_reg(regs, "x0")
    if (receiver.kind, receiver.text) != (slot.receiver.kind, slot.receiver.reference):
        raise Gap("vtable call receiver differs from its class load")
    owner = receiver.kind
    target = layout.signature_registration.virtual_method(owner, slot.slot)
    if (target["flags"] & 0x450 != 0x40 or target["genericContainerIndex"] >= 0
            or not (layout.types[owner]["flags"] & 0x100 or target["flags"] & 0x20)):
        raise Gap("vtable slot has no proven exact implementation")
    declaring = target["declaringType"]
    if layout.types[declaring]["genericContainerIndex"] >= 0:
        raise Gap("generic virtual call owner")
    address = layout.method_address(target)
    if address not in layout.elf.extents:
        raise Gap("virtual target has no proven method extent")
    parameters = list(layout.parameters(target, lowerer.signature_kind))
    gp, fp = 1, 0
    for kind, _ in parameters:
        _, gp, fp = abi_registers(lowerer, kind, gp, fp, abi_record(lowerer, kind))
    context = regs.get("g" + str(gp))
    if gp >= 8 or context is None or context.kind != VirtualEntry(slot.receiver, slot.slot, True):
        raise Gap("unproven vtable MethodInfo argument")
    arguments = lowerer.call_arguments(parameters, regs, 1)
    expression = receiver.text
    if declaring != owner:
        edges = []
        for child, parent in tuple(class_ancestry(layout, owner)):
            edges.append((child, parent))
            if parent == declaring:
                lowerer.receiver_bases.update(edges)
                expression = f"(({layout.type_name(declaring)})({expression}))"
                break
        else:
            raise Gap("virtual target declaring class is outside the receiver ancestry")
    lowerer.types.add(declaring)
    lowerer.dependencies.add(target["index"])
    lowerer.call_result(lowerer.signature_kind(target["returnTypeIndex"]),
                        f"{expression}.{method_name(target)}({', '.join(arguments)})", regs, lines)
    lowerer.features.add("exact-vtable-invocation")
    lowerer.call_bindings.append(dict(pc=lowerer.code[pos][0], target=address, method=target["index"],
                                      receiverType=owner, slot=slot.slot, dispatch="exact-vtable"))
    return True
