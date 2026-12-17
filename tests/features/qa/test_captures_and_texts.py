import json
from pathlib import Path

from PIL import Image
import pytest

from grea.development.qa_captures import plan, settings
from grea.development.qa_captures_compare import compare
from grea.development.qa_text_audit import audit, audit_log, check, compile_rules
from grea.kernel.errors import DevelopmentError

RESULTS = "grea-qa-progression-results/1"


def scenario(tmp_path, name, steps, **extra):
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(dict(id=name, steps=steps, **extra)))
    return str(path)


def planned(tmp_path, cases, selected=None, **config):
    rows = plan(cases, tmp_path / "copies", tmp_path / "captures", settings(config), selected)
    return rows, {row["id"]: json.loads(Path(row["scenario"]).read_bytes())["steps"] for row in rows}


def test_the_best_moment_is_a_step_that_already_checks_the_window(tmp_path):
    steps = [{"root": "main", "click": "@Shop", "observe": "shop"}, {"root": "shop", "text": ["Gold"]}]
    _, copies = planned(tmp_path, [dict(id="a", scenario=scenario(tmp_path, "a", steps))])
    assert [s.get("captureViewport", False) for s in copies["a"]] == [True, False, True]
    # "main" is only clicked, so a read-only step goes in front of the click.
    assert copies["a"][0] == {"root": "main", "observe": "main", "label": "capture main", "wait": 2, "captureViewport": True}


def test_pictures_are_spread_over_cases_and_stay_out_of_unselected_ones(tmp_path):
    cases = [dict(id=name, scenario=scenario(tmp_path, name, [{"root": "shop"}])) for name in "abcd"]
    rows, copies = planned(tmp_path, cases, selected={"b", "c", "d"}, perWindow=2)
    assert [name for name, steps in copies.items() if steps[0].get("captureViewport")] == ["b", "c"]
    assert rows[1]["env"] == {"GREA_STEPS_CAPTURE_DIR": str(tmp_path / "captures/b")} and "env" not in cases[1]


def test_nothing_is_photographed_right_before_a_window_that_fades(tmp_path):
    steps = [{"root": "shop", "click": "@Buy", "observe": "shop"}, {"root": "tip", "text": ["Bought"]}, {"root": "/shop/row"}]
    _, copies = planned(tmp_path, [dict(id="a", scenario=scenario(tmp_path, "a", steps))], skip=["tip"])
    assert [s["root"] for s in copies["a"] if s.get("captureViewport")] == ["shop"]
    assert "captureViewport" not in copies["a"][1] and copies["a"][1]["click"] == "@Buy"


def test_no_settle_time_is_added_before_a_window_that_comes_up_by_itself(tmp_path):
    steps = [{"root": "bag", "click": "@Upgrade", "observe": "bag", "wait": 0.15}, {"root": "done", "text": ["Upgraded"]},
             {"root": "bag", "text": ["2"]}, {"root": "bag", "click": "@Back", "observe": "main", "captureViewport": True, "wait": 0.1}]
    _, copies = planned(tmp_path, [dict(id="a", scenario=scenario(tmp_path, "a", steps))])
    assert copies["a"][0] == steps[0] and copies["a"][1]["captureViewport"] and copies["a"][2]["captureViewport"]
    assert copies["a"][3] == steps[3]  # a picture the scenario already takes keeps its own timing


def test_copies_keep_the_names_that_project_hooks_read_from_the_path(tmp_path):
    folder = tmp_path / "group/scenarios"
    folder.mkdir(parents=True)
    case = dict(id="g/a", scenario=scenario(folder, "entry-one", [{"root": "x"}]),
                cold=dict(scenario=scenario(folder, "entry-one-cold", [{"root": "x"}])))
    (row,), _ = planned(tmp_path, [case])
    assert Path(row["scenario"]) == tmp_path / "copies/g/a/main/group/scenarios/entry-one.json"
    assert Path(row["cold"]["scenario"]) == tmp_path / "copies/g/a/cold/group/scenarios/entry-one-cold.json"


def test_an_invalid_window_pattern_is_rejected():
    with pytest.raises(ValueError, match="captureWindows.window"):
        settings(dict(window="("))


