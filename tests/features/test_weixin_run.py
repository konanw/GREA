"""weixin-run with a stand-in for the DevTools that opens the copy and plays the game's part."""

import contextlib
import io
import json
import os
import re
import sys

import pytest
from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.weixin import RUN_DOCUMENT
from grea.features.build import weixin_check, weixin_run, weixin_send
from tests.features import weixin_samples as made

unix = pytest.mark.skipif(os.name == "nt", reason="The stand-in tool is a script with an interpreter line")
MIB = 1024**2

# What the game does: {"start": seconds or null, "memory": bytes, "canvas": [w, h], "speed": frames per second, "lines": [...], "picture": "game" or "black"}
TOOL = '''#!{python}
import base64, io, json, os, re, sys, threading, time, urllib.request
from pathlib import Path
from PIL import Image
here = Path(__file__).parent
words = sys.argv[1:]
with (here / "calls.txt").open("a") as log:
    log.write(" ".join(words) + "\\n")
if words[0] != "open":
    sys.exit(0)
plan = json.loads((here / "plan.json").read_text())
if plan.get("closed"):
    print("error: 没有登录")
    sys.exit(1)
if os.fork():
    sys.exit(0)
os.setsid()
os.close(1), os.close(2)
folder = Path(words[words.index("--project") + 1])
(here / "seen.json").write_text(json.dumps(dict(game=(folder / "game.js").read_text(), project=json.loads((folder / "project.config.json").read_text()), files=sorted(p.name for p in folder.iterdir()))))
address = json.loads(re.search(r"const plan = (.*);", (folder / "grea-probe.js").read_text())[1])["address"]
def send(**data):
    urllib.request.urlopen(urllib.request.Request(address, json.dumps(data).encode(), method="POST"), timeout=5).read()
image = Image.effect_noise((60, 120), 90) if plan["picture"] == "game" else Image.new("RGB", (60, 120))
raw = io.BytesIO(); image.save(raw, "PNG")
begun = time.monotonic()
try:
    for step in range(200):
        now = time.monotonic() - begun
        started = plan["start"] if plan["start"] is not None and now >= plan["start"] else None
        frames = 0 if started is None else 1 + int(min(now - started, plan.get("freeze", 1e9)) * plan["speed"])
        send(lines=plan["lines"] if step == 1 else [], state=dict(second=now, started=started, frames=frames, memory=plan["memory"], canvas=plan["canvas"], window=[400, 800]))
        if step == 6 and plan["picture"]:
            send(picture="picture-1", image="data:image/png;base64," + base64.b64encode(raw.getvalue()).decode())
        time.sleep(0.05)
except OSError:
    pass
'''


@pytest.fixture
def play(tmp_path, monkeypatch):
    """play(name, **plan) -> (exit code, answer)."""
    monkeypatch.setenv(weixin_run.TEST_APP_ID_VARIABLE, made.OTHER_FAKE_ID)
    monkeypatch.setenv(weixin_check.APP_ID_VARIABLE, made.FAKE_ID)
    package = tmp_path / "package"
    made.package(package, files={"game.js": "import './wx-game-kit/index';\nimport commFrameWork from \"./framework\";\n"})
    tool = tmp_path / "tool/cli"
    tool.parent.mkdir()
    tool.write_text(TOOL.replace("{python}", sys.executable))
    tool.chmod(0o755)

    def start(name, *more, **plan):
        (tool.parent / "plan.json").write_text(json.dumps(dict(dict(start=0.1, memory=200 * MIB, canvas=[1200, 2400], speed=60, lines=[], picture="game"), **plan)))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = route(["build", "weixin-run", "--package", str(package), "--output", str(tmp_path / name), "--cli-path", str(tool), "--seconds", "5", "--settle", "0", *map(str, more)])
        assert made.OTHER_FAKE_ID not in output.getvalue() and made.FAKE_ID not in output.getvalue()
        answer = json.loads(output.getvalue())
        if answer["result"]:
            Draft202012Validator(RUN_DOCUMENT).validate(json.loads((tmp_path / name / "weixin-run.json").read_text()))
        return code, answer["result"] or answer["error"]

    monkeypatch.setattr(weixin_run.time, "sleep", lambda seconds, sleep=weixin_run.time.sleep: sleep(min(seconds, 1.2)))  # not the whole five seconds
    start.folder, start.package = tool.parent, package
    return start


