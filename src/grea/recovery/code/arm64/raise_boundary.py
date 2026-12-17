"""Bind a v29 throw thunk that clears the exception trace before VM dispatch."""

from dataclasses import replace

from .layout import Gap
from .open_closure import Boundary
from .registered_fields import class_ancestry, instance_size


def raise_dispatch(runtime, entry):
    code = runtime.instructions(entry, limit=12)
    if (len(code) != 3 or code[:2] != (("str", "x30, [sp, #-0x10]!"),
                                      ("stp", "xzr, xzr, [x0, #0x38]"))):
        return None
    api = runtime.api("raise_exception")
    wrapper = runtime.instructions(api, limit=12)
    dispatch = runtime.destination(code[2], "bl")
    if (len(wrapper) != 3 or wrapper[:2] != (code[0], ("mov", "x1, xzr"))
            or dispatch is None or dispatch != runtime.destination(wrapper[2], "bl")
            or dispatch not in runtime.image.extents
            or any(addr in runtime.image.exception_tables for addr in (entry, api))):
        return None
    return dispatch


def trace_fields(layout, kind):
    if not isinstance(kind, int) or not 0 <= kind < len(layout.types) or not layout.is_ref(kind):
        raise Gap("throw requires a concrete exception type")
    for owner in (kind, *(parent for _, parent in class_ancestry(layout, kind))):
        if instance_size(layout, owner) < 0x48:
            break
        if (layout.assembly[owner], *layout.names[owner]) == ("mscorlib", "System", "Exception"):
            fields = layout.field_map(owner)
            trace, text = fields.get(0x38), fields.get(0x40)
            if (trace and text and trace.kind == "object" and text.kind == "string"
                    and not any(0x30 < offset < 0x48 and offset not in (0x38, 0x40) for offset in fields)):
                return trace, text
            break
        if any(field.offset < 0x48 for field in layout.instance_fields(owner)):
            break
    raise Gap("unproven exception trace storage")


def factory_result(lower, value):
    """Re-lower the exact callee. Every normal return must be a fresh allocation of one type."""
    from .components import immediate
    from .lowering import Lowerer
    from .reference_projection import project_upcast

    pc = value.direct_result_pc
    if pc is None or lower.allocation_returns is not None or not isinstance(value.kind, int):
        return None
    _, op, text = lower.code[lower.pc[pc]]
    if op != "bl":
        return None
    entry = immediate(text)
    method = lower.targets.get(entry)
    layout = lower.layout
    if (not method or entry in layout.elf.exception_tables or layout.method_address(method) != entry
            or layout.signature_kind(method["returnTypeIndex"]) != value.kind):
        return None
    ops = lower.bindings.runtime.instructions(entry, limit=1024)
    if not ops:
        return None
    code = [(entry + 4*i, op, arg) for i, (op, arg) in enumerate(ops)]
    probe = Lowerer(layout, method["declaringType"], method, code, lower.targets, lower.noops,
                    lower.bindings, null_helper=lower.null_helper, receivers=lower.receivers)
    probe.allocation_returns = []
    probe.lower()
    if not probe.allocation_returns or probe.loops or probe.managed_result is not None or probe.exception_sites:
        return None
    sites = {b["pc"]: b["typeIndex"] for b in probe.call_bindings
             if b.get("runtime") == "objectNew" and "typeIndex" in b}
    types = set()
    allocations = set()
    for result in probe.allocation_returns:
        if (not result or not result.nonnull or not isinstance(result.kind, int)
                or sites.get(result.allocation) != result.kind):
            return None
        types.add(result.kind)
        allocations.add(result.allocation)
    if len(types) != 1:
        return None
    kind, = types
    expression = value.text
    if kind != value.kind:
        if not project_upcast(lower, kind, value.kind):
            return None
        expression = f"(({layout.type_name(kind)})({expression}))"
    lower.types.add(kind)
    proof = dict(factoryPc=pc, factoryMethod=method["index"], factoryAllocations=sorted(allocations))
    return replace(value, kind=kind, text=expression, nonnull=True), proof


def emit_raise(lower, pc, entry, dispatch, regs, lines):
    from .lowering import read_reg
    from .scalar_eh import unprotected

    value, context = read_reg(regs, "x0"), read_reg(regs, "x1")
    mid = lower.method["index"]

    entry_pc = lower.code[0][0]
    if (context.kind != "method-handle" or context.address != mid or context.literal_slot is None
            or entry_pc in lower.layout.elf.exception_tables
            and not unprotected(lower.layout.elf, entry_pc, len(lower.code) * 4, pc)):
        raise Gap("unproven exception allocation, throw site or landing pad")
    proof = {}
    if not value.nonnull or value.allocation is None:
        try:
            factory = factory_result(lower, value)
        except Gap:
            factory = None
        if factory is None:
            raise Gap("unproven exception allocation, throw site or landing pad")
        value, proof = factory
        lower.features.add("exception-factory-result")
    if entry_pc in lower.layout.elf.exception_tables:
        lower.features.add("unprotected-exception-site")
    fields = trace_fields(lower.layout, value.kind)
    receiver = lower.convert(value, fields[0].owner)
    for field in fields:
        lines.append(f"{receiver}.@{field.name} = null;")
    lower.fields.update(fields)
    boundary = Boundary(mid, raise_type=value.kind)
    lower.open_specs[boundary] = ("global::System.Exception", ((value.kind, "arg0"),))
    lines.append(f"throw global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({value.text});")
    lower.features.add("open-exception-dispatch")
    lower.call_bindings.append(dict(pc=pc, target=entry, method=mid, raiseType=value.kind,
                                    metadataSlot=context.literal_slot, contextRegister="x1",
                                    dispatchTarget=dispatch, openBoundary=boundary.key, **proof))
    return True
