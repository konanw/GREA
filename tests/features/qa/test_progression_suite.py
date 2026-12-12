import json
import os
from pathlib import Path
import plistlib
import signal
import sqlite3
import subprocess
import sys
import time

import pytest

from grea.host.interactive import probe_pid

from grea.development import qa_progression, qa_progression_slots


SERVER = r"""
import json, os, subprocess, sys, time
from pathlib import Path

profile = Path(sys.argv[sys.argv.index("-server-bundle") + 1])
data = Path(sys.argv[sys.argv.index("-data") + 1])
scene = json.loads(Path(os.environ["SUITE_SCENE"]).read_text())
if scene.get("serverChild"):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(90)"])
    Path("server-child.pid").write_text(str(child.pid))
if scene.get("ready") == "exit":
    sys.exit("ERROR server startup rejected the profile")
if scene.get("ready") == "never":
    print("BLOCK waiting for listener", flush=True)
else:
    prefix = os.environ.get("SUITE_PREFIX", "SUITE_READY ")
    print(prefix + json.dumps({"data": str(data), "profile": str(profile)}), flush=True)
    if scene.get("serverCrash"):
        time.sleep(0.3)
        sys.exit("ERROR lost listener")
sys.stdin.read()
Path("server-stopped").write_text("eof")
"""

PLAYER = r"""
import json, os, signal, sqlite3, subprocess, sys, time
from pathlib import Path

def trace(event):
    fd = os.open(os.environ["SUITE_TRACE"], os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (json.dumps([scene_path.stem, event, time.monotonic()]) + "\n").encode())
    finally:
        os.close(fd)

scene_path = Path(os.environ["SUITE_SCENE"])
scene = json.loads(scene_path.read_text())
ready = json.loads(os.environ["SUITE_READY_JSON"])
assert Path(ready["profile"]).is_dir()
if "profileNow" in scene:
    rendered = json.loads((Path(ready["profile"]) / "server.json").read_text())
    assert abs(rendered["at"] - (time.time() + scene["profileNow"])) < 30, rendered
    assert rendered["second"] == rendered["at"] % 86400 and rendered["day"] in range(7), rendered
    assert rendered["label"] == f"open at {rendered['at']}" and rendered["keep"] == "{{later}}", rendered
data = Path(ready["data"])
assert Path(os.environ["CFFIXED_USER_HOME"]) == data.parent / "player-home"
assert "-batchmode" in sys.argv and data == Path.cwd() / "server-data"
assert os.environ.get("SUITE_ACCOUNT", "main") == scene.get("account", "main")
assert not (data / "stale.lock").exists()
assert not (data / "requests.jsonl").exists()
gateway = data / "gateway.jsonl"
assert not gateway.exists()
logging = Path(sys.argv[sys.argv.index("-logFile") + 1])
trace("start")
if scene.get("child"):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(90)"])
    Path("player-child.pid").write_text(str(child.pid))
if scene.get("hang") or (scene.get("retry") and Path.cwd().name == "attempt-1"):
    logging.write_text("BLOCK scene could not open the entry\n")
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(90)
time.sleep(scene.get("sleep", 0))
with sqlite3.connect(data / "save.sqlite") as db:
    db.execute("CREATE TABLE IF NOT EXISTS saves (kind, content)")
    row = db.execute("SELECT content FROM saves").fetchone()
    state = json.loads(row[0])["Account"] if row else None
    if scene.get("bootstrap"):
        assert state is None
        state = {"role": {"credits": 10, "Flags": {"2": False}}, "bag": [{"ID": 5, "Count": 2}]}
    if scene.get("emptyAccount"):
        state = {"role": {}}
    if "before" in scene:
        assert state["role"]["credits"] == scene["before"]
    if state is not None:
        if "after" in scene:
            state["role"]["credits"] = scene["after"]
        if scene.get("removeItem"):
            state["bag"] = []
        db.execute("DELETE FROM saves")
        db.execute("INSERT INTO saves VALUES (?, ?)", ("state", json.dumps({"Account": state})))
if scene.get("hangAfterSave"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(90)
for event in scene.get("events", ()):
    with gateway.open("a") as stream:
        stream.write(json.dumps(event) + "\n")
logging.write_text("".join(line + "\n" for line in scene.get("log", ())) + "scene done\n")
trace("end")
sys.exit(scene.get("exit", 0))
"""


