"""A non-null, statically typed enumerator and one shared interface cleanup."""

from dataclasses import dataclass
import re

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from .components import immediate
from .layout import Gap
from .scalar_eh import unprotected, wrapper_type
from .unwind_regions import covering_site


def interface_handler(lower, site, rtti):
    """Rebind the managed landing to the normal cleanup, including the payload test."""
    from . import scalar_eh
    from .scalar_regions import _return_only

    code, elf = lower.code, lower.layout.elf
    start = lower.pc[site[2]]
    if code[start][1] == "b":
        start = lower.pc.get(immediate(code[start][2]))
    if start is None or start + 7 >= len(code):
        return None
    pad = code[start][0]
    ops = [ins[1:] for ins in code[start:start+8]]
    saved = re.fullmatch(r"(x(?:19|2\d)), x0", ops[0][1]) if ops[0][0] == "mov" else None
    begin = 4 if saved else 2
    if (ops[2 if saved else 1][0] != "b.ne" or ops[1 if saved else 0] != ("cmp", "w1, #1")
            or saved and ops[3] != ("mov", "x0, " + saved[1])):
        return None
    payload = re.fullmatch(r"x(19|2\d), \[x0\]", ops[begin+1][1])
    if not payload or ops[begin+1][0] != "ldr" or ops[begin+3][0] != "b":
        return None
    guard = lower.pc.get(immediate(ops[begin+3][1]))
    if guard is None or guard < 1 or guard + 24 >= len(code):
        return None
    pending = "x" + payload[1]
    # The two predecessors differ only in the pending exception. Neither
    # may overwrite the receiver or its class slot.
    test = re.fullmatch(r"(x(?:19|2\d)), #(0x[\da-f]+)", code[guard][2])
    slot = re.fullmatch(r"x1, \[(x(?:19|2\d))\]", code[guard+2][2])
    if (not test or not slot or code[guard][1] != "cbz"
            or code[guard-1][1:] != ("mov", pending + ", xzr")
            or code[guard+1][1:] != ("ldr", f"x8, [{test[1]}]") or code[guard+2][1] != "ldr"
            or code[guard+3][1:] != ("ldrh", "w9, [x8, #0x12a]")
            or {test[1], slot[1]} & {pending, saved[1] if saved else None} or test[1] == slot[1]):
        return None
    after = lower.pc.get(int(test[2], 0))
    if (after != guard + 23 or code[after-1][1:] != ("blr", "x8")
            or code[guard+4][1:] not in (("cbz", f"{reg}, #{code[guard+13][0]:#x}") for reg in ("x9", "w9"))
            or code[guard+9][1:] != ("b.eq", f"#{code[guard+17][0]:#x}")
            or ("mov", "x0, " + test[1]) not in (code[guard+13][1:], code[guard+14][1:])
            or code[guard+16][1:] != ("b", f"#{code[guard+20][0]:#x}")
            or code[after-2][1:] != ("mov", "x0, " + test[1])
            or code[after][1] != "cbnz" or not code[after][2].startswith(pending + ", #")
            or not _return_only(code[after+1:])):
        return None
    reload = lower.pc.get(immediate(code[after][2].split(", ")[1]))
    if (reload is None or reload+1 >= len(code) or code[reload][1:] != ("mov", "x0, " + pending)
            or code[reload+1][1] != "bl"):
        return None
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    for i, symbol in ((begin, "__cxa_begin_catch"), (begin+2, "__cxa_end_catch")):
        if ops[i][0] != "bl" or scalar_eh.plt_name(elf, decoder, immediate(ops[i][1])) != symbol:
            return None
    offset = rtti & 4095
    add = str(offset) if offset < 10 else hex(offset)
    if (not all(unprotected(elf, code[0][0], 4*len(code), code[i][0])
                for i in (guard+15, after-1, reload+1))
            or not scalar_eh.managed_rethrow_wrapper(lower, immediate(code[reload+1][2]),
                                                    f"x1, #{rtti & ~4095:#x}", f"x1, x1, #{add}",
                                                    require_no_handlers=True)):
        return None
    return dict(kind="interface-finally", landingPad=site[2], handlerRva=pad, wrapperRtti=rtti,
                begin=code[start+begin][0], saved=int(payload[1]), cleanups=[code[after-1][0]],
                rethrowPc=code[reload+1][0], receiver=test[1], slotBase=slot[1], guard=code[guard][0])


