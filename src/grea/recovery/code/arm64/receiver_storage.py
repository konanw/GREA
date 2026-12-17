"""Bind a receiver to the actual writable subobject at the same managed address."""

import re

from .layout import Gap, WIDTH


def first_member(lower, value, target, *, readonly=False):
    from .lowering import ManagedAddress, Value

    address = value.kind
    if (isinstance(address, ManagedAddress) and address.mode == "ref" and address.field_origin
            and address.element != target and isinstance(target, int) and lower.layout.bits[target] & 3 == 1):
        # An ADD may have named the first scalar leaf of a nested receiver.
        # Rebind only an enclosing field starting at precisely the same byte.
        from .player_aggregates import field_path

        base, offset = address.field_origin
        try:
            path = field_path(lower, base.kind, offset)
        except Gap:
            # An inherited scalar may have no path on the derived type.
            # Leave its original type and receiver checks intact.
            path = ()
        start = 0
        for i, field in enumerate(path[:-1]):
            start += field.offset
            if start == offset and field.kind == target and lower.layout.value_record(target).register_layout:
                from .packed_fields import instance_leaves

                instance_leaves(lower.layout, base.kind, offset, offset + lower.layout.value_record(target).size)
                lower.fields.update(path[:i + 1])
                lower.features.add("nested-value-receiver")
                access = base.text + "".join(".@" + f.name for f in path[:i + 1])
                return Value(ManagedAddress(target, "ref"), access, 64)
    modes = ("ref", "byval", "in") if readonly else ("ref", "byval")
    if (not isinstance(address, ManagedAddress) or address.mode not in modes
            or address.element == target or not isinstance(address.element, int)
            or lower.layout.bits[address.element] & 3 != 1 or not value.text):
        return value
    record = lower.layout.value_record(address.element)
    if not record.register_layout or not record.leaves or record.leaves[0].offset:
        return value
    path = []
    for field in record.leaves[0].path:
        if field.offset:
            break
        path.append(field)
        if field.kind == target:
            lower.fields.update(path)
            lower.features.add("nested-value-receiver")
            access = value.text + "".join(".@" + f.name for f in path)
            return Value(ManagedAddress(target, address.mode), access, 64)
    return value


def guarded_scalar_read(lower, address, payload):
    """Both arms must kill x0 and its only alias without exposing either pointer."""
    if (payload not in ("int", "uint", "long", "ulong") or lower.global_memory is None
            or address in lower.layout.elf.exception_tables):
        return False
    from .image import RuntimeFunctions

    code = RuntimeFunctions(lower.layout.elf).instructions(address, limit=256)
    if len(code) < 23 or code[:3] != (("str", "x22, [sp, #-0x30]!"), ("stp", "x21, x20, [sp, #0x10]"),
                                     ("stp", "x19, x30, [sp, #0x20]")):
        return False
    if (tuple(op for op, _ in code[3:9]) != ("adrp", "adrp", "adrp", "ldrb", "ldr", "ldr")
            or any(re.search(r"\b[wx]0\b", args) for _, args in code[3:9])
            or code[9:11] != (("mov", "x19, x0"), ("tbnz", f"w8, #0, #{address + 76:#x}"))):
        return False
    for start in (11, 14):
        page, load, call = code[start:start + 3]
        if (page[0] != "adrp" or not page[1].startswith("x0, ") or load[0] != "ldr"
                or not re.fullmatch(r"x0, \[x0(?:, #(?:0x[\da-f]+|\d+))?\]", load[1]) or call[0] != "bl"):
            return False
        entry = int(call[1][1:], 0)
        if entry in lower.targets or not lower.global_memory.runtime.entry(entry):
            return False
    dest = "x19" if WIDTH[payload] == 8 else "w19"
    return (code[17] == ("mov", "w8, #1") and code[18][0] == "strb"
            and re.fullmatch(r"w8, \[x22(?:, #(?:0x[\da-f]+|\d+))?\]", code[18][1]) is not None
            and code[19:22] == (("ldr", "x1, [x20]"), ("ldr", f"{dest}, [x19]"), ("mov", "x0, xzr")))


def computed_getter(code, record, result):
    """Match only field reads followed by register computation and RET."""
    if len(code) != 4 or code[-1] != ("ret", ""):
        return False
    members = {(leaf.offset, leaf.size): leaf.kind for leaf in record.leaves}
    op, args = code[0]
    if result == "bool" and op == "ldr" and code[1:3] == (("cmp", "w8, #0"), ("cset", "w0, ne")):
        load = re.fullmatch(r"w8, \[x0(?:, #(0x[\da-f]+|\d+))?\]", args)
        return bool(load and members.get((int(load[1] or "0", 0), 4)) in ("int", "uint"))
    if result == "float" and code[2] == ("fmul", "s0, s0, s1"):
        for i, (op, args) in enumerate(code[:2]):
            load = re.fullmatch(rf"s{i}, \[x0(?:, #(0x[\da-f]+|\d+))?\]", args)
            if op != "ldr" or not load or members.get((int(load[1] or "0", 0), 4)) != "float":
                return False
        return True
    return False


def writable_receiver(lower, value, owner, frame):
    """Resolve the original storage, never a copy of a possibly mutable receiver."""
    from .address_arguments import address_offsets
    from .array_elements import ArrayData, ELEMENTS, array_lvalue
    from .layout import Gap
    from .lowering import ManagedAddress, Value
    from .static_records import static_record

    if frame is None or value.width != 64 or value.high_unknown or value.defined_low:
        return value
    if isinstance(value.kind, ArrayData) and value.kind.element == owner:
        return array_lvalue(lower, value.kind.array, ELEMENTS)
    if isinstance(value.kind, ManagedAddress) and value.kind.mode == "out":
        element = value.kind.element
        if (element == owner and value.text and not value.kind.field_origin
                and all((value.text, at) in frame.writes for at in address_offsets(lower, element))):
            lower.features.add("assigned-out-receiver")
            return Value(ManagedAddress(element, "ref"), value.text, 64)
    if value.kind == "static-storage" and isinstance(value.address, int) and lower.global_memory is not None:
        memory = lower.global_memory
        field, declaration, own = memory.checked_field(value, 0, frame.initialized, read=False)
        if field.offset or field.kind != owner or not static_record(lower.layout, field):
            raise Gap("unproven static value receiver")
        memory.record_static_field(value, field, own, declaration)
        lower.features.update(("static-record-storage", "static-field-byref"))
        name = f"{lower.layout.type_name(field.owner)}.@{field.name}"
        return Value(ManagedAddress(owner, "ref"), name, 64)
    return value