def _script(path, source):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{source}", encoding="utf-8")
    path.chmod(0o755)


requires_posix_processes = pytest.mark.skipif(
    os.name != "posix", reason="macOS Player suite fixture uses Unix shebangs and POSIX process groups"
)


@pytest.fixture
def suite(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    lock_dir = tmp_path / "slots"
    lock_dir.mkdir()
    monkeypatch.setattr(qa_progression_slots, "SLOT_DIRECTORY", lock_dir)
    monkeypatch.setattr(qa_progression_slots.os, "getloadavg", lambda: (0.0, 0.0, 0.0), raising=False)
    monkeypatch.setattr(qa_progression_slots, "free_memory_percent", lambda: 100)
    server = tmp_path / "fixture-server"
    app = tmp_path / "Fixture.app"
    _script(server, SERVER)
    _script(app / "Contents/MacOS/Fixture", PLAYER)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(dict(CFBundleExecutable="Fixture", LSBackgroundOnly=True)))
    profile = tmp_path / "profile"
    profile.mkdir()
    trace = tmp_path / "trace.jsonl"
    manifest = dict(schemaVersion=1, contract="grea-qa-progression-suite/1", profiles={"default": str(profile)},
                    runner=dict(app=str(app),
                                server={"command": [str(server), "-watch-stdin", "-wasm-gateway", "-bundle", str(profile),
                                                    "-server-bundle", "{profile}", "-data", "{data}"],
                                        "readyEnv": "SUITE_READY_JSON"},
                                player={"scenarioEnv": "SUITE_SCENE", "args": ["-logFile", "{run}/player.log"]},
                                env={"SUITE_TRACE": str(trace)}, gateway="server-data/gateway.jsonl",
                                snapshot={"sqlite": "server-data/save.sqlite", "query": "SELECT * FROM saves",
                                          "jsonColumnKey": "Account"},
                                workers={"max": 2}),
                    cases=[])

    def scene(name, **attrs):
        path = tmp_path / "scenes" / f"{name.replace('/', '-')}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(attrs), encoding="utf-8")
        return str(path)

    def case(ident, *, seed="fresh", scenario=None, **attrs):
        row = {"id": ident, "scenario": scenario or scene(ident), "profile": "default", "seed": seed, **attrs}
        manifest["cases"].append(row)
        return row

    def write():
        path = tmp_path / "suite.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return path

    def execute(name="output", **options):
        call = qa_progression.run(write(), tmp_path / name, **options)
        result = json.loads(Path(call["report"]).read_bytes())
        assert Path(call["summary"]).read_text().startswith("# Progression suite")
        return {row["id"]: row for row in result["cases"]}

    def events():
        return [json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []

    return manifest, scene, case, execute, events, write


def _replies(cmd, ret, count=1, sends=None):
    return ([dict(event="result", cmd=cmd, ret=ret)] * count
            + [dict(event="send", cmd=cmd)] * (count if sends is None else sends))


@requires_posix_processes
def test_dependency_bootstrap_cache_cold_and_concurrency(suite):
    manifest, scene, case, execute, events, _ = suite
    manifest["profiles"]["alias"] = manifest["profiles"]["default"]
    first = case("route/first", expect=[dict(cmd=70, ret=0, count=2)],
                 ledger=[dict(path="role.credits", delta=-1),
                         dict(path="role.Flags.2", equals=False),
                         dict(path="bag[ID=5].Count", delta=-2, missingAs=0)],
                 cold=dict(scenario=scene("read", before=9), ledgerUnchanged=True))
    first["profile"] = "alias"
    first["scenario"] = scene("first", before=10, after=9, removeItem=True, events=_replies(70, 0, 2), sleep=0.35)
    second = case("second")
    second["scenario"] = scene("second", before=10, after=12, sleep=0.35)
    third = case("third", seed="case:route/first")
    third["scenario"] = scene("third", before=9)
    fourth = case("fourth")
    fourth["scenario"] = scene("fourth", before=10, sleep=0.35)
    boot = case("initial", role="bootstrap")
    boot["scenario"] = scene("initial", bootstrap=True, exit=9)

    rows = execute()

    assert {row["status"] for row in rows.values()} == {"passed"}
    assert rows["initial"]["roleCreated"] and rows["initial"]["playerExit"] == 9
    assert rows["route/first"]["dependency"] == "initial"
    assert rows["third"]["dependency"] == "route/first"
    assert rows["route/first"]["responses"][0]["resultCount"] == 2
    assert rows["route/first"]["ledger"][-1]["afterMissing"]
    assert rows["route/first"]["cold"]["status"] == "passed"
    main = Path(rows["route/first"]["runDir"])
    assert (main / "after.json").read_bytes() == (main / "cold/before.json").read_bytes()
    for path in ("player.log", "server.log", "server-stopped", "server-data/gateway.jsonl"):
        assert (main / path).is_file()
    active = maximum = 0
    ordered = sorted(events(), key=lambda event: event[2])
    assert [name for name, event, _ in ordered if event == "start"].count("initial") == 1
    for _, event, _ in ordered:
        active += 1 if event == "start" else -1
        maximum = max(maximum, active)
    assert active == 0 and maximum == 2


@requires_posix_processes
def test_exact_responses_and_cold_changes_block_dependents(suite):
    _, scene, case, execute, events, _ = suite
    boot = case("boot", role="bootstrap")
    boot["scenario"] = scene("boot", bootstrap=True)
    reply = case("reply", expect=[dict(cmd=3, ret=0, count=1), dict(cmd=7, ret=4)])
    reply["scenario"] = scene("reply", events=_replies(3, 0, 2) + _replies(7, 4, sends=0))
    case("cold", ledger=[dict(path="role.credits", equals=10)],
         cold=dict(scenario=scene("changed", before=10, after=99), ledgerUnchanged=True))
    case("downstream", seed="case:cold")
    case("reply-child", seed="case:reply")

    rows = execute()

    assert rows["reply"]["status"] == "failed"
    assert [r["passed"] for r in rows["reply"]["responses"]] == [False, False]
    assert rows["cold"]["status"] == rows["cold"]["cold"]["status"] == "failed"
    assert rows["cold"]["cold"]["ledger"][0]["after"] == 99
    assert rows["downstream"]["status"] == rows["reply-child"]["status"] == "blocked"
    assert rows["downstream"]["runDir"] is None
    assert "downstream" not in {name for name, _, _ in events()}
    assert json.loads((Path(rows["cold"]["runDir"]) / "after.json").read_text())[0]["role"]["credits"] == 10


def _assert_stopped(pid):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            probe_pid(pid)
            if sys.platform.startswith("linux") and Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return
        except (ProcessLookupError, FileNotFoundError):
            return
        time.sleep(0.025)
    pytest.fail(f"Owned process {pid} is still running")


@requires_posix_processes
def test_timeouts_and_cleanup_of_owned_process_groups(suite):
    manifest, scene, case, execute, _, _ = suite
    manifest["runner"]["player"]["timeoutSeconds"] = 0.8
    manifest["runner"]["server"]["readyTimeoutSeconds"] = 0.8
    case("pre-start", scenario=scene("pre-start", ready="never", serverChild=True))
    case("hang", scenario=scene("hang", child=True, hang=True, serverChild=True))
    case("success", scenario=scene("success", child=True, serverChild=True))
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(90)"])
    try:
        rows = execute()
        assert unrelated.poll() is None
        assert rows["pre-start"]["status"] == rows["hang"]["status"] == "timeout"
        assert "playerPid" not in rows["pre-start"]
        assert rows["success"]["status"] == "passed"
        assert any("BLOCK scene" in line["text"] for line in rows["hang"]["blockingLines"])
        for row in rows.values():
            run = Path(row["runDir"])
            assert (run / "before.json").is_file() and (run / "after.json").is_file()
            assert (run / "server-data/gateway.jsonl").is_file() and not row["gatewayPresent"]
            assert (run / "server-stopped").read_text() == "eof"
            for path in run.glob("*-child.pid"):
                _assert_stopped(int(path.read_text()))
            for key in ("serverPid", "playerPid"):
                if key in row:
                    _assert_stopped(row[key])
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=3)


