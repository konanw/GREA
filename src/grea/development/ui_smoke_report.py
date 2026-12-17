"""Read window journals and compare findings within the observed coverage."""

from collections import Counter
import json
from pathlib import Path
import re

from grea.contracts.ui_smoke import CONTRACT, IDENTIFIER
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json
from .qa_text_audit import check, compile_rules, parse_patterns

STATUSES = frozenset({
    "created", "self_closed", "callback_missing", "callback_failed", "timeout", "invoke_error",
    "baseline_window", "crashed", "process_timeout", "context_unavailable", "legacy_unopened",
})
LISTS = ("errors", "missing", "cleanupErrors", "emptyImagePaths", "texts")
INCOMPLETE = {"baseline_window", "crashed", "process_timeout", "context_unavailable"}
FINDINGS = frozenset((STATUSES - {"created", "baseline_window"}) |
                     {"errors", "missing", "cleanup", "white_blocks", "no_root", "snapshot_missing", "text"})


def record(path):
    if not path.exists():
        return None
    value = load(read(path, 16 * 1024**2))
    if not isinstance(value, dict):
        fail("UI_SMOKE_RECORD", path, "Expected a JSON object")
    return value


def window_id(value):
    return isinstance(value, str) and len(value) <= 256 and bool(re.fullmatch(IDENTIFIER, value))


def check_row(row, location):
    if not isinstance(row, dict) or not window_id(row.get("window")) or row.get("status") not in STATUSES:
        fail("UI_SMOKE_ROW", location, "Invalid window or status")
    for key in LISTS:
        value = row.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            fail("UI_SMOKE_ROW", location, f"{key} must be an array of strings")
    for key in ("created", "callbackReceived", "hasRoot", "baselineRestored"):
        if key in row and type(row[key]) is not bool:
            fail("UI_SMOKE_ROW", location, f"{key} must be a boolean")
    for key in ("images", "emptyImages"):
        if key in row and (type(row[key]) is not int or row[key] < 0):
            fail("UI_SMOKE_ROW", location, f"{key} must be nonnegative")
    if row.get("status") == "self_closed" and not row.get("closePhase"):
        fail("UI_SMOKE_ROW", location, "A self-close must have an observed phase")
    return row


def journal(root):
    plan = record(root / "plan.json")
    ids = plan.get("windows") if plan else []
    if (not isinstance(ids, list) or len(ids) > 10000 or not all(window_id(item) for item in ids)
            or len(ids) != len(set(ids))):
        fail("UI_SMOKE_PLAN", root, "Invalid or duplicate window IDs")
    rows = {}
    for path in sorted((root / "cases").glob("*.json")):
        if not re.fullmatch(r"[0-9]{5}", path.stem) or int(path.stem) >= len(ids):
            fail("UI_SMOKE_ROW", path, "Case is outside the window plan")
        row = check_row(record(path), path)
        if row["window"] != ids[int(path.stem)]:
            fail("UI_SMOKE_ROW", path, "Case identity does not match the window plan")
        if row.get("screenshot"):
            relative = f"cases/{path.stem}.png"
            if row["screenshot"] != relative or not safe(root / relative).is_file():
                fail("UI_SMOKE_ROW", path, "Screenshot must be a recorded case PNG")
        rows[row["window"]] = row
    return ids, rows


def _legacy(path):
    rows = {}
    for number, line in enumerate(read(path, 128 * 1024**2).splitlines(), 1):
        if not line.strip():
            continue
        old = load(line, max_nodes=100_000)
        location = f"{path}:{number}"
        if not isinstance(old, dict) or type(old.get("opened")) is not bool:
            fail("UI_SMOKE_ROW", location, "Expected a legacy window row with boolean opened")
        row = dict(old, status=("crashed" if old.get("crashed") else "invoke_error" if old.get("invokeError")
                                else "created" if old["opened"] else "legacy_unopened"))
        check_row(row, location)
        if row["window"] in rows:
            fail("UI_SMOKE_ROW", location, "Duplicate window")
        rows[row["window"]] = row
    return list(rows), rows, True


def text_issues(row, rules):
    """[{rule, text, path}] of the displayed texts a player should not see."""
    found = []
    for entry in row.get("texts", ()):
        path, _, text = entry.partition("|")
        if rule := check(text, rules):
            found.append(dict(rule=rule, text=text, path=path))
    return found


