"""Merge QA results into one report: outcomes, failure classes, and what the passing runs actually covered.

Inputs are recognised by their contract: progression suite results, step or autoplay results and UI smoke reports.
Only passing evidence counts as coverage: a window a failed case tried to open is not covered by it.
"""

from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator

from grea.contracts.qa_progression import RESULT_CONTRACT as SUITE
from grea.contracts.qa_report import CONTRACT, GROUPS, INVENTORY, INVENTORY_CONTRACT
from grea.contracts.qa_steps import AUTOPLAY_RESULT_CONTRACT as AUTOPLAY, RESULT_CONTRACT as STEPS, WALK_CONTRACT as WALK
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json
from . import qa_conclusions, qa_walk
from .qa_progression_triage import classify
from .qa_text_audit import coverage, coverage_lines, group, markdown
from .ui_smoke_report import CONTRACT as WINDOWS

STATUSES = ("passed", "failed", "blocked", "timeout", "error", "observed")
_ROOT_KEYS = ("root", "observe", "waitClickRoot")
_LISTED = 60
_AUTOPLAY = re.compile(r"GREA-STEPS \S+ .* autoplay (rule|unknown-window) (\S+)")


def _json(path):
    try:
        return load(read(path, 256 * 1024 * 1024))
    except (OSError, ValueError) as error:
        fail("QA_REPORT_INPUT", str(path), f"Unreadable JSON: {error}")


def _roots(document):
    """Window roots a scenario file drives or observes, including its cases and autoplay rules."""
    found = set()
    for step in document.get("steps") or ():
        found.update(str(step[key]) for key in _ROOT_KEYS if isinstance(step, dict) and step.get(key))
    for case in document.get("cases") or ():
        if isinstance(case, dict):
            found |= _roots(case)
    return found


def _autoplay_windows(document, run):
    """Windows an autoplay scene really dealt with: roots of the rules that fired, and unknown windows it closed."""
    log = Path(run) / "player.log" if run else None
    if log is None or not log.is_file():
        return set()
    fired, closed = set(), set()
    with log.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if found := _AUTOPLAY.search(line):
                (fired if found[1] == "rule" else closed).add(found[2])
    roots = set(closed)
    for rule in document["autoplay"].get("rules") or ():
        if rule.get("id") in fired:
            named = (rule.get("when") or {}).get("root") or ()
            roots.update([named] if isinstance(named, str) else named)
            if (rule.get("do") or {}).get("root"):
                roots.add(rule["do"]["root"])
    return roots


def _scenario_windows(scene, cache):
    path = str(scene["scenario"])
    if path not in cache:
        try:
            document = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            document = {}
        cache[path] = document if isinstance(document, dict) else {}
    document = cache[path]
    if isinstance(document.get("autoplay"), dict):
        return _autoplay_windows(document, scene.get("runDir"))
    if journal := (scene.get("walk") or {}).get("journal"):
        return qa_walk.windows(qa_walk.rows(journal)) if Path(journal).is_file() else set()
    return _roots(document)


def _commands(gateway):
    """Commands with a served result in one gateway trace: {cmd: {"ok": n, "refused": n}}."""
    counts = defaultdict(Counter)
    if not gateway or not Path(gateway).is_file():
        return counts
    with Path(gateway).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if '"event"' not in line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("event") == "result" and type(event.get("cmd")) is int:
                counts[str(event["cmd"])]["ok" if event.get("ret") == 0 else "refused"] += 1
    return counts


