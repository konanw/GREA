"""What the calibration says about hand-made players, and what it refuses to read."""

import json

import pytest

from grea.development.server_calibrate import calibrate, middle
from grea.kernel.errors import DevelopmentError

HEAD = {"contract": "grea-progress/1", "step": "progress/levels", "idleMinutes": 10}
LIMITS = {"ratio": 1.5, "stopShare": 0.3, "quietMinutes": 1000, "minPlayers": 4}


def player(number, *reached, played=None, quiet=5000):
    end = played if played is not None else reached[-1] if reached else 0
    return {"id": f"{number:016x}", "steps": [{"step": n, "played": at, "elapsed": at * 2} for n, at in enumerate(reached, 1)], "played": end, "elapsed": end * 2, "quiet": quiet}


@pytest.fixture
def folder(tmp_path):
    made = tmp_path / "真人 一"
    made.mkdir()
    return made


def export(folder, *players, name="data.jsonl", newline="\n", **head):
    path = folder / name
    rows = [{**HEAD, "players": len(players), "skipped": 0, **head}, *players]
    path.write_bytes(newline.join(json.dumps(row, ensure_ascii=False) for row in rows).encode("utf-8"))
    return path


def plan(folder, *minutes, measure="played", **limits):
    path = folder / "plan.json"
    path.write_text(json.dumps({"contract": "grea-progress-plan/1", "measure": measure, "limits": {**LIMITS, **limits},
                                "steps": [{"step": n, "name": f"第 {n} 关", "minutes": m} for n, m in enumerate(minutes, 1)]}, ensure_ascii=False), encoding="utf-8")
    return path


def kinds(report):
    return [[f["kind"] for f in s["findings"]] for s in report["stretches"]]


def test_half_of_the_players():
    assert middle([]) == (None, None)
    assert middle([(1, True), (2, True), (3, True), (9, True)]) == (2, None)
    # Two of four are through; whoever is still at it after 5 minutes needs longer than 5.
    assert middle([(1, True), (5, False), (6, False), (7, True)]) == (7, None)
    assert middle([(1, True), (5, False), (6, False), (7, False)]) == (None, 7)


def test_every_kind_of_finding(folder):
    people = [player(n, 10, 12, 40) for n in range(5)] + [player(n, 10, played=11) for n in range(5, 9)] + [player(9, 10, played=11, quiet=3)]
    report = calibrate(export(folder, *people), plan(folder, 10, 20, 30), folder / "out", export(folder, *[player(n, 10, 18, 22) for n in range(5)], name="bots.jsonl"))
    assert report["verdict"] == "findings" and report["status"] == "failed"
    assert kinds(report) == [[], ["fast", "stops", "simulation"], ["slow", "simulation"]]
    second = report["stretches"][1]["real"]
    assert (second["began"], second["passed"], second["stopped"], second["going"]) == (10, 5, 4, 1) and second["minutes"] == 2
    text = (folder / "out/calibration.md").read_text(encoding="utf-8")
    assert "10 人走到这里，4 人停下了（40%）" in text and "是目标的 2.8 倍" in text


def test_a_wall_nobody_passed_is_slow_too(folder):
    report = calibrate(export(folder, *[player(n, 10, played=60, quiet=1) for n in range(6)]), plan(folder, 10, 20), folder / "out")
    assert kinds(report) == [[], ["slow"]] and report["stretches"][1]["real"] == {
        "began": 6, "passed": 0, "stopped": 0, "going": 6, "minutes": None, "atLeast": 50, "total": None}
    assert "至少 50 分钟" in (folder / "out/calibration.md").read_text(encoding="utf-8")


def test_players_who_are_not_there_yet_do_not_make_it_slow_or_fast(folder):
    few = calibrate(export(folder, *[player(n, 10, played=12, quiet=1) for n in range(6)]), plan(folder, 10, 20), folder / "few")
    assert few["verdict"] == "clear"
    none = calibrate(export(folder, *[player(n, 10) for n in range(3)]), plan(folder, 10), folder / "none")
    assert none["verdict"] == "incomplete" and none["status"] == "not_run" and "人太少，没有判断" in (folder / "none/calibration.md").read_text(encoding="utf-8")
    calibrate(export(folder), plan(folder, 10), folder / "empty")


def test_by_the_clock(folder):
    report = calibrate(export(folder, *[player(n, 10) for n in range(4)]), plan(folder, 20, measure="elapsed"), folder / "out")
    assert report["verdict"] == "clear" and report["stretches"][0]["real"]["minutes"] == 20


@pytest.mark.parametrize("extra", [{"name": "小明"}, {"account": "password:xiaoming"}, {"id": "password:xiaoming"}, {"createdAt": "2026-01-01"}])
def test_anything_but_numbers_is_refused_and_not_repeated(folder, extra):
    with pytest.raises(DevelopmentError) as error:
        calibrate(export(folder, {**player(1, 10), **extra}), plan(folder, 10), folder / "out")
    assert "xiaoming" not in str(error.value) and "小明" not in str(error.value) and not (folder / "out").exists()
    with pytest.raises(DevelopmentError):
        calibrate(export(folder, player(1, 10), realm="s1"), plan(folder, 10), folder / "out")


def test_other_files_that_cannot_be_right(folder):
    good, target = export(folder, *[player(n, 10) for n in range(4)], newline="\r\n"), plan(folder, 10)
    assert calibrate(good, target, folder / "windows")["verdict"] == "clear"
    with pytest.raises(ValueError, match="already exists"):
        calibrate(good, target, folder / "windows")
    bad = [export(folder, player(1, 10), name="short.jsonl", players=2), folder / "missing.jsonl",
           export(folder, {**player(1), "steps": [{"step": 2, "played": 1, "elapsed": 1}]}, name="gap.jsonl")]
    for path in bad:
        with pytest.raises(DevelopmentError):
            calibrate(path, target, folder / "out")
    with pytest.raises(DevelopmentError, match="same --step"):
        calibrate(good, target, folder / "out", export(folder, name="other.jsonl", idleMinutes=5))
    with pytest.raises(DevelopmentError, match="rise"):
        calibrate(good, plan(folder, 10, 10), folder / "out")
