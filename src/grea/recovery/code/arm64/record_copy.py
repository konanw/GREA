"""Lower bounded libc copies between proven record and private stack storage."""

import struct

from .address_arguments import StackAddress
from .layout import Gap, WIDTH
from .player_aggregates import use_record
from .stack_fragments import preserved_slots
from .stack_records import member_slot, stack_record


def stack_offset(value, frame, count):
    if not isinstance(value.kind, StackAddress):
        return None
    at = value.kind.offset
    frame.check_guard(at, count)
    if value.kind.epoch != frame.stack_epoch or not frame.sp <= at <= -count:
        raise Gap("unbound or shared direct call (copy outside private stack)")
    return at


def stack_copy(lower, frame, src, dest, count):
    """Copy only known complete lanes. Holes remain unobservable, including padding."""
    if abs(src - dest) < count:
        raise Gap("unbound or shared direct call (overlapping private copy)")
    copied = {}
    for (at, size), value in frame.slots.items():
        if at >= src + count or at + size <= src:
            continue
        if (at < src or at + size > src + count or not value or value.receiver
                or value.kind not in WIDTH and not lower.layout.is_ref(value.kind)):
            raise Gap("unbound or shared direct call (opaque or partial private copy)")
        if lower.layout.is_ref(value.kind) and (size != 8 or at % 8 or (dest - src) % 8):
            raise Gap("unbound or shared direct call (unaligned reference copy)")
        copied[dest + at - src, size] = value
    if not copied:
        raise Gap("unbound or shared direct call (unknown private copy source)")
    return copied


def emit_copy(lower, pc, address, regs, frame, lines):
    from .lowering import ManagedAddress, clobber_call_registers, integer
    from .runtime_math import imported_symbol
    from .scalar_eh import check_escape

    symbol = imported_symbol(getattr(lower.layout, "elf", None), address)
    if symbol not in ("memcpy", "memmove", "memset") or frame is None or lower.code[lower.pc[pc]][1] != "bl":
        return False
    dest, source, length = (regs.get(f"g{i}") for i in range(3))
    if (not dest or not source or not length or dest.width != 64 or dest.defined_low or dest.high_unknown
            or length.high_unknown or length.defined_low or length.immediate is None
            or not 0 < length.immediate <= 4096 or lower.check_result_order):
        return False
    count = length.immediate
    at = stack_offset(dest, frame, count)
    copied = {}
    if symbol == "memset":
        if at is None or at % 4 or count % 4 or source.immediate != 0 or source.defined_low:
            return False
        for offset in range(at, at + count, 4):
            copied[offset, 4] = integer(0, 32)
    elif source.width != 64 or source.high_unknown or source.defined_low:
        return False
    elif isinstance(source.kind, StackAddress) and at is not None:
        copied = stack_copy(lower, frame, stack_offset(source, frame, count), at, count)
    elif isinstance(source.kind, StackAddress) and isinstance(dest.kind, ManagedAddress):
        kind = dest.kind.element
        if (not dest.text or dest.kind.mode not in ("ref", "out")
                or not isinstance(kind, int) or lower.layout.bits[kind] & 0x10003 != 1
                or lower.layout.types[kind]["flags"] & 0x18 != 8):
            return False
        record = lower.layout.value_record(kind)
        if (not record.register_layout or record.size != count or sum(f.size for f in record.leaves) != count
                or any(lower.layout.is_ref(f.kind) for f in record.leaves)):
            raise Gap("unbound or shared direct call (copy into padded or reference storage)")
        # Validate each lane before committing any write to the caller.
        name = stack_record(lower, kind, "in", source.kind, frame, lines, {})
        lines.append(f"{dest.text} = {name};")
        frame.writes.update((dest.text, leaf.offset) for leaf in record.leaves)
    elif isinstance(source.kind, ManagedAddress) and source.kind.mode in ("byval", "ref", "in"):
        kind = source.kind.element
        if (not isinstance(kind, int) or lower.layout.bits[kind] & 0x10003 != 1 or not source.text
                or lower.layout.types[kind]["flags"] & 0x18 != 8):
            return False
        record = lower.layout.value_record(kind)
        if not record.register_layout or record.size != count:
            return False
        if at is None:
            # Only a whole same-type assignment. Never invent managed storage
            # for padding bytes or let the destination alias a memcpy source.
            if (symbol != "memmove" or source.kind.mode != "byval" or not dest.text
                    or not isinstance(dest.kind, ManagedAddress)
                    or dest.kind.mode != "ref" or dest.kind.element != kind):
                return False
            if sum(f.size for f in record.leaves) != count:
                raise Gap("unbound or shared direct call (memmove includes record padding)")
            lines.append(f"{dest.text} = {source.text};")
        else:
            if at % record.alignment:
                return False
            lower.locals += 1
            name = f"{lower.local_prefix}{lower.locals}"
            lines.append(f"var {name} = {source.text};")
            for leaf in record.leaves:
                copied[at + leaf.offset, leaf.size] = member_slot(lower, leaf, name, record)
        use_record(lower, record)
    else:
        return False
    check_escape(lower, pc, "record copy has a native exception landing pad")
    if at is not None:
        frame.slots = preserved_slots(frame.slots, at, at + count)
        frame.slots.update(copied)
    clobber_call_registers(regs)
    regs["g0"] = dest
    lower.call_bindings.append(dict(pc=pc, target=address, memoryImport=symbol, byteCount=count,
                                    privateDestination=at is not None))
    lower.features.add("bounded-record-copy")
    return True


def copy_sites(cases, selected):
    """Rebind the call instruction and JUMP_SLOT before emulating the libc ABI."""
    from .runtime_math import imported_symbol

    elf = cases.layout.elf
    sites = {}
    for mid in {item for root in selected for item in cases.reachable(root)}:
        row = cases.rows[mid]
        for call in row.get("callBindings", ()):
            if "memoryImport" not in call:
                continue
            pc, address = call["pc"], call["target"]
            op, = struct.unpack_from("<I", elf.data, elf.offset(pc, 4, executable=True))
            delta = ((op & 0x3ffffff) ^ 0x2000000) - 0x2000000
            symbol, count = call["memoryImport"], call["byteCount"]
            if (op >> 26 != 0x25 or pc + delta * 4 != address or pc % 4
                    or not row["rva"] <= pc < row["rva"] + row["byteLength"]
                    or symbol not in ("memcpy", "memmove", "memset") or imported_symbol(elf, address) != symbol
                    or type(call["privateDestination"]) is not bool
                    or type(count) is not int or not 0 < count <= 4096):
                raise ValueError("Unverified record copy site")
            site = sites.setdefault(str(address), {}).setdefault(str(pc + 4), dict(symbol=symbol, counts=[]))
            site["counts"].append(count)
            if site.setdefault("private", call["privateDestination"]) != call["privateDestination"]:
                raise Gap("Mixed private and managed copy destinations")
    return sites
