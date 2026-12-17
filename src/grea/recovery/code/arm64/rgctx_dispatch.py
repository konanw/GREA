"""Bind v29 MethodInfo -> declaring class -> RGCTX -> inflated method calls."""

from dataclasses import dataclass

from .layout import ClosedReference, Gap
from .lowering import Value, read_reg, reg_key
from .player_aggregates import abi_record, abi_registers
from .scalar_eh import call_supported


@dataclass(frozen=True)
class Context:
    source: int
    slot: int
    stage: str
    index: int = -1


def declaring_class(reg, source):
    layout = reg.layout
    mid, instance, args = reg.specification(source)
    closed = reg.method_class(source)
    if (instance < 0 or args != -1 or layout.methods[mid]["genericContainerIndex"] >= 0
            or not isinstance(closed, ClosedReference) or not layout.is_ref(closed)
            or layout.types[closed.definition]["flags"] & 0x20):
        raise Gap("unproven RGCTX declaring class")
    return closed


def resolve(shared, source, index):
    """Bind the inflated signature separately from the registered shared code."""
    reg = shared.registration
    layout = reg.layout
    closed = declaring_class(reg, source)
    tag, operand = reg.context_operand(closed, index)
    if tag != "contextMethod":
        raise Gap("class RGCTX slot is not a method")
    template, target, owner_args, method_args = operand
    method = layout.methods[target]
    if (method["declaringType"] != closed.definition or owner_args != closed.arguments or method_args
            or method["flags"] & 0x10 or method["genericContainerIndex"] >= 0):
        raise Gap("unproven RGCTX instance method substitution")
    # The target may have no concrete MethodSpec. Never use the uninflated
    # template as a callable identity, or infer sharing from one RVA alone.
    # Use the registration's exact mscorlib enum placeholders. Restrict
    # sharing here to references and top-level enums: changing the fields
    # of a nested value type would require a separate layout proof.
    canonical = tuple(reg.canonical_arguments((kind,))[0] if layout.is_ref(kind) or isinstance(kind, int)
                      else kind for kind in owner_args)
    exact, shared_entries = set(), set()
    for address in reg.implementations(target):
        for spec, (candidate, cls, extra) in reg.bodies[address]:
            if candidate != target or extra != -1:
                continue
            try:
                actual = reg.instance_arguments(cls)
            except Gap:
                continue
            if actual == owner_args:
                exact.add((spec, address))
            elif actual == canonical:
                shared_entries.add((spec, address))
    entries = exact or shared_entries
    if len(entries) != 1:
        raise Gap("class RGCTX lacks a unique registered implementation")
    (spec, address), = entries
    if address not in layout.elf.extents or shared.signature(address, spec) is None:
        raise Gap("unproven class RGCTX shared entry")
    signature = shared.resolved_signature(method, owner_args, method_args)
    if signature is None or signature.receiver != closed:
        raise Gap("unproven inflated RGCTX signature")
    return template, spec, address, signature


def context_load(lower, reg, base, offset, regs):
    kind = base.kind
    if kind == "method-spec" and base.address is None and base.method_spec and offset == 0x20:
        source, slot = base.method_spec
        if (base.literal_slot != slot or not lower.global_memory or not lower.global_memory.method_spec_guards.get(slot)
                or lower.layout.globals.direct_slot(slot) != (slot, 6, source)):
            raise Gap("class RGCTX requires initialization before the MethodSpec load")
        declaring_class(lower.bindings.registration, source)
        part = Context(source, slot, "class")
    elif isinstance(kind, Context):
        if kind.stage == "class" and offset == 0xc0:
            part = Context(kind.source, kind.slot, "table")
        elif kind.stage == "table" and 0 <= offset and offset % 8 == 0:
            lower.bindings.shared.context_method(kind.source, offset // 8)
            part = Context(kind.source, kind.slot, "method", offset // 8)
        elif kind.stage == "method" and offset == 8:
            part = Context(kind.source, kind.slot, "entry", kind.index)
        else:
            raise Gap("unproven class RGCTX member access")
    else:
        return False
    regs[reg_key(reg)] = Value(part, "", 64)
    return True


def invoke_context(lower, pos, part, regs, lines, frame):
    from .open_closure import emit_shared

    if part.stage != "entry" or not lower.bindings.open_closure or not call_supported(lower, pos, regs):
        raise Gap("class RGCTX call requires a proven open entry and exception path")
    shared = lower.bindings.shared
    template, spec, address, signature = shared.context_method(part.source, part.index)
    receiver = read_reg(regs, "x0")
    if (not (receiver.receiver or receiver.nonnull) or receiver.known_null or receiver.width != 64
            or receiver.defined_low or receiver.high_unknown or not receiver.text):
        raise Gap("unproven non-null class RGCTX receiver")
    if receiver.kind != signature.receiver:
        from .registered_fields import reference_ancestry

        if (not isinstance(receiver.kind, (int, ClosedReference)) or not lower.layout.is_ref(receiver.kind)
                or not any(parent == signature.receiver for _, parent in reference_ancestry(lower.layout, receiver.kind))):
            raise Gap("unproven class RGCTX receiver ancestry")
        # emit_shared still has to project this exact conversion at the call.
        lower.features.add("inherited-class-rgctx")
    gp, fp = 1, 0
    for kind in signature.parameters:
        _, gp, fp = abi_registers(lower, kind, gp, fp, abi_record(lower, kind))
    expected = Context(part.source, part.slot, "method", part.index)
    if gp >= 8 or regs.get(f"g{gp}") != Value(expected, "", 64):
        raise Gap("unproven class RGCTX MethodInfo argument")
    emit_shared(shared, lower, lower.code[pos][0], address, spec, part.slot, gp, signature, regs, lines,
                frame=frame, rgctx=(part.source, part.index))
    lower.call_bindings[-1].update(dispatch="class-rgctx", rgctxSpec=part.source, rgctxSlot=part.index,
                                   rgctxTemplate=template)
    lower.features.add("class-rgctx-invocation")
    return True
