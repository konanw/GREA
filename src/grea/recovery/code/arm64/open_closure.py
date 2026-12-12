"""Link proven caller bodies to explicitly unresolved managed signatures."""

from collections import defaultdict, deque
from dataclasses import dataclass
from types import SimpleNamespace

from .components import projected_type_definitions
from .layout import Gap, method_name
from .player_aggregates import abi_record


@dataclass(frozen=True)
class Boundary:
    method: int
    spec: int | None = None

    @property
    def key(self):
        return f"MethodDef_{self.method}" if self.spec is None else f"MethodSpec_{self.spec}"

    def evidence(self):
        return {"methodIndex": self.method} | ({"methodSpec": self.spec} if self.spec is not None else {})


def signature_stub(layout, boundary, result, parameters, *, static=False):
    name = method_name(layout.methods[boundary.method]) if boundary.spec is None else boundary.key
    types = {tid for kind in (result, *(kind for kind, _ in parameters))
             for tid in projected_type_definitions(kind)}
    args = ", ".join(f"{layout.type_name(kind)} @{param}" for kind, param in parameters)
    signature = f"public {'static ' if static else ''}{layout.type_name(result)} {name}({args})"
    evidence = f"Unrecovered call boundary {boundary.key}"
    body = [f'throw new global::System.NotImplementedException("{boundary.key}");']
    return (signature, body, evidence), types


def emit_shared(shared, lower, pc, target, spec, slot, gp, signature, regs, lines):
    try:
        shared.registration.elf.offset(target, 4, executable=True)
    except ValueError as error:
        raise Gap("shared call boundary lacks an executable entry") from error
    method, _, _ = shared.registration.generic_call(spec, target)
    boundary = Boundary(method["index"], spec)
    parameters = signature.parameters
    if signature.receiver is not None:
        parameters = (signature.receiver, *parameters)
    params = tuple((kind, f"arg{i}") for i, kind in enumerate(parameters))
    args = lower.call_arguments(params, regs, allow_address=False)
    lower.call_result(signature.result, f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join(args)})", regs, lines)
    lower.open_specs[boundary] = (signature.result, params)
    lower.features.add("open-shared-call")
    lower.call_bindings.append(dict(pc=pc, target=target, method=boundary.method, methodSpec=spec,
                                    metadataSlot=slot, contextRegister=f"x{gp}", openBoundary=boundary.key))
    if lower.global_memory is not None:
        guards = lower.global_memory.method_spec_guards.get(slot)
        if guards:
            lower.call_bindings[-1]["metadataGuardFlags"] = sorted(guards)


def propagate(callers, roots):
    """Find every caller that reaches a root, including cycles."""
    seen = set(roots)
    pending = deque(roots)
    while pending:
        new = callers[pending.popleft()] - seen
        seen.update(new)
        pending.extend(new)
    return seen


def link(layout, candidates, strict_blocked, landing_pads):
    """Resolve generated calls, stubs and transitive boundaries without downgrading strict bodies."""
    from .global_lowering import framework_type
    from .player_aggregates import abi_registers

    asm = SimpleNamespace(layout=layout)
    direct_stubs, forbidden = {}, set()
    callers = defaultdict(set)
    for mid, item in candidates.items():
        for target in item.calls:
            callers[target].add(mid)
    for target, parents in callers.items():
        if target in candidates and not candidates[target].managed_result:
            continue
        method = layout.methods[target]
        owner = method["declaringType"]
        try:
            layout.elf.offset(layout.method_address(method), 4, executable=True)
            result = layout.signature_kind(method["returnTypeIndex"])
            if (target in candidates or framework_type(layout, result) in
                    ("global::System.RuntimeTypeHandle", "global::System.RuntimeMethodHandle")):
                raise Gap("incompatible projected metadata return")
            # Calls have already checked the parameters. A direct void return
            # needs no register location.
            if result != "void":
                abi_registers(asm, result, 0, 0, abi_record(asm, result))
            if layout.bits[owner] & 2:
                raise Gap("enum method owner")
            direct_stubs[target] = (result, tuple(layout.parameters(method, layout.signature_kind)))
        except (Gap, ValueError):
            forbidden.update(parents)

    # The caller may use a proven null guard from the callee's native body.
    # If that body is replaced, this check no longer belongs to the caller.
    proven_guards = {mid: {binding["via"] for binding in item.call_bindings if "via" in binding}
                     for mid, item in candidates.items()}
    new_caught = set()
    while True:
        needs_body = {mid for mid, item in candidates.items() if mid not in forbidden
                      and any(layout.method_address(layout.methods[target]) in proven_guards[mid]
                              for target in item.calls if target not in candidates or target in forbidden)}
        unavailable = forbidden | needs_body
        roots = {mid for mid, item in candidates.items()
                 if item.open_specs or any(target not in candidates or target in unavailable for target in item.calls)}
        # Every opaque call may throw. Native landing pads require separate
        # evidence before a caller can be projected across that boundary.
        caught = (propagate(callers, roots) & landing_pads & strict_blocked.keys()) - forbidden - needs_body
        if not (caught or needs_body):
            break
        forbidden.update(caught | needs_body)
        new_caught.update(caught)
    # Rejected bodies still use the ordinary registered signature when called
    # from a different, independently proven method.
    for mid in forbidden:
        if callers.get(mid):
            method = layout.methods[mid]
            direct_stubs[mid] = (layout.signature_kind(method["returnTypeIndex"]),
                                 tuple(layout.parameters(method, layout.signature_kind)))

    frontiers, direct_edges = {}, {}
    for mid, item in candidates.items():
        if mid in forbidden:
            continue
        direct = {target: Boundary(target) for target in item.calls
                  if target not in candidates or target in forbidden}
        needed = set(direct.values()) | item.open_specs.keys()
        if direct:
            direct_edges[mid] = direct
        if needed:
            frontiers[mid] = needed

    pending = deque(frontiers)
    queued = set(pending)
    while pending:
        target = pending.popleft()
        queued.remove(target)
        for mid in callers[target] - forbidden:
            if target in direct_edges.get(mid, ()):
                continue
            old = frontiers.setdefault(mid, set())
            needed = frontiers[target]
            if needed <= old:
                continue
            old.update(needed)
            if mid not in queued:
                pending.append(mid)
                queued.add(mid)

    return forbidden, new_caught, frontiers, direct_edges, direct_stubs


def shared_source(layout, specs):
    lines = ["namespace GreaRecovered.Arm64", "{", "    internal static class OpenCalls", "    {"]
    types = set()
    for boundary, (result, params) in sorted(specs.items(), key=lambda item: item[0].spec):
        (signature, body, evidence), needed = signature_stub(layout, boundary, result, params, static=True)
        types.update(needed)
        lines.extend([f"        // {evidence}", f"        {signature}", "        {",
                      *(f"            {line}" for line in body), "        }"])
    lines.extend(["    }", "}"])
    return ("\n".join(lines) + "\n").encode("utf-8"), types


def coverage(totals, closures):
    direct = sum(totals.values()) - totals.get("no-direct-body", 0)
    noop = totals.get("native-no-op", 0)
    return dict(directMethods=direct,
                total=(closures.get("closed", 0) + closures.get("open", 0) + noop) / direct if direct else 0,
                closed=(closures.get("closed", 0) + noop) / direct if direct else 0)
