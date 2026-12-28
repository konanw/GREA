"""Record what a person decided about a failed case, and count false alarms per case.

GREA never proposes a conclusion. A failure is named by its case and the time the run ended, so the entry still fits
when the results are moved, or reused as a baseline.
"""

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import time

from jsonschema import Draft202012Validator

from grea.contracts.qa_conclusions import CONCLUSIONS, CONTRACT, DOCUMENT
from grea.contracts.qa_progression import RESULT_CONTRACT
from grea.host.files import atomic_write, file_lock
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, safe, sha

DAYS = 30
WORDS = {"defect": "real defect", "false-alarm": "false alarm", "outdated": "outdated test"}


def entries(path):
    """The entries of a conclusions file."""
    try:
        document = load(read(safe(path)))
    except (OSError, ValueError) as error:
        fail("QA_CONCLUSIONS_FILE", str(path), f"Unreadable conclusions file: {error}")
    error = next(Draft202012Validator(DOCUMENT).iter_errors(document), None)
    if error:
        fail("QA_CONCLUSIONS_FILE", f"{path}{error.json_path}", error.message)
    return document["entries"]


def current(rows):
    """The last entry of every failure: a later one corrects an earlier one."""
    return {(row["case"], row["failedAt"]): row for row in rows}


def failed(row):
    """Whether a result row holds a failure of its own. A case that passed only when repeated also failed once."""
    return bool(row.get("finishedAt")) and row.get("status") != "blocked" and (
        row.get("classification") or {}).get("class", row.get("status")) != "passed"


def conclude(results, case, conclusion, reason, log):
    """Append one conclusion to the project's file, which is created when it does not exist."""
    if conclusion not in CONCLUSIONS:
        fail("QA_CONCLUSION", conclusion, "Expected " + ", ".join(CONCLUSIONS))
    if not reason.strip():
        fail("QA_CONCLUSION", "reason", "Write what was found; a later reader has only this sentence")
    path = Path(results)
    path = path / "results.json" if path.is_dir() else path
    document = load(read(safe(path), 256 * 1024 * 1024))
    if not isinstance(document, dict) or document.get("contract") != RESULT_CONTRACT:
        fail("QA_CONCLUSION", str(path), "Expected results.json of qa progression-suite")
    row = next((row for row in document["cases"] if row["id"] == case), None)
    if row is None:
        fail("QA_CONCLUSION", case, "These results have no such case")
    if row["status"] == "blocked":
        fail("QA_CONCLUSION", case, f"The case never ran; conclude the case it waited for: {row.get('dependency')}")
    if not failed(row):
        fail("QA_CONCLUSION", case, "The case did not fail in these results")
    if not isinstance(row["finishedAt"], (int, float)) or isinstance(row["finishedAt"], bool):
        fail("QA_CONCLUSION", "finishedAt", "The results give no time in seconds for this case; were they written by qa progression-suite?")
    mark = (row.get("classification") or {}).get("signature") or {}
    entry = dict(case=case, failedAt=row["finishedAt"], conclusion=conclusion, reason=reason.strip(),
                 concludedUtc=datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                 signature=mark.get("hash"), failure=mark.get("text") or row.get("diagnostic"))
    target = Path(log).expanduser().absolute()
    if not target.parent.is_dir():
        fail("QA_CONCLUSIONS_FILE", str(target), "The folder does not exist")
    guard = Path(tempfile.gettempdir()) / f"grea-qa-conclusions-{sha(str(target.resolve()).encode())[:16]}.lock"
    guard.touch()
    with file_lock(guard):  # Two people, or two agents, may conclude at the same time.
        rows = entries(target) if target.exists() else []
        replaced = current(rows).get((case, entry["failedAt"]))
        rows.append(entry)
        atomic_write(target, encoded(dict(contract=CONTRACT, entries=rows)))
    return dict(status="ok", conclusions=str(target), entry=entry, corrected=replaced and replaced["conclusion"],
                totals=tally(rows, DAYS).get(case))


def tally(rows, days, now=None):
    """Per case, the conclusions about failures of the last ``days`` days."""
    since = (now or time.time()) - days * 86400
    result = {}
    for (case, at), row in sorted(current(rows).items(), key=lambda item: item[0][1]):
        if at < since:
            continue
        found = result.setdefault(case, dict(Counter({name: 0 for name in CONCLUSIONS}), lastFalseAlarm=None))
        found[row["conclusion"]] += 1
        if row["conclusion"] == "false-alarm":
            found["lastFalseAlarm"] = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d")
    return result


def section(path, suites, days):
    """What a report says about the conclusions: totals per case, and the failures nobody has judged yet."""
    rows = entries(path)
    judged = current(rows)
    failures = {(row["id"], row["finishedAt"]): row for row in suites if failed(row)}
    return dict(file=str(path), days=days, cases=tally(rows, days),
                concluded=[dict(case=case, conclusion=judged[case, at]["conclusion"], reason=judged[case, at]["reason"])
                           for case, at in failures if (case, at) in judged],
                open=sorted({case for case, at in failures if (case, at) not in judged}))


def lines(found, cell):
    text = ["", f"## Conclusions about failures, last {found['days']} days", ""]
    if found["cases"]:
        text += ["| Case | False alarms | Last false alarm | Real defects | Outdated test |", "| --- | ---: | --- | ---: | ---: |"]
        order = sorted(found["cases"].items(), key=lambda item: (-item[1]["false-alarm"], item[0]))
        text += [f"| `{cell(case)}` | {row['false-alarm']} | {row['lastFalseAlarm'] or '—'} | {row['defect']} | {row['outdated']} |"
                 for case, row in order]
    else:
        text += ["Nothing was concluded in this time."]
    if found["concluded"]:
        text += ["", "Failures of these results:", ""]
        text += [f"- `{cell(row['case'])}`: {WORDS[row['conclusion']]}. {cell(row['reason'], 400)}" for row in found["concluded"]]
    if found["open"]:
        text += ["", f"Without a conclusion: {len(found['open'])} (`grea qa conclude`): " + ", ".join(f"`{cell(case)}`" for case in found["open"])]
    return text
