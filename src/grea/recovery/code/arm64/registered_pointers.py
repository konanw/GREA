"""Typed v29 PTR descriptors, distinct from managed addresses and native integers."""

from dataclasses import replace

from .layout import Gap, Pointer, WIDTH


def registered_pointer(registration, index):
    layout = registration.layout
    try:
        descriptor = layout.elf.pointer(layout.type_ptrs + 8 * index)
        pointee = registration.type_pointers[layout.elf.pointer(descriptor)]
        element = layout.kind(pointee)
    except (KeyError, ValueError) as error:
        raise Gap("unsupported registered signature type (unbound registered pointer element)") from error
    # Boolean memory may contain noncanonical bytes. Do not interpret these
    # through CLR bool loads. void* is opaque and cannot be dereferenced.
    if element != "void" and (element not in WIDTH or element == "bool" or layout.is_ref(element)):
        raise Gap("unsupported registered signature type (unproven unmanaged pointer element)")
    return Pointer(element)


def pointer_expression(value, kind):
    if value.width == 64 and value.kind == kind and not value.receiver and value.covers((1 << 64) - 1):
        return value.text
    if value.immediate == 0:
        return "null"
    raise Gap("unproven registered pointer conversion")


def pointer_memory(lower, op, reg, base, offset, regs, lines):
    from .lowering import storage_width

    kind = base.kind.element
    width = WIDTH.get(kind)
    if not width or offset % width or storage_width(op, reg) != width:
        raise Gap("registered pointer access width or displacement")
    if hasattr(lower, "pointer_bounds"):
        spec = lower.pointer_bounds.get(base.text)
        if offset < 0 or spec is None or spec["element"] != kind:
            raise Gap("Pointer fixture access outside its pinned argument")
        spec["length"] = max(spec["length"], offset // width + 1)
    target = f"({base.text})[{offset // width}]"
    lower.access_storage(op, reg, kind, target, regs, lines)
    lower.features.add("registered-pointer-access")


def pointer_field(lower, op, reg, base, offset, regs, lines):
    from .lowering import Value, read_reg, reg_key
    from .registered_fields import instance_size
    from .record_lanes import leaf_width, resolve_reference_field

    layout, owner = lower.layout, base.kind
    if not hasattr(layout, "size_ptrs") or layout.types[owner]["flags"] & 0x18 == 0x10:
        return False
    fields = layout.field_map(owner)
    field = fields.get(offset)
    if not field or field.kind is not None:
        return False
    index = layout.fields[field.index]["typeIndex"]
    if layout.descriptor(index)[1] & 0x7fff0000 != 0x0f0000:
        return False
    kind = layout.signature_kind(index)
    start = 16 if layout.is_ref(owner) else 0
    end = instance_size(layout, owner) - (16 - start)
    if (not isinstance(kind, Pointer) or op not in ("ldr", "ldur", "str", "stur")
            or not reg.startswith("x") or offset % 8 or not start <= offset <= end - 8):
        raise Gap("unproven registered pointer field access")
    for at, other in fields.items():
        if at == offset or at >= offset + 8:
            continue
        if not other or at < start or at > offset:
            raise Gap("overlapping registered pointer field")
        member = resolve_reference_field(layout, other, include_values=True).kind
        if member is None:
            member = layout.signature_kind(layout.fields[other.index]["typeIndex"])
        size = 8 if isinstance(member, Pointer) else leaf_width(layout, member)
        if at + (size or layout.value_record(member).size) > offset:
            raise Gap("overlapping registered pointer field")
    target = base.text + ".@" + field.name
    if op.startswith("st"):
        lines.append(f"{target} = {pointer_expression(read_reg(regs, reg), kind)};")
    else:
        lower.locals += 1
        name = f"{lower.local_prefix}{lower.locals}"
        lines.append(f"var {name} = {target};")
        regs[reg_key(reg)] = Value(kind, name, 64)
    lower.fields.add(replace(field, kind=kind))
    lower.features.update(("registered-pointer", "field-write" if op.startswith("st") else "field-read"))
    return True


def pointer_buffers(layout, row, method, parameters):
    """Re-lift closed leaves to bound every direct access before pinning a vector."""
    from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

    from .behavior_references import CLR
    from .lowering import Lowerer

    buffers = {str(i): {"element": kind.element, "length": 1}
               for i, (kind, _) in enumerate(parameters) if isinstance(kind, Pointer)}
    if not buffers:
        return {}
    if (row.get("closure") != "closed" or row.get("fields") or row.get("callees") or row.get("callBindings")
            or any(item["element"] not in CLR for item in buffers.values())):
        raise Gap("Pointer fixtures require a closed leaf without pointer escape")
    offset, size = row["fileOffset"], row["byteLength"]
    code = [(pc, op, args) for pc, _, op, args in Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(
        layout.elf.data[offset:offset + size], row["rva"])]
    if len(code) * 4 != size:
        raise Gap("Incomplete pointer fixture body")
    lower = Lowerer(layout, method["declaringType"], method, code, {}, ())
    lower.pointer_bounds = {"@" + parameters[int(i)][1]: spec for i, spec in buffers.items()}
    lower.lower()
    if lower.fields or lower.dependencies or lower.call_bindings:
        raise Gap("Pointer fixtures require a closed leaf without pointer escape")
    return buffers
