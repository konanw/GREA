"""Bind CLR identities at open calls without changing nominal TypeDef storage."""

from .array_elements import vector_element
from .global_lowering import FRAMEWORK_TYPES, framework_type
from .layout import ByReference, Gap, ReferenceVector, VECTOR_TYPES, WIDTH
from .open_closure import Boundary


ARRAY = FRAMEWORK_TYPES["System", "Array"]
TYPE = FRAMEWORK_TYPES["System", "Type"]
FRAMEWORK_REFS = (ARRAY, TYPE)


def scalar_payload(layout, owner):
    if layout.bits[owner] & 3 != 1:
        return None
    from .behavior_references import CLR

    if layout.names[owner] not in {("System", name) for name in CLR.values()}:
        return None
    field = layout.payload(owner)
    if field and layout.names[owner] == ("System", CLR.get(field.kind)):
        return field.kind
    return None


def supported_operand(layout, kind):
    return (kind in WIDTH or kind in VECTOR_TYPES
            or isinstance(kind, ReferenceVector) and kind.rank == 1 and kind.element in WIDTH
            or isinstance(kind, int) and (layout.is_ref(kind) or layout.bits[kind] & 2))


def projected_parameter(layout, kind):
    if isinstance(kind, int) and layout.is_ref(kind):
        name = framework_type(layout, kind)
        if name in FRAMEWORK_REFS or name == "string":
            return name
    return kind


def framework_signature(layout, method, address):
    """Rebind the CLR reference and the ordinary register parameters on both runners."""
    owner = method["declaringType"]
    if (layout.types[owner]["genericContainerIndex"] >= 0 or method["genericContainerIndex"] >= 0
            or method["flags"] & 0x400 or layout.method_address(method) != address):
        raise Gap("unproven framework call identity")
    layout.elf.offset(address, 4, executable=True)
    kinds = tuple(kind for kind, _ in layout.parameters(method, layout.signature_kind))
    result = layout.signature_kind(method["returnTypeIndex"])
    instance = not method["flags"] & 16 and method["name"] != ".ctor"
    if not layout.is_ref(owner):
        # A core-library scalar receiver passes its payload by reference.
        if (layout.assembly[owner] == "mscorlib" and instance
                and (payload := scalar_payload(layout, owner)) is not None
                and all(supported_operand(layout, kind) for kind in kinds)
                and (result == "void" or supported_operand(layout, result))):
            return result, tuple((kind, f"arg{i}") for i, kind in enumerate((ByReference(payload, "ref"), *kinds)))
        raise Gap("unsupported framework receiver signature")
    adapted = tuple(projected_parameter(layout, kind) for kind in kinds)
    if (projected_parameter(layout, owner) == ARRAY and instance
            and method["name"] != ".cctor" and all(supported_operand(layout, kind) for kind in kinds)
            and (result == "void" or supported_operand(layout, result))):
        kinds = (ARRAY, *adapted)
    elif (projected_parameter(layout, owner) == "string" and instance
            and all(supported_operand(layout, kind) for kind in kinds)
            and (result == "void" or supported_operand(layout, result))):
        kinds = ("string", *kinds)
    elif (adapted != kinds and method["name"] not in (".ctor", ".cctor")
          and all(k in FRAMEWORK_REFS or layout.is_ref(k) or layout.scalar(k) in WIDTH for k in adapted)
          and (result == "void" or result in WIDTH or layout.is_ref(result))):
        kinds = adapted if method["flags"] & 16 else (owner, *adapted)
    else:
        raise Gap("unsupported framework receiver signature")
    return result, tuple((kind, f"arg{i}") for i, kind in enumerate(kinds))


