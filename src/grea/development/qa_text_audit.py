"""Find text a player should never see: raw text IDs, unfilled placeholders and program values.

A suite can pass while a title reads `1038900017`, because no assertion looks at it. The step runner already logs what
each step shows, so the audit reads Player logs and also works on runs made earlier. A project adds its own patterns,
such as the message its text table returns for a missing ID, and ignores texts that only look wrong.

A log without such lines proves nothing. The audit counts the texts it read, names the scenes that had none, and calls a
run clean only when every scene was read."""
from collections import defaultdict
from pathlib import Path
import re

from grea.contracts.qa_progression import RESULT_CONTRACT
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json

CONTRACT = "grea-qa-text-audit/1"
MARKUP = re.compile(r"</?[A-Za-z]+(?:=[^>]*)?>")
SHOWN = re.compile(r"^GREA-STEPS \S+ .*? (?:observe root=(?P<root>\S+)|(?P<screen>screen)) text=(?P<text>.*)$")
# Why a scene counts as not checked, and what would make it checkable.
NO_LINES, NO_TEXT, NOT_RUN, NOT_COUNTED = "no-text-lines", "windows-without-text", "not-run", "not-counted"
NEEDS = ("Texts come from the step runner's lines in player.log: `GREA-STEPS ... observe root=... text=...`, and `screen text=...` "
         "with GREA_STEPS_SCREEN_TEXT=1, which runner.textAudit sets. Host-driven and autoplay scenes write none. Run those cases "
         "as step scenarios, or check their windows with `qa ui-smoke-run` and `qa ui-smoke-report`.")
DONE = re.compile(r"^GREA-STEPS \S+ .*? step=(\d+) root=")
# Each pattern must match the whole text (raw-id) or any part of it.
RULES = (
    ("raw-id", r"^\d{8,10}$"),
    ("placeholder", r"\{\d+\}"),
    ("program-value", r"^(?:NaN|-?Infinity|null|undefined)$|�|\bSystem\.[A-Z]\w+"),
)


def compile_rules(config=None):
    """(rules, ignored) from {"patterns": [{"id", "pattern"}], "ignore": [pattern]}."""
    config = config or {}
    named = [*RULES, *((row["id"], row["pattern"]) for row in config.get("patterns", ()))]
    if len({name for name, _ in named}) != len(named):
        raise ValueError("Text audit pattern IDs must be unique and must not reuse " + ", ".join(name for name, _ in RULES))
    try:
        return [(name, re.compile(pattern)) for name, pattern in named], [re.compile(p) for p in config.get("ignore", ())]
    except re.error as error:
        raise ValueError(f"Invalid text audit pattern: {error}") from error


def parse_patterns(values):
    """[{id, pattern}] from command-line "ID=REGEX" values."""
    rows = [value.partition("=") for value in values]
    if any(not name or not pattern for name, _, pattern in rows):
        raise ValueError("A text pattern is written ID=REGEX")
    return [dict(id=name, pattern=pattern) for name, _, pattern in rows]


def check(text, compiled):
    """ID of the first rule a displayed text breaks, or None."""
    rules, ignored = compiled
    text = MARKUP.sub("", text).strip()
    if not text or any(pattern.search(text) for pattern in ignored):
        return None
    return next((name for name, pattern in rules if pattern.search(text)), None)


def read_log(path, compiled):
    """(issues, texts read, why none was read) of one player.log. An issue is {rule, text, root, step}, each text once
    per root; step is the first step that showed it."""
    found, step, texts, lines = {}, 0, 0, 0
    if not Path(path).is_file():
        return [], 0, NO_LINES
    with Path(path).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if not line.startswith("GREA-STEPS"):
                continue
            if shown := SHOWN.match(line.rstrip("\n")):
                root = shown["root"] or "screen"
                lines += 1
                for text in shown["text"].split("|"):
                    texts += bool(text.strip())
                    if (rule := check(text, compiled)) and (root, text) not in found:
                        found[root, text] = dict(rule=rule, text=MARKUP.sub("", text).strip()[:200], root=root, step=step)
            elif done := DONE.match(line):
                step = int(done[1]) + 1
    # A text seen in its window needs no second entry for the whole screen.
    inside = {row["text"] for (root, _), row in found.items() if root != "screen"}
    issues = [row for (root, _), row in found.items() if root != "screen" or row["text"] not in inside]
    return issues, texts, None if texts else NO_TEXT if lines else NO_LINES


def audit_log(path, compiled):
    """The issues of one player.log."""
    return read_log(path, compiled)[0]


def verdict(issues, texts, unread):
    """issues, not_checked (no text was read), partly_checked (some scenes had none) or clean."""
    return "issues" if issues else "not_checked" if not texts else "partly_checked" if unread else "clean"