@pytest.mark.parametrize("text, rule", [
    ("1038900017", "raw-id"), ("<color=#fff>20010007</color>", "raw-id"), ("draw {0} times", "placeholder"),
    ("NaN", "program-value"), ("System.Int32[]", "program-value"), ("no text, id:1", "missing"),
    ("5000", None), ("01:59:44", None), ("12345678901", None), ("null pointer club", None), ("", None),
])
def test_text_rules(text, rule):
    assert check(text, compile_rules(dict(patterns=[dict(id="missing", pattern=r"no text, id:\d+")]))) == rule


def test_text_rules_reject_bad_input():
    for patterns in ([dict(id="raw-id", pattern="x")], [dict(id="a", pattern="(")]):
        with pytest.raises(ValueError):
            compile_rules(dict(patterns=patterns))


LOG = """GREA-STEPS t shop main start view=750x1334 steps=2
GREA-STEPS t shop main observe root=/UI/shop text=Shop|1038900017
GREA-STEPS t shop main screen text=Shop|1038900017|draw {0} times
GREA-STEPS t shop main step=0 root=shop label=open
GREA-STEPS t shop main observe root=/UI/shop text=Shop|1038900017|20010007
other line text=1038900018
"""


def test_a_text_is_listed_once_with_its_window_and_first_step(tmp_path):
    (tmp_path / "player.log").write_text(LOG)
    assert audit_log(tmp_path / "player.log", compile_rules()) == [
        dict(rule="raw-id", text="1038900017", root="/UI/shop", step=0),
        dict(rule="placeholder", text="draw {0} times", root="screen", step=0),
        dict(rule="raw-id", text="20010007", root="/UI/shop", step=1)]
    assert audit_log(tmp_path / "absent.log", compile_rules()) == []


def run_of(root, name, colours):
    """A finished suite with one case per colour; every case photographs its window once."""
    cases = []
    for case, colour in colours.items():
        run = root / name / case
        run.mkdir(parents=True)
        Image.new("RGB", (75, 133), colour).save(run / "shot.png")
        (run / "player.log").write_text(LOG + f"GREA-STEPS t {case} main capture step=0 size=75x133 path={run / 'shot.png'}\n")
        path = scenario(run, case, [{"root": "shop", "label": "open"}])
        cases.append(dict(id=case, status="passed", runDir=str(run), scenario=path, cold=None))
    (root / name / "results.json").write_text(json.dumps(dict(schemaVersion=1, contract=RESULTS, cases=cases)))
    return root / name


def test_audit_merges_cases_and_rejects_other_files(tmp_path):
    run = run_of(tmp_path, "run", dict(a="red", b="red"))
    result = audit([run], tmp_path / "audit", ignore=[r"\{0\}"])
    assert (result["status"], result["casesWithIssues"], result["issues"]) == ("partial", 2, 2)
    rows = json.loads(Path(result["report"]).read_bytes())["issues"]
    assert rows[0] == dict(rule="raw-id", text="1038900017", roots=["/UI/shop"], cases=["a", "b"])
    other = tmp_path / "other.json"
    other.write_text("{}")
    with pytest.raises(DevelopmentError, match="QA_TEXT_AUDIT_INPUT"):
        audit([other], tmp_path / "rejected")


def test_compare_ranks_changes_and_limits_one_window(tmp_path):
    old = run_of(tmp_path, "old", dict(a="black", b="black", c="black", gone="black"))
    new = run_of(tmp_path, "new", dict(a="black", b="white", c="#606060", extra="white"))
    result = compare(old, new, tmp_path / "page", per_window=1)
    document = json.loads(Path(result["report"]).read_bytes())
    assert [(row["case"], row["changed"]) for row in document["pairs"]] == [("b", 1.0), ("c", 1.0), ("a", 0.0)]
    assert [row["case"] for row in document["unpaired"]] == ["extra"]
    assert result["counts"]["shown"] == 1 and len(list((tmp_path / "page/images").iterdir())) == 2
    page = Path(result["page"]).read_text()
    assert page.count("<figure>") == 1 and "images/0001-old.jpg" in page
    assert document["visual"] == "not_judged"


def test_an_inserted_step_does_not_break_the_pairing(tmp_path):
    old, new = (run_of(tmp_path, name, dict(a="black")) for name in ("old", "new"))
    log = new / "a/player.log"
    log.write_text(log.read_text().replace("capture step=0", "capture step=1"))
    steps = [{"root": "main"}, {"root": "shop"}]
    (new / "a/a.json").write_text(json.dumps(dict(id="a", steps=steps)))
    assert compare(old, new, tmp_path / "page")["counts"]["pairs"] == 1