def emit_scalar_receiver(lower, target, pc, address, regs, lines, frame):
    """A core-library value-type instance call on a proven writable payload address."""
    from .address_arguments import field_address, readonly_scalar_leaf
    from .array_elements import ArrayData
    from .receiver_storage import first_member, guarded_scalar_read
    from .lowering import ManagedAddress, Value
    from .scalar_addressing import RebasedAddress

    layout = lower.layout
    owner = target["declaringType"]
    value = regs.get("g0")
    if (value is None or value.width != 64 or layout.assembly[owner] != "mscorlib"
            or frame is None or target["flags"] & 16 or target["name"] == ".ctor"
            or value.defined_low or value.high_unknown):
        return None
    # An unboxed struct this and its first nested field can share x0.
    # Bind the actual writable leaf, keeping the original register for
    # subsequent reads of the containing value through saved aliases.
    container = (value.receiver and isinstance(value.kind, int) and value.kind != owner
                 and layout.bits[value.kind] & 3 == 1)
    if not container and not isinstance(value.kind, (ManagedAddress, RebasedAddress, ArrayData)):
        return None
    payload = scalar_payload(layout, owner)
    if payload is None or readonly_scalar_leaf(layout.elf, address):
        return None
    if container:
        record = layout.value_record(value.kind)
        if not record.register_layout or not record.leaves:
            return None
        leaf = record.leaves[0]
        if leaf.offset or leaf.kind != payload or leaf.size != WIDTH[payload]:
            return None
        lower.fields.update(leaf.path)
        value = Value(ManagedAddress(payload, "ref"), leaf.access(value.text), 64)
        regs = dict(regs, g0=value)
    if isinstance(value.kind, RebasedAddress):
        value = field_address(lower, value.kind.base, value.kind.offset)
    if isinstance(value.kind, ArrayData):
        array = value.kind.array
        bound = array.minimum_length if array.vector_length is None else array.vector_length
        if (value.kind.element != payload or not array.nonnull or not array.text or bound < 1
                or payload in ("nint", "nuint")):
            return None
        value = Value(ManagedAddress(payload, "ref"), f"({array.text})[0]", 64)
    value = first_member(lower, value, payload)
    if value.kind.element != payload:
        return None
    if value.kind.mode == "byval" and guarded_scalar_read(lower, address, payload):
        # This field is in the caller's private by-value parameter.
        value = Value(ManagedAddress(payload, "ref"), value.text, 64)
    if value.kind.mode != "ref":
        return None
    regs = dict(regs, g0=value)
    try:
        result, params = framework_signature(layout, target, address)
    except ValueError as error:
        raise Gap("unproven framework receiver signature or entry") from error
    if lower.receiver_forms.setdefault(pc, "scalar") != "scalar":
        raise Gap("mixed direct receiver forms at one call site")
    lower.features.add("scalar-framework-receiver")
    return result, params, lower.call_arguments(params, regs, frame=frame, lines=lines)


def projected_arguments(lower, target, address, regs):
    """Use the same signature to place every argument on both runners."""
    from .lowering import read_reg, reg_key
    from .scalar_stack import parameter_location

    layout = lower.layout
    values = [regs.get(f"g{i}") for i in range(8)]
    if not any(v and (v.kind in ("managed-type", "string") or vector_element(v.kind) is not None)
               for v in values):
        return None
    try:
        result, params = framework_signature(layout, target, address)
    except ValueError:
        return None
    gp = fp = 0
    operands = []
    projected = False
    for i, (kind, _) in enumerate(params):
        # Framework references use the same single GP slot as object. Only
        # their CLR spellings change, never use object as a fallback cast.
        abi = "object" if kind in FRAMEWORK_REFS else kind
        names, gp, fp, slot, _ = parameter_location(lower, abi, gp, fp, None, 0)
        if slot is not None:
            return None
        raw = regs.get(reg_key(names[0]))
        if raw is None:
            return None
        if i == 0 and not target["flags"] & 16:
            matches = vector_element(raw.kind) is not None if kind == ARRAY else raw.kind == kind
            if (not matches or not (raw.nonnull or raw.receiver) or raw.known_null or not raw.text
                    or raw.width != 64 or raw.defined_low or raw.high_unknown):
                return None
            projected = kind == "string"
        if kind in FRAMEWORK_REFS:
            if raw.width != 64:
                return None
            if raw.immediate == 0 or raw.known_null:
                operands.append(("null", None))
                continue
            if not raw.text or not (kind == TYPE and raw.kind == "managed-type"
                                    or kind == ARRAY and vector_element(raw.kind) is not None):
                return None
            projected = True
            operands.append((raw.text, None))
        else:
            # A string may also be a core library TypeDef parameter. Its
            # nominal object representation cannot stand in for a CLR string.
            if kind == "string" and raw.kind == "string":
                projected = True
            operands.append((names[0], kind))
    if not projected:
        return None
    args = [source if kind is None else lower.convert(read_reg(regs, source), kind)
            for source, kind in operands]
    return result, params, args


def emit_framework_call(lower, target, pc, address, regs, lines, *, frame=None):
    """Keep a registered call, including writes and exceptions, as a typed open boundary."""
    if lower.layout.is_ref(target["declaringType"]):
        bound = projected_arguments(lower, target, address, regs)
    else:
        bound = emit_scalar_receiver(lower, target, pc, address, regs, lines, frame)
    if bound is None:
        return False
    result, params, args = bound
    boundary = Boundary(target["index"], framework=True)
    lower.call_result(result, f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join(args)})", regs, lines)
    lower.open_specs[boundary] = result, params
    lower.call_bindings.append(dict(pc=pc, target=address, method=target["index"], dispatch="open-framework",
                                    openBoundary=boundary.key))
    lower.features.add("open-framework-call")
    return True