@requires_posix_processes
def test_fast_failure_server_exit_and_explicit_retry(suite):
    manifest, scene, case, execute, _, _ = suite
    runner = manifest["runner"]
    runner["server"].update(readyPrefix="LISTENER: ")
    runner["env"]["SUITE_PREFIX"] = "LISTENER: "
    runner["player"].update(failFastPatterns=["BLOCK"], timeoutSeconds=20)
    runner["retries"] = 1
    case("retry", scenario=scene("retry", retry=True))
    case("server-exit", scenario=scene("server-exit", ready="exit"))
    case("server-crash", scenario=scene("server-crash", serverCrash=True, sleep=15))
    rows = execute()
    assert [attempt["status"] for attempt in rows["retry"]["attempts"]] == ["failed", "passed"]
    assert rows["retry"]["durationSeconds"] < 5
    assert rows["server-exit"]["status"] == rows["server-crash"]["status"] == "error"
    assert "before readiness" in rows["server-exit"]["diagnostic"]
    assert "during the scene" in rows["server-crash"]["diagnostic"]
    assert rows["server-crash"]["durationSeconds"] < 5
    assert any("ERROR lost listener" in line["text"] for line in rows["server-crash"]["blockingLines"])


@requires_posix_processes
def test_baseline_filters_and_external_seed(suite, tmp_path):
    manifest, scene, case, execute, events, _ = suite
    seed = tmp_path.resolve() / "seed"
    seed.mkdir()
    (seed / "gateway.jsonl").write_text("old gateway data")
    (seed / "requests.jsonl").touch()
    (seed / "stale.lock").touch()
    with sqlite3.connect(seed / "save.sqlite") as db:
        db.execute("CREATE TABLE saves (kind, content)")
        db.execute("INSERT INTO saves VALUES (?, ?)", ("state", '{"Account":{"role":{"credits":4}}}'))
    upstream = case("upstream", seed=str(seed), tags=["setup"])
    upstream["scenario"] = scene("upstream", before=4, after=7)
    downstream = case("downstream", seed="case:upstream", tags=["focused"])
    downstream["scenario"] = scene("downstream", before=7, exit=3)
    case("skippable", tags=["focused"])
    initial = execute("initial")
    assert initial["upstream"]["status"] == "passed" and initial["downstream"]["status"] == "failed"
    assert len(initial["downstream"]["attempts"]) == 1
    assert (seed / "stale.lock").exists() and (seed / "gateway.jsonl").read_text() == "old gateway data"
    initial_results = tmp_path.resolve() / "initial/results.json"
    downstream["scenario"] = scene("downstream", before=7)
    incremental = execute("incremental", baseline=initial_results)
    assert incremental["upstream"]["source"]["results"] == str(initial_results)
    assert incremental["downstream"]["status"] == "passed"
    assert incremental["skippable"]["source"]["kind"] == "baseline"
    assert [name for name, event, _ in events() if event == "start"].count("upstream") == 1

    updated_results = tmp_path.resolve() / "incremental/results.json"
    selected = execute("filtered", baseline=updated_results, tags=["focused"], only=["downstream"])
    assert selected["downstream"]["source"]["kind"] == "executed"
    assert selected["upstream"]["source"]["originalResults"] == str(initial_results)
    assert selected["skippable"]["source"]["kind"] == "baseline"

    without_baseline = execute("tagged", tags=["focused"])
    assert all(row["source"]["kind"] == "executed" for row in without_baseline.values())
    assert len(manifest["cases"]) == len(without_baseline)

    (Path(initial["upstream"]["runDir"]) / "server-data").rename(tmp_path / "unavailable-seed")
    rebuilt = execute("missing-seed", baseline=initial_results, only=["downstream"])
    assert rebuilt["upstream"]["source"]["kind"] == "executed"
    assert rebuilt["downstream"]["status"] == "passed"


