"""Coalesce forward edges only in diagnostics whose output is discarded."""

from heapq import heappop, heappush

from .branch_graph import forward_graph
from .branch_join import common_snapshot, phi
from .components import immediate


class ProbeJoins:
    """Drain forward targets in address order after the enclosing path ends.

    Never return a partial state to a loop or a structured join. Probe-only
    locals stand for typed phi values and are never emitted as source.
    """

    def __init__(self, lower):
        self.targets = set()
        for i, (_, op, text) in enumerate(lower.code):
            if op == "b" or op.startswith("b.") or op in ("cbz", "cbnz", "tbz", "tbnz"):
                target = lower.pc.get(immediate(text.rsplit(", ", 1)[-1]))
                if target is not None and target > i:
                    self.targets.add(target)
        self.pending = {}
        self.order = []
        self.live = None
        self.current = -1

    def defer(self, lower, pos, regs, flags, frame):
        if pos <= self.current or pos not in self.targets:
            return False
        if self.live is None:
            _, self.live = forward_graph(lower)
        if pos not in self.pending:
            self.pending[pos] = []
            heappush(self.order, pos)
        live = {k: v for k, v in regs.items() if k in self.live[pos]}
        if "nzcv" not in self.live[pos]:
            flags = None
        state = (getattr(lower, "speculative", False), getattr(lower, "failed_comparison", None))
        for index, (saved, previous, other, context) in enumerate(self.pending[pos]):
            if (context != state or previous != flags or other.sp != frame.sp
                    or other.stack_epoch != frame.stack_epoch or other.switch_bound != frame.switch_bound
                    or other.slots != frame.slots or other.initialized != frame.initialized or other.writes != frame.writes
                    or saved.keys() != live.keys()):
                continue
            merged = {}
            for key, value in live.items():
                shared = common_snapshot(lower.layout, value, saved[key])
                if shared is None:
                    name = f"probe{pos}_{index}_{key}"
                    choice = phi(lower, value, saved[key], name)
                    if choice is None:
                        break
                    shared = choice[0]
                merged[key] = shared
            else:
                saved.update(merged)
                return True
        self.pending[pos].append((live, flags, frame.copy(), state))
        return True

    def drain(self, lower):
        while self.order:
            self.current = heappop(self.order)
            for regs, flags, frame, context in self.pending.pop(self.current):
                if lower.snapshot_on_rejection:
                    lower.speculative, lower.failed_comparison = context
                lower.path(self.current, regs, flags, 0, frame)