@unix
def test_a_game_that_runs_passes_and_the_package_is_left_alone(play, tmp_path):
    before = {path.name: path.read_bytes() for path in play.package.iterdir() if path.is_file()}
    code, result = play("one", "--tap", "1,0.5,0.6")
    assert (code, result["status"], result["reasons"]) == (0, "passed", [])
    assert result["memoryBytes"] == 200 * MIB and result["stretch"] == 0 and 40 < result["framesPerSecond"] < 80 and len(result["screenshots"]) == 1
    assert {path.name: path.read_bytes() for path in play.package.iterdir() if path.is_file()} == before
    seen = json.loads((play.folder / "seen.json").read_text())
    assert seen["project"]["appid"] == made.OTHER_FAKE_ID and seen["project"]["setting"]["urlCheck"] is False
    assert seen["game"].startswith("import './grea-probe';") and "no-float" not in seen["game"]
    calls = [line.split()[0] for line in (play.folder / "calls.txt").read_text().splitlines()]
    assert calls == ["close", "cache", "cache", "open", "close"]  # nothing is sent anywhere
    assert not (tmp_path / "one/game").exists()


@unix
@pytest.mark.parametrize("plan, reason", [
    (dict(start=None), "第一帧"), (dict(picture="black"), "黑屏"), (dict(canvas=[1200, 2600]), "拉长"), (dict(freeze=0.2), "停住"), (dict(picture=None), "截图"),
    (dict(lines=[dict(second=1, kind="engine", text="RuntimeError: null function")]), "报错"),
    (dict(lines=[dict(second=1, kind="exception", text="x is not a function")] * 3), "1 种报错")])
def test_what_is_wrong_is_named(play, plan, reason):
    code, result = play("one", "--start-timeout", "10", **plan) if plan.get("start", 0) is not None else _short(play, plan)
    assert code == 1 and result["status"] == "failed" and any(reason in text for text in result["reasons"]), result["reasons"]


def _short(play, plan):
    """A game without a first frame, without waiting for the shortest limit of ten seconds."""
    clock, shift = weixin_run.time.monotonic, [0]
    with pytest.MonkeyPatch.context() as patch:
        def faster():
            shift[0] += 0.5
            return clock() + shift[0]

        patch.setattr(weixin_run.time, "monotonic", faster)
        return play("one", "--start-timeout", "10", **plan)


@unix
def test_memory_is_compared_with_the_earlier_version(play, tmp_path):
    assert play("one")[0] == 0
    earlier = tmp_path / "one/weixin-run.json"
    assert play("same", "--previous", earlier, memory=215 * MIB)[0] == 0
    code, result = play("more", "--previous", earlier, memory=230 * MIB)
    assert code == 1 and "30.00 MiB" in result["reasons"][0] and result["previousMemoryBytes"] == 200 * MIB
    assert play("allowed", "--previous", earlier, "--memory-growth", "40MiB", memory=230 * MIB)[0] == 0


@unix
def test_the_iphone_is_imitated_before_the_engine_starts(play):
    result = play("one", "--like-iphone", "--new-player")[1]
    assert result["likeIphone"] is result["newPlayer"] is True
    seen = json.loads((play.folder / "seen.json").read_text())
    lines = seen["game"].splitlines()
    assert lines[2:4] == ["import './grea-no-float';", 'import commFrameWork from "./framework";'] and "grea-no-float.js" in seen["files"]


@unix
def test_devtools_that_do_not_open_it_and_a_missing_id_are_reported(play, monkeypatch):
    with pytest.MonkeyPatch.context() as patch:
        clock, shift = weixin_run.time.monotonic, [0]
        patch.setattr(weixin_run.time, "monotonic", lambda: (shift.__setitem__(0, shift[0] + 1), clock() + shift[0])[1])
        code, error = play("one", "--start-timeout", "10", closed=True)
    assert code == 2 and error["code"] == "WEIXIN_RUN_FAILED" and "没有登录" in error["message"]
    monkeypatch.delenv(weixin_run.TEST_APP_ID_VARIABLE)
    config = play.package / "project.config.json"
    config.write_text(re.sub(made.FAKE_ID, "", config.read_text()))
    assert play("two")[1]["code"] == "WEIXIN_APP_ID"
    assert weixin_send.CLI_VARIABLE  # the same tool as weixin-send
