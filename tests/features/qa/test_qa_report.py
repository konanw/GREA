import json
from pathlib import Path

import pytest

from grea.development import qa_report
from grea.kernel.errors import DevelopmentError


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def suite(tmp_path, broken=True):
    root = tmp_path / ("one" if broken else "two")
    shop = write(root / "shop.json", {"id": "shop", "steps": [{"root": "main", "click": "Shop", "observe": "ui.shop"},
                                                              {"root": "ui.shop", "waitClickRoot": "ui.tip", "waitClick": "Ok"}]})
    play = write(root / "play.json", {"id": "play", "autoplay": {
        "rules": [{"id": "settle", "when": {"root": "battle.final"}, "do": {"root": "battle.final", "click": "X"}},
                  {"id": "never", "when": {"root": "ui.never"}}], "flows": [{"id": "f", "until": {"root": "main"}}]}})
    bag = write(root / "bag.json", {"id": "bag", "steps": [{"root": "ui.bag"}]})
    write(root / "shop/server-data/gateway.jsonl", "\n".join(json.dumps(row) for row in [
        {"event": "send", "cmd": 7}, {"event": "result", "cmd": 7, "ret": 0}, {"event": "result", "cmd": 9, "ret": 3}]) + "\nnot json\n")
    write(root / "play/player.log", "x GREA-STEPS 2026-12-15T07:31:32Z play p autoplay rule settle #1\n"
                                    "GREA-STEPS 2026-12-15T07:31:33Z play p autoplay unknown-window ui.gift\n")
    manifest = write(root / "suite.json", {"cases": [{"id": "shop", "tags": ["economy"]}, {"id": "bag", "tags": ["economy"]}, {"id": "play"}]})

    def row(ident, scenario, status="passed", **extra):
        return dict(id=ident, status=status, scenario=str(scenario), runDir=str(root / ident), durationSeconds=3.0, source={"kind": "executed"},
                    gateway=str(root / ident / "server-data/gateway.jsonl"), diagnostic=None, blockingLines=[], cold=None,
                    attempts=[], **extra)

    failed = row("bag", bag, "failed" if broken else "passed",
                 classification={"class": "regression" if broken else "passed", "reason": "passed in the baseline", "signature": None})
    if broken:
        failed["diagnostic"] = "Player exited with code 4"
    return write(root / "results.json", {"schemaVersion": 1, "contract": "grea-qa-progression-results/1", "manifest": str(manifest),
                                         "cases": [row("shop", shop), failed, row("play", play)]})


def inventory(tmp_path):
    return write(tmp_path / "inventory.json", {"contract": "grea-qa-inventory/1", "groups": {
        "windows": ["main", {"id": "ui.shop", "label": "商店"}, {"id": "ui.bag"}, "battle.final", {"id": "ui.gift", "aliases": ["gift"]},
                    {"id": "ui.debug", "excluded": "开发工具"}],
        "commands": ["7", "9", "11"]}})


