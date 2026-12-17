"""One private record, a protected loop and two copies of its cleanup."""

from dataclasses import dataclass, replace
import re

from .address_arguments import StackAddress, finish_address_call
from .components import immediate
from .layout import Gap
from .scalar_control_flow import throw_target
from .scalar_eh import protected_sites, region_handler, wrapper_type
from .stack_records import stack_record


@dataclass
class CleanupRegion:
    move: int
    normal: int
    handlers: dict
    address: StackAddress
    receiver: object
    name: str
    slots: tuple
    statement: str | None = None
    moved: bool = False

    def prepare(self, pc, regs, frame):
        from .lowering import ManagedAddress, Value

        if pc not in self.handlers and pc != self.normal or frame.stack_epoch != self.address.epoch:
            raise Gap("protected loop left its fixed frame")
        for at, size, member in self.slots:
            # A null check may have refined the current iteration's value.
            # Forget that fact before the next mutable receiver call.
            value = frame.slots.get((at, size))
            if not value or replace(value, nonnull=member.nonnull) != member:
                raise Gap("protected loop lost its private cleanup record")
            frame.slots[at, size] = member
        if pc in (self.move, self.normal):
            if not regs.get("g0") or regs["g0"].kind != self.address:
                raise Gap("protected call uses a different stack receiver")
            if pc == self.normal:
                # Return expressions run before finally. Disallow an epilogue
                # reading post-Dispose fields through their old stack slots.
                for at, size, _ in self.slots:
                    del frame.slots[at, size]
            regs["g0"] = Value(ManagedAddress(self.receiver, "ref"), self.name, 64)
        elif any(isinstance(value.kind, StackAddress) for value in regs.values()):
            raise Gap("unproven stack alias in protected loop")

    def capture(self, lower, pc, lines, first):
        binding = lower.call_bindings[-1] if lower.call_bindings else {}
        spec = binding.get("methodSpec")
        if (binding.get("pc") != pc or spec is None or binding.get("openBoundary") != f"MethodSpec_{spec}"
                or len(lines) != first + 1 or not lines[-1].endswith(f"(ref {self.name});")):
            raise Gap("protected loop requires a single bound record call")
        if pc == self.move:
            signature = lower.bindings.shared.signature(binding["target"], spec)
            if (signature.receiver != self.receiver or signature.parameters or signature.result != "bool"
                    or binding.get("contextRegister") != "x1"):
                raise Gap("unproven protected loop condition signature")
            self.moved = True
            return
        proof = self.handlers[self.move]
        if (spec != proof["cleanupSpec"] or binding["metadataSlot"] != proof["cleanupSlot"]
                or self.statement not in (None, lines[-1])):
            raise Gap("normal and exceptional cleanup contexts differ")
        # The two machine calls correspond to one C# finally. Both must
        # enter the very same open boundary in differential execution.
        if self.statement is None:
            lower.call_bindings.append(dict(binding, pc=proof["cleanups"][1]))
        self.statement = lines.pop()


def _return_only(tail):
    """No effect or possible throw can be moved ahead of the finally."""
    for _, op, text in tail[:16]:
        if op == "ret":
            return not text
        if op in ("ldr", "ldp") and ", [sp" in text:
            continue
        if op == "add" and text.startswith("sp, sp, #"):
            continue
        if op not in ("cmp", "csel", "mov", "and") or "sp" in text:
            break
    return False


