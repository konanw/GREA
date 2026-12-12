"""Stage a pinned project adapter and correlate UI smoke results with gateway events."""

from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime, timedelta
import html
import os
from pathlib import Path, PurePosixPath

from jsonschema import Draft202012Validator

from grea.contracts.qa_smoke import documents
from grea.kernel.errors import fail
from grea.kernel.io import inside, load, new_output, read, safe, sha, write_json
from .play_probe import TARGETS


def _pinned(path, expected, limit):
    if not path.is_file():
        fail("SMOKE_INPUT", path, "Expected an existing file")
    raw = read(path, max_bytes=limit)
    if sha(raw) != expected:
        fail("SMOKE_INPUT_DRIFT", path, "File SHA256 differs from the expected hash")
    return raw


def _manifest(path, expected, name):
    path = safe(path)
    doc = load(_pinned(path, expected, 256 * 1024))
    error = next(Draft202012Validator(documents()[name]).iter_errors(doc), None)
    if error:
        fail("SMOKE_MANIFEST", path, error.message)
    return path, doc


def _adapter_path(value):
    relative = PurePosixPath(value)
    if (relative.as_posix() != value or relative.is_absolute() or ".." in relative.parts
            or len(relative.parts) < 2 or relative.suffix != ".cs" or "\\" in value):
        fail("SMOKE_ADAPTER", value, "Expected an extension-relative C# path")
    matches = set()
    for entry in filter(None, os.environ.get("GREA_CODE_EXTENSIONS", "").split(os.pathsep)):
        root = Path(entry)
        if not root.is_absolute() or not root.is_dir():
            fail("SMOKE_EXTENSION_ROOT", entry, "GREA_CODE_EXTENSIONS requires existing absolute directories")
        path = inside(safe(root), value)
        if path.is_file():
            matches.add(path)
    if len(matches) != 1:
        fail("SMOKE_ADAPTER", value, "Expected one match in GREA_CODE_EXTENSIONS")
    return matches.pop()


def prepare(manifest_path, expected, output):
    path, doc = _manifest(manifest_path, expected, "qa-smoke-prepare.schema.json")
    adapter = _adapter_path(doc["adapter"]["path"])
    source = _pinned(adapter, doc["adapter"]["sha256"], 1024 * 1024)
    try:
        if not source.decode("utf-8-sig").strip():
            fail("SMOKE_ADAPTER", adapter, "Adapter must contain C# source")
    except UnicodeDecodeError:
        fail("SMOKE_ADAPTER", adapter, "Adapter must be UTF-8 C# source")
    files = {name: read(TARGETS / name) for name in ("GreaDevelopmentSmoke.cs", "GreaDevelopmentPlayInput.cs")}
    files["ProjectSmokeAdapter.cs"] = source
    stage = new_output(output, [path, adapter])
    for name, raw in files.items():
        (stage / name).write_bytes(raw)
    receipt = dict(status="ok", contract="grea-qa-smoke-template/1", manifestSha256=expected,
                   adapter=str(adapter), directory=str(stage), files={name: sha(raw) for name, raw in files.items()},
                   report=str(stage / "smoke-template.json"))
    write_json(stage / "smoke-template.json", receipt)
    return receipt


def _source(manifest, reference):
    path = safe(manifest.parent / reference["path"])
    return path, _pinned(path, reference["sha256"], 64 * 1024**2)


def _jsonl(path, raw):
    for number, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        location = f"{path}:{number}"
        try:
            row = load(line, max_nodes=25_000, max_depth=24)
        except (ValueError, UnicodeError) as error:
            fail("SMOKE_JSONL", location, str(error))
        if not isinstance(row, dict):
            fail("SMOKE_JSONL", location, "Expected a JSON object")
        yield location, row


def timestamp(value, location):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.utcoffset() is not None:
            return parsed
    except (AttributeError, ValueError, OverflowError):
        pass
    fail("SMOKE_TIMESTAMP", location, "Expected an ISO 8601 timestamp with UTC offset")


def _strings(value, location):
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        fail("SMOKE_RESULT", location, "Expected an array of strings")
    return value


def _result_row(row, form, location):
    if form == "grea-smoke-v1":
        case, kind, status = (row.get(key) for key in ("id", "kind", "status"))
    else:
        kind = "button" if form == "entries-v1" else "window"
        case = row.get(kind)
        status = "crashed" if row.get("crashed") else "skipped" if row.get("skipped") else "observed"
    if (not isinstance(case, str) or not case or kind not in ("button", "window")
            or status not in ("observed", "crashed", "skipped", "failed")):
        fail("SMOKE_RESULT", location, "Expected a case identity, kind and supported status")
    opened = row.get("opened", [])
    if form == "windows-v1":
        if type(opened) is not bool:
            fail("SMOKE_RESULT", location, "Expected a window open result")
        opened = [case] if opened else []
    if status == "observed" and not {"opened", "errors", "missing"} <= row.keys():
        fail("SMOKE_RESULT", location, "Observed cases require opened, errors and missing")
    reason = row.get("reason") or row.get("skipped") or row.get("invokeError") or ""
    if not isinstance(reason, str):
        fail("SMOKE_RESULT", location, "Expected a textual reason")
    times = row.get("startUtc"), row.get("endUtc")
    if times[1] is None and (status != "observed" or form == "windows-v1"):
        if times[0] is not None:
            timestamp(times[0], location)
        bounds = None
    else:
        bounds = tuple(timestamp(value, location) for value in times)
        if bounds[0] > bounds[1]:
            fail("SMOKE_TIMESTAMP", location, "Start time is after end time")
    result = dict(id=case, kind=kind, status=status, reason=reason, startUtc=times[0], endUtc=times[1],
                  opened=_strings(opened, location), errors=_strings(row.get("errors", []), location),
                  missing=_strings(row.get("missing", []), location))
    if "emptyImagePaths" in row:
        result["emptyImagePaths"] = _strings(row["emptyImagePaths"], location)
    for key in ("images", "emptyImages"):
        if key in row:
            if type(row[key]) is not int or row[key] < 0:
                fail("SMOKE_RESULT", location, f"{key} must be a nonnegative integer")
            result[key] = row[key]
    return result, bounds


