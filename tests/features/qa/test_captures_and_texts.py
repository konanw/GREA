import json
from pathlib import Path

from PIL import Image
import pytest

from grea.development.qa_captures import index, plan, settings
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
    assert copies["a"][0] == {"root": "main", "observe": "main", "label": "capture main", "wait": 2, "captureViewport": True,
                                 "note": "grea:capture-before", "timeout": 80}
    assert copies["a"][2]["note"] == "grea:capture"  # the runner must not fail the case over a picture GREA added


def test_pictures_are_spread_over_cases_and_stay_out_of_unselected_ones(tmp_path):
    cases = [dict(id=name, scenario=scenario(tmp_path, name, [{"root": "shop"}])) for name in "abcd"]
    rows, copies = planned(tmp_path, cases, selected={"b", "c", "d"}, perWindow=2)
    assert [name for name, steps in copies.items() if steps[0].get("captureViewport")] == ["b", "c"]
    assert rows[1]["env"] == {"GREA_STEPS_CAPTURE_DIR": str(tmp_path / "captures/b"), "GREA_STEPS_PICTURES": "1"} and "env" not in cases[1]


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


def test_an_inserted_step_waits_as_long_as_the_step_behind_it(tmp_path):
    steps = [{"root": "battle", "click": "Start", "observe": "battle"},
             {"root": "settle", "click": "Continue", "timeout": 420}, {"root": "main", "click": "Bag"}]
    _, copies = planned(tmp_path, [dict(id="a", scenario=scenario(tmp_path, "a", steps, startupWait=95))])
    inserted = {step["root"]: step for step in copies["a"] if step.get("label", "").startswith("capture ")}
    assert inserted["settle"]["timeout"] == 420
    assert "timeout" not in inserted["main"]  # the step behind it has the default wait, and so has the picture


def test_a_step_moved_off_the_first_place_keeps_the_startup_wait(tmp_path):
    for name, extra, seconds in (("own", dict(startupWait=95), 95), ("default", {}, 80)):
        path = scenario(tmp_path, name, [{"root": "login", "click": "Enter"}], **extra)
        _, copies = planned(tmp_path / name, [dict(id=name, scenario=path)])
        assert [(step["root"], step["timeout"]) for step in copies[name]] == [("login", seconds)] * 2


def test_the_only_moment_of_a_window_is_tried_without_extra_wait(tmp_path):
    steps = [{"root": "bag", "click": "@Upgrade", "observe": "forge", "wait": 0.15}, {"root": "done", "text": ["Upgraded"]}]
    alone = [dict(id="a", scenario=scenario(tmp_path, "a", steps))]
    _, copies = planned(tmp_path / "one", alone)
    forge = next(step for step in copies["a"] if step.get("observe") == "forge")
    assert forge["captureViewport"] and forge["wait"] == 0.15
    # Any better moment of the suite makes the risky one unnecessary.
    better = [*alone, dict(id="b", scenario=scenario(tmp_path, "b", [{"root": "forge", "text": ["Forge"]}]))]
    _, copies = planned(tmp_path / "two", better)
    assert not any(step.get("captureViewport") for step in copies["a"] if step.get("observe") == "forge")


def test_the_window_left_after_another_one_closed_is_photographed(tmp_path):
    steps = [{"root": "popup", "click": "Close", "waitClosed": True, "observe": "main"}]
    _, copies = planned(tmp_path, [dict(id="a", scenario=scenario(tmp_path, "a", steps))])
    assert copies["a"][-1]["captureViewport"]


def photographed(tmp_path, steps, log, **config):
    """captures/index.json and the returned counts of a one-case run that wrote these log lines."""
    (case,), _ = planned(tmp_path, [dict(id="a", scenario=scenario(tmp_path, "a", steps))], **config)
    run = tmp_path / "run"
    run.mkdir()
    (run / "player.log").write_text("".join(f"GREA-STEPS t a main {line}\n" for line in log), encoding="utf-8")
    counts = index(tmp_path, [dict(id="a", status="passed", runDir=str(run), scenario=case["scenario"], cold=None)], settings(config))
    return json.loads((tmp_path / "captures/index.json").read_bytes()), counts


def test_the_index_says_why_a_window_has_no_picture(tmp_path):
    steps = [{"root": "main", "text": ["Go"]}, {"root": "shop", "text": ["Gold"]}, {"root": "bag", "text": ["2"]},
             {"root": "forge", "waitClickRoot": "popup", "waitClick": "Ok", "click": "@Back"}, {"root": "tip", "text": ["Done"]}]
    document, counts = photographed(tmp_path, steps, ["capture skipped step=0 detail=no end of frame within 5 s",
                                                      f"capture step=1 size=2x2 path={tmp_path / 'a.png'}"], skip=["tip"])
    missing = {row["window"]: (row["reason"], row["detail"]) for row in document["missing"]}
    assert missing["main"] == ("capture-failed", "no end of frame within 5 s")
    assert missing["bag"][0] == "step-not-reached" and missing["tip"][0] == "skipped"
    assert missing["forge"] == ("no-stable-moment", "popup may cover it until the step dismisses it")
    assert counts["missing"]["capture-failed"] == 1 and counts["interrupted"] == []
    assert "popup may cover it" in (tmp_path / "captures/index.md").read_text(encoding="utf-8")


