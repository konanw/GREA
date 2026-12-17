"""Share normal-flow continuations reached by multiple loops or switch arms."""

from .branch_join import phi
from .components import immediate
from .layout import Gap
from .loop_joins import LoopJoins
from .loop_values import symbolic_address
from .lowering import integer
from .scalar_control_flow import throw_target


def shared_tails(lower, registers):
    # Never move a continuation out of a protected region or an active
    # loop. Inner paths may transfer only after their normal exit proofs.
    if lower.check_result_order or lower.code[0][0] in getattr(lower.layout.elf, "exception_tables", ()):
        return None
    targets = set()
    for _, op, text in lower.code:
        if op in ("b", "cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
            to = lower.pc.get(immediate(text.rsplit(", ", 1)[-1]))
            if (to in lower.repeated_targets and not throw_target(lower, to)
                    and not any(head <= to <= loop.extent for head, loop in lower.loops.items())):
                targets.add(to)
    return MethodJoins(targets, lower.local_prefix + "Tail", registers) if targets else None


class MethodJoins(LoopJoins):
    """Move branch-local inputs into method scope on the incoming edges."""

    def __init__(self, targets, prefix, registers):
        super().__init__(targets, prefix)
        self.inputs = tuple(registers.values())

    def export(self, lower, state):
        # Even a single incoming edge may originate inside a while or case.
        # Only method inputs and literal addresses survive scope changes
        # verbatim. Materialize other values before the original transfer.
        def project(value):
            if value is None or value in self.inputs or symbolic_address(value, state.frame):
                return value
            if (value.kind in ("uint", "ulong") and value.immediate is not None
                    and value == integer(value.immediate, value.width)):
                return value
            name = f"{lower.local_prefix}{lower.locals + 1}"
            merged = phi(lower, value, value, name)
            if merged is None:
                return None
            result, rhs, _ = merged
            lower.locals += 1
            self.declarations.append(f"{lower.layout.type_name(result.kind)} {name};")
            for edge in state.edges:
                self.transfers[edge][0].append(f"{name} = {rhs};")
            return result

        state.regs = {key: new for key, value in state.regs.items() if (new := project(value)) is not None}
        for key, value in state.frame.slots.items():
            if value is not None:
                local = project(value)
                if local is None:
                    raise Gap("unproven shared continuation stack slot")
                state.frame.slots[key] = local
        state.frame.switch_bound = state.flags = None
