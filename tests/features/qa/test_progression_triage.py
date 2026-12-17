import pytest

from grea.development import qa_progression_triage as triage


def failed(diagnostic="Player exited with code 3", lines=(), status="failed", **extra):
    return {"status": status, "diagnostic": diagnostic, "runDir": "/r",
            "blockingLines": [{"file": "player.log", "text": text} for text in lines], **extra}


def test_signature_ignores_times_paths_ids_and_counters():
    one = failed(lines=["GREA-STEPS 2026-12-15T04:46:55.88Z buy blocked step=3 root=shop path=/tmp/a/b.png id=0f3a9c7712ab"])
    two = failed(lines=["GREA-STEPS 2026-12-16T09:01:02.11Z buy blocked step=3 root=shop path=/var/x/c.png id=99aa0011ccdd"])
    other = failed(lines=["GREA-STEPS 2026-12-16T09:01:02.11Z buy blocked step=3 root=bag path=/var/x/c.png id=99aa0011ccdd"])
    assert triage.signature(one)["hash"] == triage.signature(two)["hash"] != triage.signature(other)["hash"]
    assert "<time>" in triage.signature(one)["text"] and "<path>" in triage.signature(one)["text"]
    rich = triage.signature(failed(lines=["missing=<color=#EDD>60</color>/item/5"]))["text"]
    assert "</color>" in rich
    assert triage.signature({"status": "passed"}) is None


def test_classes_from_reruns_baseline_and_repeats():
    ok = {"status": "passed", "diagnostic": None}
    assert triage.classify("a", ok, [], None, [])["class"] == "passed"
    flaky = triage.classify("a", ok, [triage.summary(failed())], None, [])
    assert flaky["class"] == "flaky" and flaky["signature"]["text"].startswith("failed Player exited")
    assert triage.classify("a", failed(), [], None, [])["class"] == "unclassified"
    assert triage.classify("a", failed(), [triage.summary(failed())], None, [])["class"] == "consistent"
    assert triage.classify("a", failed(), [triage.summary(failed("Server exited"))], None, [])["class"] == "unstable"
    assert triage.classify("a", failed(), [], {"status": "passed"}, [])["class"] == "regression"
    assert triage.classify("a", failed(), [], failed(), [])["class"] == "existing"
    assert triage.classify("a", failed(), [], failed("Other cause"), [])["class"] == "unclassified"
    assert triage.classify("a", {"status": "blocked", "diagnostic": "Seed dependency did not pass: b"}, [], None, [])["class"] == "blocked"


def test_retries_inside_one_run_count_as_failed_attempts():
    row = {"status": "passed", "attempts": [failed(), {"status": "passed"}]}
    assert triage.classify("a", row, [], None, [])["class"] == "flaky"


def test_declared_rules_win_over_the_baseline_and_honour_case_globs():
    compiled = triage.rules([
        {"id": "late-meal", "class": "clock", "pattern": "meal slot", "cases": ["supply/*"], "reason": "fifth meal"},
        {"id": "login", "class": "environment", "pattern": "stage=Account"},
    ])
    row = failed(lines=["tavern meal slot absent"])
    found = triage.classify("supply/tavern", row, [], {"status": "passed"}, compiled)
    assert (found["class"], found["rule"], found["reason"]) == ("clock", "late-meal", "fifth meal")
    assert triage.classify("other/tavern", row, [], {"status": "passed"}, compiled)["class"] == "regression"
    with pytest.raises(ValueError, match="Invalid failure rule pattern bad"):
        triage.rules([{"id": "bad", "class": "known", "pattern": "("}])
    with pytest.raises(ValueError, match="Duplicate failure rule id"):
        triage.rules([{"id": "x", "class": "known", "pattern": "a"}, {"id": "x", "class": "known", "pattern": "b"}])
