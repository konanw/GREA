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
    # A runtime vtable dispatch on the slot that MethodDef occupies in the
    # receiver's static type. The host chooses the override.
    virtual: bool = False
    # Runtime class initialization of a registered type whose .cctor body is
    # not a standalone MethodDef. `method` names that .cctor for evidence.
    class_init: int | None = None
    framework: bool = False
    # A VM throw consumes the allocated exception and the caller's MethodInfo.
    raise_type: int | None = None
    delegate: int | None = None
    without_receiver: bool = False
    callback: int | None = None
    unused_receiver: bool = False
    rgctx: tuple[int, int] | None = None
    interface: int | None = None
    invalid_cast: int | None = None
    not_supported: bool = False
    throw_type: int | None = None
    type_test: int | None = None
    libm: str | None = None
    object_receiver: int | None = None
    interface_signature: int | None = None
    array_payload: int | None = None
    nullable_receiver: bool = False
    stack_enum: int | None = None
    host_constructor: bool = False

    @property
    def key(self):
        if self.host_constructor:
            return f"HostConstructorMethodDef_{self.method}"
        if self.array_payload is not None:
            return f"UnboxArray_T{self.array_payload}_M{self.method}"
        if self.libm is not None:
            return f"Libm_{self.libm}_M{self.method}"
        if self.type_test is not None:
            return f"IsInstance_T{self.type_test}_M{self.method}"
        if self.throw_type is not None:
            return f"ThrowMethodDef_{self.method}"
        if self.invalid_cast is not None:
            return f"InvalidCast_T{self.invalid_cast}_M{self.method}"
        if self.not_supported:
            return f"NotSupported_M{self.method}"
        if self.raise_type is not None:
            return f"RaiseException_T{self.raise_type}_M{self.method}"
        if self.class_init is not None:
            return f"ClassInit_T{self.class_init}"
        if self.callback is not None:
            prefix = "VirtualDelegateCtor" if self.virtual else "DelegateCtor"
            return f"{prefix}_T{self.delegate}_M{self.method}_M{self.callback}"
        if self.delegate is not None:
            return f"DelegateInvoke_T{self.delegate}"
        if self.interface is not None:
            suffix = "" if self.interface_signature is None else f"_T{self.interface_signature}"
            return f"InterfaceMethodDef_{self.method}{suffix}"
        if self.rgctx is not None:
            source, index = self.rgctx
            return f"MethodSpec_{self.spec}_C{source}_S{index}"
        if self.object_receiver is not None:
            return f"ObjectVirtualMethodDef_{self.method}"
        if self.virtual and self.framework:
            return f"FrameworkVirtualMethodDef_{self.method}"
        if self.virtual:
            return f"VirtualMethodDef_{self.method}" if self.spec is None else f"VirtualMethodSpec_{self.spec}"
        if self.without_receiver:
            return f"WithoutReceiverMethodDef_{self.method}"
        if self.stack_enum is not None:
            return f"StackEnum_T{self.stack_enum}_M{self.method}"
        if self.nullable_receiver:
            return f"NullableReceiverMethodDef_{self.method}"
        if self.unused_receiver:
            return f"UnusedReceiverMethodDef_{self.method}"
        if self.framework:
            return f"FrameworkMethodDef_{self.method}"
        return f"MethodDef_{self.method}" if self.spec is None else f"MethodSpec_{self.spec}"

    def evidence(self):
        return ({"methodIndex": self.method} | ({"methodSpec": self.spec} if self.spec is not None else {})
                | ({"arrayPayload": self.array_payload} if self.array_payload is not None else {})
                | ({"libm": self.libm} if self.libm is not None else {})
                | ({"typeTest": self.type_test} if self.type_test is not None else {})
                | ({"invalidCast": self.invalid_cast} if self.invalid_cast is not None else {})
                | ({"notSupported": True} if self.not_supported else {})
                | ({"throwType": self.throw_type} if self.throw_type is not None else {})
                | ({"raiseType": self.raise_type} if self.raise_type is not None else {})
                | ({"callback": self.callback} if self.callback is not None else {})
                | ({"delegateType": self.delegate} if self.delegate is not None else {})
                | ({"rgctxSpec": self.rgctx[0], "rgctxSlot": self.rgctx[1]} if self.rgctx is not None else {})
                | ({"interfaceType": self.interface} if self.interface is not None else {})
                | ({"interfaceSignature": self.interface_signature} if self.interface_signature is not None else {})
                | ({"virtual": True} if self.virtual else {})
                | ({"objectReceiver": self.object_receiver} if self.object_receiver is not None else {})
                | ({"withoutReceiver": True} if self.without_receiver else {})
                | ({"unusedReceiver": True} if self.unused_receiver else {})
                | ({"nullableReceiver": True} if self.nullable_receiver else {})
                | ({"stackEnum": self.stack_enum} if self.stack_enum is not None else {})
                | ({"hostConstructor": True} if self.host_constructor else {})
                | ({"framework": True} if self.framework else {})
                | ({"classInit": self.class_init} if self.class_init is not None else {}))

    @classmethod
    def from_evidence(cls, item):
        return cls(item["methodIndex"], item.get("methodSpec"), item.get("virtual", False), item.get("classInit"),
                   item.get("framework", False), item.get("raiseType"), item.get("delegateType"),
                   item.get("withoutReceiver", False), item.get("callback"), item.get("unusedReceiver", False),
                   (item["rgctxSpec"], item["rgctxSlot"]) if "rgctxSpec" in item else None, item.get("interfaceType"),
                   item.get("invalidCast"), item.get("notSupported", False), item.get("throwType"), item.get("typeTest"), item.get("libm"),
                   item.get("objectReceiver"), item.get("interfaceSignature"), item.get("arrayPayload"), item.get("nullableReceiver", False),
                   item.get("stackEnum"), item.get("hostConstructor", False))


