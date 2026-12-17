"""Project fixed-offset instance slots of closed generic reference receivers."""

from dataclasses import replace

from .layout import ClosedReference, Gap, ReferenceVector, WIDTH
from .player_generic_constructors import reference_prefix
from .registered_fields import instance_size


def closed_fields(layout, closed, *, through=None):
    """Pair each shared C# declaration with the type of this instantiation."""
    registration = layout.signature_registration
    owner = closed.definition
    definition = layout.types[owner]
    parent = definition["parentTypeIndex"]
    if not layout.is_ref(closed) or definition["flags"] & 0x38 or parent < 0:
        raise Gap("unproven closed receiver class layout")
    if layout.bits[owner] & 0xffc0 == 0xc00:
        from .closed_values import byref_like, declaration_field

        # The complete layout also accounts for VARs, embedded records and
        # reused base tail padding. A conflicting registration is fatal.
        if byref_like(layout, closed):
            raise Gap("stack-only closed receiver argument")
        labels = {f"T{i}" for i in range(len(closed.arguments))}
        slots = {}
        for field in layout.instance_layouts.instance(closed).fields:
            if through is not None and field.offset > through:
                break
            kind = field.kind
            if not (kind in WIDTH or layout.is_ref(kind)
                    or isinstance(kind, int) and layout.bits[kind] & 2 and layout.scalar(kind) in WIDTH):
                continue  # Sizing the record or pointer does not authorize access to it.
            if field.name in labels:
                raise Gap("ambiguous generic field name")
            declaration = declaration_field(layout, field)
            slots[field.offset] = (replace(declaration, offset=field.offset), kind)
        return slots
    first, parameters = registration.generic_parameters(owner)
    if len(parameters) != len(closed.arguments):
        raise Gap("closed receiver arity mismatch")
    base = layout.kind(parent)
    if registration.generic_type(parent, closed) != base:
        raise Gap("unproven closed receiver class layout")
    start = 16
    if base != "object":
        from .receiver_classes import hierarchy

        if (not isinstance(base, int) or not layout.is_ref(base) or layout.types[base]["flags"] & 0x138
                or layout.types[base]["genericContainerIndex"] >= 0):
            raise Gap("unproven closed receiver class layout")
        hierarchy(layout, base)
        start = instance_size(layout, base)
        if start < 16 or start % 8:
            raise Gap("unproven closed receiver class layout")
    members = layout.instance_fields(owner)

    def resolve(index, context):
        # The array slot is a reference even when the Player cannot lower its
        # element. Bind VAR here, before computing offsets of later fields.
        _, bits = layout.descriptor(index)
        if bits >> 16 & 255 == 0x1d and not bits & 0x7f000000:
            descriptor = layout.elf.pointer(layout.type_ptrs + 8 * index)
            element = registration.type_pointers.get(layout.elf.pointer(descriptor))
            if element is not None:
                datum, flags = layout.descriptor(element)
                if flags >> 16 & 255 == 0x13:
                    if flags & 0x7f000000 or not first <= datum < first + len(parameters):
                        raise Gap("unbound closed receiver array parameter")
                    return ReferenceVector(context.arguments[datum - first])
        return registration.generic_type(index, context)

    slots = reference_prefix(registration, (closed,), start, through, resolve=resolve)
    result = {}
    for number, (offset, (source, kind, declaring)) in enumerate(slots.items()):
        # Require a pointer-aligned first member after a concrete base. A
        # smaller field could reuse the tail padding of its native layout.
        if not number and base != "object" and not layout.is_ref(kind):
            raise Gap("unproven closed receiver class layout")
        if number >= len(members) or declaring != owner:
            raise Gap("missing closed receiver field registration")
        field = members[number]
        # Generic definitions may have zero placeholders. Nonzero native
        # offsets must agree with the inflated, naturally aligned prefix.
        if field.index != source["index"] or field.offset not in (0, offset):
            raise Gap("conflicting closed receiver field offset")
        index = source["typeIndex"]
        _, bits = layout.descriptor(index)
        if bits & 0x7f000000 or field.name in {f"T{i}" for i in range(len(parameters))}:
            raise Gap("unsupported closed receiver field declaration")
        if bits >> 16 & 255 == 0x1d:
            context = ClosedReference(owner, tuple(f"T{i}" for i in range(len(parameters))))
            declaration = resolve(index, context)
            if not isinstance(declaration, ReferenceVector):
                declaration = kind = layout.signature_kind(index)
        elif bits >> 16 & 255 == 0x15 and isinstance(kind, ClosedReference) and layout.is_ref(kind):
            # The field itself is always a pointer. Emit its original type
            # parameters, never the first instantiation seen by the lifter.
            context = ClosedReference(owner, tuple(f"T{i}" for i in range(len(parameters))))
            declaration = registration.generic_type(index, context)
            if not isinstance(declaration, ClosedReference) or declaration.definition != kind.definition:
                raise Gap("unsupported closed receiver field prefix")
        elif field.kind is not None and field.kind == kind and (kind in WIDTH or layout.is_ref(kind)):
            declaration = kind
        else:
            # A preceding T could change every subsequent offset. Do not
            # merge incompatible layouts into one projected generic class.
            raise Gap("unsupported closed receiver field prefix")
        result[offset] = (replace(field, kind=declaration, offset=offset), kind)
    return result