def _sites(lower, head, normal, rows, pad):
    """Every reachable exit is either a proven terminal BL or the cleanup."""
    pending, seen, sites = [head], set(), {}
    while pending:
        at = pending.pop()
        if at is None or at < head or at >= len(lower.code) or len(seen) > 128:
            return None
        if at == normal or at in seen:
            continue
        seen.add(at)
        pc, op, text = lower.code[at]
        if op in ("bl", "blr"):
            row = next((s for s in rows if s[0] <= pc and pc + 4 <= s[1]), None)
            if (not row or row[3] != 3 or any(x % 4 for x in row[:3]) or row[2] not in lower.pc
                    or row[2] != pad and lower.code[lower.pc[row[2]]][1:] != ("b", f"#{pad:#x}")):
                return None
            sites[pc] = row
            if throw_target(lower, at):
                continue
        elif op in ("br", "ret") or at > normal or op.startswith("st") and "sp" in text:
            return None
        elif op in ("b", "cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
            pending.append(lower.pc.get(immediate(text.rsplit(", ", 1)[-1])))
            if op == "b":
                continue
        pending.append(at + 1)
    return sites


def protected_loop(lower, head, regs, depth, frame):
    """Use the normal loop fixed point, with one explicit mutable ref receiver."""
    from .interface_regions import interface_loop
    from .player_blocks import scalar_loop

    code, layout = lower.code, lower.layout
    if not getattr(lower, "cleanup_region", None):
        candidate = interface_loop(lower, head, regs, depth, frame)
        if candidate is not None:
            return candidate
    if (not getattr(lower.bindings, "open_closure", False) or getattr(lower, "cleanup_region", None)
            or frame.stack_epoch != 1 or head + 3 >= len(code)
            or [op for _, op, _ in code[head:head+4]] != ["ldr", "add", "bl", "tbz"]
            or not re.fullmatch(r"x1, \[x(19|2[0-9])\]", code[head][2])
            or not code[head+3][2].startswith("w0, #0, #")
            or not re.fullmatch(r"x0, sp, #(?:0x[\da-f]+|\d+)", code[head+1][2])):
        return None
    move = code[head+2][0]
    rows = protected_sites(layout.elf, code[0][0], len(code)*4)
    site = next((s for s in rows if s[0] <= move and move+4 <= s[1]), None)
    if not site or site[2] not in lower.pc or site[3] != 3:
        return None
    rtti = wrapper_type(layout.elf, code[0][0], site[3])
    if not rtti:
        return None
    # Look for a duplicated BL on the exhausted and early-return exits.
    exhausted = lower.pc.get(immediate(code[head+3][2].rsplit(", ", 1)[1]))
    if exhausted is None or exhausted <= head+3:
        return None
    normal = next((i for i in range(exhausted, min(exhausted+8, len(code))) if code[i][1] == "bl"), None)
    if normal is None or not _return_only(code[normal+1:]):
        return None
    try:
        proof = region_handler(lower, site, rtti, regs, code[normal][0])
    except ValueError:
        return None
    if not proof or proof["stackOffset"] != immediate(code[head+1][2].split(", ")[2]):
        return None
    if proof["cleanupSlot"] not in frame.initialized:
        raise Gap("cleanup metadata is not initialized on every loop exit")
    sites = _sites(lower, head, normal, rows, proof["handlerRva"])
    if not sites or move not in sites or sites.keys() & lower.exception_sites.keys():
        return None
    signature = lower.bindings.shared.signature(proof["cleanupTarget"], proof["cleanupSpec"])
    if (not signature or signature.parameters or signature.result != "void" or signature.receiver is None
            or layout.is_ref(signature.receiver)):
        raise Gap("unproven private loop cleanup signature")
    receiver = signature.receiver
    address = StackAddress(frame.sp + proof["stackOffset"], frame.stack_epoch)
    initial, temps = [], {}
    name = stack_record(lower, receiver, "ref", address, frame, initial, temps)
    slots = next(iter(temps.values())).slots
    finish_address_call(lower, (), (), frame, temps)
    handlers = {pc: dict(proof, landingPad=row[2]) for pc, row in sites.items()}
    region = CleanupRegion(move, code[normal][0], handlers, address, receiver, name, slots)
    original = lower.throw_exits
    lower.cleanup_region, lower.throw_exits = region, {}
    try:
        body = scalar_loop(lower, head, regs, depth, frame)
    finally:
        lower.cleanup_region, lower.throw_exits = None, original
    if not region.moved or not region.statement or any(
            pc not in lower.exception_sites for pc in sites if lower.pc[pc] in lower.visited):
        raise Gap("incomplete protected loop or cleanup exit")
    lower.features.add("stack-finally")
    return [*initial, "try", "{", *("    " + s for s in body), "}", "finally", "{", "    " + region.statement, "}"]
