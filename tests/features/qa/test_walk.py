"""A walk is played like a person and judged by the project's own limits."""

import json
from pathlib import Path
import re

import pytest

from grea.contracts.qa_steps import WALK_CONTRACT, WALK_KEYS, WALK_LIMIT_KEYS, WALK_MESSAGE_KEYS, WALK_SOURCE_KEYS, WALK_WAYS
from grea.development import qa_conclusions, qa_report, qa_steps, qa_walk
from grea.kernel.errors import DevelopmentError

ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / "src/grea/development/targets/GreaStepWalk.cs"
FIXTURE = ROOT / "tools/unity/fixtures/player-walk"
MESSAGES = {"allowed": ["login", "beat*"], "pressSeconds": 2, "buttons": {"claim": ["ClaimButton"], "buy": ["@购买"]}}
LIMITS = {"gapSeconds": 10, "guideGapSeconds": 6, "reopen": {"times": 3, "seconds": 20}, "bounce": {"times": 3, "seconds": 20}, "dotTries": 3}


def press(at, button, window="Main", text="", why="guide"):
    return dict(t=at, kind="press", button=button, text=text, window=window, why=why)


def journal(*events, way="guide", limits=LIMITS, messages=MESSAGES, end=0):
    walk = dict(way=way, seconds=60, stuckSeconds=5, **({"limits": limits} if limits else {}), **({"messages": messages} if messages else {}))
    rows = [dict(t=0, kind="start", contract=WALK_CONTRACT, scenario="new", way=way, walk=walk), dict(t=0.1, kind="message", name="login"),
            dict(t=0.2, kind="begin"), *events]
    if end is not None:
        rows.append(dict(t=rows[-1]["t"] + 0.1, kind="end", code=end, detail=None))
    return rows


def kinds(*events, **options):
    return [row["kind"] for row in qa_walk.judge(journal(*events, **options))["findings"]]


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def lines(events):
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in events)


def keys(name):
    block = re.search(name + r"\s*=\s*\{(.*?)\};", RUNTIME.read_text(encoding="utf-8"), re.S).group(1)
    return tuple(re.findall(r'"([A-Za-z]+)"', block))


def test_the_player_and_the_checker_share_one_set_of_words():
    assert keys("WalkKeys") == WALK_KEYS and keys("WalkWays") == WALK_WAYS and keys("WalkSourceKeys") == WALK_SOURCE_KEYS
    assert keys("WalkMessageKeys") == WALK_MESSAGE_KEYS and keys("WalkLimitKeys") == WALK_LIMIT_KEYS
    source = RUNTIME.read_text(encoding="utf-8")
    assert f'WalkContract = "{WALK_CONTRACT}"' in source and f'"{qa_walk.JOURNAL}"' in source
    noted = set(re.findall(r'Note(?:At)?\((?:[\w.]+, )?"([a-z-]+)"', source))
    assert noted - {"start", "picture", "picture-missing", "progress"} == set(qa_walk.SHOWN)
    assert not re.search(r"^using (?!System|UnityEngine)", source, re.M)


def test_the_walk_has_no_way_around_the_pointer():
    source = RUNTIME.read_text(encoding="utf-8")
    assert "onClick" not in source and ".Invoke(" not in source and "ExecuteEvents.Execute" not in source
    assert source.count("pointer.Click(") == 1  # Only behind the check of what a person can see and reach.


def test_a_sound_walk_has_no_finding():
    events = [press(1, "SignEntry"), dict(t=1.2, kind="open", window="Sign"), press(2, "ClaimButton", "Sign"), dict(t=2.4, kind="message", name="claim"),
              dict(t=4, kind="message", name="beat-1"), press(5, "CloseButton", "Sign"), dict(t=5.1, kind="close", window="Sign"),
              press(6, "Goods", text="购买"), dict(t=6.1, kind="message", name="buy")]
    verdict = qa_walk.judge(journal(*events))
    assert (verdict["status"], verdict["findings"]) == ("passed", []) and verdict["notChecked"] == {}


def test_what_was_sent_without_a_press_is_named():
    assert kinds(dict(t=1, kind="message", name="claim")) == ["message"]
    assert kinds(press(1, "ClaimButton"), dict(t=3.5, kind="message", name="claim")) == ["message"]  # Later than pressSeconds.
    found = qa_walk.judge(journal(press(1, "CloseButton", text="关闭"), dict(t=1.2, kind="message", name="claim")))["findings"]
    assert "after a press on 关闭 (CloseButton), not on ClaimButton" in found[0]["text"]
    assert kinds(press(1, "Any"), dict(t=1.2, kind="message", name="choose")) == []  # No button is named for it.
    # A message written down late still counts from when it was sent.
    late = journal(press(5, "ClaimButton"), dict(t=6, kind="message", name="claim"))
    late.insert(-1, dict(t=4, kind="message", name="claim"))
    assert len(qa_walk.judge([late[0], *sorted(late[1:], key=lambda row: row["t"])])["findings"]) == 1


