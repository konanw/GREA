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
from .layout import Gap, Layout, identifier, method_name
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


def render(layout, methods, fields, types, fp_ops, out, receiver_bases=None, *, allocation_constructors=None, open_specs=None):
    from .registered_fields import inherited_names
    from .runtime_allocations import render_constructors

    allocation_constructors = allocation_constructors or {}
    # References are projected as distinct managed types. Declarations shared
    # by multiple accepted methods are emitted once and never count as bodies.
    for field in fields:
        types.add(field.owner)
        types.update(projected_type_definitions(field.kind))
    receiver_bases = receiver_bases or {}
    types.update(receiver_bases)
    types.update(receiver_bases.values())
    by_owner = defaultdict(list)
    for field in sorted(fields, key=lambda f: f.index):
        by_owner[field.owner].append(field)
    identities = {}
    support = []
    if open_specs:
        content, needed = shared_source(layout, open_specs)
        path = "Sources/_GreaRuntime/OpenCalls.cs"
        (out / path).parent.mkdir(exist_ok=True, parents=True)
        (out / path).write_bytes(content)
        support.append(path)
        identities[path] = sha(content)
        types.update(needed)
    for tid in sorted(types):
        name = projected_declaration_name(layout, tid)
        ns, full = layout.names[tid]
        original = ".".join(filter(None, (ns, full)))
        comment = " ".join(f"{layout.assembly[tid]} | TypeDef {tid} | {original}".splitlines())
        lines = ["// " + comment, "namespace GreaRecovered.Arm64", "{"]
        if layout.bits[tid] & 2:
            lines.append(f"    public enum {name} : {layout.payload(tid).kind} {{ }}")
        else:
            category = "struct" if layout.bits[tid] & 1 else "class"
            base = f" : {layout.type_name(receiver_bases[tid])}" if tid in receiver_bases else ""
            lines += [f"    public {category} {name}{base}", "    {"]
            hidden = inherited_names(tid, receiver_bases, by_owner)
            for field in by_owner[tid]:
                modifier = ("new " if field.name in hidden else "") + ("static " if field.static else "")
                lines.append(f"        public {modifier}{layout.type_name(field.kind)} @{field.name};")
            lines.extend(render_constructors(layout, tid, allocation_constructors.get(tid)))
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


def call_targets(layout, elf):
    targets = {}
    for method in layout.methods:
        addr = layout.method_address(method)
        if addr:
            targets[addr] = None if addr in targets else method
    noops = set()
    for addr, method in targets.items():
        off, length = elf.extents.get(addr, (0, 0))
        if method is not None and length == 4 and elf.data[off:off+4] == bytes.fromhex("c0035fd6"):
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
               for binding in item.call_bindings):
            throwing.add(mid)
    pending = list(throwing)
    while pending:
        new = callers[pending.pop()] - throwing
        throwing.update(new)
        pending.extend(new)
    return throwing & landing_pads


