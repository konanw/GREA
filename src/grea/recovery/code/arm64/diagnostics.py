"""Observe the scalar lowerer without extending its translation profile."""

import re
import sys

from .layout import Gap
from .lowering import Lowerer


def reason_code(reason):
    # Preserve the ledger family when the field resolver can narrow the cause.
    if reason.startswith("global load outside immutable scalar data ("):
        return "global-load-outside-immutable-scalar-data"
    if reason.startswith("unsupported registered signature type ("):
        return "unsupported-registered-signature-type"
    if reason.startswith("field layout or field type ("):
        return "field-layout-or-field-type"
    if reason.startswith("unbound or shared direct call ("):
        return "unbound-or-shared-direct-call"
    if reason.startswith("instruction "):
        return "instruction." + reason.removeprefix("instruction ")
    return re.sub(r"[^a-z0-9]+", "-", reason.casefold()).strip("-")


# Keep register bank, lane shape and addressing syntax. Collapse concrete
# register numbers and immediates so counts group forms across linked images.
_REGISTER = re.compile(r"\b([wxsdqbhvz])\d+\b")
_IMMEDIATE = re.compile(r"#[-+]?(?:0x[\da-f]+|\d+(?:\.\d*)?(?:e[-+]?\d+)?)", re.I)


def blocker(reason, stage, instruction=None, *, rva=None, callee=None):
    mnemonic = operands = pattern = None
    if instruction is not None:
        rva, mnemonic, operands = instruction
        form = _IMMEDIATE.sub("#imm", _REGISTER.sub(r"\g<1>N", operands))
        pattern = f"{mnemonic} {form}".rstrip()
    result = dict(reason=reason, reasonCode=reason_code(reason), stage=stage,
                  rva=rva, mnemonic=mnemonic, operands=operands, pattern=pattern)
    if callee is not None:
        result["calleeMethodIndex"] = callee
    return result


def rejection(gap):
    return str(gap).strip() or "lowering rejected without a diagnostic"


def lowering_frames(gap, lowerer):
    """Capture only the current lowerer's paths, excluding nested callee proofs."""
    frames = []
    trace = gap.__traceback__
    while trace is not None:
        if trace.tb_frame.f_code is Lowerer.path.__code__ and trace.tb_frame.f_locals["self"] is lowerer:
            frames.append(trace.tb_frame.f_locals)
        trace = trace.tb_next
    return frames


class DiagnosticLowerer(Lowerer):
    """Keep the first rejection and probe independently copied sibling paths.

    A rejected instruction ends its path. The existing branch traversal can
    still check its sibling with the pre-branch state, without supplying any
    value or skipping any instruction on the rejected path. The corpus discards
    all statements from a lowerer that recorded a rejection.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.blockers = []
        self.call_sites = {}

    def lower(self):
        lines = super().lower()
        if self.probes is not None:
            self.probes.drain(self)
        return lines

    def path(self, pos, regs, flags, depth, frame, *, stop=None):
        if stop is not None:
            # A loop body must produce its latch state or reject the enclosing path.
            return super().path(pos, regs, flags, depth, frame, stop=stop)
        try:
            return super().path(pos, regs, flags, depth, frame)
        except Gap as gap:
            frames = lowering_frames(gap, self)
            if not frames:
                raise
            site = self.failure_site(gap, frames[-1]["pos"])
            if not self.blockers:
                # Only once the result is irrevocably rejected. The first
                # failure and every successful lowering retain DFS order.
                from .branch_probes import ProbeJoins

                self.probes = ProbeJoins(self)
            if site not in self.blockers:
                self.blockers.append(site)
            return []

    def failure_site(self, gap, index):
        reason = rejection(gap)
        if index == len(self.code):
            last_rva = self.code[-1][0] if self.code else None
            return blocker(reason, "control-flow", rva=None if last_rva is None else last_rva + 4)
        if reason in ("branch depth", "control-flow expansion limit"):
            return blocker(reason, "control-flow", rva=self.code[index][0])
        return blocker(reason, "instruction", self.code[index])

    def direct_call(self, pc, addr, regs, lines, frame, *, allow_address=True):
        handled = super().direct_call(pc, addr, regs, lines, frame, allow_address=allow_address)
        method = self.targets.get(addr)
        target = method["index"] if method is not None else None
        if target is not None and target in self.dependencies and addr not in self.noops:
            site = dict(pc=pc, target=addr, method=target)
            existing = self.call_bindings[-1] if self.call_bindings else {}
            if existing.get("constructor") == target and existing.get("pc") == pc:
                existing["method"] = target
            elif not any(binding.get("pc") == pc and binding.get("method") == target
                         for binding in self.call_bindings):
                self.call_bindings.append(site)
        if target is not None and target in self.dependencies and target not in self.call_sites:
            caller = sys._getframe(1)
            if caller.f_code is not Lowerer.path.__code__:
                raise RuntimeError("ARM64 call-site observer requires the lowering path")
            self.call_sites[target] = self.code[caller.f_locals["pos"]]
        return handled