def closed_access(lower, receiver, op, register, offset, regs, lines):
    if not isinstance(receiver.kind, ClosedReference) or not lower.layout.is_ref(receiver.kind):
        return False
    if not receiver.nonnull or not receiver.text:
        raise Gap("unproven non-null closed field receiver")
    slot = closed_fields(lower.layout, receiver.kind, through=offset).get(offset)
    if slot is None:
        raise Gap("unbound closed receiver field offset")
    field, kind = slot
    lower.access_storage(op, register, kind, f"{receiver.text}.@{field.name}", regs, lines)
    if op == "ldr" and offset == 16 and field.name == "_items" and receiver.allocation is not None:
        from .lowering import reg_key

        lower.list_snapshots[regs[reg_key(register)].text] = receiver, kind
    lower.fields.add(field)
    lower.features.update(("closed-receiver-field", "field-write" if op.startswith("st") else "field-read"))
    return True


def guarded_field_addresses(lower, pos, regs, lines):
    """Select one or two live field aliases under the same receiver null test."""
    import re

    from .address_arguments import field_address
    from .address_selection import select_address
    from .lowering import ManagedAddress, integer, reg_key

    ops = lower.code[pos:pos + 5]
    if len(ops) < 3:
        return None
    count = 2 if ops[1][1] == "add" else 1
    if len(ops) < 2 * count + 1 or ops[count][1] != "cmp":
        return None
    if (count == 1 and len(ops) > 3 and ops[3][1] == "ldr"
            and ops[3][2].endswith(", [" + ops[2][2].split(", ")[0] + "]")):
        return None  # Preserve the direct conditional load below.
    guard = re.fullmatch(r"(x\d+), #0", ops[count][2])
    if not guard:
        return None
    base = regs.get(reg_key(guard[1]))
    if (not base or not isinstance(base.kind, int) or not lower.layout.is_ref(base.kind)
            or not base.text or base.nonnull or base.receiver):
        return None
    aliases, pending = [], set()
    for _, _, text in ops[:count]:
        add = re.fullmatch(rf"(x\d+), {guard[1]}, #(0x[0-9a-f]+|\d+)", text)
        if not add or add[1] == guard[1] or add[1] in pending:
            return None
        pending.add(add[1])
        aliases.append((add[1], int(add[2], 0)))
    selections, written = [], set()
    for (source, offset), (_, op, text) in zip(aliases, ops[count + 1:]):
        select = re.fullmatch(rf"(x\d+), (x\d+), {source}, eq", text)
        if (op != "csel" or not select or select[2] in pending | written or select[1] in pending):
            return None
        fallback = regs.get(reg_key(select[2]))
        if not fallback or not isinstance(fallback.kind, ManagedAddress):
            return None
        selections.append((select[1], fallback, offset))
        written.add(select[1])
    flags = (base, integer(0, 64), 64)
    test = f"object.ReferenceEquals({base.text}, null)"
    for source in pending:
        regs.pop(reg_key(source), None)
    for dest, fallback, offset in selections:
        field = field_address(lower, replace(base, nonnull=True), offset)
        regs[reg_key(dest)] = select_address(lower, fallback, field, test, lines, flags, "eq")
    lower.features.add("guarded-field-address")
    return pos + 2 * count + 1, flags


