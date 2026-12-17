"""Reconstruct the matched successor after the native wrapper has been released."""

import re

from .components import immediate
from .layout import Gap


def local_frame(code, pos, saved):
    """Top-aligned, disjoint saves above a fixed private area, with LR at entry SP - 8."""
    if not pos or code[0][1] != "sub" or not code[0][2].startswith("sp, sp, #"):
        return None
    size = immediate(code[0][2].split(", ")[2])
    if not 32 <= size <= 65536 or size % 16:
        return None
    slots, registers = {}, set()
    for _, op, text in code[1:min(pos, 13)]:
        pair = re.fullmatch(r"(x\d+)(?:, (x\d+))?, \[sp, #(0x[0-9a-f]+)\]", text)
        if not pair or op != ("stp" if pair[2] else "str"):
            break
        offset = int(pair[3], 0)
        names = text.split(", [")[0].split(", ")
        if (not 0 < offset < size or offset % 16 or offset in slots
                or len(set(names)) != len(names) or registers.intersection(names)
                or not set(names) <= {f"x{i}" for i in range(19, 31)}):
            return None
        registers.update(names)
        slots[offset] = ("ldp" if pair[2] else "ldr", text)
    offsets = range(size-16, size-16*(len(slots)+1), -16)
    if (saved not in registers or saved == "x30" or slots.keys() != set(offsets)
            or not slots[size-16][1].split(", [")[0].endswith(", x30")):
        return None
    return [slots[i] for i in offsets] + [("add", f"sp, sp, #{size:#x}")]


def shared_exit(lower, target, pos, restores):
    """Allow a straight-line post-call tail, never a branch back into the try."""
    from .scalar_eh import unprotected

    code = lower.code
    for _ in range(10):
        if [ins[1:] for ins in code[target:target+len(restores)+1]] == [*restores, ("ret", "")]:
            return True
        if target <= pos or target >= len(code):
            break
        pc, op, text = code[target]
        if op == "b":
            target = lower.pc.get(immediate(text), -1)
            if target <= pos:
                return False
            continue
        if op == "bl":
            if not unprotected(lower.layout.elf, code[0][0], len(code)*4, pc):
                return False
        elif op not in ("mov", "str", "strb", "ldr", "and") or "sp" in text or "!" in text or "], " in text:
            return False
        target += 1
    return False


def extended_path(lower, pos, start, miss, saved):
    """Leave operand and call proofs to path(), but isolate its exceptional inputs.

    Only enter after end_catch. No branch may reach the mismatch sequence,
    skip a restore, or reenter the protected body. An out-of-line throw is
    terminal, and the shared epilogue is entered with the original frame.
    """
    from .image import RuntimeFunctions
    from .scalar_catch import saved_frame
    from .scalar_eh import unprotected

    code = lower.code
    restores = saved_frame(lower, pos, saved)
    if not restores or start + 1 >= miss:
        return None
    end = start
    details = {}
    if code[start][1] == "ldr":
        reg = code[start][2].split(", ")[0]
        if code[start][2] != f"{reg}, [{saved}]" or not saved_frame(lower, pos, reg):
            return None
        details["payloadRegister"] = int(reg[1:])
        end += 1
    if end + 1 >= miss or code[end][1] != "bl":
        return None
    entry, size = code[0][0], len(code)*4
    runtime = RuntimeFunctions(lower.layout.elf)
    # Treat a full epilogue as one terminal node. No branch can
    # enter the middle of the restore sequence or return without it.
    interiors = set()
    for i in range(end+1, miss):
        if code[i][1:] == restores[0]:
            if [ins[1:] for ins in code[i:i+len(restores)+1]] != [*restores, ("ret", "")]:
                return None
            interiors.update(range(i+1, i+len(restores)+1))
    for i in range(end+1, miss):
        if i in interiors:
            continue
        pc, op, text = code[i]
        if op in ("ret", "br") or (op, text) in restores[1:]:
            return None
        if op in ("bl", "blr") and not unprotected(lower.layout.elf, entry, size, pc):
            return None
        if op in ("b", "cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
            target = lower.pc.get(immediate(text.rsplit(", ", 1)[-1]))
            if target is None or target in interiors:
                return None
            if end < target < miss:
                continue
            if target < start and shared_exit(lower, target, pos, restores):
                continue
            at, action, arg = code[target]
            if (action != "bl" or not unprotected(lower.layout.elf, entry, size, at)
                    or runtime.role(immediate(arg)) not in ("NullReferenceException", "IndexOutOfRangeException")):
                return None
        if "sp" in text and (op, text) not in restores:
            # Extra private spill space below the saved registers.
            spill = re.fullmatch(r"w\d+, \[sp, #(0x[0-9a-f]+|\d+)\]", text) if op in ("str", "strb") else None
            address = re.fullmatch(r"x1, sp, #(0x[0-9a-f]+|\d+)", text) if op == "add" else None
            if restores[-1][0] != "add" or not (spill or address):
                return None
            space = immediate(restores[-1][1].split(", ")[-1]) - 16*(len(restores)-1)
            if int((spill or address)[1], 0) + (4 if op == "str" else 1) > space:
                return None
    return end, dict(continuation=code[end+1][0], **details)


def exception_entries(layout, slot, roles):
    """Bind each script exception to its actual override, never the root implementation."""
    from .indirect_dispatch import dispatch_ancestry
    from .scalar_eh import catch_type

    entries = {}
    for owner, (_, name) in layout.names.items():
        if name not in roles or layout.assembly[owner] not in ("mscorlib", "System"):
            continue
        kind = catch_type(layout, layout.types[owner]["byvalTypeIndex"])
        if not kind or kind.split(".")[-1] != name:
            continue
        method = layout.signature_registration.virtual_method(owner, slot)
        dispatch_ancestry(layout, owner, method, slot)
        address = layout.method_address(method)
        if (method["slot"] != slot or method["flags"] & 0x450 != 0x40
                or method["genericContainerIndex"] >= 0 or method["parameterCount"]
                or layout.signature_kind(method["returnTypeIndex"]) != "string"
                or address not in layout.elf.extents or name in entries):
            raise Gap("Unverified caught exception virtual override")
        entries[name] = address
    if not entries:
        raise Gap("No registered exception virtual override for boundary fixtures")
    return entries