def test_a_window_that_comes_back_by_itself_differs_from_one_the_player_opens():
    def opened(*times, before=None):
        return [row for at in times for row in ([dict(before, t=at - 0.5)] if before else []) + [
            dict(t=at, kind="open", window="Notice"), dict(t=at + 1, kind="close", window="Notice")]]
    only = {"reopen": LIMITS["reopen"]}
    assert kinds(*opened(2, 7, 12), limits=only) == ["reopen"]
    assert kinds(*opened(2, 20, 38), limits=only) == []
    assert kinds(*opened(2, 7, 12, before=press(0, "NoticeEntry")), limits=only) == []
    # Closing it is no wish to see it again.
    assert kinds(*opened(2, 7, 12, before=press(0, "CloseButton", "Notice")), limits=only) == ["reopen"]
    assert kinds(*opened(2, 7, 12, before=press(0, "NoticeEntry")), limits={"bounce": LIMITS["bounce"]}) == ["bounce"]


def test_places_gaps_and_dots_have_their_own_limits():
    def places(*rows):
        return [dict(t=at, kind="fact", name="place", value=value) for at, value in rows]
    back = places((1, "city"), (4, "field"), (7, "city"), (10, "field"), (13, "city"))
    assert kinds(*back) == ["bounce"] and kinds(*back, limits={"gapSeconds": 10}) == []
    assert kinds(press(1, "A"), press(20, "B")) == ["gap"]
    assert kinds(press(1, "A"), *(dict(t=at, kind="progress", token="k") for at in (8, 15)), press(20, "B")) == []
    assert kinds(dict(t=3, kind="dot-stays", dot="背包 (Bag)", times=3.0), way="dots") == ["dot-stays"]


def test_a_limit_nobody_gave_is_not_a_passed_check():
    verdict = qa_walk.judge(journal(press(1, "A"), limits=None, messages=None))
    assert verdict["status"] == "passed" and set(verdict["notChecked"]) == {"messages", "gapSeconds", "guideGapSeconds", "reopen", "bounce"}
    silent = journal(press(1, "A"))
    del silent[1]
    checked = qa_walk.judge(silent)["notChecked"]
    assert "reported no message" in checked["messages"] and "named no window" in checked["reopen"]


def test_stops_sources_and_a_cut_record(tmp_path):
    stop = dict(t=9, kind="stop", why="blocked", detail="the guide points at 签到, but /Canvas/Cover lies over it")
    assert kinds(stop, end=3) == ["stopped"] and kinds(dict(stop, why="time"), end=5) == ["unfinished"]
    assert kinds(press(1, "A"), end=None) == ["record"] and kinds(end=2) == ["record"]
    row = dict(t=4, kind="source", item="gem", ok=False, link=1.0, of=2.0, button="@领取", detail="@领取 cannot be pressed: it is disabled", **{"from": "签到"})
    found = qa_walk.judge(journal(row, way="sources", limits=None, messages=None, end=4))
    assert found["sources"] == dict(tried=1, ok=0)
    assert "step 2 of 2: @领取 cannot be pressed" in found["findings"][0]["text"] and found["notChecked"] == {}
    cut = write(tmp_path / "walk.jsonl", lines(journal(press(1, "A"), end=None)) + '{"t": 5, "ki')
    assert qa_walk.rows(cut)[-1]["kind"] == "press"
    with pytest.raises(DevelopmentError, match="Unreadable line"):
        qa_walk.rows(write(tmp_path / "bad.jsonl", "{\n" + lines(journal())))
    with pytest.raises(DevelopmentError, match="Expected a grea-walk/1 journal"):
        qa_walk.rows(write(tmp_path / "other.jsonl", '{"t": 0, "kind": "press"}\n'))


def scene(folder, *events, **options):
    """A run folder with Chinese and a space in its name, as the suite leaves it."""
    run = folder / "用例 一"
    scenario = write(run / "场景 甲.json", {"id": "new", "walk": {"way": "guide", "seconds": 60, "stuckSeconds": 5}})
    write(run / "walk.jsonl", lines(journal(*events, **options)))
    return run, scenario


