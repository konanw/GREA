"""Check additional v29 class guard reloads on the cold edge."""

import re

from .global_lowering import ADDRESS
from .lowering import reg_key


def restored_classes(lower, tail, regs, initialized, tested=None):
    """Replay two preserved slots, or a GOT reload and a slot dereference."""
    ops = [op for _, op, _ in tail]
    restored = {}
    scratch = None
    if ops == ["adrp", "ldr", "ldr"]:
        page = re.fullmatch(r"(x\d+), #(0x[0-9a-f]+|\d+)", tail[0][2])
        got = ADDRESS.fullmatch(tail[1][2])
        if (not page or not got or page[1] != got[1] or page[1] != got[2]
                or int(page[1][1:]) >= 19):
            return None
        slot = lower.global_memory.index.pointer(int(page[2], 0) + int(got[3] or "0", 0))
        if slot is None or slot not in initialized:
            return None
        scratch = reg_key(page[1])
        tail = tail[2:]
    elif ops != ["ldr", "ldr"]:
        return None
    elif test := re.fullmatch(r"(w\d+), \[(x\d+), #0xe0\]", tail[1][2]):
        # The hot W value was nonzero and the cold arm re-reads it.
        # Preserve only the symbolic test, never a constant readiness bit.
        first = ADDRESS.fullmatch(tail[0][2])
        flag = regs.get(reg_key(test[1]))
        klass = regs.get(reg_key(test[2]))
        if (not first or first[1] != test[2] or not flag or flag is not tested or not klass
                or flag.kind not in ("metadata-class-ready", "metadata-class-recheck")
                or (flag.address, flag.literal_slot) != (klass.address, klass.literal_slot)):
            return None
        restored[reg_key(test[1])] = flag
        tail = tail[:1]
    for _, _, text in tail:
        load = ADDRESS.fullmatch(text)
        if not load:
            return None
        base, dest = reg_key(load[2]), reg_key(load[1])
        pointer, klass = regs.get(base), regs.get(dest)
        if base == scratch:
            address = slot
        elif (19 <= int(load[2][1:]) <= 29 and base not in restored and pointer
              and pointer.kind in ("literal-address", "metadata-slot")):
            address = pointer.address
        else:
            return None
        if (dest in restored or klass is None or klass.kind != "metadata-class"
                or address + int(load[3] or "0", 0) != klass.literal_slot
                or klass.literal_slot not in initialized):
            return None
        restored[dest] = klass
    # The volatile scratch survives only if both paths agree on its value.
    hot = regs.get(scratch)
    if scratch and hot and hot.kind == "literal-address" and hot.address == slot:
        restored[scratch] = hot
    return restored


def shared_init_call(lower, pos, end):
    """Follow only a direct jump to the call immediately before the hot join."""
    if end < 1 or pos <= end <= pos + 2 or pos + 1 >= len(lower.code):
        return None
    first = pos + 1
    jump = first + (lower.code[first][1] == "mov")
    if jump >= len(lower.code):
        return None
    _, op, text = lower.code[jump]
    if op != "b" or pos < end <= jump + 1 or lower.code[end - 1][1] != "bl":
        return None
    dest = lower.pc.get(int(text.removeprefix("#"), 0))
    if (end >= 2 and dest == end - 2 and jump == first and lower.code[dest][1] == "mov"
            and (end < pos or dest > jump)):
        # The shared predecessor also supplies X0. class_guard checks
        # its source against this edge's actual class and slot.
        return lower.code[dest:end]
    if dest != end - 1:
        return None
    # Any skipped instructions belong to another incoming edge. Its
    # receiver and saved registers are never used to prove this path.
    return [*lower.code[first:jump], lower.code[end - 1]]