def scan(layout, elf, scope, selection, *, diagnose_all_blockers=False, open_closure=False):
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    targets, noops = call_targets(layout, elf)
    bindings = ScalarCallBindings(layout, open_closure=open_closure)
    rows, candidates, call_sites = [], {}, {}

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
            if length > 16 * 1024 or length % 4:
                raise Gap("method extent outside lowering profile")
            stage = "signature"
            if layout.bits[tid] & 2:
                raise Gap("enum owner")
            stage = "decode"
            code = [(a, op, text) for a, _, op, text in decoder.disasm_lite(body, addr)]
            if len(code)*4 != length:
                gap_rva = addr + 4*len(code)
                raise Gap("incomplete ARM64 decode")
            stage = "signature"
            lower = DiagnosticLowerer(layout, tid, method, code, targets, noops, bindings,
                                      null_helper=null_helper, receivers=receivers)
            statements = lower.lower()
            for binding in lower.call_bindings:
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
            signature = "public " + ("static " if lower.static else "") + result + f" {name}({parameters})"
            candidates[mid] = Candidate(signature, statements, lower.fields, lower.types, lower.features,
                                        lower.dependencies, lower.fp_ops, lower.call_bindings, lower.managed_result,
                                        lower.receiver_bases,
                                        frozenset(lower.allocation_constructors), frozenset(lower.initializer_fields),
                                        lower.metadata_guards, lower.open_specs)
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
            collect_blockers(layout, elf, rows, targets, noops, bindings, null_helper, decoder, receivers=receivers)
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
    landing_pads = {row["methodIndex"] for row in rows if row["rva"] in elf.exception_tables}
    caught = caught_runtime_throws(candidates, landing_pads)
    for mid in caught:
        del candidates[mid]
    blocked_calls, frontiers, direct_edges, stub_signatures = {}, {}, {}, {}
    if closure == "closed":
        blocked_calls = closed_methods(candidates)
    else:
        strict = {mid: candidate for mid, candidate in candidates.items() if not candidate.open_specs}
        strict_blocked = closed_methods(strict) | dict.fromkeys(candidates.keys() - strict.keys())
        forbidden, open_caught, frontiers, direct_edges, stub_signatures = link(
            layout, candidates, strict_blocked, landing_pads)
        for mid in forbidden:
            del candidates[mid]
        caught.update(open_caught)
    out = new_output(output, [request, binary_path, metadata_path])
    methods, fields, types = defaultdict(list), set(), set()
    receiver_bases = {}
    fp_ops = set()
    allocation_constructors = defaultdict(set)
    totals, reasons, features, closures = Counter(), Counter(), Counter(), Counter()
    used_stubs, open_specs = set(), {}
    assemblies = {name: Counter() for name in scope}
    with (out / "methods.jsonl").open("w", encoding="utf-8", newline="\n") as ledger:
        for row in rows:
            tid, mid = row["typeIndex"], row["methodIndex"]
            annotate_closure(row, candidates, blocked_calls, call_sites)
            if mid in caught:
                reason = "direct-call closure has a native exception landing pad"
                row.update(status="unsupported", reason=reason, firstBlocker=blocker(reason, "closure"))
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
                features.update(item.features)
                fp_ops.update(item.fp_ops)
                for ctor in item.allocation_constructors:
                    allocation_constructors[layout.methods[ctor]["declaringType"]].add(ctor)
                if row["closure"] == "open" or item.features & {"object-allocation", "vector-allocation", "own-static-initializer-storage",
                                    "trivial-class-initialization"}:
                    row["metadataGuards"] = {flag: sorted(slots) for flag, slots in sorted(item.metadata_guards.items())}
                if item.initializer_fields:
                    row["initializerFields"] = [dict(slot=slot, field=index, offset=offset)
                                                for slot, index, offset in sorted(item.initializer_fields)]
                if item.call_bindings:
                    row["callBindings"] = [
                        binding | {"openBoundary": direct[binding["method"]].key}
                        if binding.get("method") in direct and "methodSpec" not in binding else binding
                        for binding in item.call_bindings
                    ]
                if item.receiver_bases:
                    row["receiverBases"] = sorted(item.receiver_bases.items())
                row.update(source=source_path(layout, tid), generatedType=layout.type_name(tid),
                           generatedMethod=method_name(layout.methods[mid]), features=sorted(item.features),
                           callees=sorted(item.calls - direct.keys()), fields=[f.index for f in sorted(item.fields, key=lambda f: f.index)])
            if "reason" in row:
                reasons[row["reason"]] += 1
            totals[row["status"]] += 1
            assemblies[row["assembly"]][row["status"]] += 1
            ledger.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    for boundary in sorted(used_stubs, key=lambda b: b.method):
        method = layout.methods[boundary.method]
        result, params = stub_signatures[boundary.method]
        stub, needed = signature_stub(layout, boundary, result, params, static=bool(method["flags"] & 16))
        methods[method["declaringType"]].append(stub)
        types.update(needed)
    source_hash, support = render(layout, methods, fields, types, fp_ops, out, receiver_bases,
                                  allocation_constructors=allocation_constructors, open_specs=open_specs)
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
