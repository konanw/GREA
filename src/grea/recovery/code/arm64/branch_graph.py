"""Forward convergence hints. The scalar lowerer still proves both arms."""

import re

from .components import immediate
from .layout import Gap
from .scalar_control_flow import reusable_return, throw_target

_NAMES = re.compile(r"\b([wxsdqbhv])(\d+)\b")
_ALL = frozenset(f"{bank}{i}" for bank in "gv" for i in range(32)) | {"nzcv"}
# Include the receiver, hidden MethodInfo, indirect result and FP/HFA inputs.
_CALL = frozenset(f"{bank}{i}" for bank in "gv" for i in range(9))
_RETURN = frozenset(("g0", "g1", "g30", "v0", "v1", "v2", "v3"))


def _inputs(code, start, end, outgoing):
    """Overestimate live inputs. Kill only unconditional whole-register definitions."""
    live = set(outgoing)
    for i in range(end - 1, start - 1, -1):
        _, op, args = code[i]
        if op in ("cmp", "cmn", "tst", "fcmp", "adds", "subs", "ands", "bics", "negs"):
            live.discard("nzcv")
        elif op.startswith("b.") or op in ("ccmp", "fccmp", "csel", "fcsel", "cset", "csetm",
                                             "cinc", "cneg", "cinv", "csinc", "csneg", "csinv"):
            live.add("nzcv")
        if op in ("bl", "blr"):
            live.discard("nzcv")
            live.update(_CALL)
        elif op == "ret":
            live.update(_RETURN)
        elif op in ("mov", "adr", "adrp", "ldr", "ldp", "add", "sub", "csel"):
            count = 2 if op == "ldp" else 1
            parts = args.split(", ", count)
            for dest in parts[:count]:
                if re.fullmatch(r"[wx]\d+", dest):
                    live.discard("g" + dest[1:])
            args = ", ".join(parts[count:])
        live.update(("g" if bank in "wx" else "v") + index for bank, index in _NAMES.findall(args))
    return live


def forward_graph(lower, *, side_exits=False):
    """Immediate postdominators in forward order, cutting unknown edges at exit.

    A guard targeting a standalone return or final BL is a side exit for
    scheduling only. Its taken path must still lower independently to a proven
    exit. No non-returning property is inferred from the last instruction.
    """
    code = lower.code
    exit_node = len(code)
    starts = {0, exit_node}
    edges = {}
    for i, (_, op, text) in enumerate(code):
        if op in ("b", "cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
            target = lower.pc.get(immediate(text.rsplit(", ", 1)[-1]), exit_node)
            edges[i] = target
            starts.update((i + 1, target))
        elif op in ("ret", "br"):
            starts.add(i + 1)

    parents, joins, live = {}, {}, {}
    exits = set()
    ordered = sorted(starts, reverse=True)
    for end, start in zip(ordered, ordered[1:]):
        i = end - 1
        op = code[i][1]
        target = edges.get(i, end)
        if side_exits:
            # A short return/throw arm can be on either side of a guard.
            # Propagate through unconditional jumps to a shared epilogue.
            if (op == "ret" or op == "bl" and (i == exit_node - 1 or throw_target(lower, i))
                    or op == "b" and (target in exits or target == exit_node)):
                exits.add(start)
        if op == "ret":
            parent, outgoing = exit_node, _RETURN
        elif op == "br" or target <= i or i in edges and target == exit_node:
            parent, outgoing = exit_node, _ALL
        else:
            parent = target
            outgoing = live.get(target, _ALL)
            if i in edges and op != "b":
                outgoing = outgoing | live.get(end, _ALL)
                if end in exits and target not in exits:
                    parent = target
                elif target in exits or (target == exit_node - 1 and code[target][1] == "bl") or reusable_return(lower, target):
                    parent = end
                else:
                    # Parents have strictly increasing addresses. Walk up
                    # both trees until they share the nearest continuation.
                    other = end
                    while parent != other:
                        if parent < other:
                            parent = parents[parent]
                        else:
                            other = parents[other]
                    if parent < exit_node and parent not in lower.loops:
                        joins[i] = parent
        parents[start] = exit_node if start in lower.loops else parent
        live[start] = _inputs(code, start, end, outgoing)
    return joins, live


class ExpansionBudget:
    """Charge revisits locally as well as across the entire decoded extent."""

    def __init__(self, limit=2048, *, chunk_limit=384):
        self.chunk_limit = chunk_limit
        self.remaining = limit
        self.chunks = {}
        self.repeated = set()

    def revisit(self, pos):
        self.repeated.add(pos)
        chunk = pos // 32
        self.chunks[chunk] = self.chunks.get(chunk, 0) + 1
        self.remaining -= 1
        if self.remaining < 0 or self.chunks[chunk] > self.chunk_limit:
            raise Gap("control-flow expansion limit")
