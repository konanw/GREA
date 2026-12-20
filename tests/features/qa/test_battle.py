"""Battles without Unity: rates and durations, the difficulty curve, records that replay, and code that cannot be trusted."""

import contextlib
import io
import json
import shutil
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.battle import RECORD_DOCUMENT, RESULT_DOCUMENT, SPEC_DOCUMENT
from grea.development.battle import records, simulate

from dotnet_sdk import require_sdk

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tools/unity/fixtures/battle-simulation"
SPEC, RULES = "Tools/Battle/battle.json", "Assets/BattleFixture/Rules/TeamBattle.cs"


def cli(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route([str(arg) for arg in args])
    return code, json.loads(output.getvalue())


@pytest.fixture(scope="module", autouse=True)
def sdk():
    """The commands find the .NET 8 SDK themselves; here they use the one the other C# tests use."""
    chosen = require_sdk()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(simulate, "resolve_toolchain", lambda: chosen.tools)
        yield


@pytest.fixture
def project(tmp_path):
    shutil.copytree(FIXTURE, tmp_path / "Game")
    return tmp_path / "Game"


def edit(project, before, after, name=RULES):
    path = project / name
    text = path.read_text(encoding="utf-8")
    assert text.count(before) == 1, before
    path.write_text(text.replace(before, after), encoding="utf-8")


def run(project, output, *options):
    return cli("qa", "battle-simulate", "--project", project, "--spec", SPEC, "--output", output, *options)


def replay(project, record, *options):
    return cli("qa", "battle-replay", "--project", project, "--spec", SPEC, "--record", record, *options)


def cells(result, profile="刚开始"):
    return {cell["level"]: cell for cell in result["cells"] if cell["profile"] == profile}


def test_the_planted_level_stands_out_and_a_question_gets_a_number(project, tmp_path):
    code, receipt = run(project, tmp_path / "out", "--battles", "200")
    result = receipt["result"]
    assert code == 0 and result["verdict"] == "ok", receipt
    document = json.loads((tmp_path / "out/simulation.json").read_text(encoding="utf-8"))
    Draft202012Validator(RESULT_DOCUMENT).validate(document)
    assert list(dict.fromkeys(cell["profile"] for cell in result["cells"])) == ["刚开始", "第 7 天", "第 30 天"] and len(result["cells"]) == 90
    [spike] = [jump for jump in result["jumps"] if jump["kind"] == "spike"]
    assert (spike["profile"], spike["before"], spike["level"], spike["after"]) == ("刚开始", "16", "17", "18") and spike["winRates"][1] < 0.1
    # What is the win rate of level 18 for a new account? The answer comes with its range.
    level = cells(result)["18"]
    assert level["winRateRange"][0] < level["winRate"] < level["winRateRange"][1] and level["wins"] + level["losses"] == 200
    assert level["gains"]["coins"] > 0 and level["costs"] == {"energy": 6.0} and level["seconds"]["p10"] <= level["seconds"]["median"] <= level["seconds"]["p90"]
    page = (tmp_path / "out/index.html").read_text(encoding="utf-8")
    assert "关卡 17 比前后两关都难" in page and page.count("<svg") == 3 and "http" not in page
    # The same seed gives the same numbers, whatever is asked for and however many run at a time.
    again = run(project, tmp_path / "again", "--battles", "200", "--profile", "刚开始", "--level", "16..18", "--jobs", "1")[1]["result"]
    assert [cells(again)[name] for name in ("16", "17", "18")] == [cells(result)[name] for name in ("16", "17", "18")]
    other = run(project, tmp_path / "other", "--battles", "200", "--profile", "刚开始", "--level", "18", "--seed", "2")[1]["result"]
    assert cells(other)["18"]["seeds"] != level["seeds"]


def test_a_lost_battle_replays_and_a_change_is_found_where_it_begins(project, tmp_path):
    result = run(project, tmp_path / "out", "--battles", "30", "--profile", "刚开始", "--level", "17")[1]["result"]
    record = tmp_path / "out/records" / result["cells"][0]["record"]
    recorded = json.loads(record.read_text(encoding="utf-8"))
    Draft202012Validator(RECORD_DOCUMENT).validate(recorded)
    assert recorded["outcome"] == "loss" and recorded["seed"] == result["cells"][0]["seeds"]["loss"][0] and recorded["inputs"] and recorded["log"]
    code, receipt = replay(project, record, "--out", tmp_path / "again.json")
    assert code == 0 and receipt["result"]["same"] and not receipt["result"]["configChanged"], receipt
    assert json.loads((tmp_path / "again.json").read_text(encoding="utf-8")) == recorded
    # Another configuration is a reason of its own.
    edit(project, '"health": 900', '"health": 2900', "Assets/BattleFixture/Config/heroes.json")
    code, receipt = replay(project, record)
    assert code == 1 and receipt["result"]["configChanged"] and receipt["result"]["difference"]["what"] == "event"
    edit(project, '"health": 2900', '"health": 900', "Assets/BattleFixture/Config/heroes.json")
    edit(project, "if (critical) damage *= 2;", "if (critical) damage *= 3;")
    code, receipt = replay(project, record)
    found = receipt["result"]
    assert code == 1 and not found["configChanged"] and found["difference"]["expected"].split()[1] == "critical"
    assert found["difference"]["tick"] == int(found["difference"]["expected"].split()[0]) == int(found["difference"]["actual"].split()[0])


def test_rules_that_use_anything_but_their_seed_are_not_trusted(project, tmp_path):
    edit(project, "int coins, skills;", "int coins, skills; static int battles;")
    edit(project, "coins = random.Stream", "battles++; coins = battles + random.Stream")
    code, receipt = run(project, tmp_path / "out", "--battles", "50", "--level", "1..3")
    result = receipt["result"]
    assert code == 1 and result["verdict"] == "unstable" and result["reproducible"]["different"] > 0 and result["reproducible"]["examples"], receipt
    assert "结果不可信" in (tmp_path / "out/index.html").read_text(encoding="utf-8")


def test_a_battle_that_throws_or_never_ends_is_counted_and_kept(project, tmp_path):
    edit(project, "hero.Ready = SkillTicks; skills++;", 'hero.Ready = SkillTicks; skills++; if (random.Stream("bug").Chance(1, 4)) throw new InvalidOperationException("no target");')
    edit(project, '"battles": 500,\n  "maxSeconds": 180', '"battles": 60,\n  "maxSeconds": 5', SPEC)
    code, receipt = run(project, tmp_path / "out", "--profile", "刚开始", "--level", "1", "--level", "14")
    first, long = receipt["result"]["cells"]
    assert code == 1 and receipt["result"]["verdict"] == "errors" and long["errors"] and long["timeouts"], receipt
    assert long["errorTexts"] == ["InvalidOperationException: no target"] and long["wins"] + long["losses"] + long["timeouts"] + long["errors"] == 60
    record = tmp_path / "out/records" / long["record"]
    assert json.loads(record.read_text(encoding="utf-8"))["outcome"] == "error"
    code, receipt = replay(project, record)
    assert code == 0 and receipt["result"]["now"]["error"] == "InvalidOperationException: no target"


@pytest.mark.parametrize("change, code, text", [
    ((RULES, "using System;\n", "using System;\nusing UnityEngine;\n"), "BATTLE_NEEDS_UNITY", "TeamBattle.cs"),
    ((RULES, "int coins, skills;", "int coins skills;"), "BATTLE_COMPILE", "CS1002"),
    ((SPEC, "BattleFixture.TeamGame", "BattleFixture.Missing"), "BATTLE_GAME", "No type BattleFixture.Missing"),
    ((SPEC, "BattleFixture.TeamGame", "BattleFixture.TeamBattle"), "BATTLE_GAME", "IBattleGame"),
    ((SPEC, '"Assets/BattleFixture/Rules"', '"../outside"'), "BATTLE_PATH", "相对路径"),
    ((SPEC, '"battles": 500', '"battles": 0'), "BATTLE_SPEC", "0"),
    (("Assets/BattleFixture/Config/heroes.json", '"guard"', '"shield"'), "BATTLE_CANNOT_START", " / 1: KeyNotFoundException"),
])
def test_what_cannot_run_is_named(project, tmp_path, change, code, text):
    edit(project, change[1], change[2], change[0])
    exit_code, receipt = run(project, tmp_path / "out", "--battles", "5", "--level", "1")
    assert exit_code == 3 and receipt["error"]["code"] == code and text in receipt["error"]["message"], receipt


def test_levels_and_profiles_are_chosen_by_name(project, tmp_path):
    for options, code in ((("--level", "31"), "BATTLE_LEVEL"), (("--level", "8..3"), "BATTLE_LEVEL"), (("--profile", "nobody"), "BATTLE_PROFILE")):
        exit_code, receipt = run(project, tmp_path / "out", *options)
        assert exit_code == 3 and receipt["error"]["code"] == code
    spec = json.loads((project / SPEC).read_text(encoding="utf-8"))
    spec["levels"] = ["1-1", "1-2", "boss"]
    assert simulate.chosen_levels(spec, ["boss", "1-1..1-2"]) == ["1-1", "1-2", "boss"]
    Draft202012Validator(SPEC_DOCUMENT).validate(spec)


def test_only_differences_beyond_chance_are_jumps():
    def row(*wins, battles=200):
        return [dict(profile="p", level=str(index), winRate=win / battles, winRateRange=simulate.wilson(win, battles)) for index, win in enumerate(wins, 1)]

    kinds = lambda rows, points=20: [(jump["kind"], jump["level"]) for jump in simulate.find_jumps(rows, points)]
    assert kinds(row(200, 190, 180, 175)) == []
    assert kinds(row(190, 20, 185, 180)) == [("spike", "2")] and kinds(row(20, 190, 25)) == [("dip", "2")]
    assert kinds(row(190, 100, 10)) == [("harder", "2"), ("harder", "3")] and kinds(row(10, 190)) == [("easier", "2")]
    assert kinds(row(8, 5, battles=10)) == []  # Ten battles say nothing about 30 points.
    assert simulate.wilson(0, 100)[0] == 0 and simulate.wilson(100, 100) == [0.963, 1.0]


def test_battles_a_player_recorded_are_listed_with_their_seeds(project, tmp_path):
    result = run(project, tmp_path / "out", "--battles", "30", "--profile", "刚开始", "--level", "17")[1]["result"]
    folder = tmp_path / "run/battles"
    folder.mkdir(parents=True)
    assert records.collect(folder) is None and records.collect(tmp_path / "none") is None
    lost = json.loads((tmp_path / "out/records" / result["cells"][0]["record"]).read_text(encoding="utf-8"))
    (folder / "battle-0001.json").write_text(json.dumps(dict(lost, outcome="win")))
    (folder / "battle-0002.json").write_text(json.dumps(lost))
    (folder / "battle-0003.json").write_text("{")
    found = records.collect(folder)
    assert (found["recorded"], found["won"], found["notWonCount"], found["unreadable"]) == (3, 1, 1, 1)
    assert found["notWon"][0]["file"] == "battles/battle-0002.json" and found["notWon"][0]["seed"] == lost["seed"] and found["notWon"][0]["level"] == "17"
