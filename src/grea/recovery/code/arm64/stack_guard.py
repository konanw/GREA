"""Prove an Android TLS stack protector around a single fixed-frame return."""

import re
from dataclasses import dataclass

from .layout import Gap


@dataclass(frozen=True)
class StackGuard:
    slots: tuple[int, ...]
    sp: int
    load: int
    saved_register: str
    store: int
    check: int
    resume: int
    scratch: tuple[str, str]


def recognize(lower, pos, frame, regs):
    """Skip MRS and its optional TLS spill. Lower independent work normally."""
    from .player_eh import protected_sites
    from .runtime_math import imported_symbol

    code, elf = lower.code, lower.layout.elf
    match = re.fullmatch(r"x(\d+), tpidr_el0", code[pos][2])
    if (not match or pos + 2 >= len(code) or frame.guard is not None
            or any(op not in ("str", "stp", "sub") for _, op, _ in code[:pos])):
        return False
    tls = match[1]
    at = pos + 1
    spill = re.fullmatch(r"x" + tls + r", \[sp, #(0x[0-9a-f]+|\d+)\]", code[at][2]) if code[at][1] == "str" else None
    if spill:
        at += 1
    elif (code[at][1] == "mov" and re.fullmatch(r"x(?:19|2[0-8]), x8", code[at][2])
            and tls not in ("8", code[at][2].split(",")[0][1:])):
        at += 1
    load = re.fullmatch(r"x(\d+), \[x" + tls + r", #0x28\]", code[at][2])
    if (not load or code[at][1] != "ldr" or (load[1] == tls) != bool(spill)
            or not 8 <= int(tls) <= 28 or tls == "18" or not 8 <= int(load[1]) <= 17):
        return False
    scratch = load[1]
    for store in range(at + 1, min(len(code), pos + 10)):
        _, op, text = code[store]
        save = re.fullmatch(r"x" + scratch + r", \[sp, #(0x[0-9a-f]+|\d+)\]", text)
        if op == "str" and save:
            break
        if op not in ("adrp", "mov", "movi", "ldr", "add") or re.search(r"\b[wx]" + scratch + r"\b", text):
            return False
    else:
        return False
    slots = tuple(frame.sp + int(m[1], 0) for m in (save, spill) if m)
    if len(set(slots)) != len(slots):
        return False
    for slot in slots:
        if (slot % 8 or not frame.sp <= slot <= -8
                or any(addr < slot + 8 and slot < addr + n for addr, n in frame.slots)):
            return False

    uses = re.compile(r"\b[wx]" + tls + r"\b")
    for check in range(at + 1, len(code) - 4):
        _, op, text = code[check]
        if spill:
            # The same volatile register is reusable until its exact reload.
            if op == "ldr" and text == spill[0]:
                check += 1
                if check + 4 >= len(code):
                    return False
                _, op, text = code[check]
                break
            continue
        if uses.search(text):
            break
    else:
        return False
    current = re.fullmatch(r"x(\d+), \[x" + tls + r", #0x28\]", text)
    saved = re.fullmatch(r"x(\d+), \[sp, #" + save[1] + r"\]", code[check + 1][2])
    if (check <= store or op != "ldr" or not current or not saved or current[1] == saved[1]
            or spill and current[1] != tls
            or not all(8 <= int(r) <= 17 for r in (current[1], saved[1]))
            or code[check + 1][1] != "ldr"
            or code[check + 2][1:] != ("cmp", f"x{current[1]}, x{saved[1]}")
            or code[check + 3][1] != "b.ne"):
        return False
    fail = lower.pc.get(int(code[check + 3][2][1:], 0))
    if (fail is None or code[fail][1] != "bl"
            or imported_symbol(elf, int(code[fail][2][1:], 0)) != "__stack_chk_fail"):
        return False

    # The comparison dominates the only normal exit. No branch, switch or
    # handler may enter halfway through either sequence or bypass the check.
    exits = [i for i, (_, op, _) in enumerate(code) if op == "ret"]
    if len(exits) != 1 or not check + 3 < exits[0] < fail:
        return False
    end = exits[0]
    start = check - int(bool(spill))
    for _, op, text in code[check + 4:end]:
        if op in ("ldp", "ldr") and ", [sp" in text or op == "add" and text.startswith("sp, sp, #"):
            continue
        if op != "mov" or not spill and uses.search(text):
            return False
    for i, (_, op, text) in enumerate(code):
        if not spill and int(tls) < 19 and i != fail and op in ("bl", "blr"):
            return False
        if op == "br" or op == "mrs" and i != pos:
            return False
        if pos < i < check and (text.startswith("sp, ") or "[sp" in text and ("!" in text or "], " in text)):
            return False
        if i > end and not spill and uses.search(text):
            return False
        if op == "b" or op.startswith("b.") or op in ("cbz", "cbnz", "tbz", "tbnz"):
            dest = lower.pc.get(int(text.rsplit("#", 1)[-1], 0))
            if dest is None or dest <= store or start < dest <= end:
                return False
    for _, _, pad, _ in protected_sites(elf, code[0][0], len(code) * 4):
        dest = lower.pc.get(pad)
        if dest is None or dest <= store or start < dest <= end:
            return False
    frame.guard = StackGuard(slots, frame.sp, at, "g" + scratch, store, start, check + 4,
                             ("g" + current[1], "g" + saved[1]))
    regs.pop("g" + tls, None)
    lower.features.add("tls-stack-guard")
    return pos + 1 + int(bool(spill))


def consume(guard, pos, frame, regs):
    if frame.sp != guard.sp:
        raise Gap("stack protector frame changed")
    if pos == guard.load:
        regs.pop(guard.saved_register, None)
        return pos + 1
    if pos == guard.store:
        return pos + 1
    for key in guard.scratch:
        regs.pop(key, None)
    return guard.resume
