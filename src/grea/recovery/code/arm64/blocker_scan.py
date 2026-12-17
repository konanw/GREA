"""Continue diagnostics over decoded control flow with conservative state invalidation."""

from functools import cached_property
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
    split_budget = True

    def __init__(self, *args, decoded, **kwargs):
        super().__init__(*args, **kwargs)
        self.decoded = decoded
        self.limits = set()
        self.speculative = False
        self.failed_comparison = None

    @cached_property
    def flag_sources(self):
        """Unique reaching NZCV definition on the decoded direct edges, never a value proof."""
        edges = [[] for _ in self.code]
        for pos, (_, op, text) in enumerate(self.code):
            if op in _CONDITIONAL or op.startswith("b.") or op == "b":
                target = self.pc.get(int(text.rsplit(", ", 1)[-1].removeprefix("#"), 0))
                if target is not None:
                    edges[target].append(pos)
            if op not in ("b", "br", "ret") and pos + 1 < len(edges):
                edges[pos + 1].append(pos)

        incoming, outgoing = [], []
        for pos, predecessors in enumerate(edges):
            # Unknown entry and unresolved backedges cannot establish agreement.
            sources = {outgoing[i] if i < pos else None for i in predecessors}
            source = sources.pop() if pos and len(sources) == 1 else None
            incoming.append(source)
            inst = self.decoded[pos]
            if inst.group(CS_GRP_CALL) or inst.mnemonic in ("bl", "blr", "msr"):
                source = None
            elif inst.update_flags:
                source = pos
            outgoing.append(source)
        return incoming

    def dependent_flags(self, pos, reason):
        return (reason in ("unbound conditional select flags", "unbound conditional comparison flags")
                and self.failed_comparison is not None and self.flag_sources[pos] == self.failed_comparison)

    def path(self, pos, regs, flags, depth, frame, *, stop=None):
        if stop is not None:
            # A partially visited loop cannot supply a latch state to the lowerer.
            return Lowerer.path(self, pos, regs, flags, depth, frame, stop=stop)
        previous = self.speculative, self.failed_comparison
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
                    if self.speculative and self.dependent_flags(pos, reason):
                        self.limits.add("unproven-comparison-inputs")
                    elif self.speculative and reason in _DEPENDENT:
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
                        for key in disabled_loops[head].carried:
                            regs.pop(key, None)
                        flags = None
                        continue
                successor = self.resume(pos, regs, flags, depth, frame)
                if successor is None:
                    return []
                pos, flags = successor
            return []
        finally:
            self.speculative, self.failed_comparison = previous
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
        if "nzcv" in writes or inst.update_flags:
            flags = None
            # Track only a rejected producer on this path. A later consumer
            # still fails and invalidates its destination in resume().
            self.failed_comparison = pos if op in (
                "cmp", "cmn", "ccmp", "fcmp", "fccmp", "tst", "adds", "subs", "ands", "bics", "negs"
            ) else None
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
            flags = self.failed_comparison = None
            # Only carry existing v29 slot proofs across a demonstrably
            # read-only call chain. Do not infer any facts from the failed call.
            prior = frame.initialized
            if (frame.initialized and op == "bl" and self.global_memory is not None
                    and self.global_memory.runtime.effects.preserves_slots(inst, self.code[pos][0], int(text[1:], 0))):
                frame.initialized = frozenset(slot for slot in frame.initialized if isinstance(slot, int))
            else:
                frame.initialized = self.guarded_dispatch_slots(op, text, frame.initialized)
            if frame.initialized:
                from .runtime_class_init import ready_key

                # A normally returning managed call cannot undo a completed
                # guard. Require both its path fact and a surviving bound slot.
                frame.initialized |= {ready_key(site["typeIndex"]) for site in self.call_bindings
                                      if site.get("runtime") in ("classInit", "objectNew")
                                      and "initializer" in site and site.get("metadataSlot") in frame.initialized
                                      and ready_key(site["typeIndex"]) in prior}
            self.limits.add("unresolved-call-effects")
        elif inst.group(CS_GRP_JUMP) or inst.group(CS_GRP_RET) or op.startswith(("br", "ret", "eret")):
            if not op.startswith("ret"):
                self.limits.add("unresolved-indirect-edge")
            return None
        elif inst.group(CS_GRP_INT) or op in ("udf", "hlt"):
            self.limits.add("unresolved-trap-continuation")
            return None
        return pos + 1, flags

    def guarded_dispatch_slots(self, op, text, initialized):
        """Retain only earlier, path-proven VM identities on normal continuation.

        A registered managed call can fail argument lowering without undoing
        v29 metadata publication. Never infer a guard from the callee, another
        branch, or the slot tag alone. Unknown transfers still kill all facts.
        """
        if op != "bl" or not initialized or not self.global_memory:
            return frozenset()
        target = int(text.removeprefix("#"), 0)
        registration = getattr(self.bindings, "registration", None)
        if target not in self.layout.elf.extents:
            return frozenset()
        if target in self.targets:
            methods = [self.targets[target]]
        elif registration:
            methods = [self.layout.methods[mid] for _, (mid, _, _) in registration.bodies.get(target, ())]
        else:
            return frozenset()
        if not methods or any(m is None or m["flags"] & 0x2400 or m["implementationFlags"] & 0x1007
                              for m in methods):
            return frozenset()
        return frozenset(slot for group in self.metadata_guards.values() for slot in group
                         if slot in initialized and self.layout.globals.direct_slot(slot)[1] in (1, 6))

    def collect(self):
        from .branch_probes import ProbeJoins

        self.probes = ProbeJoins(self)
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
            self.probes.drain(self)


def collect_blockers(layout, elf, rows, targets, noops, bindings, null_helper, decoder, *, receivers=None, loop_hints=None):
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
        if row.get("displacedLoads"):
            elf.restore_displaced_loads(code, targets, decoder, decoded=decoded)
        mid = row["methodIndex"]
        options = dict(decoded=decoded, null_helper=null_helper, receivers=receivers)
        args = layout, row["typeIndex"], layout.methods[mid], code, targets, noops, bindings
        try:
            probe = BlockerScan(*args, **options)
        except Gap:
            probe = BlockerScan(*args, signature=("void", []), **options)
            probe.limits.add("unproven-entry-signature")
            probe.speculative = True
        # Recheck the same typed loop entries as the ordinary pass.
        if loop_hints and mid in loop_hints:
            probe.loop_slot_types, probe.loop_register_facts = loop_hints[mid]
        probe.collect()
        known = [row["firstBlocker"], *row.get("additionalBlockers", ())]
        observed = [site for site in probe.blockers if site not in known]
        if observed:
            row["continuedBlockers"] = observed
        if probe.limits:
            row["blockerScanLimits"] = sorted(probe.limits)
        if probe.call_sites:
            row["continuedCallees"] = sorted(probe.call_sites)