def interleaved_storage(lower, tail, regs, initialized):
    """A static base load can overwrite a temporary class in the same register."""
    from .lowering import Value

    if len(tail) not in (2, 3) or any(op != "ldr" for _, op, _ in tail):
        return None
    if len(tail) == 2:
        first, last = (ADDRESS.fullmatch(text) for _, _, text in tail)
        if not first or not last or not first[1] == last[1] == last[2] or int(last[3] or "0", 0) != 0xb8:
            return None
    cold = {}
    for _, _, text in tail:
        load = ADDRESS.fullmatch(text)
        if not load:
            return None
        dest, base = reg_key(load[1]), reg_key(load[2])
        offset = int(load[3] or "0", 0)
        if base in cold:
            klass = cold[base]
            if offset != 0xb8 or klass.kind != "metadata-class":
                return None
            value = Value("static-storage", "", 64, address=klass.address, literal_slot=klass.literal_slot)
        else:
            pointer = regs.get(base)
            if (not 19 <= int(load[2][1:]) <= 29 or not pointer
                    or pointer.kind not in ("literal-address", "metadata-slot")
                    or pointer.address + offset not in initialized):
                return None
            value = lower.global_memory.slot_value(pointer.address + offset)
            if value.kind != "metadata-class":
                return None
        cold[dest] = value
    if (len(cold) == len(tail) - 1 and any(v.kind == "static-storage" for v in cold.values())
            and all(regs.get(key) == value for key, value in cold.items())):
        return cold
    return None


def saved_loads(lower, block, first, regs, initialized, frame):
    """Check cold-only private spills and immutable length reloads against the hot snapshots."""
    from .layout import ReferenceVector, VECTOR_TYPES
    from .lowering import clobber_call_registers
    from .player_blocks_support import scalar_stack_access

    if frame is None or not first < len(block) <= first + 2:
        return None
    cold = regs.copy()
    stack = frame.copy()
    if block[first - 1][1] == "str":
        spill = block[first - 1][2]
        if (len(block) != first + 2 or block[-1][1:] != ("ldr", spill)
                or not re.fullmatch(r"[sdq]\d+, \[sp(?:, #[0-9a-fx]+)?\]", spill)):
            return None
        scalar_stack_access(stack, "str", spill, cold)
        if not frame.slots.items() <= stack.slots.items():
            return None
        first += 1
    if block[first - 1][1] != "bl":
        return None
    clobber_call_registers(cold)
    cold.pop("g30", None)
    restored = {}
    for _, op, text in block[first:]:
        if op != "ldr":
            return None
        dest = reg_key(text.split(", ")[0])
        hot = regs.get(dest)
        if not hot or dest in restored or dest == "g30":
            return None
        if stack_load := re.fullmatch(r"[wxsdq]\d+, \[sp(?:, #([0-9a-fx]+))?\]", text):
            if stack.sp + int(stack_load[1] or "0", 0) >= 0:
                return None
            scalar_stack_access(stack, op, text, cold)
        elif literal := re.fullmatch(r"([sd]\d+), \[(x\d+)(?:, #([0-9a-fx]+))?\]", text):
            source = cold.get(reg_key(literal[2]))
            width = 4 if literal[1].startswith("s") else 8
            if (source is None or source.kind != "literal-address" or hot.width != width * 8
                    or hot not in lower.global_memory.literal_bits
                    or lower.layout.elf.scalar_data(source.address + int(literal[3] or "0", 0), width)
                    != lower.global_memory.literal_bits[hot]):
                return None
            cold[dest] = hot
        elif load := re.fullmatch(r"([wx]\d+), \[(x\d+)(?:, #([0-9a-fx]+))?\]", text):
            source = cold.get(reg_key(load[2]))
            offset = int(load[3] or "0", 0)
            if not source:
                return None
            if (source.kind in ("literal-address", "metadata-slot") and load[1].startswith("x")
                    and source.address + offset in initialized and hot.kind == "metadata-class"):
                cold[dest] = lower.global_memory.slot_value(source.address + offset)
            elif (offset == 0x18 and source.nonnull and source.text and hot.length_of == source.text
                  and (source.kind in VECTOR_TYPES or isinstance(source.kind, ReferenceVector) and source.kind.rank == 1)
                  and (hot.kind, hot.width) == (("int", 32) if load[1][0] == "w" else ("long", 64))):
                # A managed array's length cannot change during class initialization.
                cold[dest] = hot
            else:
                return None
        else:
            return None
        if cold.get(dest) != hot:
            return None
        restored[dest] = hot
    return block[first - 1], restored