@requires_posix_processes
def test_cold_whole_snapshot_and_gateway_expectation(suite):
    _, scene, case, execute, _, _ = suite
    case("bootstrap", role="bootstrap", scenario=scene("bootstrap", bootstrap=True))
    case("unchanged", cold=dict(scenario=scene("read", before=10, events=_replies(7, 3)),
                               ledgerUnchanged=True, expect=[dict(cmd=7, ret=3)]))
    case("changed", cold=dict(scenario=scene("changed-read", before=10, after=20), ledgerUnchanged=True))
    rows = execute()
    assert rows["unchanged"]["status"] == "passed"
    assert rows["unchanged"]["cold"]["responses"][0]["passed"]
    assert rows["changed"]["cold"]["ledger"] == [{"path": "$", "check": "unchanged", "passed": False}]


def test_schema_rejects_excess_retry_before_launch(suite):
    manifest, _, case, execute, events, _ = suite
    manifest["runner"]["retries"] = 2
    case("scenario")
    with pytest.raises(ValueError, match="runner.retries"):
        execute()
    assert not events()


def test_pressure_and_machine_slot_contention(suite, monkeypatch):
    assert qa_progression_slots.PlayerSlots({}).maximum == 6
    monkeypatch.setattr(qa_progression_slots.os, "cpu_count", lambda: 10)
    monkeypatch.setattr(qa_progression_slots.os, "getloadavg", lambda: (6.0, 0.0, 0.0), raising=False)
    first = qa_progression_slots.PlayerSlots({"max": 2}).acquire()
    assert first is not None
    try:
        assert qa_progression_slots.PlayerSlots({"max": 2}).acquire() is None
        monkeypatch.setattr(qa_progression_slots.os, "getloadavg", lambda: (5.99, 0.0, 0.0), raising=False)
        monkeypatch.setattr(qa_progression_slots, "free_memory_percent", lambda: 39.99)
        assert qa_progression_slots.PlayerSlots({"max": 2}).acquire() is None
        monkeypatch.setattr(qa_progression_slots, "free_memory_percent", lambda: 40)
        extra = qa_progression_slots.PlayerSlots({"max": 2}).acquire()
        assert extra is not None
        try:
            assert qa_progression_slots.PlayerSlots({"max": 2}).acquire() is None
        finally:
            os.close(extra)
    finally:
        os.close(first)