def _suite(path, document, cover):
    tags = {}
    manifest = document.get("manifest")
    if manifest and Path(manifest).is_file():
        tags = {case["id"]: case.get("tags", []) for case in _json(manifest).get("cases", ())}
    cache, rows = {}, []
    for row in document["cases"]:
        found = row.get("classification") or classify(row["id"], row, row.get("reruns", ()), None, [])
        first = (row.get("reruns") or [row])[0]
        rows.append(dict(id=row["id"], kind="case", status=row["status"], **{"class": found["class"]},
                         reason=found.get("reason"), durationSeconds=row.get("durationSeconds"), evidence=row.get("runDir"),
                         detail=None if found["class"] == "passed" else
                         ((found.get("signature") or {}).get("text") or first.get("diagnostic")),
                         clockStart=row.get("clockStart"), tags=tags.get(row["id"], [])))
        if issues := [*row.get("textIssues", ()), *(row.get("cold") or {}).get("textIssues", ())]:
            rows[-1]["textIssues"] = issues
        if walk := row.get("walk"):
            rows[-1]["walk"] = walk
        if row["status"] != "passed":
            lost = [dict(battle, file=f"{scene['runDir']}/{battle['file']}") for scene in (row, row.get("cold") or {}) for battle in (scene.get("battles") or {}).get("notWon", ())]
            if lost:
                rows[-1]["battles"] = lost
        for tag in tags.get(row["id"], ()):
            cover["tags"][tag]["passed" if row["status"] == "passed" else "failed"] += 1
        if row["status"] != "passed":
            continue
        for scene in (row, row.get("cold") or {}):
            for name in _scenario_windows(scene, cache) if scene.get("scenario") else ():
                cover["windows"][name]["passed"] += 1
            for command, count in _commands(scene.get("gateway")).items():
                cover["commands"][command].update(count)
                cover["commands"][command]["passed"] += 1
    return rows


def _windows(path, document, cover):
    rows = []
    findings = document.get("findings", {})
    for name in document.get("coverage", {}):
        issues = findings.get(name, [])
        rows.append(dict(id=name, kind="window", status="observed", **{"class": "passed" if not issues else "unclassified"},
                         reason=", ".join(issues) or None, durationSeconds=None, evidence=str(path), detail=None, tags=[]))
        if not issues:
            cover["windows"][name]["passed"] += 1
    return rows


def _scene(path, document, cover):
    """A step or autoplay result written by the Player itself (GREA_STEPS_RESULT)."""
    status = document.get("status")
    passed = status == "passed"
    detail = document.get("detail")
    return [dict(id=document.get("scenario") or path.stem, kind="scenario",
                 status="passed" if passed else {"stalled": "blocked", "stuck": "failed", "invalid": "error"}.get(status, status
                        if status in STATUSES else "error"),
                 **{"class": "passed" if passed else "unclassified"}, reason=None if passed else status, durationSeconds=None,
                 evidence=str(path), detail=None if passed else detail, records=document.get("records"), tags=[])]


def _walk(path, document, cover):
    """The journal of a walk the project ran by itself, without a suite."""
    verdict = qa_walk.judge(document["events"])
    passed = verdict["status"] == "passed"
    for name in qa_walk.windows(document["events"]) if passed else ():
        cover["windows"][name]["passed"] += 1
    return [dict(id=document["events"][0].get("scenario") or path.stem, kind="walk", status=verdict["status"],
                 **{"class": "passed" if passed else "unclassified"}, reason=None if passed else f"{len(verdict['findings'])} findings",
                 durationSeconds=verdict["seconds"], evidence=str(path), detail=None if passed else verdict["findings"][0]["text"], tags=[],
                 walk=dict(verdict, journal=str(path), page=None))]


_READERS = {SUITE: ("suite", _suite), WINDOWS: ("windows", _windows), STEPS: ("steps", _scene), AUTOPLAY: ("autoplay", _scene), WALK: ("walk", _walk)}


def _inventory(path):
    if path is None:
        return {}
    document = _json(safe(path))
    error = next(Draft202012Validator(INVENTORY).iter_errors(document), None)
    if error:
        fail("QA_REPORT_INVENTORY", f"{path}{error.json_path}", error.message)
    groups = {}
    for name, items in document["groups"].items():
        rows, names = [], {}
        for item in items:
            item = {"id": item} if isinstance(item, str) else item
            for label in (item["id"], *item.get("aliases", ())):
                if label in names:
                    fail("QA_REPORT_INVENTORY", str(path), f"{name} names {label} twice")
                names[label] = item["id"]
            rows.append(item)
        groups[name] = (rows, names)
    return groups


