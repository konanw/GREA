"""Check a stack-address cleanup that binds to a shared MethodSpec."""

import re


def _reloads(lower, ops, evidence, *, pending=None):
    """Track scheduled loads, including W/X aliases, up to the next live instruction."""
    from .components import field_offset, immediate

    pages, slots, writes = {}, {}, set()
    for i, (op, text) in enumerate(ops):
        dst = text.split(", ")[0]
        if not re.fullmatch(r"x(?:[89]|1[0-7]|19|2[0-9])", dst) or dst == pending:
            break
        if op == "adrp":
            pages[dst] = immediate(text.split(", ")[1])
        elif op == "ldr" and dst in pages and text.startswith(f"{dst}, [{dst}"):
            base, offset = field_offset(text, dst)
            slots[dst] = lower.layout.globals.relocated_slot(pages.pop(base) + offset)
        elif pending and op == "mov" and re.fullmatch(r"x(?:19|2[0-9]|zr)", text.split(", ")[1]):
            pages.pop(dst, None)
        elif pending and op == "ldr" and (m := re.fullmatch(r"x\d+, \[sp(?:, #(0x[0-9a-f]+|\d+))?\]", text)):
            evidence.setdefault("stackReloads", []).append(int(m[1] or "0", 0))
            pages.pop(dst, None)
        else:
            break
        writes.add(dst)
        if op != "ldr" or "[sp" in text:
            slots.pop(dst, None)
    else:
        i = len(ops)
    return i, slots, writes


