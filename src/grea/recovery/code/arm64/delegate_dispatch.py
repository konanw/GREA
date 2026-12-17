"""Prove v29 delegate Invoke operands without assuming a particular subscriber."""

from dataclasses import dataclass

from .layout import ByReference, ClosedReference, Gap, WIDTH
from .lowering import Value, reg_key
from .open_closure import Boundary
from .player_aggregates import abi_record, abi_registers
from .scalar_eh import call_supported


PARTS = {0x18: "invoke_impl", 0x28: "method", 0x40: "method_code"}


@dataclass(frozen=True)
class DelegatePart:
    kind: object
    reference: str
    offset: int


def delegate_load(lower, reg, base, offset, regs):
    if (offset not in PARTS or not (base.receiver or base.nonnull)
            or not isinstance(base.kind, (int, ClosedReference))
            or not getattr(lower.bindings, "open_closure", False)):
        return False
    layout = lower.layout
    owner = getattr(base.kind, "definition", base.kind)
    if (not layout.is_ref(base.kind) or not layout.types[owner]["flags"] & 0x100
            or layout.types[owner].get("parentTypeIndex", -1) < 0):
        return False
    if layout.signature_registration.delegate_invoke(base.kind) is None:
        return False
    delegate_layout(layout, owner)
    regs[reg_key(reg)] = Value(DelegatePart(base.kind, base.text, offset), "", 64)
    return True


def signature_index(lower, kind):
    layout = lower.layout
    if isinstance(kind, int):
        return layout.types[kind]["byvalTypeIndex"]
    # Reuse a registered closed descriptor, never the generic definition.
    indices = {layout.fields[field.index]["typeIndex"] for field in lower.fields if field.kind == kind}
    if not indices:
        indices.update(index for index, _ in layout.parameters(lower.method, lambda index: index)
                       if layout.signature_kind(index) == kind)
    for index in sorted(indices):
        if layout.signature_kind(index) == kind:
            return index
    # A generic call can return a delegate stored as a type argument of
    # an observed field. Use the actual registered argument, not its owner.
    for field in sorted(lower.fields, key=lambda f: f.index):
        if not isinstance(field.kind, ClosedReference) or kind not in field.kind.arguments:
            continue
        index = layout.fields[field.index]["typeIndex"]
        if layout.signature_kind(index) != field.kind:
            continue
        elf = layout.elf
        klass = elf.pointer(elf.pointer(layout.type_ptrs + 8 * index))
        count, argv = elf.table(elf.pointer(klass + 8), 8)
        if count != len(field.kind.arguments):
            continue
        for i, argument in enumerate(field.kind.arguments):
            if argument == kind:
                nested = layout.signature_registration.type_pointers.get(elf.pointer(argv + 8 * i))
                if nested is not None and layout.signature_kind(nested) == kind:
                    return nested
    raise Gap("unproven closed delegate signature descriptor")


def delegate_layout(layout, owner):
    registration = layout.signature_registration
    parent = registration.parent(owner)
    if not isinstance(parent, int):
        raise Gap("unproven delegate parent")
    root = registration.parent(parent)
    if (not isinstance(root, int) or layout.names[root] != ("System", "Delegate")
            or layout.assembly[root] != "mscorlib"):
        raise Gap("unproven delegate base class")
    fields = layout.field_map(root)
    for offset, name in PARTS.items():
        field = fields.get(offset)
        if (not field or field.name != name
                or layout.descriptor(layout.fields[field.index]["typeIndex"])[1] >> 16 & 0x7fff != 0x18):
            raise Gap("unproven delegate invocation layout")


def delegate_signature(layout, kind):
    registration = layout.signature_registration
    owner = getattr(kind, "definition", kind)
    mid = registration.delegate_invoke(kind)
    if mid is None or not layout.types[owner]["flags"] & 0x100 or not layout.is_ref(kind):
        raise Gap("unproven sealed delegate type")
    method = layout.methods[mid]
    if (method["declaringType"] != owner or method["genericContainerIndex"] >= 0
            or registration.virtual_method(owner, method["slot"])["index"] != mid):
        raise Gap("unproven delegate Invoke identity")
    delegate_layout(layout, owner)

    def resolve(index):
        value = (registration.generic_type(index, kind) if isinstance(kind, ClosedReference)
                 else layout.signature_kind(index))
        if not isinstance(value, (int, ByReference)) and value not in WIDTH and value != "void" and not layout.is_ref(value):
            raise Gap("unsupported delegate invocation ABI")
        return value

    parameters = tuple(layout.parameters(method, resolve))
    result = resolve(method["returnTypeIndex"])
    if isinstance(result, ByReference):
        raise Gap("unproven delegate byref return lifetime")
    return method, parameters, result


def invoke_delegate(lower, pos, code, regs, lines, frame):
    if code.offset != 0x18 or not getattr(lower.bindings, "open_closure", False):
        raise Gap("unproven delegate invocation pointer")
    if not call_supported(lower, pos, regs):
        raise Gap("delegate call covered by native exception handler")
    layout = lower.layout
    method, parameters, result = delegate_signature(layout, code.kind)
    index = signature_index(lower, code.kind)
    if layout.signature_kind(index) != code.kind:
        raise Gap("delegate signature differs from its registered type")
    gp, fp = 1, 0
    for kind, _ in parameters:
        _, gp, fp = abi_registers(lower, kind, gp, fp, abi_record(lower, kind))
    for key, offset in (("g0", 0x40), (f"g{gp}", 0x28)):
        if gp >= 8 or regs.get(key) != Value(DelegatePart(code.kind, code.reference, offset), "", 64):
            raise Gap("unproven delegate receiver or MethodInfo")
    # Use the same address, initialization and writeback proofs as direct
    # calls. Never forward an address as an integer or infer a ref return.
    args = lower.call_arguments(parameters, regs, 1, frame=frame, lines=lines)
    boundary = Boundary(method["index"], delegate=index)
    expression = f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join([code.reference, *args])})"
    lower.call_result(result, expression, regs, lines)
    kinds = (code.kind, *(kind for kind, _ in parameters))
    lower.open_specs[boundary] = (result, tuple((kind, f"arg{i}") for i, kind in enumerate(kinds)))
    lower.features.add("open-delegate-invocation")
    lower.call_bindings.append(dict(pc=lower.code[pos][0], method=method["index"], dispatch="open-delegate",
                                    signatureTypeIndex=index, openBoundary=boundary.key))
    return True
