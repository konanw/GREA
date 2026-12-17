"""Checked interior addresses of shared records returned through open calls."""

from dataclasses import replace
import re

from .components import projected_type_definitions
from .layout import ClosedReference, Gap, WIDTH


def returned_field(layout, holder):
    """Inflate one final VAR after a fixed scalar prefix on a direct object subclass."""
    owner = holder.definition
    definition = layout.types[owner]
    members = layout.instance_fields(owner)
    if (not members or not layout.is_ref(holder) or definition["flags"] & 0x38 or definition["parentTypeIndex"] < 0
            or layout.kind(definition["parentTypeIndex"]) != "object"):
        raise Gap("unproven shared address holder")
    first, names = layout.signature_registration.generic_parameters(owner)
    if len(names) != len(holder.arguments):
        raise Gap("unproven shared address holder arity")
    end = 16
    for field in members[:-1]:
        if field.kind not in WIDTH or layout.is_ref(field.kind):
            raise Gap("unproven shared address holder prefix")
        size = WIDTH[field.kind]
        at = (end + size - 1) & -size
        if field.offset not in (0, at):
            raise Gap("unproven shared address holder offset")
        end = at + size
    field = members[-1]
    ordinal, bits = layout.descriptor(layout.fields[field.index]["typeIndex"])
    if (bits & 0x7fff0000 != 0x130000 or not first <= ordinal < first + len(names)
            or field.name in {f"T{i}" for i in range(len(names))}):
        raise Gap("unproven shared returned field")
    element = holder.arguments[ordinal - first]
    record = layout.value_record(element)
    at = (end + record.alignment - 1) & -record.alignment
    if not record.register_layout or field.offset not in (0, at):
        raise Gap("unproven shared returned field alignment")
    return replace(field, kind=f"T{ordinal - first}"), element, at


def static_holder(lower, value, wrapper, holder, frame):
    """Bind the exact reference leaf inside a registered static value field."""
    from .player_aggregates import use_record
    from .scalar_addressing import rebase

    base, offset = rebase(value, 0)
    if (base.kind != "static-storage" or not isinstance(base.address, int)
            or frame is None or lower.global_memory is None or offset % 8):
        raise Gap("unproven shared address receiver slot")
    memory = lower.global_memory
    field, declaration, own = memory.checked_field(base, offset, frame.initialized, read=True)
    record = lower.layout.value_record(field.kind)
    if record.register_layout and field.offset % record.alignment == 0:
        for leaf in record.leaves:
            if (field.offset + leaf.offset == offset and leaf.size == 8 and leaf.kind == holder
                    and len(leaf.path) >= 2 and leaf.path[-2].kind == wrapper):
                use_record(lower, record)
                memory.record_static_field(base, field, own, declaration)
                lower.features.update(("static-field-read", "shared-static-receiver"))
                return leaf.access(f"{lower.layout.type_name(field.owner)}.@{field.name}")
    raise Gap("unproven shared address receiver slot")


def field_result(shared, lower, pc, target, signature, regs, lines, *, frame=None):
    """Inline exactly a checked field-address getter. Snapshot the holder, not its payload."""
    from .lowering import ManagedAddress, Value, clobber_call_registers, read_reg
    from .scalar_eh import check_escape

    layout = lower.layout
    code = shared.runtime.instructions(target, limit=28)
    if (signature.parameters or target in layout.elf.exception_tables or len(code) != 7
            or code[:3] != (("str", "x30, [sp, #-0x10]!"), ("ldr", "x8, [x0]"),
                            ("cbz", f"x8, #{target + 24:#x}"))
            or code[3][0] != "add" or not re.fullmatch(r"x0, x8, #(?:0x[0-9a-f]+|[0-9]+)", code[3][1])
            or code[4:6] != (("ldr", "x30, [sp], #0x10"), ("ret", ""))
            or (helper := shared.runtime.destination(code[6], "bl")) is None
            or shared.runtime.role(helper) != "NullReferenceException"):
        raise Gap("unproven shared by-reference call ABI")
    offset = int(code[3][1].split("#")[1], 0)
    wrapper = layout.value_record(signature.receiver)
    holder = wrapper.leaves[0].kind
    if (wrapper.size != 8 or len(wrapper.leaves) != 1 or not isinstance(holder, ClosedReference)
            or not layout.is_ref(holder)):
        raise Gap("unproven shared address receiver")
    element = signature.result.element
    field, kind, at = returned_field(layout, holder)
    if at != offset or kind != element:
        raise Gap("shared returned field disagrees with getter")
    value = read_reg(regs, "x0")
    if isinstance(value.kind, ManagedAddress) and value.kind.element == holder and value.kind.mode in ("ref", "in"):
        source = value.text
    elif value.receiver and isinstance(value.kind, int) and not layout.is_ref(value.kind):
        leaf = layout.value_record(value.kind).leaves[0]
        if leaf.offset or leaf.kind != holder:
            raise Gap("unproven shared address receiver slot")
        lower.fields.update(leaf.path)
        source = leaf.access(value.text)
    else:
        source = static_holder(lower, value, signature.receiver, holder, frame)
    check_escape(lower, pc, "shared field address has a native exception handler")
    lower.fields.add(field)
    lower.types.update(projected_type_definitions(holder))
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.extend([f"var {name} = {source};", f"if (object.ReferenceEquals({name}, null))",
                  "    throw new global::System.NullReferenceException();"])
    clobber_call_registers(regs)
    regs["g0"] = Value(ManagedAddress(element, "in"), f"{name}.@{field.name}", 64)
    lower.features.update(("shared-field-address", "field-read", "null-exception"))
    return field.index, helper


def static_getter_fields(layout, field, bindings):
    """Rebind a static getter for zero-initialized heap fixtures.

    Compare the full static record, including its null references. The
    returned member belongs to the holder, not to a separate fixture root.
    """
    from .layout import ByReference
    from .shared_calls import SharedCalls

    if not isinstance(field.kind, int) or layout.bits[field.kind] & 3 != 1:
        return set()
    record = layout.value_record(field.kind)
    if (not record.register_layout or field.offset % record.alignment
            or any(leaf.kind in ("nint", "nuint") for leaf in record.leaves)):
        return set()
    members = set()
    for call in bindings:
        if "returnedField" not in call:
            continue
        shared = SharedCalls(layout.signature_registration, None)
        signature = shared.signature(call["target"], call["methodSpec"])
        if not signature or not isinstance(signature.result, ByReference):
            raise Gap("Heap fixture lacks a shared address signature")
        for leaf in record.leaves:
            if (len(leaf.path) < 2 or leaf.path[-2].kind != signature.receiver
                    or not isinstance(leaf.kind, ClosedReference) or not layout.is_ref(leaf.kind)):
                continue
            slot, element, _ = returned_field(layout, leaf.kind)
            if slot.index != call["returnedField"] or element != signature.result.element:
                raise Gap("Heap fixture shared getter field differs from its registration")
            members.add(slot.index)
            for item in layout.value_record(element).leaves:
                members.update(f.index for f in item.path)
    return members