def test_pressure_without_a_load_average_admits_no_extra_slots(monkeypatch):
    monkeypatch.delattr(qa_progression_slots.os, "getloadavg", raising=False)
    monkeypatch.setattr(qa_progression_slots, "free_memory_percent", lambda: 100)
    assert not qa_progression_slots.PlayerSlots({"max": 2})._roomy()


@pytest.mark.parametrize("seeds,diagnostic", [
    (("case:two", "case:one"), "dependency cycle"),
    (("case:absent", "fresh"), "Unknown seed case"),
])
def test_rejects_invalid_graph_before_launch(suite, seeds, diagnostic):
    _, _, case, execute, events, _ = suite
    case("one", seed=seeds[0])
    case("two", seed=seeds[1])
    with pytest.raises(ValueError, match=diagnostic):
        execute()
    assert not events()


@requires_posix_processes
def test_bootstrap_requires_persisted_role_even_on_zero_exit(suite):
    _, scene, case, execute, _, _ = suite
    case("bootstrap", role="bootstrap", scenario=scene("no-role", emptyAccount=True))
    case("depends")
    rows = execute()
    assert rows["bootstrap"]["status"] == "failed"
    assert rows["bootstrap"]["roleCreated"] is False
    assert rows["depends"]["status"] == "blocked"


