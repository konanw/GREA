"""Summarize and compare frozen ARM64 MethodDef ledgers."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
import gzip
import json
from pathlib import Path

from grea.recovery.io import inside, load, new_output, read, safe, write_json
from grea.recovery.output_limits import digest_file

from .diagnostics import reason_code
from .open_closure import coverage
from .runtime_math import SIGNATURES as MATH_SIGNATURES

BLOCKED = {"unsupported", "no-direct-body", "no-proven-extent"}
STATUSES = BLOCKED | {"generated", "native-no-op", "runtime-provided"}
CLOSURE = "callee-outside-generated-closure"
UNKNOWN_ROOT = "closure-root-without-evidence"
UNESTIMATED = {
    "legacy-reason-missing", "lowering-rejected-without-a-diagnostic", UNKNOWN_ROOT,
    "dependency-outside-selection", "no-direct-body", "no-proven-extent", "closure-excluded-runtime-provided",
}


@dataclass
class Method:
    identity: tuple
    status: str
    first: dict
    reasons: set
    callees: tuple
    scan_limits: set
    closure: str | None = None


@dataclass
class Run:
    methods: dict
    input: Path
    evidence: dict
    complete_diagnostics: bool
    continued: bool


def first_blocker(row):
    site = row.get("firstBlocker")
    if site is not None:
        return site
    status = row["status"]
    if status == "unsupported":
        reason = (row.get("reason") or "").strip() or "legacy reason missing"
        return dict(reason=reason, reasonCode=reason_code(reason), stage="legacy")
    if status in BLOCKED:
        return dict(reason=status, reasonCode=status, stage="registration")
    return {}


def blocker_code(site):
    code = site["reasonCode"]
    if not isinstance(code, str) or not code or not isinstance(site["stage"], str):
        raise ValueError("invalid first-blocker reason code or stage")
    if site.get("mnemonic") is not None and not (
        isinstance(site["mnemonic"], str) and isinstance(site.get("pattern"), str)
    ):
        raise ValueError("invalid blocker instruction or operand pattern")
    return code


def read_run(path):
    path = safe(path)
    receipt, receipt_path = {}, None
    if path.is_dir() and (path / "recovery.json").exists():
        receipt_path = path / "recovery.json"
    elif path.name == "recovery.json":
        receipt_path = path
    if receipt_path is not None:
        receipt = load(read(receipt_path))
        if (not isinstance(receipt, dict) or receipt.get("profile") != "il2cpp-arm64-v29"
                or not isinstance(receipt.get("methodsLedger"), str)):
            raise ValueError(f"Expected an ARM64 scalar recovery receipt: {receipt_path}")
        ledger = inside(receipt_path.parent, receipt["methodsLedger"])
    elif path.is_dir():
        choices = [path / name for name in ("methods.jsonl", "methods.jsonl.gz") if (path / name).is_file()]
        if len(choices) != 1:
            raise ValueError(f"Expected one ARM64 methods ledger in {path}; select the file explicitly")
        ledger = safe(choices[0])
    else:
        ledger = path
    if not ledger.name.endswith((".jsonl", ".jsonl.gz")):
        raise ValueError(f"Expected an ARM64 JSONL or gzipped JSONL ledger: {ledger}")
    ledger_hash = digest_file(ledger)
    if receipt and ledger_hash != receipt.get("methodsLedgerSha256"):
        raise ValueError(f"ARM64 ledger SHA-256 differs from receipt: {ledger}")
    scan_version = receipt.get("blockerScanVersion")
    if scan_version not in (None, 1):
        raise ValueError("Unknown ARM64 blocker scan version")
    identity_fields = ("manifestSha256", "binarySha256", "metadataSha256", "sourceTreeSha256")
    evidence = {name: receipt[name] for name in identity_fields if name in receipt}
    evidence.update(ledger=str(ledger), ledgerSha256=ledger_hash)
    if receipt_path is not None:
        evidence["recoveryReceipt"] = str(receipt_path)

    opener = gzip.open if ledger.suffix == ".gz" else open
    methods, diagnosed, blocked = {}, 0, 0
    try:
        with opener(ledger, "rt", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, 1):
                try:
                    row = json.loads(line)
                    mid, status = row["methodIndex"], row["status"]
                    identity = (row["assembly"], row["typeIndex"], row["token"])
                    if type(mid) is not int or mid < 0 or mid in methods or status not in STATUSES:
                        raise ValueError("invalid or duplicate MethodDef")
                    if not isinstance(identity[0], str) or type(identity[1]) is not int or not isinstance(identity[2], str):
                        raise ValueError("invalid MethodDef identity")
                    site = first_blocker(row)
                    reasons = {blocker_code(item) for item in row.get("additionalBlockers", [])}
                    limits = set()
                    if scan_version == 1:
                        reasons.update(blocker_code(item) for item in row.get("continuedBlockers", []))
                        limits = set(row.get("blockerScanLimits", []))
                        if any(not isinstance(limit, str) or not limit for limit in limits):
                            raise ValueError("invalid blocker scan limit")
                    if status in BLOCKED:
                        reasons.add(blocker_code(site))
                    elif site or reasons:
                        raise ValueError("successful MethodDef has blockers")
                    callees = tuple(row.get("observedCallees", row.get("callees", ())))
                    if scan_version == 1:
                        callees += tuple(row.get("continuedCallees", ()))
                    if any(type(callee) is not int or callee < 0 for callee in callees):
                        raise ValueError("invalid callee MethodDef")
                    closure = row.get("closure", "closed" if status == "generated" else None)
                    if (status == "generated" and closure not in ("open", "closed")
                            or status != "generated" and closure is not None
                            or (closure == "open") != bool(row.get("openCallees"))):
                        raise ValueError("invalid generated closure")
                    if closure == "open":
                        boundaries = row["openCallees"]
                        if not isinstance(boundaries, list) or any(
                            not isinstance(edge, dict)
                            or set(edge) not in ({"methodIndex"}, {"methodIndex", "methodSpec"}, {"methodIndex", "virtual"},
                                         {"methodIndex", "virtual", "objectReceiver"},
                                         {"methodIndex", "virtual", "framework"},
                                         {"methodIndex", "methodSpec", "virtual"}, {"methodIndex", "classInit"},
                                         {"methodIndex", "hostConstructor"}, {"methodIndex", "stackEnum"}, {"methodIndex", "nullableReceiver"},
                                         {"methodIndex", "framework"}, {"methodIndex", "raiseType"},
                                         {"methodIndex", "delegateType"}, {"methodIndex", "withoutReceiver"}, {"methodIndex", "unusedReceiver"}, {"methodIndex", "delegateType", "callback"},
                                         {"methodIndex", "delegateType", "callback", "virtual"},
                                         {"methodIndex", "methodSpec", "rgctxSpec", "rgctxSlot"},
                                         {"methodIndex", "interfaceType"}, {"methodIndex", "interfaceType", "interfaceSignature"},
                                         {"methodIndex", "invalidCast"},
                                         {"methodIndex", "notSupported"}, {"methodIndex", "throwType"},
                                         {"methodIndex", "typeTest"}, {"methodIndex", "arrayPayload"}, {"methodIndex", "libm"})
                            or "libm" in edge and (not isinstance(edge["libm"], str) or edge["libm"] not in MATH_SIGNATURES)
                            or edge.get("notSupported", True) is not True
                            or edge.get("virtual", True) is not True
                            or edge.get("framework", True) is not True
                            or edge.get("withoutReceiver", True) is not True
                            or edge.get("hostConstructor", True) is not True
                            or edge.get("nullableReceiver", True) is not True
                            or edge.get("unusedReceiver", True) is not True
                            or any(type(value) is not int or value < 0 for key, value in edge.items()
                                   if key not in ("libm", "virtual", "framework", "withoutReceiver", "unusedReceiver", "nullableReceiver", "hostConstructor", "notSupported"))
                            for edge in boundaries
                        ):
                            raise ValueError("invalid open callee identity")
                    methods[mid] = Method(identity, status, site, reasons, callees, limits, closure)
                    blocked += status in BLOCKED
                    diagnosed += status in BLOCKED and row.get("firstBlocker") is not None
                except (AttributeError, KeyError, TypeError, ValueError) as error:
                    raise ValueError(f"Invalid ARM64 ledger row {ledger}:{line_number}: {error}") from error
    except EOFError as error:
        raise ValueError(f"Truncated ARM64 ledger: {ledger}") from error
    if receipt and receipt.get("selectedMethods") != len(methods):
        raise ValueError(f"ARM64 ledger MethodDef count differs from receipt: {ledger}")
    complete_diagnostics = blocked == diagnosed and (diagnosed > 0 or receipt.get("blockerDiagnosticsVersion") == 1)
    if receipt.get("blockerDiagnosticsVersion") == 1 and not complete_diagnostics:
        raise ValueError(f"ARM64 ledger lacks first-blocker records declared in receipt: {ledger}")
    return Run(methods, path, evidence, complete_diagnostics, scan_version == 1)


def repair_requirements(methods):
    """Find the least union of observed local and transitive requirements.

    Clauses are conjunctive: lowering needs all observed paths and all
    required callees. Cycles share the external requirements that reach them.
    """
    roots, limits, callers = {}, {}, defaultdict(set)
    for mid, method in methods.items():
        if method.status != "unsupported":
            continue
        needed = roots[mid] = method.reasons - {CLOSURE}
        limits[mid] = method.scan_limits.copy()
        for callee in method.callees:
            target = methods.get(callee)
            if target is None:
                needed.add("dependency-outside-selection")
            elif target.status == "unsupported":
                callers[callee].add(mid)
            elif target.status in ("native-no-op", "runtime-provided"):
                needed.add("closure-excluded-" + target.status)
            elif target.status != "generated":
                needed.add(target.status)

    def propagate(changed):
        pending = deque(changed)
        queued = set(pending)
        while pending:
            callee = pending.popleft()
            queued.remove(callee)
            for caller in callers[callee]:
                if roots[callee] <= roots[caller] and limits[callee] <= limits[caller]:
                    continue
                roots[caller].update(roots[callee])
                limits[caller].update(limits[callee])
                if caller not in queued:
                    pending.append(caller)
                    queued.add(caller)

    propagate(mid for mid, reasons in roots.items() if reasons or limits[mid])
    unknown = [mid for mid, reasons in roots.items() if not reasons]
    for mid in unknown:
        roots[mid].add(UNKNOWN_ROOT)
    propagate(unknown)
    return roots, limits


def repair_estimates(methods):
    roots, _ = repair_requirements(methods)
    groups, singleton, involved = Counter(), Counter(), Counter()
    for reasons in roots.values():
        key = tuple(sorted(reasons))
        groups[key] += 1
        involved.update(key)
        if len(key) == 1 and key[0] not in UNESTIMATED:
            singleton[key[0]] += 1
    return dict(
        model="least union of observed path and transitive callee reasons",
        limitations=[
            "A path ends at its first rejection. Later instructions on that path may have additional blockers.",
            "Counts assume every observed instance of the selected reason codes can be repaired safely.",
            "Generated-method gains are optimistic estimates, not measured translation results.",
        ],
        unsupportedMethods=len(roots),
        unknownOrUnavailableMethods=sum(count for key, count in groups.items() if UNESTIMATED.intersection(key)),
        estimatedGeneratedIfFixedAlone=dict(singleton),
        methodsRequiringReason=dict(involved),
        observedMinimalRepairSets=[
            dict(reasonCodes=list(key), methods=count)
            for key, count in sorted(groups.items(), key=lambda item: (-item[1], item[0]))
        ],
    )


def combination_rows(counts):
    return [dict(reasonCodes=list(codes), methods=count)
            for codes, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]


def write_blocker_profile(run, path):
    roots, limits = repair_requirements(run.methods)
    combinations, pairs, single = Counter(), Counter(), Counter()
    scanned_pairs, scanned_single, limit_counts = Counter(), Counter(), Counter()
    bounded = 0
    with path.open("x", encoding="utf-8", newline="\n") as ledger:
        for mid, method in sorted(run.methods.items()):
            reasons = tuple(sorted(roots.get(mid, method.reasons)))
            obstacles = sorted(limits.get(mid, method.scan_limits))
            if mid in roots:
                combinations[reasons] += 1
                limit_counts.update(obstacles)
                eligible = not obstacles and not UNESTIMATED.intersection(reasons)
                bounded += eligible
                if len(reasons) == 1:
                    single[reasons[0]] += 1
                    if eligible:
                        scanned_single[reasons[0]] += 1
                elif len(reasons) == 2:
                    pairs[reasons] += 1
                    if eligible:
                        scanned_pairs[reasons] += 1
            record = dict(methodIndex=mid, status=method.status, reasonCodes=reasons, scanLimits=obstacles)
            ledger.write(json.dumps(record, separators=(",", ":")) + "\n")
    return dict(
        schemaVersion=1, ledger=path.name, ledgerSha256=digest_file(path),
        unsupportedMethods=len(roots), methodsWithoutRecordedLimits=bounded,
        methodsByScanLimit=limit_counts,
        observedSingleReason=single, observedTwoReasonCombinations=combination_rows(pairs),
        singleReasonWithoutRecordedLimits=scanned_single,
        twoReasonCombinationsWithoutRecordedLimits=combination_rows(scanned_pairs),
        topCombinations=combination_rows(combinations)[:30],
        topMultipleReasonCombinations=combination_rows({
            reasons: count for reasons, count in combinations.items() if len(reasons) > 1
        })[:30],
        interpretation=[
            "Includes observed local and transitive callee blockers; fix counts are estimates.",
            "Continuation discards unavailable state and traverses decoded forward edges only.",
            "Unknown values, indirect edges, unresolved calls and scan budgets can hide additional requirements.",
        ],
    )


def summary(run):
    totals, stages, reasons = Counter(), Counter(), Counter()
    closures = Counter(closed=0, open=0)
    assembly_totals, assembly_reasons = defaultdict(Counter), defaultdict(Counter)
    mnemonics, patterns = Counter(), Counter()
    assembly_mnemonics, reason_mnemonics = defaultdict(Counter), defaultdict(Counter)
    additional = without_instruction = missing_reason = 0
    for method in run.methods.values():
        assembly = method.identity[0]
        totals[method.status] += 1
        if method.status == "generated":
            closures[method.closure or "closed"] += 1
        assembly_totals[assembly][method.status] += 1
        if not method.first:
            continue
        site = method.first
        code = site["reasonCode"]
        reasons[code] += 1
        assembly_reasons[assembly][code] += 1
        stages[site["stage"]] += 1
        if site.get("mnemonic") is None:
            without_instruction += 1
        else:
            mnemonic = site["mnemonic"]
            mnemonics[mnemonic] += 1
            patterns[site["pattern"]] += 1
            assembly_mnemonics[assembly][mnemonic] += 1
            reason_mnemonics[code][mnemonic] += 1
        additional += len(method.reasons) > 1
        missing_reason += code == "legacy-reason-missing"
    return dict(
        evidence=run.evidence, selectedMethods=len(run.methods), totals=totals,
        generatedByClosure=closures, coverage=coverage(totals, closures),
        firstBlockers=dict(byReason=reasons, byStage=stages, byMnemonic=mnemonics, byPattern=patterns,
                           byReasonAndMnemonic=reason_mnemonics, withoutInstruction=without_instruction,
                           legacyMissingReason=missing_reason,
                           methodsWithMultipleObservedReasonCodes=additional),
        byAssembly={name: dict(totals=counts, firstBlockersByReason=assembly_reasons[name],
                               firstBlockersByMnemonic=assembly_mnemonics[name])
                    for name, counts in assembly_totals.items()},
        repairEstimates=repair_estimates(run.methods) if run.complete_diagnostics and not run.continued else None,
    )


def compare(before, after, old_totals, new_totals):
    source_fields = ("binarySha256", "metadataSha256")
    common_hashes = [k for k in source_fields if before.evidence.get(k) and after.evidence.get(k)]
    if any(before.evidence[k] != after.evidence[k] for k in common_hashes):
        raise ValueError("ARM64 run source identities differ")
    if before.methods.keys() != after.methods.keys():
        raise ValueError("ARM64 run MethodDef selections differ")
    moves = Counter()
    closed_regressions = []
    for mid, old in before.methods.items():
        new = after.methods[mid]
        if old.identity != new.identity:
            raise ValueError(f"ARM64 run MethodDef identity differs at {mid}")
        origin = (old.status, old.first.get("reasonCode", ""))
        destination = (new.status, new.first.get("reasonCode", ""))
        if origin != destination:
            moves[origin, destination] += 1
        if old.closure == "closed" and new.closure != "closed":
            closed_regressions.append(mid)

    def state(pair):
        return dict(status=pair[0], reasonCode=pair[1] or None)

    return dict(
        sourceHashesVerified=len(common_hashes) == len(source_fields),
        methodsNoLongerClosed=len(closed_regressions), closedRegressionMethodIndices=sorted(closed_regressions),
        statusDeltas={
            name: dict(before=old_totals[name], after=new_totals[name], delta=new_totals[name] - old_totals[name])
            for name in old_totals.keys() | new_totals.keys()
        },
        newlyGeneratedMethods=sum(count for (origin, destination), count in moves.items()
                                  if origin[0] != "generated" and destination[0] == "generated"),
        methodsNoLongerGenerated=sum(count for (origin, destination), count in moves.items()
                                    if origin[0] == "generated" and destination[0] != "generated"),
        reasonMigrations=[{"from": state(origin), "to": state(destination), "methods": count}
                          for (origin, destination), count in sorted(moves.items(), key=lambda item: (-item[1], item[0]))],
    )


def report(run, output, baseline=None):
    after = read_run(run)
    after_summary = summary(after)
    result = dict(schemaVersion=1, run=after_summary)
    inputs = [after.input]
    if baseline is not None:
        before = read_run(baseline)
        result["baseline"] = before_summary = summary(before)
        result["comparison"] = compare(before, after, before_summary["totals"], after_summary["totals"])
        inputs.append(before.input)
    dest = new_output(output, inputs) / "diagnostics.json"
    if after.continued:
        result["run"]["blockerProfile"] = write_blocker_profile(after, dest.with_name("method-blockers.jsonl"))
    write_json(dest, result)
    return dict(status="completed", selectedMethods=len(after.methods), report=str(dest))
