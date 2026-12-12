"""Continue diagnostics over decoded control flow with conservative state invalidation."""

import re

from capstone import CS_GRP_CALL, CS_GRP_INT, CS_GRP_JUMP, CS_GRP_RET

from .diagnostics import DiagnosticLowerer, lowering_frames
from .frame import Frame
from .layout import Gap
from .lowering import Lowerer, Value, clobber_call_registers

_CONDITIONAL = {"cbz", "cbnz", "tbz", "tbnz"}
_DEPENDENT = {
    "unbound register", "unbound branch flags", "uninitialized or overlapping stack slot",
    "unproven stack frame", "stack access outside private frame", "unrestored stack or link register",
    "read of unassigned out parameter", "read of unassigned aggregate field",
    "return with unassigned out parameter", "indirect result has unassigned fields",
}


def register_key(name):
    if name in ("fp", "lr"):
        return {"fp": "g29", "lr": "g30"}[name]
    if re.fullmatch(r"[wx][0-9]+", name):
        return "g" + name[1:]
    if re.fullmatch(r"[bhsdqv][0-9]+", name):
        return "v" + name[1:]
    return name


class BlockerScan(DiagnosticLowerer):
    """Resume at direct successors. All C# produced by this pass is discarded."""

    snapshot_on_rejection = True

    def __init__(self, *args, decoded, **kwargs):
        super().__init__(*args, **kwargs)
        self.decoded = decoded
        self.limits = set()
        self.speculative = False

    def path(self, pos, regs, flags, depth, frame, *, stop=None):
        if stop is not None:
            # A partially visited loop cannot supply a latch state to the lowerer.
            return Lowerer.path(self, pos, regs, flags, depth, frame, stop=stop)
        previous = self.speculative
        disabled_loops = {}
        try:
            while pos < len(self.code):
                try:
                    return Lowerer.path(self, pos, regs, flags, depth, frame)
                except Gap as gap:
                    frames = lowering_frames(gap, self)
                    if not frames:
                        raise
                    origin, failure = frames[0], frames[-1]
                    pos = failure["pos"]
                    site = self.failure_site(gap, pos)
                    reason = site["reason"]
                    if self.speculative and reason in _DEPENDENT:
                        self.limits.add("unproven-state-after-blocker")
                    elif site not in self.blockers:
                        self.blockers.append(site)
                    if reason in ("branch depth", "control-flow expansion limit", "control flow falls through method extent"):
                        self.limits.add(site["reasonCode"])
                        return []
                    regs, flags, frame = failure["checkpoint"]
                self.speculative = True
                head = origin["pos"]
                if head in self.loops:
                    disabled_loops[head] = self.loops.pop(head)
                    self.limits.add("loop-latch-state-unproven")
                    if pos == head:
                        _, carried = disabled_loops[head]
                        for key in carried:
                            regs.pop(key, None)
                        flags = None
                        continue
                successor = self.resume(pos, regs, flags, depth, frame)
                if successor is None:
                    return []
                pos, flags = successor
            return []
        finally:
            self.speculative = previous
            self.loops.update(disabled_loops)

    def resume(self, pos, regs, flags, depth, frame):
        _, op, text = self.code[pos]
        inst = self.decoded[pos]
        _, written = inst.regs_access()
        writes = {register_key(inst.reg_name(reg)) for reg in written}
        # Guard and call failures do not establish initialization or output
        # proofs. A skipped native store may alias any tracked storage.
        if "sp" in writes or inst.writeback or op.startswith("st"):
            frame.slots.clear()
            frame.writes.clear()
            if "sp" in writes or inst.writeback:
                self.limits.add("stack-or-writeback-state-unproven")
        for key in writes:
            regs.pop(key, None)
        if "nzcv" in writes:
            flags = None
        if op in _CONDITIONAL or op.startswith("b.") or op == "b":
            target = self.pc.get(int(text.rsplit(", ", 1)[-1].removeprefix("#"), 0))
            if target is not None and target > pos:
                if op == "b":
                    return target, flags
                self.path(target, regs.copy(), flags, depth + 1, frame.copy())
            else:
                self.limits.add("unresolved-branch-edge")
            if op == "b":
                return None
        elif inst.group(CS_GRP_CALL) or op in ("bl", "blr"):
            clobber_call_registers(regs)
            regs.pop("g30", None)
            flags = None
            frame.initialized = frozenset()
            self.limits.add("unresolved-call-effects")
        elif inst.group(CS_GRP_JUMP) or inst.group(CS_GRP_RET) or op.startswith(("br", "ret", "eret")):
            if not op.startswith("ret"):
                self.limits.add("unresolved-indirect-edge")
            return None
        elif inst.group(CS_GRP_INT) or op in ("udf", "hlt"):
            self.limits.add("unresolved-trap-continuation")
            return None
        return pos + 1, flags

    def collect(self):
        try:
            self.lower()
        except Gap:
            # The first pass retains the precise signature failure. The ABI
            # of the unknown inputs cannot be invented for the instruction scan.
            self.limits.add("unproven-entry-signature")
            self.speculative = True
            self.params, self.result = [], "void"
            regs = {"g30": Value("link", "", 64)}
            self.loops = {}
            self.path(0, regs, None, 0, Frame())


def collect_blockers(layout, elf, rows, targets, noops, bindings, null_helper, decoder, *, receivers=None):
    for row in rows:
        if row["status"] != "unsupported" or row["firstBlocker"]["stage"] == "closure":
            continue
        if row["firstBlocker"]["stage"] in ("method-extent", "decode"):
            row["blockerScanLimits"] = [row["firstBlocker"]["stage"]]
            continue
        start, length = row["fileOffset"], row["byteLength"]
        decoded = list(decoder.disasm(elf.data[start:start + length], row["rva"]))
        if len(decoded) * 4 != length:
            row["blockerScanLimits"] = ["decode"]
            continue
        code = [(inst.address, inst.mnemonic, inst.op_str) for inst in decoded]
        mid = row["methodIndex"]
        options = dict(decoded=decoded, null_helper=null_helper, receivers=receivers)
        args = layout, row["typeIndex"], layout.methods[mid], code, targets, noops, bindings
        try:
            probe = BlockerScan(*args, **options)
        except Gap:
            probe = BlockerScan(*args, signature=("void", []), **options)
            probe.limits.add("unproven-entry-signature")
            probe.speculative = True
        probe.collect()
        known = [row["firstBlocker"], *row.get("additionalBlockers", ())]
        observed = [site for site in probe.blockers if site not in known]
        if observed:
            row["continuedBlockers"] = observed
        if probe.limits:
            row["blockerScanLimits"] = sorted(probe.limits)
        if probe.call_sites:
            row["continuedCallees"] = sorted(probe.call_sites)
