import json
import os
import plistlib
import subprocess
import sys

import pytest

from grea.development.player import run
from grea.development.qa_smoke import prepare, report
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import sha, write_json


def pin(path):
    return dict(path=str(path), sha256=sha(path.read_bytes()))


def manifest(root, action, **fields):
    path = root / f"{action}.json"
    write_json(path, dict(schemaVersion=1, contract=f"grea-qa-smoke-{action}/1", **fields))
    return path, pin(path)["sha256"]


def jsonl(path, *rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def test_prepare_only_loads_explicit_pinned_adapter(tmp_path, monkeypatch):
    tools = tmp_path / "Tools"
    adapter = tools / "sample" / "Smoke.cs"
    adapter.parent.mkdir(parents=True)
    adapter.write_text("sealed class SmokeFixture {}")
    reference = dict(pin(adapter), path="sample/Smoke.cs")
    path, expected = manifest(tmp_path, "prepare", adapter=reference)
    monkeypatch.delenv("GREA_CODE_EXTENSIONS", raising=False)
    with pytest.raises(DevelopmentError, match="GREA_CODE_EXTENSIONS"):
        prepare(path, expected, tmp_path / "out")
    monkeypatch.setenv("GREA_CODE_EXTENSIONS", str(tools))
    with pytest.raises(DevelopmentError, match="SMOKE_INPUT_DRIFT"):
        prepare(path, "0" * 64, tmp_path / "out")

    receipt = prepare(path, expected, tmp_path / "out")
    assert set(receipt["files"]) == {"GreaDevelopmentSmoke.cs", "GreaDevelopmentPlayInput.cs", "ProjectSmokeAdapter.cs"}
    assert (tmp_path / "out/ProjectSmokeAdapter.cs").read_bytes() == adapter.read_bytes()
    with pytest.raises(DevelopmentError, match="OUTPUT_EXISTS"):
        prepare(path, expected, tmp_path / "out")
    adapter.write_text("sealed class Changed {}")
    with pytest.raises(DevelopmentError, match="SMOKE_INPUT_DRIFT"):
        prepare(path, expected, tmp_path / "other")


def test_prepare_refuses_ambiguous_and_escaping_paths(tmp_path, monkeypatch):
    roots = (tmp_path / "Tools", tmp_path / "OtherTools")
    for root in roots:
        adapter = root / "sample/Adapter.cs"
        adapter.parent.mkdir(parents=True)
        adapter.write_text("sealed class Fixture {}")
    monkeypatch.setenv("GREA_CODE_EXTENSIONS", os.pathsep.join(map(str, roots)))
    for path in ("sample/Adapter.cs", "sample/../Adapter.cs", str(adapter)):
        request, expected = manifest(tmp_path, "prepare", adapter=dict(pin(adapter), path=path))
        with pytest.raises(DevelopmentError, match="SMOKE_ADAPTER"):
            prepare(request, expected, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_report_correlates_both_endpoints_deduplicates_and_ignores_commands(tmp_path):
    entries = jsonl(
        tmp_path / "entries.jsonl",
        dict(button="Menu/Details", opened=["Details"], errors=["failure"], missing=["icon"],
             startUtc="2040-01-02T00:00:03.0000000Z", endUtc="2040-01-02T00:00:04Z"),
        dict(button="Menu/Hidden", skipped="inactive"),
        dict(button="Menu/Crashed", crashed=True),
    )
    gateway = jsonl(
        tmp_path / "gateway.jsonl",
        dict(time="2040-01-02T00:00:05.000001Z", event="recv", cmd=8),
        dict(time="2040-01-02T00:00:05Z", event="unserved", cmd="Details"),
        dict(time="2040-01-02T00:00:03Z", event="recv", cmd=4),
        dict(time="2040-01-02T08:00:03+08:00", event="recv", cmd=4),
        dict(time="2040-01-02T00:00:02.999999Z", event="recv", cmd=9),
        dict(time="2040-01-02T00:00:04Z", event="recv", cmd=99),
        dict(event="disconnect"),
    )
    path, expected = manifest(tmp_path, "report", results=dict(pin(entries), format="entries-v1"),
                              gateway=pin(gateway), tailSeconds=1, ignoreCommands=[99])
    receipt = report(path, expected, tmp_path / "report")
    cases = json.loads((tmp_path / "report/smoke-report.json").read_text())["cases"]
    assert cases[0]["requests"] == [4]
    assert cases[0]["unserved"] == ["Details"]
    assert cases[1]["requests"] is None
    assert receipt["ignoredEvents"] == 1
    assert receipt["summary"]["withClientErrors"] == 1
    assert receipt["summary"]["withMissingResources"] == 1
    assert receipt["summary"]["unservedCommands"] == [dict(command="Details", cases=1)]
    assert receipt["summary"]["statuses"] == dict(observed=1, skipped=1, crashed=1)


@pytest.mark.parametrize(("form", "row"), [
    ("windows-v1", dict(window="Panel|Details", opened=False, errors=[], missing=[], emptyImages=2)),
    ("grea-smoke-v1", dict(id="Panel|Details", kind="window", status="crashed", startUtc="2040-01-02T00:00:00Z")),
])
def test_report_supports_unbounded_window_and_interrupted_rows(tmp_path, form, row):
    results = jsonl(tmp_path / "results.jsonl", row)
    path, expected = manifest(tmp_path, "report", results=dict(pin(results), format=form))
    receipt = report(path, expected, tmp_path / "report")
    assert receipt["summary"]["windowsNotOpened"] == 1
    assert receipt["summary"]["correlatedCases"] == 0
    assert "Panel&#124;Details" in (tmp_path / "report/smoke-report.md").read_text()


@pytest.mark.parametrize(("bad", "code"), [
    ("drift", "SMOKE_INPUT_DRIFT"),
    ("naive", "SMOKE_TIMESTAMP"),
    ("reverse", "SMOKE_TIMESTAMP"),
    ("gateway", "SMOKE_GATEWAY"),
    ("malformed", "SMOKE_JSONL"),
    ("manifest", "SMOKE_MANIFEST"),
])
def test_report_rejects_invalid_inputs_before_creating_output(tmp_path, bad, code):
    start, end = "2040-01-02T00:00:00Z", "2040-01-02T00:00:01Z"
    if bad == "naive":
        start = start[:-1]
    if bad == "reverse":
        start, end = end, start
    results = jsonl(tmp_path / "results.jsonl",
                    dict(button="Details", opened=[], missing=[], errors=[], startUtc=start, endUtc=end))
    gateway = jsonl(tmp_path / "gateway.jsonl", dict(event="recv", cmd=True, time=start))
    options = dict(gateway=pin(gateway)) if bad == "gateway" else {}
    if bad == "manifest":
        options["tailSeconds"] = -1
    if bad == "malformed":
        results.write_text('{"button":"Details","button":"Duplicate"}\n')
    path, expected = manifest(tmp_path, "report", results=dict(pin(results), format="entries-v1"), **options)
    if bad == "drift":
        results.write_text("")
    with pytest.raises(DevelopmentError, match=code):
        report(path, expected, tmp_path / "report")
    assert not (tmp_path / "report").exists()


FAKE_PLAYER = r"""
import json
import os
from pathlib import Path
import time

stage = Path(os.environ["GREA_DEVELOPMENT_PLAY_PROBE"])
home = Path(os.environ["CFFIXED_USER_HOME"])
mode = os.environ["GREA_QA_SMOKE_MODE"]
assert mode in ("entry", "windows")
assert "-batchmode" in __import__("sys").argv and "-force-metal" in __import__("sys").argv
assert "-nographics" not in __import__("sys").argv
assert home.is_relative_to(stage)
print("fixture console output", flush=True)

def receive(index):
    path = stage / "commands" / f"{index:06d}.json"
    while not path.exists():
        time.sleep(.01)
    return json.loads(path.read_text())

def write(name, **value):
    path = stage / name
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value))
    temp.replace(path)

assert receive(1)["op"] == "hello"
write("responses/000001.json", status="ok", contract="grea-qa-player-smoke/1", batchMode=True,
      graphics="Metal", screen=[750, 1334], persistentDataPath=str(home / "data"), pid=os.getpid(),
      frontmostPid=1 if os.environ.get("SMOKE_FIXTURE") != "foreground" else os.getpid())
command = receive(2)
assert command["op"] == "smoke-start"
write("responses/000002.json", status="ok")
(stage / "cases").mkdir()
if mode == "windows":
    write("plan.json", ids=["Panel"])
    write("cases/00001.json", id="Panel", kind="window", status="observed", opened=["Panel"],
          startUtc="2040-01-02T00:00:00Z", endUtc="2040-01-02T00:00:01Z", errors=[], missing=[])
    write("smoke-completion.json", status="completed")
    raise SystemExit(0)
ids = ["Open", "Interrupted", "Finish"]
write("plan.json", ids=ids)
first_attempt = stage.name == "attempt-01"
assert command["expectedIds"] == ([] if first_attempt else ids)
assert command["excludedIds"] == ([] if first_attempt else ["Interrupted", "Open"])
fields = dict(kind="button", startUtc="2040-01-02T00:00:00Z", endUtc="2040-01-02T00:00:01Z",
              opened=[], errors=[], missing=[], status="observed")
if first_attempt:
    write("cases/00001.json", id="Open", **fields)
    write("pending.json", id="Interrupted", **fields)
    if os.environ.get("SMOKE_FIXTURE") == "timeout":
        time.sleep(30)
    raise SystemExit(9)
write("cases/00003.json", id="Finish", **fields)
write("smoke-completion.json", status="completed")
"""


def fake_player(root, *, background=True):
    app = root / "build/player/Fixture.app"
    binary = app / "Contents/MacOS/Fixture"
    binary.parent.mkdir(parents=True)
    binary.write_text(f"#!{sys.executable}\n" + FAKE_PLAYER)
    binary.chmod(0o755)
    info = app / "Contents/Info.plist"
    info.write_bytes(plistlib.dumps(dict(CFBundleExecutable="Fixture", LSBackgroundOnly=background)))
    build = root / "build"
    path = build / "artifact-manifest.json"
    write_json(path, dict(schemaVersion=1, sourceSha256="a" * 64, files=[
        dict(path=p.relative_to(build).as_posix(), sha256=pin(p)["sha256"], bytes=p.stat().st_size)
        for p in (info, binary)
    ]))
    return path


@pytest.mark.skipif(os.name != "posix", reason="POSIX self-authored process fixture")
def test_player_run_resumes_after_crash_without_replaying_cases(tmp_path):
    path = fake_player(tmp_path)
    out = tmp_path / "out"
    command = [sys.executable, "-m", "grea.cli", "qa", "player-run", "--manifest", str(path),
               "--expected-manifest", pin(path)["sha256"], "--output", str(out), "--duration", "8",
               "--smoke", "entry", "--attempts", "2"]
    process = subprocess.run(command, capture_output=True, text=True, check=False)
    assert process.returncode == 1, process.stdout + process.stderr
    result = json.loads((out / "player-result.json").read_text())
    assert result["status"] == "partial"
    assert result["smoke"]["completedPlan"] is True
    assert [p["exitCode"] for p in result["smoke"]["attempts"]] == [9, 0]
    rows = [json.loads(line) for line in (out / "smoke.jsonl").read_text().splitlines()]
    assert [(row["id"], row["status"]) for row in rows] == [
        ("Open", "observed"), ("Interrupted", "crashed"), ("Finish", "observed"),
    ]
    assert (out / "attempt-01/console.log").read_text().strip() == "fixture console output"
    request, digest = manifest(tmp_path, "report", results=dict(pin(out / "smoke.jsonl"), format="grea-smoke-v1"))
    assert report(request, digest, tmp_path / "report")["summary"]["statuses"] == dict(observed=2, crashed=1)


@pytest.mark.skipif(os.name != "posix", reason="POSIX self-authored process fixture")
@pytest.mark.parametrize("mode", ["timeout", "foreground"])
def test_player_run_stops_own_process_and_does_not_retry_non_crash(tmp_path, monkeypatch, mode):
    path = fake_player(tmp_path)
    monkeypatch.setenv("SMOKE_FIXTURE", mode)
    result = run(path, tmp_path / "out", duration=3, expected=pin(path)["sha256"], smoke="entry", attempts=2)
    assert result["status"] == "failed"
    assert len(result["smoke"]["attempts"]) == 1
    attempt = result["smoke"]["attempts"][0]
    assert attempt["pid"] and attempt["exitCode"] != 0
    if mode == "timeout":
        assert attempt["stoppedByBudget"] is True
        assert result["smoke"]["reportedCases"] == 2
    else:
        assert "background Player" in attempt["diagnostic"]
        assert not (tmp_path / "out/attempt-01/commands/000002.json").exists()


def test_player_run_rejects_incompatible_and_foreground_modes_before_output(tmp_path):
    path = fake_player(tmp_path, background=False)
    for flags, code in [(dict(headless=True, smoke="entry"), "PLAYER_MODE"),
                        (dict(smoke="windows"), "LSBackgroundOnly"),
                        (dict(attempts=2), "PLAYER_ATTEMPTS")]:
        with pytest.raises(DevelopmentError, match=code):
            run(path, tmp_path / "out", expected=pin(path)["sha256"], **flags)
    assert not (tmp_path / "out").exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX self-authored process fixture")
def test_player_run_completes_window_plan(tmp_path):
    path = fake_player(tmp_path)
    out = tmp_path / "out"
    result = run(path, out, duration=5, expected=pin(path)["sha256"], smoke="windows")
    assert result["status"] == "ok"
    assert result["smoke"]["completedPlan"] is True
    assert json.loads((out / "smoke.jsonl").read_text())["opened"] == ["Panel"]
