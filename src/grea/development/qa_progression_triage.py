"""Classify suite failures: what kind of failure it is, and whether a rerun changed the outcome.

A case that failed and then passed is "flaky", never plainly "passed". A case that still fails is named by a declared
failure rule (environment, known or clock), else by the baseline (regression or existing), else by how it repeats
(consistent, unstable, or unclassified after a single attempt). The first failure always stays in the record.
"""

from fnmatch import fnmatchcase
import hashlib
import re

CLASSES = ("passed", "flaky", "regression", "existing", "consistent", "unstable", "unclassified",
           "environment", "known", "clock", "blocked")
RULE_CLASSES = ("environment", "known", "clock")
FAILING = ("failed", "timeout", "error")

# Volatile parts of a failure line: timestamps, absolute paths, hashes and ids, then every other number.
_VOLATILE = (
    (re.compile(r"\d{4}-\d{2}-\d{2}T[\d:.]+Z?"), "<time>"),
    (re.compile(r"(?<![\w.<])/(?:[^\s'\"|,;:()\[\]]+/)+[^\s'\"|,;:()\[\]]*"), "<path>"),
    (re.compile(r"\b[0-9a-fA-F]{8,}\b"), "<id>"),
    (re.compile(r"\d+(?:\.\d+)?"), "#"),
)


def rules(declared):
    """Compile declared failure rules; raises ValueError naming the rule with an invalid pattern."""
    compiled, seen = [], set()
    for rule in declared or ():
        if rule["id"] in seen:
            raise ValueError(f"Duplicate failure rule id: {rule['id']}")
        seen.add(rule["id"])
        try:
            pattern = re.compile(rule["pattern"])
        except re.error as error:
            raise ValueError(f"Invalid failure rule pattern {rule['id']}: {error}") from error
        compiled.append({**rule, "pattern": pattern, "cases": tuple(rule.get("cases", ()))})
    return compiled


def failure_text(row):
    lines = [str(row.get("diagnostic") or "")]
    lines.extend(str(line.get("text", "")) for line in row.get("blockingLines") or () if isinstance(line, dict))
    return "\n".join(line for line in lines if line)


def signature(row):
    """A failure fingerprint that survives timestamps, paths, ids and counters changing between runs."""
    if row.get("status") == "passed":
        return None
    # The status and the first project line identify the failure; later lines are often consequences.
    lines = [line for line in failure_text(row).split("\n") if line][:2]
    text = row["status"] + " " + " | ".join(lines)
    for pattern, replacement in _VOLATILE:
        text = pattern.sub(replacement, text)
    text = " ".join(text.split())[:400]
    return {"hash": hashlib.sha256(text.encode()).hexdigest()[:12], "text": text}


def match(compiled, ident, row):
    """The first declared rule whose case globs and pattern fit this failure."""
    text = failure_text(row)
    for rule in compiled:
        if rule["cases"] and not any(fnmatchcase(ident, glob) for glob in rule["cases"]):
            continue
        if rule["pattern"].search(text):
            return rule
    return None


def summary(row):
    """What a later report needs from an attempt that was replaced by a rerun."""
    return {"status": row["status"], "runDir": row.get("runDir"), "durationSeconds": row.get("durationSeconds"),
            "diagnostic": row.get("diagnostic"), "blockingLines": (row.get("blockingLines") or [])[:4],
            "signature": signature(row)}


def classify(ident, row, earlier, baseline, compiled):
    """Return {class, rule?, reason?, signature?} for a finished row and the attempts it replaced."""
    failures = list(earlier) + [attempt for attempt in row.get("attempts", ())[:-1] if attempt.get("status") != "passed"]
    if row["status"] == "passed":
        if not failures:
            return {"class": "passed"}
        first = failures[0]
        return {"class": "flaky", "reason": f"passed after {len(failures)} failed attempt(s)",
                "signature": first.get("signature") or signature(first)}
    if row["status"] == "blocked":
        return {"class": "blocked", "reason": row.get("diagnostic")}
    mark = signature(row)
    result = {"signature": mark}
    if rule := match(compiled, ident, row):
        return {**result, "class": rule["class"], "rule": rule["id"], "reason": rule.get("reason")}
    probe = row.get("clockProbe")
    if probe and probe["status"] == "passed":
        return {**result, "class": "clock", "reason": f"passes when started at {probe['clockStart']}"}
    if baseline is not None:
        if baseline["status"] == "passed":
            return {**result, "class": "regression", "reason": "passed in the baseline"}
        previous = (baseline.get("classification") or {}).get("signature") or signature(baseline)
        if baseline["status"] in FAILING and previous and previous["hash"] == mark["hash"]:
            return {**result, "class": "existing", "reason": "fails the same way in the baseline"}
    marks = {(item.get("signature") or signature(item))["hash"] for item in failures} | {mark["hash"]}
    if not failures:
        return {**result, "class": "unclassified", "reason": "one attempt; rerun to tell a flake from a defect"}
    if len(marks) == 1:
        return {**result, "class": "consistent", "reason": f"same failure in {len(failures) + 1} attempts"}
    return {**result, "class": "unstable", "reason": f"{len(marks)} different failures in {len(failures) + 1} attempts"}
