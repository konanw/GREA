"""Prove alternate layouts of a v29 class readiness test."""

import re

from .layout import Gap
from .lowering import clobber_call_registers


def destination(lower, text):
    return lower.pc.get(int(text.split(", ")[-1].removeprefix("#"), 0))


def successor(lower, pos):
    if pos < len(lower.code) and lower.code[pos][1] == "b":
        return destination(lower, lower.code[pos][2])
    return pos


def same_continuation(lower, hot, cold):
    """A copied zero test may reverse the branch, but must have both original successors."""
    if hot >= len(lower.code) or cold >= len(lower.code):
        return False
    if successor(lower, cold) == hot:
        return True

    def edges(pos):
        _, op, text = lower.code[pos]
        if op not in ("cbz", "cbnz", "tbz", "tbnz"):
            return None
        operand, _ = text.rsplit(", ", 1)
        taken, other = destination(lower, text), successor(lower, pos + 1)
        if taken is None or other is None or other >= len(lower.code):
            return None
        zero, nonzero = (taken, other) if op.endswith("bz") else (other, taken)
        return op[0], operand, zero, nonzero

    # Lower the original hot test with the register intersection. In particular
    # a volatile operand killed by the BL cannot be read from the hot snapshot.
    branch = edges(hot)
    return branch is not None and branch == edges(cold)


def reverse_guard(lower, pos, cold):
    """Return just the cold initializer and reloads. The caller still checks the actual call site."""
    code = lower.code
    hot = pos + 1
    call = cold + int(code[cold][1] == "mov")
    if call < len(code) and code[call][1] == "bl":
        for end in range(call + 1, min(call + 5, len(code))):
            if same_continuation(lower, hot, end):
                return code[cold:end]
            if code[end][1] != "ldr":
                break
    # A void tail call can restore the frame before the branch. Require
    # identical stack-only epilogues preserving X0. The ordinary hot path
    # checks all frame slots, SP and the restored return link.
    if lower.result == "void":
        for i in range(min(10, len(code) - max(hot, cold))):
            _, op, text = code[hot + i]
            tail = code[cold + i]
            if (op, text) == ("ret", "") and tail[1] == "b":
                return [tail]
            if (tail[1:] != (op, text) or op not in ("ldp", "ldr")
                    or not re.fullmatch(r"x(?:19|2\d|30)(?:, x(?:19|2\d|30))?, \[sp[^]]*\](?:, #[\da-fx]+)?", text)):
                break
    raise Gap("unproven reverse class guard continuation")


def preserved_moves(block, regs):
    """Simulate register-only saves. Forget every register that disagrees at the join."""
    if not 3 <= len(block) <= 20 or sum(op == "bl" for _, op, _ in block) != 1:
        return None
    cold = regs.copy()
    call = None
    for ins in block:
        _, op, text = ins
        if op == "bl":
            if cold.get("g0") != regs.get("g0"):
                return None
            call = ins
            clobber_call_registers(cold)
            cold.pop("g30", None)
            continue
        if op != "mov":
            return None
        if move := re.fullmatch(r"x(\d+), x(\d+)", text):
            dest, source = ("g" + number for number in move.groups())
            allowed = (32, 64)
        elif move := re.fullmatch(r"v(\d+)\.16b, v(\d+)\.16b", text):
            dest, source = ("v" + number for number in move.groups())
            allowed = (32, 64, 128)
        else:
            return None
        value = cold.get(source)
        if dest == "g30" or value is None or value.width not in allowed:
            return None
        cold[dest] = value
    common = {key: val for key, val in regs.items() if cold.get(key) == val}
    return call, common


def transparent_guard(lower, call, regs, frame):
    """Reuse the managed exception proof only for an empty cleanup followed by rethrow."""
    from .scalar_cleanup import check_spills
    from .scalar_eh import call_supported

    pc = call[0]
    if (frame is None or lower.code[0][0] not in lower.layout.elf.exception_tables
            or not call_supported(lower, lower.pc[pc], regs)):
        return False
    handler = lower.exception_sites.get(pc)
    if not handler or handler["kind"] != "empty-cleanup-rethrow":
        return False
    check_spills(handler, frame)
    return True