def test_a_scene_that_ended_well_fails_by_its_walk(tmp_path):
    run, scenario = scene(tmp_path, dict(t=1, kind="message", name="claim"), dict(t=1, kind="picture", of="message claim", file=str(tmp_path / "用例 一/captures/walk-001-2026.png")))
    result = dict(status="passed")
    qa_walk.settle(result, run, scenario)
    assert result["status"] == "failed" and result["blockingLines"][0]["text"].startswith("Done without a press: claim was sent")
    page = (run / "walk.md").read_text(encoding="utf-8")
    assert "| 0:01.0 | sent claim |" in page and "[walk-001](<captures/walk-001-2026.png>)" in page and "2 messages" not in page
    ordinary = dict(status="passed")
    qa_walk.settle(ordinary, run, write(tmp_path / "steps.json", {"id": "s", "steps": [{"root": "r"}]}))
    assert ordinary == dict(status="passed")
    (run / "walk.jsonl").unlink()
    without = dict(status="passed")
    qa_walk.settle(without, run, scenario)
    assert without["status"] == "failed" and "wrote no walk.jsonl" in without["blockingLines"][0]["text"]
    stopped = dict(status="timeout", diagnostic="Player exceeded 5 seconds")
    qa_walk.settle(stopped, run, scenario)
    assert stopped["status"] == "timeout" and "exceeded" in stopped["diagnostic"]


def test_the_report_shows_the_time_line_and_a_conclusion_can_be_given(tmp_path):
    run, scenario = scene(tmp_path, press(1, "Sign|Entry"), dict(t=1.2, kind="open", window="Sign"),
                          dict(t=9, kind="stop", why="guide-lost", detail="the guide has pointed at nothing for 6 s"), end=3)
    row = dict(id="new/号", status="failed", scenario=str(scenario), runDir=str(run), durationSeconds=9.0, source={"kind": "executed"}, finishedAt=1.8e9,
               diagnostic="x", blockingLines=[], attempts=[], cold=None)
    qa_walk.settle(row, run, scenario)
    results = write(tmp_path / "results.json", dict(schemaVersion=1, contract="grea-qa-progression-results/1", manifest="/none", cases=[row]))
    done = qa_report.report([results], tmp_path / "报告")
    text = Path(done["markdown"]).read_text(encoding="utf-8")
    assert done["outcome"] == "failed" and "## Walk: new/号 · guide: failed" in text and "**pressed Sign\\|Entry**" in text
    assert "The player got stuck** at 0:09.0: the guide has pointed at nothing" in text
    assert qa_conclusions.conclude(results, "new/号", "defect", "the guide ends too early", tmp_path / "log.json")["totals"]["defect"] == 1
    # A project that starts its Player itself hands in the journal.
    alone = qa_report.report([run / "walk.jsonl"], tmp_path / "alone")
    assert alone["outcome"] == "failed" and alone["rows"] == 1


@pytest.mark.parametrize("walk, message", [
    ({"way": "run", "seconds": 5}, "is not one of"), ({"way": "guide", "seconds": 5}, "stuckSeconds is required"),
    ({"way": "idle"}, "'seconds' is a required property"), ({"way": "idle", "seconds": 5, "limits": {"gap": 1}}, "'gap' was unexpected"),
    ({"way": "dots", "seconds": 5, "stuckSeconds": 5, "sources": [{"item": "a", "from": "b", "path": ["c"]}]}, "belongs to the way sources"),
    ({"way": "idle", "seconds": 5, "until": {"check": "won"}}, "check won is not declared"),
    ({"way": "idle", "seconds": 5, "limits": {"reopen": {"times": 3}}}, "'seconds' is a required property"),
])
def test_check_rejects_an_unusable_walk(tmp_path, walk, message):
    write(tmp_path / "bad.json", {"id": "w", "walk": walk})
    messages = [error["message"] for row in qa_steps.check([tmp_path])["failures"] for error in row["errors"]]
    assert any(message in text for text in messages), messages


def test_a_walk_stands_alone_in_its_scenario(tmp_path):
    write(tmp_path / "both.json", {"id": "w", "walk": {"way": "idle", "seconds": 5}, "steps": [{"root": "r"}]})
    write(tmp_path / "case.json", {"id": "w", "cases": [{"id": "c", "steps": [{"root": "r"}], "walk": {"way": "idle", "seconds": 5}}]})
    assert qa_steps.check([tmp_path])["failed"] == 2


def test_the_player_fixture_checks_as_documented():
    report = qa_steps.check([FIXTURE / "scenarios"], FIXTURE / "extension.json")
    assert report["files"] == 4 and report["failures"] == []
    suite = json.loads((FIXTURE / "suite.json").read_text(encoding="utf-8"))
    faults = {case["env"]["FIXTURE_FAULT"] for case in suite["cases"] if "env" in case}
    game = (FIXTURE / "Assets/Fixture/NewcomerGame.cs").read_text(encoding="utf-8")
    assert faults == {"guide", "covered", "claim", "popup", "source", "useless", "freeze"} == set(re.findall(r'fault [!=]= "(\w+)"', game))
