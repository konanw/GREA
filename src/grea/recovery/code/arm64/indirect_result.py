"""Recognize a complete registered field snapshot returned through AAPCS64 x8."""

import re

from .address_arguments import StackAddress, storage_path
from .layout import Gap
from .player_aggregates import abi_record, record_initializer, use_record
from .registered_fields import instance_size
from .stack_records import member_slot


_TRANSFER = re.compile(r"([wxq]\d+)(?:, ([wxq]\d+))?, \[(x\d+)(?:, #(0x[0-9a-f]+|\d+))?\]")
_STORE = re.compile(r"[wxsd](?:zr|\d+)(, [wxsd](?:zr|\d+))?, \[x8(?:, #(?:0x[0-9a-f]+|\d+))?\]")


def reserve_result(lower, result, regs, frame, stack_temps):
    """Reserve x8 before binding arguments. No address input may alias this interval."""
    record = abi_record(lower, result)
    if not record or record.hfa or record.size <= 16:
        return None
    address = regs.get("g8")
    if frame is None or not address or not isinstance(address.kind, StackAddress):
        raise Gap("unproven address result at call")
    at = address.kind.offset
    end = at + record.size
    if (address.kind.epoch != frame.stack_epoch or not frame.sp <= at or end > 0
            or at % record.alignment or not record.register_layout):
        raise Gap("unproven address result at call")
    if any(pos < end and at < pos + n for pos, n in stack_temps):
        raise Gap("overlapping private stack argument")
    # The normal call cleanup invalidates every prior spill including padding.
    stack_temps[at, record.size] = None
    return frame, at


def publish_result(lower, buffer, record, name):
    """A successful call defines each member, never the bytes between members."""
    if buffer is None:
        raise Gap("unproven address result at call")
    frame, at = buffer
    use_record(lower, record)
    for leaf in record.leaves:
        frame.store_slot(at + leaf.offset, leaf.size, member_slot(lower, leaf, name, record))
    lower.features.add("private-stack-indirect-result")


def stores_only(code):
    """There can be no read through an alias when the only operation is an x8 write."""
    return (len(code) >= 2 and code[-1][1:] == ("ret", "")
            and all(op in ("str", "stur", "stp") and (match := _STORE.fullmatch(text))
                    and bool(match[1]) == (op == "stp") for _, op, text in code[:-1]))


def result_constructor(lower, target, address, frame):
    """Accept a complete register-to-result store sequence with no alias reads."""
    from .image import RuntimeFunctions

    result = lower.indirect_result
    record = lower.result_record
    if (not result or not record or not target or target["declaringType"] != lower.result
            or target["name"] != ".ctor" or target["flags"] & 16 or frame is None
            or lower.signature_kind(target["returnTypeIndex"]) != "void"
            or any((result.text, leaf.offset) not in frame.writes for leaf in record.leaves)):
        return False
    params = tuple(lower.layout.parameters(target, lower.signature_kind))
    if not 1 <= len(params) <= 7 or record.size != len(params) * 8:
        return False
    if (any(lower.layout.scalar(kind) not in ("long", "ulong") for kind, _ in params)
            or any(leaf.kind not in ("long", "ulong") or leaf.offset != i * 8
                   for i, leaf in enumerate(record.leaves))
            or len(record.leaves) != len(params)):
        return False
    code = RuntimeFunctions(lower.layout.elf).instructions(address, limit=32)
    if not code or code[-1] != ("ret", ""):
        return False
    cursor = 0
    for op, text in code[:-1]:
        match = _TRANSFER.fullmatch(text)
        if (not match or match[3] != "x0" or op != ("stp" if match[2] else "str")
                or int(match[4] or "0", 0) != cursor * 8):
            return False
        for reg in filter(None, match.group(1, 2)):
            cursor += 1
            if reg != f"x{cursor}":
                return False
    return cursor == len(params)


def check_result_tail(lower, pos, regs, frame, stop):
    """After the first result write, allow only further result writes and private restores."""
    result = lower.indirect_result
    if not any(name == result.text for name, _ in frame.writes):
        return
    if stop is not None or pos in lower.loops or pos in lower.throw_exits:
        raise Gap("unproven indirect result aliasing")
    _, op, text = lower.code[pos]
    if (op == "ret" or op in ("ldr", "ldp", "ldur") and ", [sp" in text
            or op == "add" and text.startswith("sp, sp, #")):
        return
    if op in ("mov", "movi", "fmov", "fcvtzs", "fcmp", "csel", "fadd", "fsub", "fmul"):
        # These instructions have no memory operand. The ordinary lowering
        # still checks the registers and every consumed lane.
        return
    if op in ("b", "bl") and text.startswith("#") and regs.get("g0") == result:
        entry = int(text[1:], 0)
        if entry not in lower.pc and result_constructor(lower, lower.targets.get(entry), entry, frame):
            return
    # An unconditional forward edge keeps the exact same writes and registers.
    # Continue checking at the destination. External branches can invoke code.
    if op == "b" and text.startswith("#") and lower.pc.get(int(text[1:], 0), -1) > pos:
        return
    if op in ("str", "strb", "strh", "stur", "stp"):
        base = re.search(r", \[x(\d+)(?:, #(?:0x[0-9a-f]+|\d+))?\]$", text)
        if base and regs.get("g" + base[1]) == result:
            return
    raise Gap("unproven indirect result aliasing")