@requires_posix_processes
def test_public_cli_and_sigterm_cleanup(suite, tmp_path):
    manifest, scene, case, _, _, write = suite
    manifest["runner"]["workers"]["max"] = 1
    case("hanging", scenario=scene("hanging", child=True, hang=True, serverChild=True))
    output = tmp_path.resolve() / "cli"
    process = subprocess.Popen([sys.executable, "-m", "grea.cli", "qa", "progression-suite", "--manifest",
                                str(write()), "--out", str(output), "--only", "hanging"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 12
        while not list(output.glob("cases/*/*/player-child.pid")) and process.poll() is None:
            if time.monotonic() > deadline:
                pytest.fail("Public command failed to start fake Player")
            time.sleep(0.05)
        assert process.poll() is None
        process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=10)
        receipt = json.loads(stdout)
        assert process.returncode == 2, stderr
        assert receipt["result"]["data"]["status"] == "failed"
        row, = json.loads((output / "results.json").read_text())["cases"]
        assert row["status"] == "error" and "interrupted" in row["diagnostic"]
        assert row["source"]["kind"] == "executed"
        for path in Path(row["runDir"]).glob("*-child.pid"):
            _assert_stopped(int(path.read_text()))
        _assert_stopped(row["serverPid"])
        _assert_stopped(row["playerPid"])
    finally:
        if process.poll() is None:
            process.terminate()
            process.communicate(timeout=10)


@requires_posix_processes
def test_bootstrap_that_outlives_its_timeout_passes_once_the_role_is_saved(suite):
    manifest, scene, case, execute, _, _ = suite
    manifest["runner"]["player"]["timeoutSeconds"] = 0.8
    case("bootstrap", role="bootstrap", scenario=scene("busy", bootstrap=True, hangAfterSave=True))
    case("depends", seed="case:bootstrap", scenario=scene("depends", before=10, after=11))
    rows = execute()
    assert rows["bootstrap"]["status"] == "passed"
    assert rows["bootstrap"]["roleCreated"] is True
    assert rows["bootstrap"]["playerOutcome"] == "timeout"
    assert rows["depends"]["status"] == "passed"
    _assert_stopped(rows["bootstrap"]["playerPid"])


@requires_posix_processes
def test_diagnostic_patterns_pick_the_first_project_failure_lines(suite):
    manifest, scene, case, execute, _, _ = suite
    manifest["runner"]["player"]["diagnosticPatterns"] = [" blocked step="]
    noise = ["resource failedBundle=none"] * 20
    case("blocked", scenario=scene("blocked", exit=3,
                                   log=["op start", "op blocked step=2 detail=selector absent", *noise]))
    case("plain", scenario=scene("plain", exit=3, log=["ERROR plain failure"]))
    rows = execute()
    assert [line["text"] for line in rows["blocked"]["blockingLines"]] == ["op blocked step=2 detail=selector absent"]
    assert any("ERROR plain failure" in line["text"] for line in rows["plain"]["blockingLines"])


@requires_posix_processes
def test_case_timeout_overrides_the_runner_default(suite):
    manifest, scene, case, execute, _, _ = suite
    manifest["runner"]["player"]["timeoutSeconds"] = 0.8
    case("slow", scenario=scene("slow", sleep=1.5), timeoutSeconds=10,
         cold={"scenario": scene("slow-cold", sleep=1.5)})
    case("default", scenario=scene("default", sleep=1.5))
    rows = execute()
    assert rows["slow"]["status"] == "passed" and rows["slow"]["cold"]["status"] == "passed"
    assert rows["default"]["status"] == "timeout"


@requires_posix_processes
def test_case_env_overrides_runner_env_for_main_and_cold_runs(suite):
    _, scene, case, execute, _, _ = suite
    case("other", scenario=scene("other", account="second"), env={"SUITE_ACCOUNT": "second"},
         cold={"scenario": scene("other-cold", account="second")})
    case("main")
    rows = execute()
    assert rows["other"]["status"] == "passed" and rows["other"]["cold"]["status"] == "passed"
    assert rows["main"]["status"] == "passed"


@requires_posix_processes
def test_case_snapshot_overrides_the_runner_query_for_main_and_cold_runs(suite):
    _, scene, case, execute, _, _ = suite
    doubled = {"query": "SELECT kind, json_set(content, '$.Account.role.doubled', "
                        "json_extract(content, '$.Account.role.credits') * 2) FROM saves"}
    case("city", role="bootstrap", scenario=scene("city", bootstrap=True))
    case("custom", seed="case:city", scenario=scene("custom", before=10, after=11), snapshot=doubled,
         ledger=[{"path": "role.doubled", "delta": 2}],
         cold={"scenario": scene("custom-cold", before=11, after=11), "ledgerUnchanged": True})
    case("plain", seed="case:city", scenario=scene("plain", before=10, after=11),
         ledger=[{"path": "role.doubled", "delta": 2}])
    rows = execute()
    assert rows["custom"]["status"] == "passed" and rows["custom"]["cold"]["status"] == "passed", rows["custom"]
    assert rows["plain"]["status"] == "failed"
    after = json.loads((Path(rows["custom"]["runDir"]) / "after.json").read_text())
    assert after[0]["role"]["doubled"] == 22


@requires_posix_processes
def test_profile_template_renders_case_relative_times_for_main_and_cold_runs(suite, tmp_path):
    manifest, scene, case, execute, _, _ = suite
    template = tmp_path / "timed"
    (template / "nested").mkdir(parents=True)
    (template / "server.json").write_text(json.dumps(
        {"at": "{{now+3600}}", "second": "{{now+3600|secondOfDayUtc}}", "day": "{{now+3600|weekdayUtc}}",
         "label": "open at {{now+3600}}", "keep": "{{later}}"}), encoding="utf-8")
    (template / "nested" / "blob.bin").write_bytes(b"{{now}}")
    manifest["profiles"]["timed"] = {"template": str(template)}
    case("timed/city", profile="timed", role="bootstrap", scenario=scene("timed-city", bootstrap=True))
    case("timed/read", profile="timed", seed="case:timed/city",
         scenario=scene("timed-read", profileNow=3600), cold={"scenario": scene("timed-cold", profileNow=3600)})
    rows = execute()
    assert rows["timed/read"]["status"] == "passed", rows["timed/read"]
    assert rows["timed/read"]["cold"]["status"] == "passed"
    rendered = Path(rows["timed/read"]["runDir"]).parent / "profile-1"
    assert (rendered / "nested" / "blob.bin").read_bytes() == b"{{now}}"
    assert "{{now" in (template / "server.json").read_text()


@requires_posix_processes
def test_expired_seed_is_rebuilt_and_seed_sensitive_cases_run_first(suite):
    manifest, scene, case, execute, events, _ = suite
    manifest["runner"]["workers"]["max"] = 1
    case("city", role="bootstrap", scenario=scene("city", bootstrap=True))
    case("plain", seed="case:city", scenario=scene("plain"))
    case("fresh-chance", seed="case:city", scenario=scene("fresh-chance"), seedMaxAgeSeconds=3600)
    case("stale-chance", seed="case:city", scenario=scene("stale-chance", before=10, after=11),
         seedMaxAgeSeconds=0.001, ledger=[{"path": "role.credits", "delta": 1}])
    rows = execute()
    assert all(row["status"] == "passed" for row in rows.values()), rows
    starts = [name for name, event, _ in events() if event == "start"]
    assert starts.index("fresh-chance") < starts.index("plain")
    assert starts.count("city") == 2
    refresh = rows["stale-chance"]["seedRefresh"]
    assert refresh["case"] == "city" and refresh["status"] == "passed"
    assert Path(refresh["runDir"]).name == "seed-refresh"
    assert "seedRefresh" not in rows["fresh-chance"]
    assert type(rows["plain"]["finishedAt"]) is float


PREPARE = r"""
import json, sqlite3, sys
from pathlib import Path

data, profile, counter = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
assert profile.is_dir() and not data.exists()
with counter.open("a") as stream:
    stream.write("run\n")
if sys.argv[4] == "fail":
    print("ERROR seed command rejected", flush=True)
    sys.exit(3)
data.mkdir()
with sqlite3.connect(data / "save.sqlite") as db:
    db.execute("CREATE TABLE saves (kind, content)")
    db.execute("INSERT INTO saves VALUES (?, ?)", ("state", json.dumps({"Account": {"role": {"credits": 20}}})))
"""


@requires_posix_processes
def test_prepared_bootstrap_seed_is_rebuilt_when_it_ages(suite, tmp_path):
    manifest, scene, case, execute, events, _ = suite
    manifest["runner"]["workers"]["max"] = 1
    script, counter = tmp_path / "prepare.py", tmp_path / "prepared.txt"
    _script(script, PREPARE)

    def prepare(mode):
        return {"command": [str(script), "{data}", "{profile}", str(counter), mode], "timeoutSeconds": 30}

    case("friends", role="bootstrap", scenario=scene("friends", before=20), prepare=prepare("ok"))
    # The first dependent keeps the seed young; the second sees it after the first one finished.
    case("list", seed="case:friends", scenario=scene("list", before=20, sleep=0.2), seedMaxAgeSeconds=3600)
    case("claim", seed="case:friends", scenario=scene("claim", before=20, after=25), seedMaxAgeSeconds=0.1,
         ledger=[{"path": "role.credits", "delta": 5}])
    (tmp_path / "other-profile").mkdir()
    manifest["profiles"]["other"] = str(tmp_path / "other-profile")
    case("broken", profile="other", role="bootstrap", scenario=scene("broken"), prepare=prepare("fail"))
    case("after-broken", profile="other", seed="case:broken", scenario=scene("after-broken"))
    rows = execute()

    assert rows["friends"]["status"] == "passed" and rows["friends"]["roleCreated"], rows["friends"]
    assert (Path(rows["friends"]["runDir"]) / "prepared-data/save.sqlite").is_file()
    assert rows["claim"]["status"] == "passed", rows["claim"]
    assert rows["claim"]["seedRefresh"]["status"] == "passed"
    assert (Path(rows["claim"]["seedRefresh"]["runDir"]) / "prepare.log").is_file()
    assert counter.read_text().count("run") == 3
    assert rows["broken"]["status"] == "error"
    assert rows["broken"]["diagnostic"] == "Seed preparation exited with code 3"
    assert "rejected" in rows["broken"]["blockingLines"][0]["text"]
    assert rows["after-broken"]["status"] == "blocked"
    assert "broken" not in [name for name, event, _ in events() if event == "start"]


def test_prepare_requires_a_fresh_seed(suite):
    _, _, case, execute, events, _ = suite
    case("one")
    case("two", seed="case:one", prepare={"command": [sys.executable, "{data}"]})
    with pytest.raises(ValueError, match="prepared seed replaces a fresh save"):
        execute()
    assert not events()