def _coverage(cover, inventory):
    result = {}
    for group in GROUPS:
        counted = cover[group]
        rows, names = inventory.get(group, ([], {}))
        hits = Counter()
        unlisted = {}
        for name, count in counted.items():
            if names and name not in names:
                unlisted[name] = count["passed"]
            elif names:
                hits[names[name]] += count["passed"]
        entry = dict(exercised=sum(count["passed"] > 0 for count in counted.values()))
        if group == "commands":
            entry["onlyRefused"] = sorted((name for name, count in counted.items() if not count["ok"]), key=int)
        if rows:
            wanted = [row for row in rows if not row.get("excluded")]
            missing = [row for row in wanted if not hits[row["id"]]]
            entry.update(listed=len(wanted), covered=len(wanted) - len(missing),
                         percent=round(100 * (len(wanted) - len(missing)) / len(wanted), 1) if wanted else None,
                         excluded=[dict(id=row["id"], reason=row["excluded"]) for row in rows if row.get("excluded")],
                         missing=[dict(id=row["id"], label=row.get("label")) for row in missing],
                         unlisted=sorted(unlisted))
        else:
            entry["items"] = {name: count["passed"] for name, count in sorted(counted.items())}
        result[group] = entry
    result["tags"]["outcomes"] = {tag: dict(count) for tag, count in sorted(cover["tags"].items())}
    return result


def _compare(now, before):
    def index(report):
        return {(row["source"], row["kind"], row["id"]): row for row in report["rows"]}

    current, previous = index(now), index(before)
    good = {"passed", "observed"}
    changes = {"broken": [], "fixed": [], "added": [], "removed": []}
    for key, row in current.items():
        old = previous.get(key)
        if old is None:
            changes["added"].append(row["id"])
        elif row["class"] != "passed" and old["class"] == "passed":
            changes["broken"].append(row["id"])
        elif row["status"] in good and row["class"] == "passed" and old["class"] != "passed":
            changes["fixed"].append(row["id"])
    changes["removed"] = sorted(key[2] for key in previous.keys() - current.keys())
    shifts = {}
    for group in GROUPS:
        one, two = before["coverage"].get(group, {}), now["coverage"].get(group, {})
        shifts[group] = {"exercised": [one.get("exercised"), two.get("exercised")],
                         **({"percent": [one.get("percent"), two.get("percent")]} if "percent" in two else {}),
                         "lost": sorted({row["id"] for row in two.get("missing", ())} - {row["id"] for row in one.get("missing", ())})
                         if one.get("missing") is not None and two.get("missing") is not None else []}
    return {**{key: sorted(value) for key, value in changes.items()}, "coverage": shifts}


def _cell(text, limit=160):
    return str(text if text not in (None, "") else "—").replace("|", "\\|").replace("\n", " ")[:limit]