def metadata_continuation(lower, pos, cold, regs, initialized, flag):
    """The hot edge skips a second metadata prologue, the cold edge retests its byte."""
    from .global_lowering import ADDRESS, COLD_STORE
    from .lowering import Value, reg_key

    code = lower.code
    if (pos + 2 >= len(code) or cold + 1 >= len(code) or code[cold][1] != "bl"
            or code[cold + 1][1] != "ldrb" or code[pos + 2][1] != "b"):
        return None
    load = COLD_STORE.fullmatch(code[cold + 1][2])
    if not load or not 19 <= int(load[2][1:]) <= 29:
        return None
    base = regs.get(reg_key(load[2]))
    if base is None or base.kind != "literal-address":
        return None
    address = base.address + int(load[3] or "0", 0)
    if flag.literal_slot not in initialized or flag.literal_slot not in lower.metadata_guards.get(address, ()):
        return None
    dest = load[1]
    join = destination(lower, code[pos + 2][2])
    if join is None or join <= pos or code[pos + 1][1] != "mov":
        return None
    hot = code[pos + 1][2]
    predicate = {}
    at = cold + 2
    if at < join and code[at][1] == "ldr":
        reload = ADDRESS.fullmatch(code[at][2])
        if not reload or not 19 <= int(reload[2][1:]) <= 29 or reg_key(reload[2]) == reg_key(dest):
            return None
        base = regs.get(reg_key(reload[2]))
        klass = regs.get(reg_key(reload[1]))
        if (not base or base.kind not in ("literal-address", "metadata-slot")
                or base.address + int(reload[3] or "0", 0) != flag.literal_slot
                or not klass or klass.kind != "metadata-class" or klass.literal_slot != flag.literal_slot
                or klass.address != flag.address or reg_key(reload[1]) == reg_key(dest)):
            return None
        predicate[reg_key(reload[1])] = klass
        at += 1
    if join == at and hot == f"{dest}, #1":
        kind = "metadata-retest"
    elif (join == at + 2 and hot == f"{dest}, wzr" and code[at][1:] == ("cmp", f"{dest}, #0")
          and code[at + 1][1:] == ("cset", f"{dest}, eq")):
        kind = "metadata-inverted-retest"
    else:
        return None
    # This is a symbolic branch predicate only. Do not substitute a constant
    # for the actual byte, or infer publication of any new slots at the join.
    predicate[reg_key(dest)] = Value(kind, "", 32, address=address)
    return join, predicate


def storage_continuation(lower, pos, cold, regs, initialized, flag):
    """Both arms compute the same storage address before a shared or duplicated test."""
    from .global_lowering import ADDRESS
    from .lowering import Value, reg_key

    code = lower.code
    if (cold <= pos + 2 or cold + 3 >= len(code) or code[pos + 1][1] != "ldr"
            or [op for _, op, _ in code[cold:cold+3]] != ["bl", "ldr", "ldr"]
            or not same_continuation(lower, pos + 2, cold + 3)):
        return None
    hot = re.fullmatch(r"(x\d+), \[x0, #0xb8\]", code[pos + 1][2])
    reload = ADDRESS.fullmatch(code[cold + 1][2])
    if (not hot or not reload or hot[1] != reload[1] or not 19 <= int(reload[2][1:]) <= 29
            or code[cold + 2][2] != f"{hot[1]}, [{hot[1]}, #0xb8]"):
        return None
    pointer = regs.get(reg_key(reload[2]))
    if (not pointer or pointer.kind not in ("literal-address", "metadata-slot")
            or pointer.address + int(reload[3] or "0", 0) != flag.literal_slot
            or flag.literal_slot not in initialized):
        return None
    storage = Value("static-storage", "", 64, address=flag.address, literal_slot=flag.literal_slot)
    return pos + 2, {reg_key(hot[1]): storage}