def shared_cleanup(lower, ops, regs, *, region=False):
    from .components import field_offset, immediate

    # LLVM can preserve the context in another callee-saved register
    # before reusing the original one for the wrapper or exception object.
    if len(ops) < 9:
        return None
    evidence = {}
    skipped, slots, writes = _reloads(lower, ops, evidence)
    ops = ops[skipped:]
    if len(ops) < 9:
        return None
    copied = re.fullmatch(r"x(19|2[0-9]), x(19|2[0-9])", ops[0][1]) if ops[0][0] == "mov" else None
    # Some selectors arrive in a scratch register. A selector copy
    # destroys its old value and cannot double as a MethodSpec base.
    selector = re.fullmatch(r"x([1-9]|[12][0-9]), x1", ops[0][1]) if ops[0][0] == "mov" else None
    prefix = int(bool(copied or selector))
    header = ops[prefix:]
    compare = ("cmp", f"w{selector[1] if selector else 1}, #1")
    if header[0] == compare and header[1][0] == "b.ne":
        wrapper = None
        begin = prefix + 2
    else:
        if len(header) < 7:
            return None
        move = header[1] if header[0] == compare else header[0]
        match = re.fullmatch(r"(x(?:19|2[0-9])), x0", move[1])
        if compare not in header[:2] or header[2][0] != "b.ne":
            return None
        if move[0] == "str" and re.fullmatch(r"x0, \[sp(?:, #(0x[0-9a-f]+|\d+))?\]", move[1]):
            if header[3] != ("ldr", move[1]):
                return None
            evidence["wrapperSpill"] = int(move[1].split("#")[1][:-1], 0) if "#" in move[1] else 0
            wrapper = None
        else:
            if not match or move[0] != "mov" or header[3] != ("mov", "x0, " + match[1]):
                return None
            wrapper = match[1]
            if selector and move == header[0] and wrapper == "x" + selector[1]:
                return None
        begin = prefix + 4
    if len(ops) < begin + 7:
        return None
    pending = re.fullmatch(r"x(19|2[0-9]), \[x0\]", ops[begin + 1][1])
    spill = ops[begin + 1] == ("ldr", "x8, [x0]")
    if spill:
        store = ops[begin + 2]
        if store[0] != "str" or store[1] not in ("x8, [sp]", "x8, [sp, #8]"):
            return None
        evidence.update(payloadSpill=8 if "#8" in store[1] else 0, endOffset=4 * (skipped + begin + 3))
        register = "x8"
    elif pending and "x" + pending[1] != wrapper and ops[begin + 1][0] == "ldr":
        register = "x" + pending[1]
    else:
        return None
    first = begin + 3 + int(spill)
    body = ops[first:]
    if len(body) < 4:
        return None
    layout = lower.layout
    evidence["beginOffset"] = 4 * (skipped + begin)
    temp = body[0][1].split(", ")[0]
    if (len(body) >= 6 and body[0][0] == "adrp" and re.fullmatch(r"x(?:8|19|2[0-9])", temp)
            and (spill or temp != register) and body[1][0] == "ldr"):
        base, offset = field_offset(body[1][1], temp)
        if base != temp or body[3] != ("ldr", f"x1, [{temp}]"):
            return None
        got = immediate(body[0][1].split(", ")[1]) + offset
        slot, tag, spec = layout.globals.relocated_slot(got)
        address, call = 2, 4
    else:
        # AAPCS64 preserves the context across the throwing call. Both the
        # wrapper and pending-exception moves must leave that register intact.
        saved = re.fullmatch(r"x1, \[x(19|2[0-9])\]", body[0][1])
        if (not saved or body[0][0] != "ldr" or "x" + saved[1] in (wrapper, register)):
            return None
        if selector and selector[1] == saved[1]:
            return None
        source = copied[2] if copied and copied[1] == saved[1] else saved[1]
        if "x" + source in writes:
            if "x" + source not in slots:
                return None
            slot, tag, spec = slots["x" + source]
        else:
            value = (regs or {}).get("g" + source)
            if value is None or value.kind not in ("literal-address", "metadata-slot", "method-spec") or not value.address:
                return None
            slot, tag, spec = layout.globals.direct_slot(value.address)
            if value.kind == "method-spec" and value.method_spec != (spec, slot):
                return None
            evidence["cleanupRegister"] = int(source)
        address, call = 1, 2
    branch = call + 1 + int(spill)
    if len(body) <= branch or (spill and body[call+1] != ("ldr", store[1])):
        return None
    if not spill:
        branch += _reloads(lower, body[branch:], evidence, pending=register)[0]
    if (len(body) <= branch or tag != 6 or not (body[address] == ("mov", "x0, sp") or body[address][0] == "add"
                         and re.fullmatch(r"x0, sp, #(?:0x[0-9a-f]+|[0-9]+)", body[address][1]))
            or body[call][0] != "bl" or body[branch][0] not in ("cbz", "cbnz")
            or not body[branch][1].startswith(register + ", #")):
        return None
    target = immediate(body[call][1])
    elf = layout.elf
    off, size = elf.extents.get(target, (0, 0))
    if region:
        if spill or "wrapperSpill" in evidence or "stackReloads" in evidence or size <= 4:
            return None
        evidence.update(cleanupOffset=4 * (skipped + first + call),
                        stackOffset=immediate(body[address][1].split(", ")[2]) if body[address][0] == "add" else 0,
                        saved=int(register[1:]))
    elif size != 4 or target in elf.exception_tables or elf.data[off:off+4] != bytes.fromhex("c0035fd6"):
        return None
    # A nonempty target still needs a protected region and an actual ref call.
    method, _, _ = layout.signature_registration.generic_call(spec, target)
    if method["flags"] & 16 or method["parameterCount"] or layout.kind(method["returnTypeIndex"]) != "void":
        return None
    evidence.update(cleanupSlot=slot, cleanupSpec=spec, cleanupTarget=target)
    return skipped + first + branch, register, evidence


def check_spills(handler, frame):
    """Only private, dead-on-unwind scratch can hold the wrapper or payload."""
    from .layout import Gap

    for layer in handler.get("outerCleanups", ()):
        check_spills(layer, frame)
    if "outerCleanups" in handler and any("cleanupSlot" in layer and layer["cleanupSlot"] not in frame.initialized
                                          for layer in (handler, *handler["outerCleanups"])):
        raise Gap("uninitialized shared unwind context")
    for offset in handler.get("stackReloads", ()):
        if frame.stack_epoch != 1 or offset % 8 or not frame.sp <= frame.sp + offset <= -8:
            raise Gap("cleanup reload outside private frame")
    spills = [handler[k] for k in ("wrapperSpill", "payloadSpill") if k in handler]
    for offset in (*spills, *handler.get("unwindStores", ())):
        address = frame.sp + offset
        link = frame.slots.get((-8, 8))
        if (frame.stack_epoch != 1 or address % 8 or not frame.sp <= address <= -16 or not link or link.kind != "link"
                or any(at < address + 8 and address < at + size and (value is None or value.kind == "link")
                       for (at, size), value in frame.slots.items())):
            raise Gap("exception spill overlaps an unproven private frame or saved register")