def _markdown(report, folder):
    total = Counter(row["status"] for row in report["rows"])
    lines = ["# QA report", "", f"**{report['status']}** · " + " · ".join(f"{key} {total[key]}" for key in STATUSES if total[key]), "",
             "| Source | Kind | Rows | Executed | Passed |", "| --- | --- | ---: | ---: | ---: |"]
    for source in report["sources"]:
        lines.append(f"| {_cell(source['path'])} | {source['kind']} | {source['rows']} | {source.get('executed', '—')} | {source['passed']} |")
    for source in report["sources"]:
        if source.get("unobserved"):
            lines += ["", f"{len(source['unobserved'])} planned windows of {_cell(source['path'])} were never observed: "
                      + ", ".join(f"`{_cell(name)}`" for name in source["unobserved"][:_LISTED])]
    attention = [row for row in report["rows"] if row["class"] != "passed"]
    if attention:
        lines += ["", "## Needs attention", "", " · ".join(f"{name} {count}" for name, count in report["classes"].items() if name != "passed"),
                  "", "| Id | Class | Reason | Detail |", "| --- | --- | --- | --- |"]
        lines += [f"| `{_cell(row['id'])}` | {row['class']} | {_cell(row['reason'])} | {_cell(row['detail'], 240)} |" for row in attention]
    if report["conclusions"]:
        lines += qa_conclusions.lines(report["conclusions"], _cell)
    if battles := [(row["id"], battle) for row in report["rows"] for battle in row.get("battles", ())]:
        lines += ["", f"## Battles not won in failed cases ({len(battles)})", "", "Repeat one with `grea qa battle-replay --record FILE`: the same course means the rules, not chance, decided it.", "",
                  "| Case | Level | Outcome | Seed | Record |", "| --- | --- | --- | --- | --- |"]
        lines += [f"| `{_cell(ident)}` | {_cell(battle['level'])} | {battle['outcome']} after {battle['seconds']:g} s | `{battle['seed']}` | {_cell(battle['file'], 300)} |" for ident, battle in battles[:_LISTED]]
    for row in report["rows"]:
        journal = (row.get("walk") or {}).get("journal")
        if journal and Path(journal).is_file():
            lines += ["", *qa_walk.lines(qa_walk.rows(journal), row["walk"], folder, "## Walk:", row["id"])]
    if report["textAudit"]:
        lines += ["", *coverage_lines(report["textAudit"])]
    if report["textIssues"]:
        lines += ["", f"## Texts a player should not see ({len(report['textIssues'])})", "", *markdown(report["textIssues"], _LISTED)]
    lines += ["", "## Coverage", "", "| Group | Exercised by passing runs | Of inventory |", "| --- | ---: | ---: |"]
    for group in GROUPS:
        entry = report["coverage"][group]
        share = f"{entry['covered']}/{entry['listed']} ({entry['percent']}%)" if "listed" in entry else "no inventory"
        lines.append(f"| {group} | {entry['exercised']} | {share} |")
    for group in GROUPS:
        entry = report["coverage"][group]
        if entry.get("missing"):
            shown = [f"`{row['id']}`" + (f" {row['label']}" if row.get("label") else "") for row in entry["missing"][:_LISTED]]
            more = len(entry["missing"]) - len(shown)
            lines += ["", f"### {group} not covered ({len(entry['missing'])})", "", "、".join(shown) + (f" … and {more} more" if more > 0 else "")]
        if entry.get("onlyRefused"):
            lines += ["", f"Commands that only ever returned an error: {', '.join(entry['onlyRefused'][:_LISTED])}"]
    if compared := report.get("comparison"):
        lines += ["", "## Since the previous report", ""]
        lines += [f"- {key}: " + (", ".join(f"`{item}`" for item in compared[key][:_LISTED]) or "none") for key in ("broken", "fixed", "added", "removed")]
        for group, shift in compared["coverage"].items():
            one, two = shift.get("percent", shift["exercised"])
            unit = "%" if "percent" in shift else ""
            lines.append(f"- {group}: {one}{unit} → {two}{unit}" + (f"; no longer covered: {', '.join(shift['lost'][:_LISTED])}" if shift["lost"] else ""))
    slow = sorted((row for row in report["rows"] if row.get("durationSeconds")), key=lambda row: -row["durationSeconds"])[:10]
    if slow:
        lines += ["", "## Slowest", "", "| Id | Time (s) |", "| --- | ---: |"]
        lines += [f"| `{_cell(row['id'])}` | {row['durationSeconds']:.0f} |" for row in slow]
    return "\n".join(lines) + "\n"