def field_snapshot(lower):
    """All source bytes must be captured before *any* store, even for an aliased result."""
    if lower.static or lower.params or not lower.code or lower.code[-1][1:] != ("ret", ""):
        return None
    record = lower.result_record
    references = [leaf.offset for leaf in record.leaves if lower.layout.is_ref(leaf.kind)]
    if any(at % 8 for at in references):
        return None
    # Padding is copied verbatim from the same registered field, never
    # interpreted as data. Every byte still needs an identical source offset.
    source_base, bias = "x0", 0
    code = lower.code[:-1]
    if code and code[0][1] == "add":
        base = re.fullmatch(r"(x(?:[1-79]|1[0-7])), x0, #(0x[0-9a-f]+|\d+)", code[0][2])
        if not base:
            return None
        source_base, bias = base[1], int(base[2], 0)
        code = code[1:]
    loads, stored = {}, set()
    start = None
    for _, op, text in code:
        if op not in ("ldr", "ldur", "ldp", "str", "stur", "stp"):
            return None
        match = _TRANSFER.fullmatch(text)
        if not match:
            return None
        first, second, base, displacement = match.groups()
        if bool(second) != (op in ("ldp", "stp")) or second and first[0] != second[0]:
            return None
        offset = int(displacement or "0", 0)
        for reg in (first, second) if second else (first,):
            width = {"w": 4, "x": 8, "q": 16}[reg[0]]
            if op.startswith("ld"):
                if base != source_base or stored or reg in loads:
                    return None
                # Only volatile temporaries. Keep x0 and x8 live, including W aliases.
                number = int(reg[1:])
                if reg[0] == "q":
                    if 8 <= number < 16:
                        return None
                elif (not 1 <= number <= 17 or number == 8 or "x" + reg[1:] == source_base
                      or any(bank + reg[1:] in loads for bank in "wx")):
                    return None
                loads[reg] = bias + offset
            else:
                if base != "x8" or reg not in loads or offset + width > record.size:
                    return None
                # Never split a managed reference across transfers, or turn
                # one into an integer. The final expression copies the struct.
                if any(offset < at + 8 and at < offset + width
                       and not (offset <= at and at + 8 <= offset + width) for at in references):
                    return None
                source = loads.pop(reg) - offset
                if start is not None and source != start:
                    return None
                start = source
                stored.update(range(offset, offset + width))
            offset += width
    if loads or len(stored) != record.size or start is None:
        return None
    if references and start % 8:
        return None
    owner = lower.owner
    if lower.layout.is_ref(owner) and start + record.size > instance_size(lower.layout, owner):
        return None
    path = storage_path(lower, owner, start)
    if len(path) != 1 or path[0].kind != lower.result:
        return adjacent_snapshot(lower, start)
    use_record(lower, record)
    lower.fields.update(path)
    lower.features.update(("field-read", "indirect-value-result", "indirect-field-snapshot"))
    return f"return this.@{path[0].name};"


def adjacent_snapshot(lower, start):
    """Map a byte-proven snapshot of consecutive scalar fields to an equal result shape."""
    from .packed_fields import instance_leaves

    record = lower.result_record
    if (lower.layout.bits[lower.owner] & 0x10000 or start % record.alignment
            or sum(leaf.size for leaf in record.leaves) != record.size
            or any(leaf.kind not in ("int", "uint", "long", "ulong", "float", "double")
                   for leaf in record.leaves)):
        return None
    sources = instance_leaves(lower.layout, lower.owner, start, start + record.size)
    if len(sources) != len(record.leaves):
        return None
    expressions = []
    for src, dest in zip(sources, record.leaves, strict=True):
        if (len(src.path) != 1 or src.kind != dest.kind or src.size != dest.size
                or src.offset != start + dest.offset or src.offset % src.size):
            return None
        expressions.append(src.access("this"))
    use_record(lower, record)
    lower.fields.update(src.path[0] for src in sources)
    lower.features.update(("field-read", "indirect-value-result", "indirect-member-snapshot"))
    return f"return {record_initializer(lower, lower.result, record, expressions)};"
