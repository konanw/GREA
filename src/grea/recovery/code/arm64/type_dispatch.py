"""Virtual calls on CLR Type snapshots, distinct from projected TypeDef objects."""

from .framework_receivers import TYPE
from .global_lowering import framework_type
from .layout import Gap
from .open_closure import Boundary
from .registered_fields import class_ancestry


def type_slot(layout, owner, slot):
    from .indirect_dispatch import dispatch_ancestry

    if (framework_type(layout, owner) != TYPE or not layout.is_ref(owner)
            or layout.types[owner]["genericContainerIndex"] >= 0):
        raise Gap("unproven System.Type receiver")
    method = layout.signature_registration.virtual_method(owner, slot)
    declaring = method["declaringType"]
    dispatch_ancestry(layout, owner, method, slot)
    if (method["slot"] != slot or method["flags"] & 0x50 != 0x40
            or method["genericContainerIndex"] >= 0 or method["parameterCount"]
            or layout.assembly[declaring] != layout.assembly[owner]
            or layout.types[declaring]["genericContainerIndex"] >= 0
            or layout.signature_kind(method["returnTypeIndex"]) != "string"):
        raise Gap("unproven System.Type virtual signature")
    return method


def invoke_type(lower, pos, entry, regs, lines):
    from .indirect_dispatch import VirtualEntry
    from .lowering import Value

    receiver = entry.receiver.receiver
    if (not getattr(lower.bindings, "open_closure", False) or regs["g0"] != receiver
            or not receiver.nonnull or receiver.type_owner is None or lower.code[pos][1] != "blr"
            or regs.get("g1") != Value(VirtualEntry(entry.receiver, entry.slot, True), "", 64)):
        raise Gap("unproven System.Type virtual receiver or context")
    method = type_slot(lower.layout, receiver.type_owner, entry.slot)
    key = Boundary(method["index"], virtual=True, framework=True)
    lower.call_result("string", f"global::GreaRecovered.Arm64.OpenCalls.{key.key}({receiver.text})", regs, lines)
    lower.open_specs[key] = "string", ((TYPE, "arg0"),)
    binding = dict(pc=lower.code[pos][0], method=method["index"], receiverType=receiver.type_owner,
                   slot=entry.slot, dispatch="open-vtable", openBoundary=key.key, typeReceiver=True)
    if address := lower.layout.method_address(method):
        binding["target"] = address
    lower.call_bindings.append(binding)
    lower.features.add("framework-type-virtual")
    return True


def runtime_entry(layout, call):
    """The fixture needs a registered implementation even for an abstract declaration."""
    owner, slot = call["receiverType"], call["slot"]
    method = type_slot(layout, owner, slot)
    if method["index"] != call["method"] or "methodSpec" in call:
        raise Gap("System.Type dispatch differs from registered slot")
    matches = [i for i in range(len(layout.types)) if layout.names[i] == ("System", "RuntimeType")
               and layout.assembly[i] == layout.assembly[owner]]
    if len(matches) != 1 or owner not in {base for _, base in class_ancestry(layout, matches[0])}:
        raise Gap("unproven System.RuntimeType ancestry")
    actual = layout.signature_registration.virtual_method(matches[0], slot)
    address = layout.method_address(actual)
    if (actual["slot"] != slot or actual["flags"] & 0x450 != 0x40 or actual["genericContainerIndex"] >= 0
            or actual["declaringType"] != matches[0] or actual["parameterCount"]
            or layout.signature_kind(actual["returnTypeIndex"]) != "string" or address not in layout.elf.extents):
        raise Gap("unproven System.RuntimeType implementation")
    return address