def conditional_field_load(lower, pos, regs, frame, lines):
    """Fold ADD/CMP/CSEL/LDR only where the field is selected on the non-null arm."""
    import re

    from .address_arguments import field_address
    from .lowering import ManagedAddress, integer, reg_key, storage_width
    from .scalar_addressing import stack_address

    if selected := guarded_field_addresses(lower, pos, regs, lines):
        return selected
    ops = lower.code[pos:pos + 5]
    if len(ops) < 4 or ops[1][1] != "cmp":
        return None
    add = re.fullmatch(r"(x\d+), (x\d+), #(0x[0-9a-f]+|\d+)", ops[0][2])
    if not add or add[1] == add[2] or ops[1][2] != f"{add[2]}, #0":
        return None
    base = regs.get(reg_key(add[2]))
    if (base is None or not isinstance(base.kind, int) or not lower.layout.is_ref(base.kind)
            or not base.text or base.nonnull or base.receiver):
        return None
    i = 3 if ops[2][1] == "add" else 2
    if len(ops) <= i + 1 or ops[i][1] != "csel" or ops[i + 1][1] != "ldr":
        return None
    select = re.fullmatch(rf"(x\d+), (x\d+), {add[1]}, eq", ops[i][2])
    if not select or select[2] == add[1]:
        return None
    load = re.fullmatch(rf"([wx]\d+), \[{select[1]}\]", ops[i + 1][2])
    if not load:
        return None
    width = storage_width("ldr", load[1])
    address = field_address(lower, replace(base, nonnull=True), int(add[3], 0))
    kind = address.kind.element
    if kind not in WIDTH and not lower.layout.is_ref(kind) or width != WIDTH.get(kind, 8):
        raise Gap("conditional field load width or type")
    other = regs.get(reg_key(select[2]))
    literal = False
    if i == 3:
        stack = stack_address("add", ops[2][2], frame)
        if not stack or stack[0] != reg_key(select[2]):
            return None
        value = frame.slots.get((stack[1].kind.offset, width))
        if value is None or value.width != width * 8 or value.immediate != 0:
            raise Gap("conditional field fallback needs a zero stack slot")
        fallback = lower.convert(value, kind)
        regs[stack[0]] = stack[1]
    elif other and isinstance(other.kind, ManagedAddress) and other.kind.mode == "ref" and other.kind.element == kind:
        fallback = other.text
    elif (other and other.kind in ("literal-address", "metadata-slot") and kind == "string"
          and lower.global_memory is not None and other.address in frame.initialized
          and lower.global_memory.index.direct_slot(other.address)[1] == 5):
        fallback = lower.global_memory.slot_value(other.address).text
        literal = True
    else:
        raise Gap("unproven conditional field fallback")
    target = f"(object.ReferenceEquals({base.text}, null) ? {fallback} : {address.text})"
    regs.pop(reg_key(add[1]), None)
    regs.pop(reg_key(select[1]), None)
    lower.access_storage("ldr", load[1], kind, target, regs, lines)
    if literal:
        key = reg_key(load[1])
        regs[key] = replace(regs[key], literal_slot=-lower.locals)
        lower.features.add("conditional-string-literal")
    lower.features.update(("conditional-field-load", "field-read"))
    return pos + i + 2, (base, integer(0, 64), 64)