@dataclass
class InterfaceRegion:
    handlers: dict
    cleanup: int
    receiver: object
    metadata: int
    statement: str | None = None

    def invoke(self, lower, entry, pc, lines, first):
        if pc != self.cleanup:
            if pc not in self.handlers or entry.lookup not in self.handlers:
                raise Gap("interface dispatch crosses cleanup regions")
            lower.exception_sites[pc] = self.handlers[pc]
            return
        if (entry.receiver != self.receiver or entry.metadata != self.metadata or entry.slot != 0
                or entry.lookup != pc - 28 or len(lines) != first + 1
                or not lines[-1].startswith("global::GreaRecovered.Arm64.OpenCalls.InterfaceMethodDef_")
                or self.statement not in (None, lines[-1])):
            raise Gap("different interface cleanup receiver or target")
        self.statement = lines.pop()


def interface_loop(lower, head, regs, depth, frame):
    from .player_blocks import scalar_loop
    from .player_eh import protected_sites
    from .scalar_regions import _sites

    code = lower.code
    if (not getattr(lower.bindings, "open_closure", False) or frame.stack_epoch != 1
            or getattr(lower, "interface_region", None) or head+24 >= len(code)
            or code[head][1] != "ldr" or code[head+2][1:] != ("ldrh", "w9, [x8, #0x12a]")):
        return None
    rows = protected_sites(lower.layout.elf, code[0][0], len(code)*4)
    site = covering_site(rows, code[head+14][0])
    if not site or site[2] not in lower.pc or not (rtti := wrapper_type(lower.layout.elf, code[0][0], site[3])):
        return None
    proof = interface_handler(lower, site, rtti)
    if not proof or code[head][2] != f"x8, [{proof['receiver']}]":
        return None
    receiver = regs.get("g" + proof["receiver"][1:])
    metadata = regs.get("g" + proof["slotBase"][1:])
    if (not receiver or not receiver.nonnull or receiver.known_null or not receiver.text
            or not metadata or metadata.kind != "literal-address" or metadata.address not in frame.initialized):
        return None
    normal = lower.pc[proof["guard"]] - 1
    if normal <= head or lower.loops[head].extent >= normal:
        return None
    sites = _sites(lower, head, normal, rows, proof["handlerRva"])
    if not sites or sites.keys() & lower.exception_sites.keys():
        return None
    # No callee-saved input of the shared cleanup may be defined inside
    # the loop (including a W alias, second LDP result or writeback).
    for _, op, text in code[head:normal]:
        if "]!" in text or "]," in text:
            return None
        if op in ("b", "bl", "blr", "cmp", "tst") or op.startswith(("b.", "cb", "tb", "str", "stp")):
            continue
        outputs = text.split(", ")[:2 if op.startswith(("ldp", "ldnp")) else 1]
        if any("x" + name[1:] in (proof["receiver"], proof["slotBase"]) for name in outputs):
            return None
    region = InterfaceRegion({pc: dict(proof, landingPad=row[2]) for pc, row in sites.items()},
                             proof["cleanups"][0], receiver, metadata.address)
    original = lower.throw_exits
    lower.interface_region, lower.throw_exits = region, {}
    try:
        body = scalar_loop(lower, head, regs, depth, frame)
    finally:
        lower.interface_region, lower.throw_exits = None, original
    if not region.statement or any(pc not in lower.exception_sites for pc in sites if lower.pc[pc] in lower.visited):
        raise Gap("incomplete protected interface loop")
    lower.features.add("interface-finally")
    return ["try", "{", *("    " + line for line in body), "}", "finally", "{", "    " + region.statement, "}"]
