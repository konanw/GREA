"""Conclusions about failures are written by people; GREA keeps them and counts."""

import json
from pathlib import Path
import time

import pytest

from grea.development import qa_conclusions, qa_report
from grea.kernel.errors import DevelopmentError

NOW = time.time()
DAY = 86400


def results(folder, *rows):
    cases = []
    for ident, status, kind, at in rows:
        cases.append(dict(id=ident, status=status, scenario="/none.json", runDir=str(folder), durationSeconds=1.0, source={"kind": "executed"},
                          finishedAt=at, attempts=[], blockingLines=[], cold=None, dependency="other",
                          diagnostic=None if status == "passed" else "Player exited with code 4",
                          classification=dict(**{"class": kind}, signature=None if kind == "passed" else dict(hash="ab12", text="failed step"))))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "results.json"
    path.write_text(json.dumps(dict(schemaVersion=1, contract="grea-qa-progression-results/1", manifest="/none", cases=cases)), encoding="utf-8")
    return path


def test_three_conclusions_are_counted_per_case(tmp_path):
    log = tmp_path / "conclusions.json"
    old = results(tmp_path / "old", ("shop", "failed", "consistent", NOW - 40 * DAY))
    first = results(tmp_path / "one", ("shop", "passed", "flaky", NOW - 3 * DAY), ("bag", "failed", "regression", NOW - 3 * DAY),
                    ("mail", "timeout", "consistent", NOW - 3 * DAY), ("map", "passed", "passed", NOW - 3 * DAY))
    second = results(tmp_path / "two", ("shop", "failed", "unclassified", NOW - DAY), ("bag", "failed", "unclassified", NOW - DAY))
    for path, case, conclusion in ((old, "shop", "false-alarm"), (first, "shop", "false-alarm"), (first, "bag", "defect"),
                                   (first, "mail", "outdated"), (second, "shop", "false-alarm")):
        qa_conclusions.conclude(path, case, conclusion, "seen in the picture", log)

    done = qa_report.report([first, second], tmp_path / "report", conclusions_path=log)
    found = json.loads(Path(done["report"]).read_text(encoding="utf-8"))["conclusions"]
    counts = {case: (row["false-alarm"], row["defect"], row["outdated"]) for case, row in found["cases"].items()}
    assert counts == dict(shop=(2, 0, 0), bag=(0, 1, 0), mail=(0, 0, 1))  # The failure of 40 days ago is not recent.
    assert found["cases"]["shop"]["lastFalseAlarm"] == time.strftime("%Y-%m-%d", time.gmtime(NOW - DAY))
    assert found["open"] == ["bag"] == done["withoutConclusion"] and done["falseAlarms"] == 2
    text = Path(done["markdown"]).read_text(encoding="utf-8")
    assert "| `shop` | 2 |" in text and "Without a conclusion: 1" in text and "outdated test. seen in the picture" in text
    wide = qa_report.report([first], tmp_path / "wide", conclusions_path=log, days=60)
    assert wide["falseAlarms"] == 3
    assert "Conclusions about" not in Path(qa_report.report([first], tmp_path / "plain")["markdown"]).read_text(encoding="utf-8")


def test_a_later_conclusion_corrects_the_earlier_one(tmp_path):
    log, path = tmp_path / "conclusions.json", results(tmp_path / "one", ("shop", "failed", "consistent", NOW))
    assert qa_conclusions.conclude(path, "shop", "false-alarm", "looked slow", log)["corrected"] is None
    done = qa_conclusions.conclude(path.parent, "shop", "defect", "the button is covered on tall screens", log)
    assert done["corrected"] == "false-alarm" and done["totals"]["false-alarm"] == 0 and done["totals"]["defect"] == 1
    assert len(qa_conclusions.entries(log)) == 2  # What was thought first stays readable.


def test_only_a_failure_of_the_case_itself_can_be_concluded(tmp_path):
    log = tmp_path / "conclusions.json"
    path = results(tmp_path / "one", ("good", "passed", "passed", NOW), ("waited", "blocked", "blocked", None), ("bad", "failed", "consistent", NOW))
    for case, conclusion, why, message in (("good", "defect", "x", "did not fail"), ("waited", "defect", "x", "never ran; conclude the case it waited for: other"),
                                           ("none", "defect", "x", "no such case"), ("bad", "maybe", "x", "Expected defect"), ("bad", "defect", " ", "Write what was found")):
        with pytest.raises(DevelopmentError, match=message):
            qa_conclusions.conclude(path, case, conclusion, why, log)
    assert not log.exists()
    log.write_text('{"contract": "grea-qa-conclusions/1", "entries": [{"case": "bad"}]}')
    with pytest.raises(DevelopmentError):  # A damaged file is reported, never replaced.
        qa_conclusions.conclude(path, "bad", "defect", "x", log)
    assert "case" in log.read_text()


def test_a_time_in_words_is_refused_before_anything_is_written(tmp_path):
    path = results(tmp_path / "run", ("shop", "failed", "consistent", "2026-01-05T10:00:00Z"))
    with pytest.raises(DevelopmentError):
        qa_conclusions.conclude(path, "shop", "defect", "covered", tmp_path / "log.json")
    assert not (tmp_path / "log.json").exists()
