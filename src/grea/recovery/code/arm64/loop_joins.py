"""Share crossing forward continuations in a single-latch loop on the final retry."""

from dataclasses import dataclass
from heapq import heappop, heappush

from .components import immediate
from .layout import Gap


@dataclass
class Incoming:
    regs: dict
    flags: object
    frame: object
    edges: list


def crossing_joins(lower, scope):
    """Nested diamonds use the ordinary structured emitter. Only a forward
    DAG with crossing arms needs labels inside its enclosing while.
    """
    if (not lower.loop_graph or scope.early_latches or scope.rejoins
            or any(scope.head < head <= scope.latch for head in lower.loops)):
        return None
    targets, ends = set(), []
    crossing = False
    for pos in range(scope.head, scope.latch):
        _, op, text = lower.code[pos]
        if op == "br":
            return None
        if op not in ("b", "cbz", "cbnz", "tbz", "tbnz") and not op.startswith("b."):
            continue
        to = lower.pc.get(immediate(text.rsplit(", ", 1)[-1]))
        if to is None or not scope.head <= to <= scope.latch:
            continue
        if to <= pos:
            return None
        while ends and ends[0] <= pos:
            heappop(ends)
        if ends and ends[0] < to:
            crossing = True
        targets.add(to)
        heappush(ends, to)
    if crossing:
        lower.locals += 1
        return LoopJoins(targets, f"{lower.local_prefix}Join{lower.locals}_")
    return None


class LoopJoins:
    """Queue edges until all earlier blocks have finished. Edge assignments
    are inserted in the originating scope, before transferring to the join.
    """

    def __init__(self, targets, prefix):
        self.targets = targets
        self.prefix = prefix
        self.pending = {}
        self.order = []
        self.declarations = []
        self.transfers = {}

    def arrive(self, pos, regs, flags, frame):
        if pos not in self.pending:
            self.pending[pos] = []
            heappush(self.order, pos)
        marker = f"@{self.prefix}{pos}_{len(self.pending[pos])}@"
        self.pending[pos].append(Incoming(regs, flags, frame, [marker]))
        self.transfers[marker] = ([], f"goto {self.prefix}{pos};")
        return marker

    def merge(self, lower, pos, a, b):
        from .branch_join import merge_inputs

        left, right = [], []
        declarations, common = merge_inputs(lower, pos, a.regs, b.regs, a.frame, b.frame, left, right, None)
        self.declarations.extend(declarations)
        for incoming, assignments in ((a, right), (b, left)):
            for edge in incoming.edges:
                self.transfers[edge][0].extend(assignments)
        flags = a.flags if a.flags == b.flags else None
        return Incoming(common, flags, a.frame, a.edges + b.edges)

    def finish(self, lower, scope, body, depth, *, export=None):
        lower.features.add("loop-branch-join" if scope else "shared-method-tail")
        while self.order:
            pos = heappop(self.order)
            self.targets.remove(pos)
            states = self.pending.pop(pos)
            # Pairwise reduction bounds copies of earlier edge assignments.
            while len(states) > 1:
                states = [self.merge(lower, pos, states[i], states[i + 1]) if i + 1 < len(states) else states[i]
                          for i in range(0, len(states), 2)]
            state = states[0]
            if export is not None:
                export(lower, state)
            body.append(f"{self.prefix}{pos}:")
            body.extend(lower.path(pos, state.regs, state.flags, depth, state.frame, stop=scope))
        lines = self.declarations
        for line in body:
            marker = line.lstrip()
            if marker not in self.transfers:
                lines.append(line)
                continue
            assignments, jump = self.transfers.pop(marker)
            indent = line[:-len(marker)]
            lines.extend(indent + text for text in assignments)
            lines.append(indent + jump)
        if self.transfers:
            raise Gap("branch arm terminated before its join")
        return lines