def _command_order(value):
    return (isinstance(value, str), value)


class Gateway:
    def __init__(self, rows, ignored):
        events = []
        self.ignored = 0
        for location, row in rows:
            event = row.get("event")
            if not isinstance(event, str) or not event:
                fail("SMOKE_GATEWAY", location, "Expected a gateway event name")
            if event not in ("recv", "unserved"):
                continue
            command = row.get("cmd")
            if type(command) is not int and (not isinstance(command, str) or not command):
                fail("SMOKE_GATEWAY", location, "Expected a numeric or named command")
            at = timestamp(row.get("time"), location)
            if command in ignored:
                self.ignored += 1
            else:
                events.append((at, event, command))
        self.events = sorted(events, key=lambda row: row[0])
        self.times = [row[0] for row in self.events]

    def correlate(self, bounds, tail):
        first = bisect_left(self.times, bounds[0])
        last = bisect_right(self.times, bounds[1] + tail)
        groups = {"recv": set(), "unserved": set()}
        for _, event, command in self.events[first:last]:
            groups[event].add(command)
        return [sorted(groups[event], key=_command_order) for event in ("recv", "unserved")]


def _text(value):
    return html.escape(str(value).replace("\r", " ").replace("\n", " ")).replace("|", "&#124;").replace("`", "&#96;")


def _markdown(summary, rows, has_gateway):
    lines = [
        "# UI smoke report", "",
        f"- Cases: {summary['cases']}",
        f"- With client errors: {summary['withClientErrors']}",
        f"- No observed effect: {summary['noVisibleEffect'] if has_gateway else 'not assessed'}",
        f"- Windows that did not open: {summary['windowsNotOpened']}",
        f"- Cases with empty images: {summary['withEmptyImages']}",
        f"- Cases with missing resources: {summary['withMissingResources']}",
        f"- Unserved request commands: {_text(summary['unservedCommands'])}", "",
        "| Case | Status | Opened | Requests | Unserved | Errors | Missing |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        fields = [row["id"], row["status"] + (f" ({row['reason']})" if row["reason"] else ""),
                  ", ".join(row["opened"]) or "—",
                  *("—" if row[key] is None else str(row[key]) for key in ("requests", "unserved")),
                  len(row["errors"]), len(row["missing"])]
        lines.append("| " + " | ".join(map(_text, fields)) + " |")
        if row["errors"]:
            lines.append("| | First error | " + _text(row["errors"][0][:140]) + " | | | | |")
    return "\n".join(lines) + "\n"


def report(manifest_path, expected, output):
    path, doc = _manifest(manifest_path, expected, "qa-smoke-report.schema.json")
    results_path, results_raw = _source(path, doc["results"])
    inputs = dict(manifest=path, results=results_path)
    gateway = None
    if "gateway" in doc:
        gateway_path, raw = _source(path, doc["gateway"])
        inputs["gateway"] = gateway_path
        gateway = Gateway(_jsonl(gateway_path, raw), set(doc.get("ignoreCommands", [])))

    tail = timedelta(seconds=doc.get("tailSeconds", 0))
    rows, unserved = [], Counter()
    for location, raw in _jsonl(results_path, results_raw):
        row, bounds = _result_row(raw, doc["results"]["format"], location)
        requests, gaps = gateway.correlate(bounds, tail) if gateway is not None and bounds else (None, None)
        unserved.update(gaps or ())
        rows.append(dict(row, requests=requests, unserved=gaps))
    if not rows:
        fail("SMOKE_RESULT", results_path, "Expected at least one case")
    counts = Counter(row["status"] for row in rows)
    summary = dict(
        cases=len(rows), statuses=dict(sorted(counts.items())), withClientErrors=sum(bool(r["errors"]) for r in rows),
        withMissingResources=sum(bool(r["missing"]) for r in rows), emptyImages=sum(r.get("emptyImages", 0) for r in rows),
        withEmptyImages=sum(r.get("emptyImages", 0) > 0 for r in rows),
        windowsNotOpened=sum(r["kind"] == "window" and not r["opened"] for r in rows),
        noVisibleEffect=sum(r["kind"] == "button" and r["status"] == "observed" and r["requests"] == []
                            and not r["opened"] and not r["errors"] for r in rows),
        correlatedCases=sum(r["requests"] is not None for r in rows),
        unservedCommands=[dict(command=cmd, cases=count) for cmd, count in unserved.most_common()],
    )
    stage = new_output(output, inputs.values())
    receipt = dict(status="ok", contract="grea-qa-smoke-report/1", manifestSha256=expected,
                   inputs={key: str(value) for key, value in inputs.items()},
                   inputSha256={key: doc[key]["sha256"] for key in inputs if key != "manifest"},
                   tailSeconds=tail.total_seconds(), ignoredEvents=None if gateway is None else gateway.ignored,
                   summary=summary, report=str(stage / "smoke-report.md"), data=str(stage / "smoke-report.json"))
    write_json(stage / "smoke-report.json", dict(receipt, cases=rows))
    (stage / "smoke-report.md").write_text(_markdown(summary, rows, gateway is not None), encoding="utf-8", newline="\n")
    return receipt
