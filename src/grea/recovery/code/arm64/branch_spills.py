"""Liveness of explicit SP-relative reads at a forward join."""

import re

from .components import immediate


_SP = re.compile(r"([wxsdq](?:\d+|zr))(?:, [wxsdq](?:\d+|zr))?, \[sp(?:, #(0x[0-9a-f]+|\d+))?\](?:, #(0x[0-9a-f]+|\d+))?")
_SIZE = {"w": 4, "x": 8, "s": 4, "d": 8, "q": 16}


def live_spills(lower, start, sp, keys):
    """Keep ranges that may be reloaded before a full overwrite or pop.

    This only discards definitions. Indirect reads, argument marshalling
    and ref/record aliases still require actual slots at their use sites.
    Unknown transfers and changes to the frame conservatively keep inputs.
    """
    live = set()
    pending = [(start, keys)]
    seen = {}
    while pending:
        pos, needed = pending.pop()
        while pos < len(lower.code) and needed:
            if pos in seen:
                needed = needed - seen[pos]
                if not needed:
                    break
                seen[pos].update(needed)
            else:
                seen[pos] = set(needed)
            _, op, text = lower.code[pos]
            if op == "ret":
                break
            if op == "br":
                live.update(needed)
                break
            if op == "b" or op.startswith("b.") or op in ("cbz", "cbnz", "tbz", "tbnz"):
                target = lower.pc.get(immediate(text.rsplit(", ", 1)[-1]))
                if target is not None:
                    pending.append((target, needed))
                if op == "b":
                    break
            if "sp" in text:
                access = _SP.fullmatch(text)
                if op == "add" and text.startswith("sp, sp, #") and text.count(",") == 2:
                    pop = int(text.split("#")[1], 0)
                elif (op == "add" and re.fullmatch(r"x\d+, sp, #(?:0x[0-9a-f]+|\d+)", text)
                      or op == "mov" and re.fullmatch(r"x\d+, sp", text)):
                    # A stack address alone reads no bytes. Keep the addressed
                    # spill as a possible receiver; any later displaced or
                    # aggregate use must independently bind all its bytes.
                    address = sp + (int(text.split("#")[1], 0) if op == "add" else 0)
                    live.update(k for k in needed if k[0] <= address < sum(k))
                    pop = 0
                elif access and op.startswith(("ld", "st")):
                    address = sp + int(access[2] or "0", 0)
                    size = _SIZE[access[1][0]]
                    if op in ("ldp", "stp", "ldnp", "stnp"):
                        size *= 2
                    elif op == "ldpsw":
                        size = 8
                    elif op.endswith("b"):
                        size = 1
                    elif op.endswith("h"):
                        size = 2
                    elif op.endswith("sw"):
                        size = 4
                    if op.startswith("ld"):
                        live.update(k for k in needed if k[0] < address + size and sum(k) > address)
                    else:
                        needed = {k for k in needed if k[0] < address or sum(k) > address + size}
                    pop = int(access[3] or "0", 0)
                else:
                    live.update(needed)
                    break
                if pop:
                    live.update(k for k in needed if sum(k) > sp + pop)
                    break
            pos += 1
    return live


def discard_dead(lower, end, frame, other):
    keys = frame.slots.keys() | other.slots.keys()
    changed = {key for key in keys if key not in frame.slots or key not in other.slots
               or frame.slots[key] != other.slots[key]}
    dead = changed - live_spills(lower, end, frame.sp, changed)
    if dead:
        lower.features.add("dead-branch-spill")
        for key in dead:
            frame.slots.pop(key, None)
            other.slots.pop(key, None)
