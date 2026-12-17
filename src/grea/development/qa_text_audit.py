"""Find text a player should never see: raw text IDs, unfilled placeholders and program values.

A suite can pass while a title reads `1038900017`, because no assertion looks at it. The step runner already logs what
each step shows, so the audit reads Player logs and also works on runs made earlier. A project adds its own patterns,
such as the message its text table returns for a missing ID, and ignores texts that only look wrong."""
from collections import defaultdict
from pathlib import Path
import re

from grea.contracts.qa_progression import RESULT_CONTRACT
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json

CONTRACT = "grea-qa-text-audit/1"
MARKUP = re.compile(r"</?[A-Za-z]+(?:=[^>]*)?>")
SHOWN = re.compile(r"^GREA-STEPS \S+ .*? (?:observe root=(?P<root>\S+)|(?P<screen>screen)) text=(?P<text>.*)$")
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


def audit_log(path, compiled):
    """[{rule, text, root, step}] of one player.log, each text once per root. step is the first step that showed it."""
    found, step = {}, 0
    if not Path(path).is_file():
        return []
    with Path(path).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if not line.startswith("GREA-STEPS"):
                continue
            if shown := SHOWN.match(line.rstrip("\n")):
                root = shown["root"] or "screen"
                for text in shown["text"].split("|"):
                    if (rule := check(text, compiled)) and (root, text) not in found:
                        found[root, text] = dict(rule=rule, text=MARKUP.sub("", text).strip()[:200], root=root, step=step)
            elif done := DONE.match(line):
                step = int(done[1]) + 1
    # A text seen in its window needs no second entry for the whole screen.
    inside = {row["text"] for (root, _), row in found.items() if root != "screen"}
    return [row for (root, _), row in found.items() if root != "screen" or row["text"] not in inside]


def audit_scene(run, compiled):
    """Issues of a case directory, including its cold check."""
    rows = [dict(row, phase="main") for row in audit_log(Path(run) / "player.log", compiled)]
    return rows + [dict(row, phase="cold") for row in audit_log(Path(run) / "cold/player.log", compiled)]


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
    cases, checked = {}, 0
    paths = [Path(item).resolve() for item in results]
    for path in paths:
        path = path / "results.json" if path.is_dir() else path
        document = load(read(path, 256 * 1024 * 1024))
        if not isinstance(document, dict) or document.get("contract") != RESULT_CONTRACT:
            fail("QA_TEXT_AUDIT_INPUT", str(path), "Expected progression suite results")
        for row in document["cases"]:
            if row.get("runDir"):
                checked += 1
                if issues := audit_scene(path.parent / row["runDir"], compiled):
                    cases[row["id"]] = issues
    rows = group(cases)
    out = new_output(output, paths)
    write_json(out / "text-audit.json", dict(contract=CONTRACT, status="issues" if rows else "clean", casesChecked=checked,
                                             casesWithIssues=len(cases), issues=rows, cases=cases))
    (out / "text-audit.md").write_text("\n".join(["# Text audit", "", f"{len(rows)} texts in {len(cases)} of {checked} cases.", "",
                                                  *markdown(rows)]) + "\n", encoding="utf-8", newline="\n")
    return dict(status="partial" if rows else "ok", report=str(out / "text-audit.json"), markdown=str(out / "text-audit.md"),
                casesChecked=checked, casesWithIssues=len(cases), issues=len(rows))