def report(inputs, out, inventory_path=None, previous_path=None, conclusions_path=None, days=qa_conclusions.DAYS):
    if days < 1:
        fail("QA_REPORT_DAYS", days, "Expected at least one day")
    cover = {group: defaultdict(Counter) for group in GROUPS}
    sources, rows, suites = [], [], []
    for item in inputs:
        path = safe(item)
        if path.is_dir():
            named = [path / name for name in ("results.json", "report.json", "result.json", qa_walk.JOURNAL) if (path / name).is_file()]
            if not named:
                fail("QA_REPORT_INPUT", str(path), "Expected a result file, or a directory with results.json or report.json")
            path = named[0]
        document = dict(contract=WALK, events=qa_walk.rows(path)) if path.suffix == ".jsonl" else _json(path)
        contract = document.get("contract") if isinstance(document, dict) else None
        if contract not in _READERS:
            fail("QA_REPORT_INPUT", str(path), f"Unsupported result contract {contract!r}; expected one of {', '.join(sorted(_READERS))}")
        if document.get("status") == "unfinished":  # Its cases say nothing about those that were still to come.
            fail("QA_REPORT_INPUT", str(path), "The suite was ended before it finished; continue it with --baseline")
        kind, reader = _READERS[contract]
        found = reader(path, document, cover)
        source = len(sources)
        sources.append(dict(path=str(path), kind=kind, contract=contract, rows=len(found),
                            passed=sum(row["class"] == "passed" for row in found)))
        if isinstance(document.get("reached"), dict):
            sources[-1]["executed"] = document["reached"]["executed"]
        if contract == WINDOWS and document.get("unobserved"):
            sources[-1]["unobserved"] = document["unobserved"]
        suites.extend(document["cases"] if contract == SUITE else ())
        rows.extend(dict(row, source=source) for row in found)
    inventory = _inventory(inventory_path)
    previous = None
    if previous_path:
        previous = _json(safe(previous_path))
        if not isinstance(previous, dict) or previous.get("contract") != CONTRACT:
            fail("QA_REPORT_PREVIOUS", str(previous_path), "Expected an earlier qa report (report.json)")
    classes = Counter(row["class"] for row in rows)
    good = all(row["status"] in ("passed", "observed") for row in rows)
    result = dict(contract=CONTRACT, status="not_checked" if not rows else "passed" if good else "failed",
                  sources=sources, classes=dict(classes.most_common()), coverage=_coverage(cover, inventory),
                  inventory=str(inventory_path) if inventory_path else None,
                  textIssues=group({row["id"]: row["textIssues"] for row in rows if row.get("textIssues")}),
                  textAudit=coverage(suites) if suites else None,
                  conclusions=qa_conclusions.section(conclusions_path, suites, days) if conclusions_path else None, rows=rows)
    if previous is not None:
        # Sources are matched by position, so the same inputs must be given in the same order.
        result["comparison"] = _compare(result, previous)
    stage = new_output(out, [Path(item) for item in inputs] + [Path(p) for p in (inventory_path, previous_path, conclusions_path) if p])
    write_json(stage / "report.json", result)
    (stage / "report.md").write_text(_markdown(result, stage), encoding="utf-8", newline="\n")
    shares = {group: {key: result["coverage"][group].get(key) for key in ("exercised", "covered", "listed", "percent")
                      if key in result["coverage"][group]} for group in GROUPS}
    return dict(status="ok" if rows else "not_checked", outcome=result["status"], report=str(stage / "report.json"), markdown=str(stage / "report.md"),
                rows=len(rows), passed=sum(row["class"] == "passed" for row in rows), classes=result["classes"],
                **(dict(falseAlarms=sum(row["false-alarm"] for row in result["conclusions"]["cases"].values()),
                        withoutConclusion=result["conclusions"]["open"]) if result["conclusions"] else {}), textIssues=len(result["textIssues"]),
                textAudit=result["textAudit"] and result["textAudit"]["status"], coverage=shares)