def coverage(rows):
    """What the audit of a suite run read, from the result rows: {status, textsRead, casesChecked, casesTotal, notChecked}."""
    texts, checked, unread, issues = 0, 0, [], False
    for row in rows:
        scenes = [("main", row)] + ([("cold", row["cold"])] if row.get("cold") else [])
        counts = [scene.get("textsRead", 0) for _, scene in scenes]
        texts, checked = texts + sum(counts), checked + any(counts)
        issues = issues or any(scene.get("textIssues") for _, scene in scenes)
        for (phase, scene), count in zip(scenes, counts):
            if not count:
                reason = NOT_RUN if not row.get("runDir") else scene.get("textsMissing", NOT_COUNTED)
                unread.append(dict(case=row["id"], phase=phase, reason=reason))
    return dict(status=verdict(issues, texts, unread), textsRead=texts, casesChecked=checked, casesTotal=len(rows),
                notChecked=unread, **(dict(needs=NEEDS) if unread else {}))


def coverage_lines(found, limit=20):
    """The same for a readable report."""
    lines = [f"Text audit: {found['status']}. Read {found['textsRead']} texts in {found['casesChecked']} of {found['casesTotal']} cases."]
    if (unread := found["notChecked"]) and all(row["reason"] == NOT_COUNTED for row in unread):
        lines += ["", "These results do not record what was read; run `qa text-audit` on them, or the suite with runner.textAudit."]
    elif unread:
        names = ", ".join(f"`{row['case']}`{' (cold)' if row['phase'] == 'cold' else ''} {row['reason']}" for row in unread[:limit])
        more = f" and {len(unread) - limit} more" if len(unread) > limit else ""
        lines += ["", f"Not checked ({len(unread)}): {names}{more}.", "", found["needs"]]
    return lines


def group(cases):
    """One row per distinct problem from {case: issues}, most widespread first."""
    merged = defaultdict(lambda: dict(roots=set(), cases=set()))
    for case, issues in cases.items():
        for row in issues:
            entry = merged[row["rule"], row["text"]]
            entry["roots"].add(row["root"])
            entry["cases"].add(case)
    rows = [dict(rule=rule, text=text, roots=sorted(entry["roots"]), cases=sorted(entry["cases"]))
            for (rule, text), entry in merged.items()]
    return sorted(rows, key=lambda row: (row["rule"], -len(row["cases"]), row["text"]))


def markdown(rows, limit=200):
    lines = ["| Rule | Text | Shown in | Cases |", "| --- | --- | --- | --- |"]
    for row in rows[:limit]:
        more = f" +{len(row['cases']) - 2}" if len(row["cases"]) > 2 else ""
        text = row["text"].replace("|", "\\|")[:120]
        lines.append(f"| {row['rule']} | {text} | {', '.join(row['roots'][:2])} | {', '.join(row['cases'][:2])}{more} |")
    return lines + ([f"", f"{len(rows) - limit} more in the JSON report."] if len(rows) > limit else [])


def audit(results, output, patterns=(), ignore=()):
    """Audit the Player logs behind one or more progression suite results."""
    compiled = compile_rules(dict(patterns=parse_patterns(patterns), ignore=list(ignore)))
    cases, rows = defaultdict(list), []
    paths = [Path(item).resolve() for item in results]
    for path in paths:
        path = path / "results.json" if path.is_dir() else path
        document = load(read(path, 256 * 1024 * 1024))
        if not isinstance(document, dict) or document.get("contract") != RESULT_CONTRACT:
            fail("QA_TEXT_AUDIT_INPUT", str(path), "Expected progression suite results")
        for row in document["cases"]:
            read_row = dict(id=row["id"], runDir=row.get("runDir"))
            if row.get("runDir"):
                run = path.parent / row["runDir"]
                for phase, folder in (("main", run), ("cold", run / "cold")):
                    if phase == "cold" and not row.get("cold") and not folder.is_dir():
                        continue
                    issues, texts, missing = read_log(folder / "player.log", compiled)
                    cases[row["id"]] += [dict(issue, phase=phase) for issue in issues]
                    scene = read_row if phase == "main" else read_row.setdefault("cold", {})
                    scene.update(textsRead=texts, textIssues=issues, **(dict(textsMissing=missing) if missing else {}))
            rows.append(read_row)
    cases = {case: issues for case, issues in cases.items() if issues}
    found, rows = coverage(rows), group(cases)
    out = new_output(output, paths)
    write_json(out / "text-audit.json", dict(contract=CONTRACT, **found, casesWithIssues=len(cases), issues=rows, cases=cases))
    (out / "text-audit.md").write_text("\n".join(["# Text audit", "", f"{len(rows)} texts in {len(cases)} of {found['casesTotal']} cases.",
                                                  "", *coverage_lines(found), "", *markdown(rows)]) + "\n", encoding="utf-8", newline="\n")
    outcome = found["status"]
    return dict(status={"clean": "ok", "not_checked": "not_checked"}.get(outcome, "partial"), outcome=outcome,
                report=str(out / "text-audit.json"), markdown=str(out / "text-audit.md"), textsRead=found["textsRead"],
                casesChecked=found["casesChecked"], casesTotal=found["casesTotal"], notChecked=len(found["notChecked"]),
                casesWithIssues=len(cases), issues=len(rows), **(dict(needs=NEEDS) if found["notChecked"] else {}))
