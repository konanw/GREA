"""Players without anybody in front of them: the command against the server of the sample game, and the page for people."""

import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from grea.contracts.player_run import RUN, SIDE_BY_SIDE
from grea.development import server_players as players

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "examples/firefly-ferry"
READY = "GREA_SERVER_READY "
needs_go = pytest.mark.skipif(shutil.which("go") is None, reason="needs the Go toolchain")


@pytest.fixture(scope="module")
def ferry(tmp_path_factory):
    """The sample's server as a project of its own, on the framework of this checkout, with a running local server."""
    from grea.development.server_framework import sync

    root = tmp_path_factory.mktemp("渡口 ferry")
    server = root / "Server"
    shutil.copytree(EXAMPLE / "Server", server, ignore=shutil.ignore_patterns("bin", "data"))
    sync(server, build=False)
    bundle, data = root / "bundle", root / "data"
    bundle.mkdir()
    settings = json.loads((server / "configs/local/server.json").read_text(encoding="utf-8"))
    settings["gateway"].update(clientRate=1000, clientBurst=4000)  # every player comes from this address
    (bundle / "server.json").write_text(json.dumps(settings), encoding="utf-8")
    shutil.copyfile(EXAMPLE / "Project/Assets/Game/Content/Config/store.json", bundle / "store.json")
    program = players.build(server, "./cmd/server", root)
    running = subprocess.Popen([str(program), "companion", "-bundle", str(bundle), "-data", str(data), "-watch-stdin"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    line = next(line for line in running.stdout if line.startswith(READY))
    yield dict(project=server, url=json.loads(line[len(READY):])["url"], secret=data / "companion.credential", pid=running.pid)
    running.stdin.close()
    assert running.wait(timeout=30) == 0


def grea(*args):
    done = subprocess.run([sys.executable, str(ROOT / "launch.py"), *map(str, args)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    return done, json.loads(done.stdout) if done.stdout.lstrip().startswith("{") else None


@needs_go
def test_players_join_in_groups_lose_connections_and_are_measured(ferry, tmp_path):
    out = tmp_path / "第一次"
    done, result = grea("server", "players-live", "--project", ferry["project"], "--out", out, "--url", ferry["url"], "--credential-file", ferry["secret"],
                        "--players", 9, "--group", 3, "--group-every", "1.5s", "--for", "10s", "--drop", 2, "--drop-every", "2s", "--sample-every", "2s",
                        "--speed", 1200, "--server-pid", ferry["pid"], "--set", "harder=0")
    assert done.returncode == 0, done.stdout + done.stderr
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    Draft202012Validator(RUN).validate(report)
    assert result["status"] == "ok" and report["players"] == 9 and report["drops"] >= 4 and report["rejoins"] >= 4 and not report["errors"]
    assert report["steps"][0]["reached"] == 9 and report["steps"][0]["did"]["渡河"]["middle"] >= 1
    assert [s["joined"] for s in report["samples"]][-1] == 9 and report["samples"][0]["joined"] < 9
    page = (out / "report.md").read_text(encoding="utf-8")
    assert "不是战斗算出来的" in page and "第 1 关" in page and "9 个玩家" in page
    if os.name != "nt":
        assert any(row.get("serverMegabytes", 0) > 1 for row in report["machine"]["load"]) and "服务器内存" in page
    assert not list(tmp_path.glob(".players-*"))


@needs_go
def test_a_server_that_does_not_answer_is_no_success(ferry, tmp_path):
    done, result = grea("server", "players-live", "--project", ferry["project"], "--out", tmp_path / "out", "--url", "http://127.0.0.1:9",
                        "--credential-file", ferry["secret"], "--players", 2, "--for", "3s")
    assert done.returncode == 1 and result["status"] == "partial" and result["result"]["data"]["errors"] >= 2
    assert "connect:" in (tmp_path / "out/report.md").read_text(encoding="utf-8")


@needs_go
def test_mistakes_are_told_before_anybody_plays(ferry, tmp_path):
    base = ("server", "players-live", "--project", ferry["project"], "--url", ferry["url"], "--credential-file", ferry["secret"])
    for extra, message in ((("--set", "harder=11"), "crossings 1 to 10"), (("--set", "nothing=1"), "nothing"), (("--set", "players=3"), "use --players"),
                           (("--set", "harder"), "NAME=VALUE"), (("--package", "./cmd/none"), "no package folder"), (("--drop", 1), "time between two drops")):
        done, _ = grea(*base, "--out", tmp_path / "out", *extra)
        assert done.returncode not in (0, 1) and message in done.stdout + done.stderr, extra
        assert not (tmp_path / "out").exists()
    (tmp_path / "out").mkdir()
    done, _ = grea(*base, "--out", tmp_path / "out")
    assert done.returncode not in (0, 1) and "exists already" in done.stdout + done.stderr


@needs_go
def test_the_same_seed_gives_the_same_week_and_a_harder_crossing_is_found(ferry, tmp_path):
    # The rules need the product table where the sample keeps it.
    shutil.copytree(EXAMPLE / "Project/Assets/Game/Content/Config", ferry["project"].parent / "Project/Assets/Game/Content/Config", dirs_exist_ok=True)
    base = ("server", "players-fast", "--project", ferry["project"], "--players", 80)
    reports = []
    for name in ("一", "二"):
        done, result = grea(*base, "--for", "7d", "--set", "sitting=40m", "--drop", 2, "--drop-every", "5h", "--out", tmp_path / name)
        assert done.returncode == 0 and result["status"] == "ok", done.stdout + done.stderr
        reports.append(json.loads((tmp_path / name / "report.json").read_text(encoding="utf-8")))
        Draft202012Validator(RUN).validate(reports[-1])
        assert reports[-1].pop("machine")["seconds"] < 120
    assert reports[0] == reports[1] and reports[0]["seconds"] == 7 * 86400 and reports[0]["steps"][-1]["reached"] == 80
    page = (tmp_path / "一/report.md").read_text(encoding="utf-8")
    assert "7 天" in page and "虚拟时间" in page and "不是战斗算出来的" in page and "机器负载" not in page

    done, result = grea(*base, "--for", "8h", "--set", "harder=7", "--against-set", "harder=0", "--out", tmp_path / "并排")
    assert done.returncode == 0, done.stdout + done.stderr
    comparison = json.loads((tmp_path / "并排/comparison.json").read_text(encoding="utf-8"))
    Draft202012Validator(SIDE_BY_SIDE).validate(comparison)
    # Only one crossing takes more attempts. Later ones may take fewer: who tried more often has a stronger boat by then.
    harder = [s["name"] for s in comparison["steps"] for c in s["changes"] if (c["what"], c["kind"], c["direction"]) == ("attempts", "渡河", 1)]
    assert harder == ["第 7 关"], comparison["steps"]
    page = (tmp_path / "并排/comparison.md").read_text(encoding="utf-8")
    assert "**第 7 关**：渡河要得多了" in page and page.index("渡河要得多了") < page.index("花的时间长了")
    assert (tmp_path / "并排/before/report.md").is_file() and (tmp_path / "并排/after/run.log").is_file()

    done, result = grea("server", "players-compare", "--before", tmp_path / "一", "--after", tmp_path / "二/report.json", "--out", tmp_path / "一样")
    assert done.returncode == 0 and result["result"]["data"]["changed"] == [] and "没有。" in (tmp_path / "一样/comparison.md").read_text(encoding="utf-8")


@needs_go
def test_two_running_servers_are_played_at_the_same_time(ferry, tmp_path):
    out = tmp_path / "out"
    done, result = grea("server", "players-live", "--project", ferry["project"], "--out", out, "--url", ferry["url"], "--credential-file", ferry["secret"],
                        "--against-url", ferry["url"], "--players", 4, "--for", "4s", "--sample-every", "1s", "--speed", 1200, "--server-pid", ferry["pid"])
    assert done.returncode == 0, done.stdout + done.stderr
    comparison = json.loads((out / "comparison.json").read_text(encoding="utf-8"))
    Draft202012Validator(SIDE_BY_SIDE).validate(comparison)
    assert [s["name"] for s in comparison["sides"]] == ["旧", "新"] and all(s["middleMs"] > 0 for s in comparison["sides"])
    page = (out / "comparison.md").read_text(encoding="utf-8")
    assert "九成五请求在几毫秒内" in page and "人数少于 20 个" in page


SPREAD = dict(low=1, middle=2.25, high=3)
REPORT = dict(contract="grea-player-run", schemaVersion=1, kind="live", seed=1, players=4, ended=1, seconds=90, speed=1,
              steps=[dict(name="到了 | 村口", reached=4, stopped=3, did={"打怪": SPREAD}, minutes=SPREAD, own=dict(did={"打怪": SPREAD}, minutes=SPREAD)), dict(name="出村", reached=0, stopped=0, did={}, minutes=dict(low=0, middle=0, high=0), own=dict(did={}, minutes=dict(low=0, middle=0, high=0)))],
              refused=[dict(what="买", code="NO_COINS", count=44000)], errors=[], drops=0, rejoins=0, rejoinMs=dict(low=0, middle=0, high=0), requests=10, slowestMs=812.4,
              samples=[dict(seconds=30, joined=4, online=4, acts=9, requests=10, middleMs=1.5, highMs=20, rejoins=0, errors=0)],
              machine=dict(system="Linux x86_64", processors=4, seconds=90, load=[dict(seconds=0, machine=1), dict(seconds=30, machine=9)]))


def test_the_page_shows_what_was_refused_who_stopped_and_how_busy_the_machine_was():
    Draft202012Validator(RUN).validate(REPORT)
    page = players.page(REPORT)
    assert "| 到了 \\| 村口 | 4 | 1 / 2.2 / 3 | 1 / 2.2 / 3 | 3 |" in page
    assert "| 出村 | 0 | – | – | – |" in page
    assert "| 买 | NO_COINS | 44000 |" in page and "没有自己断的" in page
    assert "负载 1 到 9" in page and "负载超过处理器个数" in page
    assert players.verdict(REPORT) == "ok"
    broken = copy.deepcopy(REPORT)
    broken["errors"] = [dict(text="act: closed", count=2)]
    broken["machine"]["load"] = [dict(seconds=0)]
    assert players.verdict(broken) == "partial" and "| act: closed | 2 |" in players.page(broken) and "不报负载" in players.page(broken)


def with_step(attempts, minutes, reached=40):
    report = copy.deepcopy(REPORT)
    report["players"], step = 40, report["steps"][0]
    step["reached"], step["own"] = reached, dict(did={"打怪": dict(zip(("low", "middle", "high"), attempts))}, minutes=dict(zip(("low", "middle", "high"), minutes)))
    return report


def test_a_change_needs_more_than_a_jump_of_the_middle():
    old = with_step((1, 2, 4), (2, 5, 9))
    changes = lambda new: [(c["what"], c["direction"]) for c in players.compare(old, new, players.NAMES)["steps"][0]["changes"]]
    assert changes(old) == []
    assert changes(with_step((1, 3, 4), (2, 5, 9))) == []  # only the middle of small counts moved
    assert changes(with_step((1, 3, 6), (2, 5, 9))) == [("attempts", 1)]
    assert changes(with_step((1, 2, 4), (1, 3, 5))) == [("minutes", -1)]
    assert changes(with_step((1, 2, 4), (2, 5, 9), reached=30)) == [("reached", -1)]
    page = players.comparison_page(players.compare(old, with_step((1, 2, 4), (1, 3, 5)), players.NAMES))
    assert "次数没变，差在每次花的时间" in page
    other = copy.deepcopy(old)
    other["steps"][0]["name"] = "别的"
    with pytest.raises(ValueError, match="different steps"):
        players.compare(old, other, players.NAMES)


def test_only_reports_are_compared(tmp_path):
    (tmp_path / "report.json").write_text('{"contract":"something"}', encoding="utf-8")
    with pytest.raises(ValueError, match="no grea-player-run report"):
        players.read(tmp_path)
    with pytest.raises(ValueError, match="no report at"):
        players.read(tmp_path / "none")


def test_times_with_days():
    from grea.features.server.players import _duration, _seconds

    assert _duration("7d") == "168h" and _duration("1.5d") == "36h" and _duration("1h30m") == "1h30m" and _seconds("1h30m") == 5400
    for wrong in ("", "7", "0s", "3w", "-1h", "1h x"):
        with pytest.raises(argparse.ArgumentTypeError):
            _duration(wrong)


def test_processor_times_of_ps():
    assert [players._clock(t) for t in ("0:01.50", "12:30", "1:02:03", "2-01:00:00")] == [1.5, 750, 3723, 176400]
