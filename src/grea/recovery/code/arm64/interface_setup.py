"""Prove the two loads of VirtualInvokeData and the lookup's unwind edge."""

import re

from .layout import Gap
from .lowering import clobber_call_registers
from .player_eh import scalar_exception_escapes
from .scalar_cleanup import check_spills
from .scalar_eh import call_supported


def stack_setup(op, text):
    """Private-frame work with no writeback, leaving the pair pointer live."""
    if op in ("ldr", "ldur", "ldp", "str", "stur", "strb", "stp"):
        return ", [sp" in text and text.endswith("]") and not re.search(r"\b[wx]0\b", text)
    return op == "add" and re.fullmatch(r"x[1-7], sp, #(?:0x[0-9a-f]+|\d+)", text)


def pair_loads(code, pos):
    """A single LDP, or two loads from unmodified X0 around independent stack work."""
    _, op, text = code[pos]
    pair = re.fullmatch(r"(x(?:[1-9]|1[0-7])), (x[1-9]), \[x0\]", text)
    if op == "ldp" and pair and pair[1] != pair[2]:
        return pos, *pair.groups()
    first = re.fullmatch(r"(x(?:[1-9]|1[0-7])), \[x0\]", text)
    if op == "ldr" and first:
        for at in range(pos + 1, len(code)):
            _, op, text = code[at]
            second = re.fullmatch(r"(x[1-9]), \[x0, #8\]", text)
            if op == "ldr" and second and first[1] != second[1]:
                return at, first[1], second[1]
            if not stack_setup(op, text) or re.search(rf"\b[wx]{first[1][1:]}\b", text):
                break
    raise Gap("interface fast path differs from fallback slot or pair")


def protected_interface_site(lower, pos):
    region = getattr(lower, "interface_region", None)
    return region is not None and lower.code[pos][0] in region.handlers


def lookup_unwind(lower, call, join, invocation, regs, frame, spill):
    """Collapse two throwing PCs only inside the same independently proven cleanup."""
    code, elf = lower.code, lower.layout.elf
    if scalar_exception_escapes(elf, code, call) or protected_interface_site(lower, call):
        # An interface region has already rebound both PCs to one cleanup.
        return
    pc, target = code[call][0], code[invocation][0]
    region = getattr(lower, "cleanup_region", None)
    # No spill, stack mutation, saved-register write or intervening effect
    # may distinguish an exception from the lookup from one at the BLR.
    if (spill or code[invocation][1] != "blr" or invocation <= join
            or code[join][1] != "ldp" or not code[join][2].endswith(", [x0]")
            or any(op != "mov" or not re.fullmatch(r"[xw][0-7], (?:[xw](?:\d+|zr)|#-?(?:0x[\da-f]+|\d+))", text)
                   for _, op, text in code[join+1:invocation])):
        raise Gap("unproven protected interface argument setup")
    saved = regs.copy()
    clobber_call_registers(saved)
    saved.pop("g30", None)
    if region:
        if any(at not in region.handlers or at in (region.move, region.normal) for at in (pc, target)):
            raise Gap("interface lookup and invocation leave the cleanup region")
        region.prepare(pc, saved, frame)
    if not call_supported(lower, call, saved):
        raise Gap("unproven interface lookup fallback or join")
    evidence = lower.exception_sites.get(pc)
    if not evidence or not region and evidence["kind"] != "empty-cleanup-rethrow":
        raise Gap("unsupported protected interface lookup handler")
    if evidence["kind"] == "empty-cleanup-rethrow":
        check_spills(evidence, frame)


def invocation_unwind(lower, entry, regs):
    pos = entry.invocation
    lookup = lower.exception_sites.get(entry.lookup)
    if not lookup:
        return scalar_exception_escapes(lower.layout.elf, lower.code, pos) or protected_interface_site(lower, pos)
    if not call_supported(lower, pos, regs):
        return False
    handler = lower.exception_sites.get(lower.code[pos][0])
    # A branch-only landing pad may have a different PC. Both handlers
    # have already been rebound, including the actual common handler RVA.
    if not handler or dict(handler, landingPad=lookup["landingPad"]) != lookup:
        return False
    lower.call_bindings.append(dict(pc=entry.lookup, target=entry.helper, runtime="interfaceLookup"))
    lower.features.add("protected-interface-call")
    return True