def summarize(ids, rows, *, legacy=False, rules=None):
    rules = rules or compile_rules()
    texts = {name: issues for name, row in rows.items() if (issues := text_issues(row, rules))}
    findings = {}
    coverage = {}
    status = Counter()
    for name, row in rows.items():
        state = row["status"]
        status[state] += 1
        flags = set()
        if state not in {"created", "baseline_window", "legacy_unopened"}:
            flags.add(state)
        if row.get("errors"):
            flags.add("errors")
        if row.get("missing"):
            flags.add("missing")
        if row.get("emptyImagePaths") or row.get("emptyImages"):
            flags.add("white_blocks")
        if name in texts:
            flags.add("text")
        if row.get("cleanupErrors") or row.get("baselineRestored") is False and state not in INCOMPLETE:
            flags.add("cleanup")
        if state == "created" and row.get("hasRoot") is False:
            flags.add("no_root")
        if state == "created" and not row.get("screenshot"):
            flags.add("snapshot_missing")
        # Only dimensions exercised in both rows can establish absence of an issue.
        known = set()
        if state not in INCOMPLETE:
            known.update({"errors", "missing"})
            if not legacy:
                known.update((STATUSES - INCOMPLETE - {"created", "legacy_unopened"}) | {"cleanup"})
            if state == "created":
                known.update({"white_blocks", "no_root", "snapshot_missing"})
                if "texts" in row:  # runs of an older driver did not record them
                    known.add("text")
        coverage[name] = sorted(known | flags)
        if flags:
            findings[name] = sorted(flags)
    return dict(contract=CONTRACT, legacy=legacy, planned=len(ids), observed=len(rows),
                unobserved=sorted(set(ids) - rows.keys()), counts=dict(sorted(status.items())),
                findings=findings, coverage=coverage, textIssues=texts,
                textsRead=sum(bool(entry.partition("|")[2].strip()) for row in rows.values() for entry in row.get("texts", ())),
                textsNotRecorded=sorted(name for name, row in rows.items() if "texts" not in row))


def compare(current, previous):
    def keys(doc, field):
        return {(name, issue) for name, issues in doc[field].items() for issue in issues}

    now, old = keys(current, "findings"), keys(previous, "findings")
    now_covered, old_covered = keys(current, "coverage"), keys(previous, "coverage")
    groups = {
        "new": (now - old) & old_covered,
        "persisting": now & old,
        "resolved": (old - now) & now_covered,
        "newlyObserved": (now - old) - old_covered,
        "notReobserved": (old - now) - now_covered,
    }
    return {key: [dict(window=name, finding=issue) for name, issue in sorted(values)]
            for key, values in groups.items()}


def _load_summary(path, rules=None):
    if path.is_dir():
        ids, rows = journal(path)
        return summarize(ids, rows, rules=rules), rows
    if path.suffix == ".jsonl":
        ids, rows, legacy = _legacy(path)
        return summarize(ids, rows, legacy=legacy), rows
    summary = record(path)
    if not summary or summary.get("contract") != CONTRACT:
        fail("UI_SMOKE_REPORT", path, "Expected a previous report.json")
    for field in ("findings", "coverage"):
        value = summary.get(field)
        if not isinstance(value, dict) or any(
            not window_id(name) or not isinstance(kinds, list)
            or any(not isinstance(kind, str) or kind not in FINDINGS for kind in kinds)
            for name, kinds in value.items()
        ):
            fail("UI_SMOKE_REPORT", path, f"Invalid {field}")
    return summary, {}


def report(input_path, baseline_path, output, *, patterns=(), ignore=()):
    rules = compile_rules(dict(patterns=parse_patterns(patterns), ignore=list(ignore)))
    current_path = safe(input_path)
    if not current_path.is_dir() and current_path.suffix != ".jsonl":
        fail("UI_SMOKE_REPORT", current_path, "Expected a run directory or a legacy windows.jsonl")
    current, rows = _load_summary(current_path, rules)
    previous_path = safe(baseline_path) if baseline_path else None
    previous = _load_summary(previous_path)[0] if previous_path else None
    stage = new_output(output, [current_path, *([previous_path] if previous_path else [])])
    result = dict(current, source=str(current_path), baseline=str(previous_path) if previous_path else None,
                  comparison=compare(current, previous) if previous is not None else None)
    write_json(stage / "report.json", result)
    observations = stage / "observations.jsonl"
    with observations.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows.values():
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    counts = ", ".join(f"{key}={value}" for key, value in current["counts"].items()) or "none"
    lines = ["# UI smoke", "", f"Reported {current['observed']} of {current['planned']} windows.", "", counts, "",
             f"Read {current['textsRead']} texts; {len(current['textsNotRecorded'])} windows recorded none.", ""]
    if current["unobserved"]:
        lines += [f"Never observed ({len(current['unobserved'])}): " + ", ".join(f"`{name}`" for name in current["unobserved"][:60]), ""]
    if result["comparison"] is not None:
        for group, items in result["comparison"].items():
            lines.extend([f"## {group} ({len(items)})", ""])
            lines.extend(f"- `{item['window']}` · `{item['finding']}`" for item in items)
            lines.append("")
    lines.extend(["## Findings", ""])
    lines.extend(f"- `{name}` · " + ", ".join(f"`{issue}`" for issue in issues)
                 for name, issues in sorted(current["findings"].items()))
    if current["textIssues"]:
        lines.extend(["", "## Texts a player should not see", ""])
        lines.extend(f"- `{name}` · {item['rule']} · {item['text'][:120]} (`{item['path']}`)"
                     for name, items in sorted(current["textIssues"].items()) for item in items)
    (stage / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    # Windows nobody observed are not windows without findings.
    status = "not_checked" if not current["observed"] else "partial" if current["unobserved"] else "ok"
    return dict(status=status, report=str(stage / "report.json"), markdown=str(stage / "report.md"),
                observations=str(observations), planned=current["planned"], observed=current["observed"],
                unobserved=len(current["unobserved"]), textsRead=current["textsRead"], findings=len(current["findings"]),
                comparison={key: len(value) for key, value in (result["comparison"] or {}).items()})
