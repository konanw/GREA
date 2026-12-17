"""Read a boxed v29 record through an exact-class-guarded interior alias."""

from dataclasses import dataclass, replace
import re

from .layout import Gap, WIDTH
from .lowering import Value, clobber_call_registers, reg_key, storage_width
from .player_eh import scalar_exception_escapes


@dataclass(frozen=True)
class BoxInterior:
    owner: int
    reference: str


def payload(layout, owner):
    """Require a flat nominal record of naturally aligned scalars or enums."""
    if (not isinstance(owner, int) or layout.bits[owner] & 3 != 1
            or layout.types[owner]["genericContainerIndex"] >= 0):
        raise Gap("unproven boxed record type")
    record = layout.value_record(owner)
    if (not record.register_layout or record.size > 4096 - 16
            or sum(leaf.size for leaf in record.leaves) != record.size
            or any(len(leaf.path) != 1 or layout.is_ref(leaf.kind)
                   or isinstance(leaf.kind, int) and not layout.bits[leaf.kind] & 2
                   or layout.scalar(leaf.kind) not in WIDTH or leaf.kind in ("nint", "nuint")
                   for leaf in record.leaves)):
        raise Gap("unproven boxed record layout")
    return tuple(leaf.path[0] for leaf in record.leaves)


def guarded_unbox(lower, pos, source, target, regs, frame, depth):
    """Consume only the matched arm's MOV X0 + BL. The miss retains its own registers."""
    _, branch, label = lower.code[pos + 1]
    if branch not in ("b.eq", "b.ne"):
        raise Gap("unproven boxed class branch")
    to = lower.target(label, pos + 1)
    hit, miss = (to, pos + 2) if branch == "b.eq" else (pos + 2, to)
    owner, reference = target.address, source.kind.reference
    slot = target.literal_slot
    layout = lower.layout
    index = layout.types[owner]["byvalTypeIndex"]
    if (owner != lower.owner or lower.static or hit + 2 >= len(lower.code)
            or not any(kind == "object" and reference == "@" + name for kind, name in lower.params)
            or lower.bindings is None or layout.globals.direct_slot(slot) != (slot, 1, index)
            or layout.kind(index) != owner or layout.descriptor(index)[1] & 0x7f00ffff):
        raise Gap("unproven boxed record identity")
    fields = payload(layout, owner)
    matched, prefix = regs.copy(), []
    # An optional instance read belongs only to the matched edge. Replay it
    # before checking the argument, since it may overwrite a saved alias.
    if lower.code[hit][1] == "ldr":
        load = re.fullmatch(r"[wx]\d+, \[(x\d+)\]", lower.code[hit][2])
        base = matched.get(reg_key(load[1])) if load else None
        if not base or not base.receiver or base.kind != owner or hit + 3 >= len(lower.code):
            raise Gap("unproven boxed record receiver load")
        lower.memory("ldr", lower.code[hit][2], matched, prefix, frame=frame.copy())
        hit += 1
    (_, op, text), (pc, call, operand) = lower.code[hit:hit + 2]
    move = re.fullmatch(r"x0, (x\d+)", text)
    obj = matched.get(reg_key(move[1])) if move else None
    address = int(operand[1:], 0) if call == "bl" else None
    if (op != "mov" or not obj or obj.kind != "object" or not obj.nonnull or obj.text != reference
            or address is None or address in lower.targets or lower.bindings.runtime.role(address) != "unbox"
            or not scalar_exception_escapes(layout.elf, lower.code, hit + 1)):
        raise Gap("unproven boxed record unbox call")
    clobber_call_registers(matched)
    matched.pop("g30", None)
    # Keep the box, not a copied struct or a managed numeric address. A
    # register copy retains identity. Each load snapshots one named field.
    matched["g0"] = Value(BoxInterior(owner, reference), "", 64)
    lower.fields.update(fields)
    lower.features.update(("exact-class-test", "boxed-record-read"))
    lower.call_bindings.append(dict(pc=pc, target=address, runtime="unbox", metadataSlot=slot,
                                    signatureTypeIndex=index, typeIndex=owner))
    success = prefix + lower.path(hit + 2, matched, None, depth + 1, frame.copy())
    failure = lower.path(miss, regs.copy(), None, depth + 1, frame.copy())
    test = f"(((object)({reference})).GetType() == typeof({layout.type_name(owner)}))"
    return [f"if ({test})", "{", *("    " + line for line in success), "}", *failure]


def read_member(lower, alias, op, reg, offset, regs, lines):
    if op not in ("ldr", "ldur", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw") or reg.startswith("q"):
        raise Gap("unsupported boxed record alias write or transfer")
    field = lower.layout.field_map(alias.owner).get(offset)
    width = storage_width(op, reg)
    if not field or field not in lower.fields or WIDTH[lower.layout.scalar(field.kind)] > width:
        raise Gap("unproven boxed record member access")
    base = f"(({lower.layout.type_name(alias.owner)})({alias.reference}))"
    if WIDTH[lower.layout.scalar(field.kind)] < width:
        from .packed_fields import packed_instance

        packed_instance(lower, op, reg, base, alias.owner, offset, width, regs, lines, live=True)
    else:
        lower.access_storage(op, reg, field.kind, f"{base}.@{field.name}", regs, lines)
    lower.features.add("field-read")


def heap_record(builder, owner):
    """Independently place the fixture members after the two-word box header."""
    name = builder.cases.type_name(owner)
    members = payload(builder.layout, owner)
    spec = builder.types.setdefault(name, dict(fields={}, size=16))
    spec["size"] = 16 + builder.layout.value_record(owner).size
    for field in members:
        builder.field(replace(field, offset=16 + field.offset), spec)
    return name, {f.index for f in members}
