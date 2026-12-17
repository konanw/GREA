"""AArch64 strong compare-exchange on one registered reference field."""

from .layout import Gap


def compare_exchange_body(address, code):
    """Both exits return the observed word and pass through the full barrier."""
    return tuple(code) == (
        ("mov", "x8, x0"), ("ldaxr", "x0, [x8]"), ("cmp", "x0, x2"),
        ("b.ne", f"#{address + 28:#x}"), ("stlxr", "w9, x1, [x8]"),
        ("cbnz", f"w9, #{address + 4:#x}"), ("b", f"#{address + 32:#x}"),
        ("clrex", ""), ("dmb", "ish"), ("ret", ""))


def compare_exchange_entry(image, address, code):
    if not compare_exchange_body(address, code):
        return False
    if (address % 4 or address in image.exception_tables or image.unread_relocations
            or any(at in image.relocations for at in range(address - 7, address + 40))):
        return False
    return any(start <= address <= end - 40 and flags & 3 == 1
               and offset + address - start == image.extents[address][0]
               for start, end, offset, flags in image.segments)


def reference_field(lower, location):
    from .lowering import ManagedAddress
    from .packed_fields import instance_leaves
    from .scalar_addressing import RebasedAddress

    pointer = location.kind
    if isinstance(pointer, RebasedAddress):
        base, offset = pointer.base, pointer.offset
    elif isinstance(pointer, ManagedAddress) and pointer.mode == "ref" and pointer.field_origin:
        base, offset = pointer.field_origin
    else:
        raise Gap("unbound or shared direct call (atomic requires an instance field)")
    layout = lower.layout
    if (not isinstance(base.kind, int) or not layout.is_ref(base.kind) or not base.text
            or not (base.receiver or base.nonnull) or base.known_null or base.width != 64
            or base.defined_low or base.high_unknown or base.literal_slot is not None
            or offset < 16 or offset % 8 or not layout.field_map(base.kind).get(offset)):
        raise Gap("unbound or shared direct call (atomic field address)")
    leaves = instance_leaves(layout, base.kind, offset, offset + 8)
    if (len(leaves) != 1 or len(leaves[0].path) != 1 or leaves[0].size != 8
            or not layout.is_ref(leaves[0].kind)):
        raise Gap("unbound or shared direct call (atomic requires one reference word)")
    field, = leaves[0].path
    if layout.descriptor(layout.fields[field.index]["typeIndex"])[1] & 0x20:
        raise Gap("unbound or shared direct call (atomic readonly field)")
    name = f"{base.text}.@{field.name}"
    if isinstance(pointer, ManagedAddress) and (pointer.element != field.kind or location.text != name):
        raise Gap("unbound or shared direct call (atomic field origin)")
    return field, name


def emit_compare_exchange(lower, pc, target, regs, lines):
    from .lowering import read_reg

    location, value, expected = (read_reg(regs, reg) for reg in ("x0", "x1", "x2"))
    if any(v.width != 64 or v.defined_low or v.high_unknown or v.literal_slot is not None
           for v in (location, value, expected)):
        raise Gap("unbound or shared direct call (atomic requires full reference identities)")
    if any(not v.text and not (v.immediate == 0 or v.known_null) for v in (value, expected)):
        raise Gap("unbound or shared direct call (atomic reference without an expression)")
    field, name = reference_field(lower, location)
    args = [lower.convert(v, field.kind) for v in (value, expected)]
    call = f"global::System.Threading.Interlocked.CompareExchange(ref {name}, {args[0]}, {args[1]})"
    lower.call_result(field.kind, call, regs, lines)
    lower.fields.add(field)
    lower.features.update(("atomic-reference-compare-exchange", "field-read", "field-write"))
    evidence = dict(pc=pc, target=target, runtime="compareExchangeReference", field=field.index)
    if evidence not in lower.call_bindings:
        lower.call_bindings.append(evidence)
