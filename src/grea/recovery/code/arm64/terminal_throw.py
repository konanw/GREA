"""Prove a registered throw helper before closing a final BL."""

from .components import immediate
from .layout import Gap
from .lowering import Lowerer
from .nonnull import ReceiverEvidence
from .open_closure import Boundary
from .raise_boundary import raise_dispatch


def throw_parameters(layout, method):
    """Explicit reference registers, including the receiver of an instance call."""
    kinds = [kind for kind, _ in layout.parameters(method, layout.signature_kind)]
    if not method["flags"] & 16:
        kinds.insert(0, method["declaringType"])
    if len(kinds) > 7 or not all(layout.is_ref(kind) for kind in kinds):
        raise Gap("unsupported terminal helper arguments")
    return tuple((kind, f"arg{i}") for i, kind in enumerate(kinds))


def _forward_only(runtime, ops, entry, chain):
    """Every normal successor stays inside the extent and advances to the final BL."""
    end = entry + 4 * len(ops)
    for i, (op, args) in enumerate(ops):
        if op in ("b", "cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
            target = immediate(args.rsplit(", ", 1)[-1])
            if not entry + 4 * i < target < end or target % 4:
                return False
        elif op == "bl":
            target = runtime.destination((op, args), op)
            if target is None or entry <= target < end or target in chain:
                return False
        elif op not in ("stp", "str", "strb", "ldr", "ldrb", "adrp", "add", "mov", "cmp", "nop"):
            return False
    return True


class _ThrowProbe(Lowerer):
    """All earlier calls may raise out of the helper or continue normally."""

    def direct_call(self, pc, addr, regs, lines, frame, *, allow_address=True):
        if pc == self.code[-1][0] and self.nested:
            # The next helper is already proven. Validate its actual ABI inputs.
            _arguments(self, addr, regs)
            self.call_bindings.append(dict(pc=pc, target=addr, method=self.targets[addr]["index"], **self.nested))
            self.exits.append(self.nested)
            return True
        if not super().direct_call(pc, addr, regs, lines, frame, allow_address=allow_address):
            return False
        last = self.call_bindings[-1] if self.call_bindings else {}
        if (pc != self.code[-1][0] or "raiseType" not in last or last["pc"] != pc
                or last["target"] != addr or last["method"] != self.method["index"]):
            raise Gap("unverified terminal helper exit")
        self.exits.append(dict(throwType=last["raiseType"], throwPc=pc, dispatchTarget=last["dispatchTarget"]))
        return True


def throw_proof(layout, targets, bindings, entry, chain=()):
    """No handlers, indirect transfers, return instructions or recursive proofs.

    Check both successors of forward branches, then require the ordinary
    lowerer to establish the same VM dispatch on every path reaching the end.
    """
    method = targets.get(entry)
    if (not method or entry in chain or len(chain) >= 4 or method["genericContainerIndex"] >= 0
            or method["flags"] & 0x2400 or method.get("implementationFlags", 0) & 0x1007
            or layout.types[method["declaringType"]]["genericContainerIndex"] >= 0
            or entry in layout.elf.exception_tables or layout.method_address(method) != entry):
        return None
    runtime = bindings.runtime
    ops = runtime.instructions(entry, limit=256)
    if not ops or not _forward_only(runtime, ops, entry, chain):
        return None
    thunk = runtime.destination(ops[-1], "bl")
    if thunk is None:
        return None
    nested = None
    if thunk in targets:
        nested = throw_proof(layout, targets, bindings, thunk, (*chain, entry))
        if not nested:
            return None
        nested = dict(nested, throwVia=[thunk, *nested.get("throwVia", ())])
    elif raise_dispatch(runtime, thunk) is None:
        return None
    code = [(entry + i * 4, op, args) for i, (op, args) in enumerate(ops)]
    receivers = ReceiverEvidence(bindings, targets, (), lambda _: False)
    try:
        throw_parameters(layout, method)
        result = layout.signature_kind(method["returnTypeIndex"])
        if result not in ("void", "bool", "int", "uint", "long", "ulong") and not layout.is_ref(result):
            return None
        probe = _ThrowProbe(layout, method["declaringType"], method, code, targets, (), bindings, receivers=receivers)
        probe.nested, probe.exits = nested, []
        # No factory inference or independent recursive final-BL lookup.
        probe.allocation_returns = []
        probe.lower()
    except Gap:
        return None
    if (not probe.exits or probe.exception_sites or probe.allocation_returns
            or any(site != probe.exits[0] for site in probe.exits)):
        return None
    return probe.exits[0]


def _arguments(lower, entry, regs):
    method = lower.targets[entry]
    params = throw_parameters(lower.layout, method)
    if not method["flags"] & 16:
        from .unused_arguments import default_argument

        receiver = regs.get("g0")
        owner = method["declaringType"]
        proven = (receiver and receiver.kind == owner and receiver.width == 64
                  and (receiver.receiver or receiver.nonnull))
        # The static boundary introduces no CLR null check. Missing X0
        # still needs the ordinary whole-body non-observation proof.
        if not proven and not default_argument(lower, entry, owner, "x0", regs):
            raise Gap("unproven terminal helper receiver")
    unused = []
    args = lower.call_arguments(params, regs, entry=entry, unused=unused, allow_address=False)
    return params, args, unused


def emit_terminal_throw(lower, pc, entry, regs, lines):
    if (lower.allocation_returns is not None or lower.code[0][0] in lower.layout.elf.exception_tables
            or not lower.targets.get(entry)):
        return False
    try:
        proof = throw_proof(lower.layout, lower.targets, lower.bindings, entry, (lower.code[0][0],))
    except Gap:
        return False
    if not proof:
        return False
    params, args, unused = _arguments(lower, entry, regs)
    mid = lower.targets[entry]["index"]
    boundary = Boundary(mid, throw_type=proof["throwType"])
    lower.open_specs[boundary] = ("global::System.Exception", params)
    if unused:
        proof["unusedArguments"] = unused
    lower.call_bindings.append(dict(pc=pc, target=entry, method=mid, dispatch="terminal-throw",
                                    openBoundary=boundary.key, **proof))
    lower.features.add("terminal-throw-call")
    lines.append(f"throw global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join(args)});")
    return True