def signature_stub(layout, boundary, result, parameters, *, static=False):
    name = method_name(layout.methods[boundary.method]) if boundary == Boundary(boundary.method) else boundary.key
    types = {tid for kind in (result, *(kind for kind, _ in parameters))
             for tid in projected_type_definitions(kind)}
    args = ", ".join(f"{layout.type_name(kind)} @{param}" for kind, param in parameters)
    from .layout import Pointer

    unsafe = isinstance(result, Pointer) or any(isinstance(kind, Pointer) for kind, _ in parameters)
    modifier = ("static " if static else "") + ("unsafe " if unsafe else "")
    signature = f"public {modifier}{layout.type_name(result)} {name}({args})"
    evidence = f"Unrecovered call boundary {boundary.key}"
    if boundary.stack_enum is not None:
        evidence += f": reconstruct a private enum receiver of TypeDef {boundary.stack_enum} from arg0"
    if boundary.host_constructor:
        evidence += ": attach native state to the fresh arg0 and run the entire constructor"
    if boundary.nullable_receiver:
        evidence += ": pass arg0 unchanged, including null, without a CLR instance check"
    if boundary.invalid_cast is not None or boundary.not_supported:
        evidence += ": preserve the VM diagnostic message, exception construction and unwind"
    if boundary.array_payload is not None:
        evidence += ": VM scalar payload at a matching array unbox, zero for SZARRAY"
    if boundary.libm is not None:
        evidence += f": native {boundary.libm}, preserve FP bits, outputs and runtime side effects"
    if boundary.type_test is not None:
        evidence += ": run the entire VM type test including COM queries, cache updates and exceptions"
    if boundary.throw_type is not None:
        evidence += f": execute the entire throw helper, propagate exceptions (TypeDef {boundary.throw_type})"
    if boundary.raise_type is not None:
        evidence += ": VM raise after trace reset, preserve the supplied exception and throw site"
    if boundary.class_init is not None:
        closed = layout.type_name(layout.signature_kind(boundary.class_init))
        evidence += f": Runtime::ClassInit({closed}), .cctor MethodDef {boundary.method}"
    body = [f'throw new global::System.NotImplementedException("{boundary.key}");']
    return (signature, body, evidence), types


def emit_shared(shared, lower, pc, target, spec, slot, gp, signature, regs, lines, *, frame=None, rgctx=None):
    try:
        shared.registration.elf.offset(target, 4, executable=True)
    except ValueError as error:
        raise Gap("shared call boundary lacks an executable entry") from error
    method, _, _ = shared.registration.generic_call(spec, target)
    boundary = Boundary(method["index"], spec, rgctx=rgctx)
    parameters = signature.boundary_parameters(lower.layout)
    params = tuple((kind, f"arg{i}") for i, kind in enumerate(parameters))
    from .indirect_result import reserve_result

    temps = {}
    buffer = reserve_result(lower, signature.result, regs, frame, temps)
    args = lower.call_arguments(params, regs, frame=frame, lines=lines, allow_address=frame is not None,
                                stack_temps=temps, result_buffer=buffer)
    lower.call_result(signature.result, f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join(args)})",
                      regs, lines, result_buffer=buffer)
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
    from .host_allocation import host_constructors_bound
    from .player_aggregates import abi_registers

    asm = SimpleNamespace(layout=layout)
    direct_stubs, forbidden = {}, set()
    callers = defaultdict(set)
    for mid, item in candidates.items():
        if not host_constructors_bound(item, candidates):
            forbidden.add(mid)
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
    # A partial struct receiver projection also depends on a generated body.
    required_bodies = {mid: {binding["via"] for binding in item.call_bindings if "via" in binding}
                       | {binding["target"] for binding in item.call_bindings if binding.get("requiresReceiverBody")}
                       for mid, item in candidates.items()}
    new_caught = set()
    while True:
        needs_body = {mid for mid, item in candidates.items() if mid not in forbidden
                      and any(layout.method_address(layout.methods[target]) in required_bodies[mid]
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


def shared_source(layout, specs, *, readiness=()):
    lines = ["namespace GreaRecovered.Arm64", "{", "    internal static class OpenCalls", "    {"]
    types = set()
    for boundary, (result, params) in sorted(specs.items(), key=lambda item: (item[0].class_init is not None, item[0].virtual, item[0].class_init or 0,
                                                        item[0].spec or 0, item[0].method, item[0].key)):
        (signature, body, evidence), needed = signature_stub(layout, boundary, result, params, static=True)
        types.update(needed)
        lines.extend([f"        // {evidence}", f"        {signature}", "        {",
                      *(f"            {line}" for line in body), "        }"])
    for index in sorted(readiness):
        lines.extend([f"        // Query ClassInit_T{index} completion without triggering it.",
                      f"        public static bool ClassReady_T{index}()", "        {",
                      f'            throw new global::System.NotImplementedException("ClassReady_T{index}");', "        }"])
    lines.extend(["    }", "}"])
    return ("\n".join(lines) + "\n").encode("utf-8"), types


def coverage(totals, closures):
    direct = sum(totals.values()) - totals.get("no-direct-body", 0)
    noop = totals.get("native-no-op", 0)
    runtime = totals.get("runtime-provided", 0)
    return dict(directMethods=direct, **({"runtimeProvided": runtime} if runtime else {}),
                total=(closures.get("closed", 0) + closures.get("open", 0) + noop + runtime) / direct if direct else 0,
                closed=(closures.get("closed", 0) + noop) / direct if direct else 0)
