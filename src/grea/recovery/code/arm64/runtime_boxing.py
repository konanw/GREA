"""Bind scalar value boxes to registered classes and complete private spills."""

from .address_arguments import StackAddress
from .layout import Gap, WIDTH
from .lowering import Value, clobber_call_registers, read_reg
from .runtime_allocations import declared_methods

_SCALARS = dict(bool="Boolean", char="Char", sbyte="SByte", byte="Byte", short="Int16", ushort="UInt16",
                int="Int32", uint="UInt32", long="Int64", ulong="UInt64", float="Single", double="Double",
                nint="IntPtr", nuint="UIntPtr")


def scalar_class(layout, index, *, identity_only=False):
    """A class operand is a symbolic descriptor, never a native integer."""
    owner, bits = layout.descriptor(index)
    kind = layout.kind(index)
    if (owner >= len(layout.types) or layout.types[owner]["byvalTypeIndex"] != index
            or layout.types[owner]["genericContainerIndex"] >= 0 or not layout.bits[owner] & 1
            or bits & 0x7f00ffff
            or not identity_only and any(m["name"] == ".cctor" for m in declared_methods(layout, owner))):
        raise Gap("unproven scalar class identity or initialization")
    if isinstance(kind, int):
        if kind != owner:
            raise Gap("unproven boxed value type")
    elif (kind not in _SCALARS or layout.bits[owner] & 2
          or layout.assembly[owner] not in ("mscorlib", "System.Private.CoreLib")
          or layout.names[owner] != ("System", _SCALARS[kind])):
        raise Gap("unproven primitive class descriptor")
    return kind


def initialization_kind(layout, index):
    """Use the registered TypeDef only for a canonical scalar .cctor trigger."""
    from .runtime_class_init import class_initializer

    kind = layout.signature_kind(index)
    if kind not in _SCALARS:
        return kind
    owner, _ = layout.descriptor(index)
    if scalar_class(layout, index, identity_only=True) != kind:
        raise Gap("unproven scalar class identity or initialization")
    try:
        ctor = class_initializer(layout, owner)
    except Gap as error:
        raise Gap("unproven scalar class identity or initialization") from error
    if ctor is None:
        raise Gap("unproven scalar class identity or initialization")
    return owner


def zero_storage(layout, index):
    if scalar_class(layout, index) != "nint":
        raise Gap("unproven native integer class")
    owner, bits = layout.descriptor(index)
    size, members = layout.globals.static_layout(owner)
    if size != 8 or len(members) != 1:
        raise Gap("unproven native integer zero storage")
    (offset, field, attrs), = members
    if (offset or field["name"] != "Zero" or attrs != bits | 0x36
            or layout.descriptor(field["typeIndex"]) != (owner, attrs)):
        raise Gap("unproven native integer zero field")
    return field["index"]


def box_payload(layout, index, *, identity_only=False):
    kind = scalar_class(layout, index, identity_only=identity_only)
    owner, _ = layout.descriptor(index)
    if isinstance(kind, int) and not layout.bits[owner] & 2:
        # Unlike an enum, this is a nominal struct. Its sole instance field
        # must itself be a primitive and cover the complete unboxed payload.
        members = layout.instance_fields(owner)
        if len(members) != 1 or members[0].kind not in _SCALARS or members[0].offset:
            raise Gap("unproven boxed value type")
    field = layout.payload(owner)
    if (not field or field.kind not in _SCALARS or field.kind in ("nint", "nuint")
            or (layout.bits[owner] & 2 and field.kind in ("bool", "char", "float", "double"))
            or (not isinstance(kind, int) and field.kind != kind)):
        raise Gap("unproven boxed scalar payload")
    return kind, field.kind


def emit_box(lower, pc, address, regs, lines, frame):
    klass, source = read_reg(regs, "x0"), read_reg(regs, "x1").kind
    if (klass.kind not in ("metadata-class", "scalar-class", "scalar-init-class") or klass.literal_slot is None
            or not isinstance(source, StackAddress) or frame is None or source.epoch != frame.stack_epoch):
        raise Gap("runtime helper box requires typed VM operands")
    layout = lower.layout
    _, tag, index = layout.globals.direct_slot(klass.literal_slot)
    owner, _ = layout.descriptor(index)
    trigger = klass.kind == "scalar-init-class" or (
        klass.kind == "metadata-class" and isinstance(klass.address, int)
        and any(m["name"] == ".cctor" for m in declared_methods(layout, klass.address)))
    kind, scalar = box_payload(layout, index, identity_only=trigger)
    expected = owner if klass.kind == "scalar-init-class" else kind
    if tag != 1 or klass.address != expected:
        raise Gap("unproven boxed class slot")
    size = WIDTH[scalar]
    value = frame.slots.get((source.offset, size))
    if (source.offset % size or not frame.sp <= source.offset <= -size or value is None
            or value.kind not in WIDTH or layout.is_ref(value.kind) or value.receiver
            or value.defined_low and value.defined_low < size * 8):
        raise Gap("unproven boxed scalar spill")
    if (value.kind in ("float", "double")) != (scalar in ("float", "double")):
        from .player_blocks_support import scalar_field_bitcast

        value = scalar_field_bitcast(lower, value, size, scalar in ("float", "double"))
    evidence = {}
    if trigger:
        from .box_initialization import initializer
        from .scalar_eh import unprotected
        from .runtime_class_init import ready_key, run_initializer

        if (not getattr(lower.bindings, "open_closure", False) or lower.code[lower.pc[pc]][1] != "bl"
                or lower.code[0][0] in layout.elf.exception_tables
                and not unprotected(layout.elf, lower.code[0][0], len(lower.code)*4, pc)):
            raise Gap("unproven scalar class identity or initialization")
        owner, ctor, site = initializer(layout, lower.bindings.runtime, index)
        run_initializer(lower, owner, ctor, lines)
        evidence.update(typeIndex=owner, initializer=ctor["index"], boxAllocationPc=site)
        frame.initialized |= {ready_key(owner)}
        lower.features.add("box-class-initialization")
    if isinstance(kind, int):
        lower.types.add(kind)
        if not layout.bits[kind] & 2:
            evidence["boxField"] = layout.payload(kind).index
    if isinstance(kind, int) and layout.bits[kind] & 2:
        expression = f"({layout.type_name(kind)})({lower.convert(value, scalar)})"
    else:
        expression = lower.convert(value, kind)
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"object {name} = (object)({expression});")
    clobber_call_registers(regs)
    regs["g0"] = Value("object", name, 64, nonnull=True, allocation=pc)
    lower.features.update(("scalar-box", "object-allocation"))
    lower.call_bindings.append(dict(pc=pc, target=address, runtime="box", metadataSlot=klass.literal_slot,
                                    signatureTypeIndex=index, payload=scalar, stackOffset=source.offset - frame.sp,
                                    **evidence))
