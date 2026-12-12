"""Read pinned candidate method ledgers and classify the original lowering blockers."""
from collections import Counter, defaultdict
import hashlib
import json
import re

from grea.kernel.io import inside, load, new_output, read, safe, sha, write_json
from grea.contracts.reviewed_bodies import documents

GAP_STATUSES = frozenset({"partial_body", "unrestored_body"})
FAMILIES = (
    ("generics", r"RGCTX|[Gg]eneric|Shared instance|Shared implementation|[Oo]pen parameter|declaring generic|shared virtual"),
    ("calls", r"call target is not uniquely bound|indirect callee signature|Unsupported static instance-context"),
    ("layout", r"field receiver lacks proved layout|Unproved source field offset|field access width|lookup table|empty layout"),
    ("typing", r"numeric operand|value/target identities|reference ordering|select operands|void branch|[Bb]ox|unboxed|Expected encoded type|packed store"),
    ("structure", r"Exception handling|by-ref aggregate|By-ref state|[Pp]re-base|constructor call outside|enumerator|delegate|Merged method|no bound function slot|foreign receiver|State writes require|record|no-op bodies|External wrapper|reads an unbound local"),
)
MIB = 1024 * 1024


def path_for(base, pin):
    return safe(base / pin["path"])


def read_pin(path, expected, limit):
    data = read(path, limit)
    if sha(data) != expected:
        raise ValueError(f"Input fingerprint mismatch: {path}")
    return data


def pin_bytes(base, pin, limit=8 * MIB):
    return read_pin(path_for(base, pin), pin["sha256"], limit)


def request(args, action):
    from jsonschema import Draft202012Validator

    path = safe(args.manifest)
    spec = load(read_pin(path, args.expected_manifest, 8 * MIB))
    schema = documents()[f"{action}-input.schema.json"]
    error = next(Draft202012Validator(schema).iter_errors(spec), None)
    if error:
        raise ValueError(f"Invalid {action} manifest at {error.json_path}: {error.message}")
    return path, spec


def read_methods(path, expected):
    """Verify the same bytes used for classification or method identity."""
    fingerprint = hashlib.sha256()
    seen = set()
    total = 0
    with safe(path).open("rb") as f:
        while line := f.readline(8 * MIB + 1):
            total += len(line)
            if len(line) > 8 * MIB or total > 512 * MIB:
                raise ValueError("Method ledger exceeds byte budget")
            fingerprint.update(line)
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("Expected method record")
            index = row.get("metadataMethodIndex")
            if (type(index) is not int or index < 0 or index in seen
                    or type(row.get("typeIndex")) is not int or row["typeIndex"] < 0
                    or any(not isinstance(row.get(key), str) or not row[key]
                           for key in ("type", "name", "status", "assembly"))):
                raise ValueError(f"Invalid or duplicate method identity: {index}")
            seen.add(index)
            yield row
    if fingerprint.hexdigest() != expected:
        raise ValueError(f"Input fingerprint mismatch: {path}")


def selected_gaps(rows, indices, *, reviewed=()):
    selected = {row["metadataMethodIndex"]: row for row in rows if row["metadataMethodIndex"] in indices}
    invalid = indices - {i for i, row in selected.items()
                         if row["status"] in GAP_STATUSES or i in reviewed and row["status"] == "reviewed_body"}
    if invalid:
        raise ValueError(f"Requested methods absent or without a candidate gap: {sorted(invalid)}")
    return selected


def gap_reasons(row):
    failures = row.get("failure")
    if isinstance(failures, str) and failures:
        return [failures]
    attempts = [entry for entry in failures if isinstance(entry, dict)] if isinstance(failures, list) else []
    typed = next((entry for entry in attempts if entry.get("pattern") == "typed-object-ir"), None)
    if typed and typed.get("partialBody"):
        reasons = {g["reason"] for g in typed["partialBody"]["gaps"] if g.get("root")}
        if reasons:
            return sorted(reasons)
        return ["(no failure record)"]
    primary = typed or (attempts[0] if attempts else {})
    return [primary.get("reason") or "(no failure record)"]


def summarize(rows):
    families = defaultdict(dict)
    statuses = Counter()
    counts = Counter()
    for row in rows:
        if row["status"] not in GAP_STATUSES:
            continue
        statuses[row["status"]] += 1
        for reason in gap_reasons(row):
            key = re.sub(r"\b\d+\b", "N", re.sub(r"\b0x[0-9a-f]+\b", "0xN", reason))[:160]
            family = next((name for name, pattern in FAMILIES if re.search(pattern, key)), "frames")
            record = families[family].setdefault(key, dict(reason=key, methods=0, samples=[]))
            record["methods"] += 1
            counts[family] += 1
            if len(record["samples"]) < 12:
                record["samples"].append(dict(method=row["metadataMethodIndex"], typeIndex=row["typeIndex"],
                                              type=row["type"], name=row["name"], status=row["status"],
                                              reason=reason[:300]))
    details = {name: dict(family=name, methodReasonPairs=counts[name],
                          reasons=sorted(reasons.values(), key=lambda r: -r["methods"]))
               for name, reasons in families.items()}
    summary = dict(statuses=dict(statuses),
                   families={name: dict(methodReasonPairs=counts[name], distinctReasons=len(detail["reasons"]))
                             for name, detail in details.items()})
    return summary, details


def families(args):
    manifest, spec = request(args, "gap-families")
    ledger = path_for(manifest.parent, spec["methods"])
    summary, details = summarize(read_methods(ledger, spec["methods"]["sha256"]))
    out = new_output(args.output, [manifest, ledger])
    for name, detail in details.items():
        write_json(out / f"{name}.json", detail)
    result = dict(summary, schemaVersion=1, status="prepared", inputSha256=args.expected_manifest,
                  report=str(out / "summary.json"))
    write_json(out / "summary.json", result)
    return result


def candidate_path(root, target):
    path = inside(root, target["path"])
    if path.suffix != ".cs" or "DeclarationClosure" in path.relative_to(root).parts:
        raise ValueError(f"Expected an emitted C# owner file: {path}")
    return path
