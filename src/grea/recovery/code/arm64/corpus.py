"""Recover every selected MethodDef from the pinned ELF and normalized metadata."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from functools import cache
import hashlib
import json
import re
import struct

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
from elftools.common.exceptions import ELFError

from grea.recovery.io import load, new_output, read, safe, sha, write_json
from .diagnostics import DiagnosticLowerer, blocker, rejection
from .components import projected_declaration_name, projected_type_definitions
from .image import Image
from .layout import ClosedReference, Gap, Layout, Pointer, identifier, method_name
from .native_bindings import declaration, provider
from .nonnull import ReceiverEvidence
from .open_closure import coverage, link, shared_source, signature_stub
from .player_calls import ScalarCallBindings
from .player_eh import scalar_null_helper


def pinned(base, item, limit):
    if (not isinstance(item, dict) or set(item) != {"path", "sha256"}
            or not isinstance(item["path"], str) or not item["path"]
            or not isinstance(item["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", item["sha256"])):
        raise ValueError("Expected an input path and SHA-256")
    path = safe(base / item["path"])
    data = read(path, max_bytes=limit)
    if sha(data) != item["sha256"]:
        raise ValueError(f"Input identity differs: {path}")
    return path, data


def source_path(layout, tid):
    return f"Sources/{identifier(layout.assembly[tid])}/{layout.type_name(tid)}.cs"


def class_init_holder(layout, owner, *, readiness=False):
    """A nested holder whose CLR static constructor runs the recovered .cctor once."""
    from .runtime_class_init import class_initializer

    ctor = class_initializer(layout, owner)
    # Reading readiness must not itself cause the nested .cctor to run.
    publish = " GreaClassReady = true;" if readiness else ""
    return [*(["        internal static volatile bool GreaClassReady;"] if readiness else []),
            "        internal static class GreaClassInit",
            "        {",
            f"            static GreaClassInit() {{ {layout.type_name(owner)}.{method_name(ctor)}();{publish} }}",
            "            internal static void Run() { }",
            "        }"]


def render(layout, methods, fields, types, fp_ops, out, receiver_bases=None, *, allocation_constructors=None,
           open_specs=None, class_inits=(), declared_bases=(), runtime=None, readiness=()):
    from .reference_projection import declaration_bases, definition as definition_of
    from .registered_fields import inherited_names
    from .runtime_allocations import render_constructors

    runtime = runtime or {}
    allocation_constructors = allocation_constructors or {}
    # References are projected as distinct managed types. Declarations shared
    # by multiple accepted methods are emitted once and never count as bodies.
    for field in fields:
        types.add(field.owner)
        types.update(projected_type_definitions(field.kind))
    receiver_bases = receiver_bases or {}
    extra_bases, interfaces = declaration_bases(layout, declared_bases)
    for owner, edge in declared_bases:
        types.add(owner)
        types.update(projected_type_definitions(edge))
    types.update(receiver_bases)
    for base in receiver_bases.values():
        types.update(projected_type_definitions(base))
    from .closed_values import declaration_field
    from .explicit_words import explicit_word

    by_owner = defaultdict(list)
    for field in sorted({declaration_field(layout, f) for f in fields}, key=lambda f: f.index):
        by_owner[field.owner].append(field)
    identities = {}
    support = []
    open_holders = {}
    if open_specs:
        for boundary in open_specs:
            if boundary.class_init is not None:
                from .runtime_boxing import initialization_kind

                kind = initialization_kind(layout, boundary.class_init)
                if isinstance(kind, int):
                    open_holders[kind] = boundary.key
        queries = {layout.types[t]["byvalTypeIndex"] for t in readiness if t in open_holders}
        content, needed = shared_source(layout, open_specs, readiness=queries)
        path = "Sources/_GreaRuntime/OpenCalls.cs"
        (out / path).parent.mkdir(exist_ok=True, parents=True)
        (out / path).write_bytes(content)
        support.append(path)
        identities[path] = sha(content)
        types.update(needed)
    # A nested byte view shares the canonical word, but its declaration
    # still needs all byte fields even when callers only use the word.
    for tid in tuple(types):
        if layout.bits[tid] & 3 == 1 and explicit_word(layout, tid):
            for field in layout.instance_fields(tid):
                if isinstance(field.kind, int):
                    types.add(field.kind)
                    by_owner[field.kind] = list(layout.instance_fields(field.kind)) + [
                        f for f in by_owner[field.kind] if f.static]
    for tid in sorted(types):
        name = projected_declaration_name(layout, tid)
        ns, full = layout.names[tid]
        original = ".".join(filter(None, (ns, full)))
        comment = " ".join(f"{layout.assembly[tid]} | TypeDef {tid} | {original}".splitlines())
        lines = ["// " + comment, "namespace GreaRecovered.Arm64", "{"]
        declarations = runtime.get(tid, {})
        delegate = next((item for item in declarations.values() if item["provider"] == "Runtime"), None)
        if delegate and not delegate.get("opaqueReceiver"):
            lines.append("    " + delegate["declaration"])
        elif layout.bits[tid] & 2:
            lines.append(f"    public enum {name} : {layout.payload(tid).kind} {{ }}")
        else:
            category = "struct" if layout.bits[tid] & 1 else "class"
            if layout.bits[tid] & 0x10001 == 0x10001:
                category = "ref struct"
            if tid in interfaces:
                category = "interface"
            parents = []
            # The receiver evidence and a declared base may name the same edge.
            for parent in ([receiver_bases[tid]] if tid in receiver_bases else []) + extra_bases.get(tid, []):
                if parent not in parents:
                    parents.append(parent)
            if sum(definition_of(parent) not in interfaces for parent in parents) > 1:
                raise ValueError(f"TypeDef {tid} has conflicting projected base classes")
            base = " : " + ", ".join(map(layout.type_name, parents)) if parents else ""
            word = explicit_word(layout, tid) if category == "struct" else None
            if word:
                interop = "global::System.Runtime.InteropServices"
                lines.append(f"    [{interop}.StructLayout({interop}.LayoutKind.Explicit)]")
                by_owner[tid] = list(layout.instance_fields(tid)) + [f for f in by_owner[tid] if f.static]
            lines += [f"    public {category} {name}{base}", "    {"]
            hidden = inherited_names(tid, receiver_bases, by_owner)
            for field in by_owner[tid]:
                if word and not field.static:
                    lines.append(f"        [{interop}.FieldOffset({field.offset})]")
                modifier = ("new " if field.name in hidden else "") + ("static " if field.static else "")
                if isinstance(field.kind, Pointer):
                    modifier += "unsafe "
                lines.append(f"        public {modifier}{layout.type_name(field.kind)} @{field.name};")
            if delegate:
                lines.append("        " + delegate["declaration"])
            else:
                for mid, item in declarations.items():
                    lines += ["", f"        // Runtime MethodDef {mid}", "        " + item["declaration"]]
            lines.extend(render_constructors(layout, tid, allocation_constructors.get(tid)))
            if tid in class_inits:
                lines.extend(class_init_holder(layout, tid, readiness=tid in readiness))
            elif tid in open_holders:
                if tid in readiness:
                    query = f"ClassReady_T{layout.types[tid]['byvalTypeIndex']}"
                    lines.append(f"        internal static bool GreaClassReady => global::GreaRecovered.Arm64.OpenCalls.{query}();")
                # The host owns once-only execution, recursion and failures.
                lines.extend(["        internal static class GreaClassInit", "        {",
                              f"            internal static void Run() => global::GreaRecovered.Arm64.OpenCalls.{open_holders[tid]}();",
                              "        }"])
            for signature, body, evidence in methods.get(tid, ()):
                lines += ["", f"        // {evidence}", "        " + signature, "        {", "            unchecked", "            {"]
                lines += ["                " + s for s in body]
                lines += ["            }", "        }"]
            lines.append("    }")
        lines.append("}")
        path = source_path(layout, tid)
        dest = out / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        content = ("\n".join(lines) + "\n").encode("utf-8")
        dest.write_bytes(content)
        identities[path] = sha(content)
    if fp_ops:
        # Each source instruction rounds once. A separately compiled operation
        # prevents Unity Mono from contracting consecutive operations to an FMA.
        symbols = {"Add": "+", "Subtract": "-", "Multiply": "*", "Divide": "/"}
        lines = ["namespace GreaRecovered.Arm64", "{", "    internal static class NativeFloat", "    {"]
        for kind, op in sorted(fp_ops):
            lines.append("        [System.Runtime.CompilerServices.MethodImpl(System.Runtime.CompilerServices.MethodImplOptions.NoInlining)]")
            if op == "FromBits":
                signed, convert = ("int", "Int32BitsToSingle") if kind == "float" else ("long", "Int64BitsToDouble")
                lines.append(f"        internal static {kind} FromBits({signed} bits) => System.BitConverter.{convert}(bits);")
            elif op not in symbols:
                from .scalar_float import float_helper

                lines.extend("        " + line for line in float_helper(kind, op))
            else:
                lines.append(f"        internal static {kind} {op}({kind} left, {kind} right) => left {symbols[op]} right;")
        lines += ["    }", "}"]
        path = "Sources/_GreaRuntime/NativeFloat.cs"
        content = ("\n".join(lines) + "\n").encode()
        (out / path).parent.mkdir(exist_ok=True, parents=True)
        (out / path).write_bytes(content)
        identities[path] = sha(content)
        support.append(path)
    return sha("".join(f"{p}\0{identities[p]}\n" for p in sorted(identities)).encode()), support


@dataclass
class Candidate:
    signature: str
    body: list
    fields: set
    types: set
    features: set
    calls: set
    fp_ops: set
    call_bindings: list
    managed_result: str | None = None
    receiver_bases: dict = field(default_factory=dict)
    allocation_constructors: frozenset = frozenset()
    initializer_fields: frozenset = frozenset()
    metadata_guards: dict | None = None
    open_specs: dict = field(default_factory=dict)
    class_inits: frozenset = frozenset()
    static_fields: frozenset = frozenset()
    declared_bases: frozenset = frozenset()
    eager: frozenset = frozenset()


def call_targets(layout, elf):
    targets = {}
    for method in layout.methods:
        addr = layout.method_address(method)
        if addr:
            targets[addr] = None if addr in targets else method
    noops = set()
    for addr, method in targets.items():
        off, length = elf.extents.get(addr, (0, 0))
        if method is not None and not provider(method) and length == 4 and elf.data[off:off+4] == bytes.fromhex("c0035fd6"):
            try:
                if layout.kind(method["returnTypeIndex"]) == "void":
                    noops.add(addr)
            except Gap:
                pass
    return targets, noops


def closed_methods(candidates):
    """Propagate missing callees through the entire selected graph."""
    callers = defaultdict(set)
    missing = deque()
    for mid, item in candidates.items():
        for target in sorted(item.calls):
            callers[target].add(mid)
            if target not in candidates or getattr(candidates[target], "managed_result", None):
                missing.append((mid, target))
    blocked = {}
    while missing:
        mid, cause = missing.popleft()
        if mid not in blocked:
            blocked[mid] = cause
            missing.extend((caller, mid) for caller in sorted(callers[mid]))
    return blocked


def caught_runtime_throws(candidates, landing_pads):
    """Find projected callers that could intercept a recovered runtime throw."""
    if not landing_pads:
        return set()
    callers = defaultdict(set)
    throwing = set()
    for mid, item in candidates.items():
        for target in item.calls:
            callers[target].add(mid)
        if any(binding.get("runtime") in ("NullReferenceException", "IndexOutOfRangeException")
               or binding.get("runtime") == "arrayNew" and "overflowPc" in binding
               for binding in item.call_bindings):
            throwing.add(mid)
    pending = list(throwing)
    while pending:
        new = callers[pending.pop()] - throwing
        throwing.update(new)
        pending.extend(new)
    return throwing & landing_pads


# Each join mode adds to the previous ones.
JOIN_MODES = ((), ("join_loops", "join_branches", "split_budget"), ("graph_joins",), ("region_joins",),
              ("converge",), ("loop_graph",))
SPLIT_LIMITS = "control-flow expansion limit", "branch depth"
JOIN_LIMITS = *SPLIT_LIMITS, "incompatible branch stack states", "branch arm terminated before its join"


def lower_method(create):
    """Assume a loop carries a value read only after a side exit when the
    ordinary proof fails. Report the first rejection if neither succeeds.
    """
    lower, statements = search_proof(create)
    if lower.blockers and lower.exit_candidates:
        retry, retried = search_proof(create, exit_inputs=True)
        if not retry.blockers:
            return retry, retried
    return lower, statements


def search_proof(create, *, exit_inputs=False):
    """Keep previously successful bodies stable. Each retry starts from entry
    and must independently prove every statement and all call bindings.
    """
    from .scalar_control_flow import next_loop_slots

    def walk(mode, slots=None, facts=frozenset(), *, repeated=()):
        lower = create()
        lower.exit_inputs = exit_inputs
        lower.repeated_targets = repeated
        for names in JOIN_MODES[:mode + 1]:
            for name in names:
                setattr(lower, name, True)
        if slots:
            lower.loop_slot_types = slots
        lower.loop_register_facts = facts
        return lower, lower.lower()

    def blocked(lower, reasons):
        return lower.blockers and lower.blockers[0]["reason"] in reasons

    mode = 0
    lower, statements = walk(mode)
    while mode < 3 and blocked(lower, JOIN_LIMITS if mode else SPLIT_LIMITS):
        mode += 1
        lower, statements = walk(mode)
    advancing = mode > 0
    while True:
        # An inner loop may expose another changed input in its parent.
        # Reprove the entire method on each strictly growing proposal.
        for _ in range(8):
            if not lower.blockers:
                return lower, statements
            hints = next_loop_slots(lower)
            facts = lower.loop_register_facts | lower.loop_register_candidates
            if not hints and facts == lower.loop_register_facts:
                break
            lower, statements = walk(mode, hints or lower.loop_slot_types, facts)
        # A proved loop input can also expose path duplication for the first
        # time. Try every stronger join with those same proposals, never with
        # facts from the failed walk. A mode may fail in its own way where the
        # next one succeeds.
        advancing = blocked(lower, JOIN_LIMITS) or advancing and bool(lower.loops)
        if mode == len(JOIN_MODES) - 1 or not advancing:
            if blocked(lower, SPLIT_LIMITS) and getattr(lower, "expansion", None):
                # Reuse positions only, never path facts. Preserve the original
                # failure if even the method-scope joins cannot be proven.
                try:
                    retry, body = walk(mode, lower.loop_slot_types, lower.loop_register_facts,
                                       repeated=lower.expansion.repeated)
                except Gap:
                    return lower, statements
                if not retry.blockers:
                    return retry, body
            return lower, statements
        mode += 1
        lower, statements = walk(mode, lower.loop_slot_types, lower.loop_register_facts)


def scan(layout, elf, scope, selection, *, diagnose_all_blockers=False, open_closure=False):
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    targets, noops = call_targets(layout, elf)
    bindings = ScalarCallBindings(layout, open_closure=open_closure)
    rows, candidates, call_sites = [], {}, {}
    loop_hints = {}

    @cache
    def null_helper(address):
        return address not in targets and scalar_null_helper(elf, decoder, address)

    receivers = ReceiverEvidence(bindings, targets, noops, null_helper, elf)
    for method in layout.methods:
        tid, mid = method["declaringType"], method["index"]
        assembly = layout.assembly[tid]
        if assembly not in scope or (selection is not None and mid not in selection):
            continue
        ns, name = layout.names[tid]
        addr = layout.method_address(method)
        row = dict(assembly=assembly, typeIndex=tid, owner=".".join(filter(None, (ns, name))),
                   methodIndex=mid, method=method["name"], token=method["token"], rva=addr)
        rows.append(row)
        if not addr or addr not in elf.extents:
            status = "no-proven-extent" if addr else "no-direct-body"
            row.update(status=status, firstBlocker=blocker(status, "registration", rva=addr or None))
            continue
        off, length = elf.extents[addr]
        body = elf.data[off:off + length]
        row.update(fileOffset=off, byteLength=length, bodySha256=sha(body))
        stage, gap_rva = "method-extent", None
        try:
            if length > 80 * 1024 or length % 4:
                raise Gap("method extent outside lowering profile")
            stage = "signature"
            if layout.bits[tid] & 2:
                raise Gap("enum owner")
            stage = "decode"
            code = [(a, op, text) for a, _, op, text in decoder.disasm_lite(body, addr)]
            if len(code)*4 != length:
                gap_rva = addr + 4*len(code)
                raise Gap("incomplete ARM64 decode")
            displaced = elf.restore_displaced_loads(code, targets, decoder) if isinstance(elf, Image) else ()
            if displaced:
                row["displacedLoads"] = displaced
            stage = "signature"
            if provider(method):
                stage = "runtime-binding"
                proof = declaration(layout, method, targets, code)
                row.update(status="runtime-provided", runtimeBinding=proof, source=source_path(layout, tid))
                continue
            lower, statements = lower_method(lambda: DiagnosticLowerer(
                layout, tid, method, code, targets, noops, bindings, null_helper=null_helper, receivers=receivers))
            if diagnose_all_blockers and lower.blockers and (lower.loop_slot_types or lower.loop_register_facts):
                loop_hints[mid] = lower.loop_slot_types, lower.loop_register_facts
            for binding in lower.call_bindings:
                if binding.get("pc") in lower.exception_sites:
                    binding["exceptionHandler"] = lower.exception_sites[binding["pc"]]
                if binding.get("dispatch") == "exact-vtable":
                    lower.call_sites.setdefault(binding["method"], code[lower.pc[binding["pc"]]])
            if lower.call_sites:
                call_sites[mid] = lower.call_sites
            if lower.blockers:
                first, *additional = lower.blockers
                row.update(status="unsupported", reason=first["reason"], firstBlocker=first)
                if additional:
                    row["additionalBlockers"] = additional
                continue
            if lower.folded_noops:
                row["foldedNoopCallees"] = sorted(lower.folded_noops)
            if lower.result == "void" and statements == ["return;"]:
                row["status"] = "native-no-op"
                if "noop-tail-chain" in lower.features:
                    row.update(features=["noop-tail-chain"], callBindings=lower.call_bindings)
                continue
            stage = "declaration"
            name = method_name(method)
            parameters = ", ".join(layout.type_name(k) + " @" + n for k, n in lower.params)
            result = lower.managed_result or layout.type_name(lower.result)
            modifier = ("static " if lower.static else "") + ("unsafe " if "registered-pointer" in lower.features else "")
            signature = f"public {modifier}{result} {name}({parameters})"
            candidates[mid] = Candidate(signature, statements, lower.fields, lower.types, lower.features,
                                        lower.dependencies, lower.fp_ops, lower.call_bindings, lower.managed_result,
                                        lower.receiver_bases,
                                        frozenset(lower.allocation_constructors), frozenset(lower.initializer_fields),
                                        lower.metadata_guards, lower.open_specs, frozenset(lower.class_inits),
                                        frozenset(lower.global_memory.static_fields if lower.global_memory else ()),
                                        frozenset(lower.declared_bases),
                                        frozenset(lower.global_memory.eager if lower.global_memory else ()))
            row["status"] = "generated"
        except Gap as gap:
            reason = rejection(gap)
            row.update(status="unsupported", reason=reason, firstBlocker=blocker(reason, stage, rva=gap_rva))
    if diagnose_all_blockers:
        from .blocker_scan import collect_blockers

        decoder.detail = True
        globals_index = layout.globals
        observed, initializers = globals_index.observed_slots, globals_index.initializers
        globals_index.observed_slots, globals_index.initializers = set(), {}
        try:
            collect_blockers(layout, elf, rows, targets, noops, bindings, null_helper, decoder,
                             receivers=receivers, loop_hints=loop_hints)
        finally:
            globals_index.observed_slots, globals_index.initializers = observed, initializers
    return rows, candidates, call_sites


def annotate_closure(row, candidates, blocked_calls, call_sites):
    mid = row["methodIndex"]
    sites = call_sites.get(mid, {})
    if not sites or (row["status"] != "unsupported" and mid not in blocked_calls):
        return
    row["observedCallees"] = sorted(sites)
    gaps = []
    for callee, instruction in sites.items():
        if callee not in candidates or callee in blocked_calls:
            reason = "callee outside generated closure"
        elif candidates[callee].managed_result:
            reason = "call to projected metadata return"
        else:
            continue
        gaps.append(blocker(reason, "closure", instruction, callee=callee))
    if mid in blocked_calls and gaps:
        row.update(status="unsupported", reason=gaps[0]["reason"], firstBlocker=gaps[0],
                   missingCallee=blocked_calls[mid])
        gaps = gaps[1:]
    if gaps:
        row.setdefault("additionalBlockers", []).extend(gaps)


def recover(manifest, expected, output, *, diagnose_all_blockers=False, closure="closed"):
    if closure not in ("open", "closed"):
        raise ValueError("Expected closed or open call closure")
    request = safe(manifest)
    data = read(request, max_bytes=1024*1024)
    if sha(data) != expected:
        raise ValueError("ARM64 recovery manifest SHA-256 mismatch")
    spec = load(data)
    required = {"schemaVersion", "binary", "metadata", "codeRegistration", "metadataRegistration"}
    if not isinstance(spec, dict) or not required <= set(spec) <= required | {"assemblies", "methodIndices", "unityComponents"} or spec["schemaVersion"] != 1:
        raise ValueError("Invalid ARM64 recovery request")
    for key in ("codeRegistration", "metadataRegistration"):
        if type(spec[key]) != int or not 0 < spec[key] <= 2**64 - 128 or spec[key] % 8:
            raise ValueError("Expected aligned link-time registration RVAs")
    binary_path, binary = pinned(request.parent, spec["binary"], 1024**3)
    metadata_path, raw = pinned(request.parent, spec["metadata"], 256*1024**2)
    try:
        elf = Image(binary)
        layout = Layout(raw, elf, spec["codeRegistration"], spec["metadataRegistration"])
    except (ELFError, OverflowError, struct.error) as exc:
        raise ValueError(f"Invalid ELF or registrations: {exc}") from exc
    if "unityComponents" in spec:
        if closure != "closed":
            raise ValueError("Open closure requires the standalone MethodDef projection")
        if diagnose_all_blockers:
            raise ValueError("Blocker continuation requires the standalone MethodDef projection")
        if "assemblies" in spec or "methodIndices" in spec:
            raise ValueError("Unity callback and scalar projections use separate selections")
        from .components import recover_components
        return recover_components(layout, spec, new_output(output, [request, binary_path, metadata_path]), expected)
    scope = spec.get("assemblies", layout.assemblies)
    if (not isinstance(scope, list) or not scope or any(a not in layout.assemblies for a in scope)
            or len(scope) != len(set(scope))):
        raise ValueError("Unknown or duplicate assembly")
    selection = spec.get("methodIndices")
    if selection is not None:
        if (not isinstance(selection, list) or not selection or any(type(i) != int or not 0 <= i < len(layout.methods)
                or layout.assembly[layout.methods[i]["declaringType"]] not in scope for i in selection)
                or len(selection) != len(set(selection))):
            raise ValueError("Unknown, out-of-scope or duplicate method index")
        selection = set(selection)
    rows, candidates, call_sites = scan(layout, elf, set(scope), selection,
                                        diagnose_all_blockers=diagnose_all_blockers, open_closure=closure == "open")
    from .scalar_eh import unresolved_handlers

    landing_pads = unresolved_handlers(elf, rows, candidates)
    caught = caught_runtime_throws(candidates, landing_pads)
    for mid in caught:
        del candidates[mid]
    uninitialized = {}
    blocked_calls, frontiers, direct_edges, stub_signatures = {}, {}, {}, {}
    if closure == "closed":
        blocked_calls = closed_methods(candidates)
    else:
        from .runtime_class_init import bind_missing_initializers

        while True:
            uninitialized.update(bind_missing_initializers(layout, candidates))
            strict = {mid: candidate for mid, candidate in candidates.items() if not candidate.open_specs}
            strict_blocked = closed_methods(strict) | dict.fromkeys(candidates.keys() - strict.keys())
            forbidden, open_caught, frontiers, direct_edges, stub_signatures = link(
                layout, candidates, strict_blocked, landing_pads)
            caught.update(open_caught)
            for mid in forbidden:
                del candidates[mid]
            # Link may itself reject a .cctor (for example a landing pad).
            if not any(layout.methods[mid]["name"] == ".cctor" for mid in forbidden):
                break
    out = new_output(output, [request, binary_path, metadata_path])
    methods, fields, types = defaultdict(list), set(), set()
    receiver_bases = {}
    declared_bases = set()
    class_inits = set()
    readiness = set()
    eager = set()
    fp_ops = set()
    allocation_constructors = defaultdict(set)
    totals, reasons, features, closures = Counter(), Counter(), Counter(), Counter()
    used_stubs, open_specs = set(), {}
    runtime = defaultdict(dict)
    # Generated allocation and invocation use opaque receiver objects, not
    # CLR delegate construction. Keep that projection for referenced types.
    projected = {tid for mid, item in candidates.items() if mid not in blocked_calls for tid in item.types}
    projected.update(layout.methods[mid]["declaringType"] for mid in stub_signatures)
    assemblies = {name: Counter() for name in scope}
    with (out / "methods.jsonl").open("w", encoding="utf-8", newline="\n") as ledger:
        for row in rows:
            tid, mid = row["typeIndex"], row["methodIndex"]
            annotate_closure(row, candidates, blocked_calls, call_sites)
            if row["status"] == "runtime-provided":
                proof = row["runtimeBinding"]
                if proof["provider"] == "Runtime" and tid in projected:
                    proof["opaqueReceiver"] = True
                    proof["declaration"] = proof["declaration"].replace(f" {layout.type_name(tid)}(", " RuntimeSignature(")
                runtime[tid][mid] = proof
                types.add(tid)
                types.update(proof["signatureTypes"])
            elif mid in caught:
                reason = "direct-call closure has a native exception landing pad"
                row.update(status="unsupported", reason=reason, firstBlocker=blocker(reason, "closure"))
            elif mid in uninitialized:
                reason = "class initializer outside generated closure"
                row.update(status="unsupported", reason=reason, missingCallee=uninitialized[mid],
                           firstBlocker=blocker(reason, "closure", callee=uninitialized[mid]))
            elif mid in blocked_calls and row["status"] != "unsupported":
                reason = "callee outside generated closure"
                row.update(status="unsupported", reason=reason, missingCallee=blocked_calls[mid],
                           firstBlocker=blocker(reason, "closure", callee=blocked_calls[mid]))
            elif row["status"] == "generated" and mid not in candidates:
                reason = "callee has no compatible open signature"
                row.update(status="unsupported", reason=reason, firstBlocker=blocker(reason, "closure"))
            elif mid in candidates and mid not in blocked_calls:
                item = candidates[mid]
                boundaries = frontiers.get(mid, ())
                row["closure"] = "open" if boundaries else "closed"
                closures[row["closure"]] += 1
                if boundaries:
                    row["openCallees"] = [boundary.evidence() for boundary in sorted(boundaries, key=lambda b: b.key)]
                direct = direct_edges.get(mid, {})
                used_stubs.update(direct.values())
                open_specs.update(item.open_specs)
                evidence = f"MethodDef {mid}, {row['token']}, ARM64 {row['rva']:#x} ({row['byteLength']} bytes)"
                methods[tid].append((item.signature, item.body, evidence))
                fields.update(item.fields)
                types.update(item.types)
                receiver_bases.update(item.receiver_bases)
                if item.declared_bases:
                    declared_bases.update(item.declared_bases)
                    row["declaredBases"] = sorted((child, layout.type_name(edge)) for child, edge in item.declared_bases)
                if item.eager:
                    eager.update(item.eager)
                    row["eagerInitializers"] = [layout.globals.eager_initializers[t].evidence
                                                for t in sorted(item.eager)]
                class_inits.update(item.class_inits)
                readiness.update(b["typeIndex"] for b in item.call_bindings if "classReadyPc" in b)
                if item.class_inits:
                    row["classInits"] = sorted(item.class_inits)
                features.update(item.features)
                fp_ops.update(item.fp_ops)
                for ctor in item.allocation_constructors:
                    allocation_constructors[layout.methods[ctor]["declaringType"]].add(ctor)
                if row["closure"] == "open" or item.static_fields or item.features & {
                        "object-allocation", "vector-allocation", "own-static-initializer-storage",
                        "trivial-class-initialization", "framework-string-empty", "class-hierarchy-test", "exact-class-test",
                        "framework-intptr-zero", "scalar-box", "framework-empty-array",
                        "direct-class-initialization",
                        "conditional-string-slot", "conditional-string-literal", "closed-receiver-field", "inflated-base-field",
                        "closed-generic-value-abi"}:
                    row["metadataGuards"] = {flag: sorted(slots) for flag, slots in sorted(item.metadata_guards.items())}
                if item.static_fields:
                    row["staticFields"] = [dict(slot=slot, field=index, offset=offset)
                                           for slot, index, offset in sorted(item.static_fields)]
                    if "closed-generic-static" in item.features:
                        for access in row["staticFields"]:
                            _, _, index = layout.globals.direct_slot(access["slot"])
                            if isinstance(layout.signature_kind(index), ClosedReference):
                                access["signatureTypeIndex"] = index
                if item.initializer_fields:
                    row["initializerFields"] = [dict(slot=slot, field=index, offset=offset)
                                                for slot, index, offset in sorted(item.initializer_fields)]
                if item.call_bindings:
                    row["callBindings"] = [
                        binding | {"openBoundary": direct[binding["method"]].key}
                        if binding.get("method") in direct and "methodSpec" not in binding
                        and "openBoundary" not in binding else binding
                        for binding in item.call_bindings
                    ]
                concrete = {child: base for child, base in item.receiver_bases.items() if isinstance(base, int)}
                if concrete:
                    row["receiverBases"] = sorted(concrete.items())
                closed_bases = sorted((child, layout.type_name(base)) for child, base in item.receiver_bases.items()
                                      if isinstance(base, ClosedReference))
                if closed_bases:
                    row["closedReceiverBases"] = closed_bases
                row.update(source=source_path(layout, tid), generatedType=layout.type_name(tid),
                           generatedMethod=method_name(layout.methods[mid]), features=sorted(item.features),
                           callees=sorted(item.calls - direct.keys()), fields=sorted({f.index for f in item.fields}))
            if "reason" in row:
                reasons[row["reason"]] += 1
            totals[row["status"]] += 1
            assemblies[row["assembly"]][row["status"]] += 1
            ledger.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    from .startup_storage import emit_startup

    emit_startup(layout, eager, methods, fields, fp_ops, types)
    for boundary in sorted(used_stubs, key=lambda b: b.method):
        method = layout.methods[boundary.method]
        if runtime.get(method["declaringType"], {}).get(boundary.method, {}).get("provider") in ("InternalCall", "PInvokeImpl"):
            continue
        result, params = stub_signatures[boundary.method]
        stub, needed = signature_stub(layout, boundary, result, params, static=bool(method["flags"] & 16))
        methods[method["declaringType"]].append(stub)
        types.update(needed)
    source_hash, support = render(layout, methods, fields, types, fp_ops, out, receiver_bases,
                                  allocation_constructors=allocation_constructors, open_specs=open_specs,
                                  class_inits=class_inits, declared_bases=declared_bases, runtime=runtime,
                                  readiness=readiness)
    ledger_hash = hashlib.sha256()
    with (out / "methods.jsonl").open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024*1024), b""):
            ledger_hash.update(chunk)
    blocked = sum(totals[k] for k in ("unsupported", "no-direct-body", "no-proven-extent"))
    report = dict(schemaVersion=1, blockerDiagnosticsVersion=1, status="partial" if blocked else "candidate", profile="il2cpp-arm64-v29",
                  manifestSha256=expected, binarySha256=spec["binary"]["sha256"], metadataSha256=spec["metadata"]["sha256"],
                  metadataMethods=len(layout.methods), selectedMethods=sum(totals.values()), generatedMethods=totals["generated"],
                  closureMode=closure, generatedByClosure=dict(closed=closures["closed"], open=closures["open"]),
                  coverage=coverage(totals, closures), blockedMethods=blocked, totals=dict(totals), assemblies=assemblies, features=dict(features),
                  blockedReasons=dict(reasons.most_common()), sourceFiles=len(types)+len(support), sourceTypes=len(types),
                  runtimeSupportFiles=support, methodsLedger="methods.jsonl",
                  sourceTreeSha256=source_hash, methodsLedgerSha256=ledger_hash.hexdigest(),
                  namespace="GreaRecovered.Arm64", compiled="not_run", runtime="not_run",
                  globalAddresses=layout.globals.write_receipt(out))
    if diagnose_all_blockers:
        report["blockerScanVersion"] = 1
    write_json(out / "recovery.json", report)
    return {k: report[k] for k in ("status", "selectedMethods", "generatedMethods", "generatedByClosure", "coverage", "blockedMethods", "sourceFiles")} | {
        "report": str(out / "recovery.json"), "globalAddresses": report["globalAddresses"]}