def test_a_case_ended_by_a_picture_in_an_older_player_is_listed(tmp_path):
    steps = [{"root": "main", "text": ["Go"]}, {"root": "settle", "click": "Continue", "timeout": 420}]
    document, counts = photographed(tmp_path, steps, ["blocked step=1 root=settle click= detail=root absent"])
    assert counts["interrupted"] == ["a"] and document["interrupted"][0]["window"] == "settle"
    # The project's own step failing at the same window is the case's own result.
    other = tmp_path / "other"
    other.mkdir()
    _, counts = photographed(other, steps, ["blocked step=2 root=settle click=Continue detail=root absent"])
    assert counts["interrupted"] == []


def test_the_time_for_pictures_is_not_taken_from_the_case(tmp_path):
    steps = [{"root": "main", "click": "Go", "observe": "shop", "wait": 0.5}, {"root": "shop", "text": ["Gold"]}]
    (case,), _ = planned(tmp_path, [dict(id="a", scenario=scenario(tmp_path, "a", steps))], settleSeconds=3)
    assert case["captureSeconds"] == 3 + 1 + 1  # settling in front of the click, and two pictures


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


def suite_of(root, logs, **cold):
    """Suite results of one case per log; None is a case that never ran."""
    cases = []
    for case, log in logs.items():
        run = root / "suite" / case
        run.mkdir(parents=True)
        if log is not None:
            (run / "player.log").write_text(log, encoding="utf-8")
        if case in cold:
            (run / "cold").mkdir()
            (run / "cold/player.log").write_text(cold[case], encoding="utf-8")
        cases.append(dict(id=case, status="passed", runDir=str(run) if log is not None else None,
                          cold=dict(status="passed") if case in cold else None))
    (root / "suite/results.json").write_text(json.dumps(dict(schemaVersion=1, contract=RESULTS, cases=cases)), encoding="utf-8")
    return root / "suite"


GOOD = "GREA-STEPS t a main observe root=/UI/shop text=Shop|Gold\nGREA-STEPS t a main screen text=Shop\n"
DRIVEN = "Player started\n[driver] tap shop\n"


def test_logs_without_texts_are_not_checked(tmp_path):
    result = audit([suite_of(tmp_path, dict(a=DRIVEN, b="", c="GREA-STEPS t c main observe root=/UI/art text=\n"))], tmp_path / "out")
    document = json.loads(Path(result["report"]).read_bytes())
    assert (result["status"], result["outcome"], document["status"]) == ("not_checked",) * 3
    assert (result["textsRead"], result["casesChecked"], result["casesTotal"]) == (0, 0, 3)
    assert [(row["case"], row["reason"]) for row in document["notChecked"]] == [
        ("a", "no-text-lines"), ("b", "no-text-lines"), ("c", "windows-without-text")]
    assert "GREA_STEPS_SCREEN_TEXT" in document["needs"] and "Not checked" in Path(result["markdown"]).read_text(encoding="utf-8")


def test_only_texts_that_were_read_make_a_run_clean(tmp_path):
    result = audit([suite_of(tmp_path, dict(a=GOOD, b=GOOD), b=GOOD)], tmp_path / "out")
    assert (result["status"], result["outcome"], result["textsRead"], result["notChecked"]) == ("ok", "clean", 9, 0)


def test_cases_without_texts_stay_visible_beside_checked_ones(tmp_path):
    folder = suite_of(tmp_path, dict(a=GOOD, b=DRIVEN, c=GOOD, d=None), c=DRIVEN)
    result = audit([folder], tmp_path / "out")
    document = json.loads(Path(result["report"]).read_bytes())
    assert (result["status"], document["status"], document["casesChecked"], document["casesTotal"]) == ("partial", "partly_checked", 2, 4)
    assert [(row["case"], row["phase"], row["reason"]) for row in document["notChecked"]] == [
        ("b", "main", "no-text-lines"), ("c", "cold", "no-text-lines"), ("d", "main", "not-run")]


def test_a_missing_check_does_not_exit_with_success(tmp_path):
    from argparse import Namespace
    from grea.development.result import development_result

    arguments = Namespace(command="qa", action="text-audit")
    receipt, code = development_result(arguments, operation=lambda _: audit([suite_of(tmp_path, dict(a=DRIVEN))], tmp_path / "out"))
    assert (receipt["status"], receipt["data"]["status"], code) == ("not_run", "not_checked", 3)


def test_compare_without_pictures_is_not_checked(tmp_path):
    folder = suite_of(tmp_path, dict(a=GOOD))
    result = compare(folder, folder, tmp_path / "page")
    assert (result["status"], result["counts"]["pairs"]) == ("not_checked", 0)


def test_a_change_of_colour_alone_counts_as_a_change(tmp_path):
    from PIL import Image, ImageDraw

    from grea.development.qa_captures_compare import measure

    # A button that turns from red to green of the same brightness: in grey nothing has happened.
    for name, colour in (("old", (200, 40, 40)), ("new", (40, 121, 40))):
        image = Image.new("RGB", (750, 1334), (90, 90, 90))
        ImageDraw.Draw(image).rectangle((0, 0, 749, 666), fill=colour)
        image.save(tmp_path / f"{name}.png")
    with Image.open(tmp_path / "old.png") as old, Image.open(tmp_path / "new.png") as new:
        assert abs(old.convert("L").getpixel((9, 9)) - new.convert("L").getpixel((9, 9))) < 6
    changed, mean, sizes = measure(tmp_path / "old.png", tmp_path / "new.png")
    assert 0.49 < changed < 0.51 and mean > 50 and not sizes
    assert measure(tmp_path / "old.png", tmp_path / "old.png") == (0, 0, False)