def test_report_merges_results_and_counts_only_passing_evidence(tmp_path):
    steps = write(tmp_path / "steps.json", {"contract": "grea-steps-result/1", "scenario": "cold", "status": "passed", "exitCode": 0})
    play = write(tmp_path / "play.json", {"contract": "grea-autoplay-result/1", "scenario": "camp", "status": "stuck", "exitCode": 4,
                                          "detail": "level 1002 lost twice", "records": ["#1 won=False"]})
    smoke = write(tmp_path / "smoke/report.json", {"contract": "grea-ui-smoke/1", "coverage": {"ui.mail": [], "ui.bag": ["white_blocks"]},
                                                   "findings": {"ui.bag": ["white_blocks"]}})
    done = qa_report.report([suite(tmp_path), steps, play, smoke.parent], tmp_path / "out", inventory(tmp_path))
    report = json.loads(Path(done["report"]).read_text())
    assert done["outcome"] == "failed" and report["classes"] == {"passed": 4, "unclassified": 2, "regression": 1}
    assert [source["kind"] for source in report["sources"]] == ["suite", "steps", "autoplay", "windows"]
    windows = report["coverage"]["windows"]
    # bag failed in the suite and has a smoke finding, so nothing covers it; the rule that never fired covers nothing.
    assert [row["id"] for row in windows["missing"]] == ["ui.bag"] and windows["covered"] == 4 and windows["listed"] == 5
    assert windows["unlisted"] == ["ui.mail", "ui.tip"] and windows["excluded"][0]["reason"] == "开发工具"
    commands = report["coverage"]["commands"]
    assert commands["covered"] == 2 and [row["id"] for row in commands["missing"]] == ["11"] and commands["onlyRefused"] == ["9"]
    assert report["coverage"]["tags"]["outcomes"] == {"economy": {"passed": 1, "failed": 1}}
    text = Path(done["markdown"]).read_text()
    assert "### windows not covered (1)" in text and "Commands that only ever returned an error: 9" in text
    assert "| `bag` | regression |" in text and "level 1002 lost twice" in text


def test_report_compares_with_an_earlier_one(tmp_path):
    before = qa_report.report([suite(tmp_path)], tmp_path / "before", inventory(tmp_path))
    after = qa_report.report([suite(tmp_path, broken=False)], tmp_path / "after", inventory(tmp_path), before["report"])
    compared = json.loads(Path(after["report"]).read_text())["comparison"]
    assert compared["fixed"] == ["bag"] and compared["broken"] == [] and compared["added"] == compared["removed"] == []
    assert compared["coverage"]["windows"]["percent"] == [80.0, 100.0]
    back = qa_report.report([suite(tmp_path)], tmp_path / "back", inventory(tmp_path), after["report"])
    compared = json.loads(Path(back["report"]).read_text())["comparison"]
    assert compared["broken"] == ["bag"] and compared["coverage"]["windows"]["lost"] == ["ui.bag"]
    assert "no longer covered: ui.bag" in Path(back["markdown"]).read_text()


def test_report_rejects_unknown_contracts_and_ambiguous_inventories(tmp_path):
    other = write(tmp_path / "x.json", {"contract": "something/1"})
    with pytest.raises(DevelopmentError, match="Unsupported result contract"):
        qa_report.report([other], tmp_path / "o1")
    twice = write(tmp_path / "i.json", {"contract": "grea-qa-inventory/1", "groups": {"windows": ["a", {"id": "b", "aliases": ["a"]}]}})
    with pytest.raises(DevelopmentError, match="names a twice"):
        qa_report.report([suite(tmp_path)], tmp_path / "o2", twice)
    with pytest.raises(DevelopmentError, match="earlier qa report"):
        qa_report.report([suite(tmp_path)], tmp_path / "o3", None, other)


def test_report_says_when_nothing_was_checked(tmp_path):
    empty = write(tmp_path / "smoke/report.json", {"contract": "grea-ui-smoke/1", "coverage": {}, "findings": {}, "unobserved": ["ui.bag"]})
    done = qa_report.report([empty], tmp_path / "out")
    assert (done["status"], done["outcome"], done["textAudit"]) == ("not_checked", "not_checked", None)
    assert "never observed: `ui.bag`" in Path(done["markdown"]).read_text(encoding="utf-8")


def test_report_shows_what_the_text_audit_read(tmp_path):
    path = suite(tmp_path, broken=False)
    assert qa_report.report([path], tmp_path / "old")["textAudit"] == "not_checked"  # made without runner.textAudit
    document = json.loads(path.read_text())
    for row in document["cases"]:
        row["textsRead"] = 5
    document["cases"][1].update(textsRead=0, textsMissing="no-text-lines")
    done = qa_report.report([write(path, document)], tmp_path / "new")
    assert done["textAudit"] == "partly_checked" and "`bag` no-text-lines" in Path(done["markdown"]).read_text(encoding="utf-8")
