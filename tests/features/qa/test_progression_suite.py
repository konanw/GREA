import json
import os
import shutil
from pathlib import Path
import plistlib
import signal
import sqlite3
import subprocess
import sys
import time

from PIL import Image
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
    payload = {"data": str(data), "profile": str(profile)}
    payload.update(scene.get("readyMore", {}))
    if scene.get("portTaken"):
        sys.exit("listen tcp 127.0.0.1:8080: bind: address already in use")
    clock = os.environ.get("SUITE_CLOCK", "")
    if clock and not scene.get("ignoresClock"):
        payload["clockOffsetSeconds"] = float(clock.removeprefix("offset:").removesuffix("s"))
    print(prefix + json.dumps(payload), flush=True)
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
    assert abs(rendered["at"] - (time.time() + ready.get("clockOffsetSeconds", 0) + scene["profileNow"])) < 30, rendered
    assert rendered["second"] == rendered["at"] % 86400 and rendered["day"] in range(7), rendered
    assert rendered["label"] == f"open at {rendered['at']}" and rendered["keep"] == "{{later}}", rendered
offset = ready.get("clockOffsetSeconds", 0)
Path("clock.json").write_text(json.dumps(offset))
if "openHours" in scene:
    hour = time.gmtime(time.time() + offset).tm_hour
    if not scene["openHours"][0] <= hour < scene["openHours"][1]:
        Path(sys.argv[sys.argv.index("-logFile") + 1]).write_text(f"BLOCK closed at {hour}\n")
        sys.exit(3)
data = Path(ready["data"])
assert Path(os.environ["CFFIXED_USER_HOME"]) == data.parent / "player-home"
assert ("-batchmode" in sys.argv) == (os.environ.get("SUITE_BATCH", "1") == "1") and data == Path.cwd() / "server-data"
assert os.environ.get("SUITE_ACCOUNT", "main") == scene.get("account", "main")
assert not (data / "stale.lock").exists()
assert not (data / "requests.jsonl").exists()
gateway = data / "gateway.jsonl"
assert not gateway.exists()
logging = Path(sys.argv[sys.argv.index("-logFile") + 1])
trace("start")
if os.environ.get("SUITE_ROUTE"):
    assert json.loads(Path(os.environ["SUITE_ROUTE"]).read_text())["ready"]["data"] == str(data)
if scene.get("launched"):
    assert os.environ.get("SUITE_LAUNCHED") == "1"
if scene.get("awaitQuit"):
    deadline = time.monotonic() + 20
    while not Path("quit").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    if scene["awaitQuit"] == "ignore":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        time.sleep(90)
if scene.get("child"):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(90)"])
    Path("player-child.pid").write_text(str(child.pid))
if scene.get("hang") or (scene.get("retry") and Path.cwd().name == "attempt-1"):
    logging.write_text("BLOCK scene could not open the entry\n")
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(90)
time.sleep(scene.get("sleep", 0))
if "meets" in scene:
    # As GreaStepPlayers.cs does: this player, then what the others wrote.
    meeting = Path(os.environ["GREA_PLAYERS"])
    with (meeting / "main.jsonl").open("a") as own:
        for row in scene["meets"]:
            if "wait" in row:
                other, deadline = meeting / (row["wait"] + ".jsonl"), time.monotonic() + 10
                while time.monotonic() < deadline and not (other.exists() and any(word in other.read_text() for word in ('"did"', '"gone"'))):
                    time.sleep(0.02)
            else:
                own.write(json.dumps(dict(at=time.time(), **row)) + "\n")
                own.flush()
elif "GREA_PLAYERS" in os.environ or "GREA_PLAYER" in os.environ:
    sys.exit("a scene with one player was told of others")
if "failTimes" in scene:
    # Fail the first N launches of this scene, whichever run directory they use.
    counter = Path(str(scene_path) + ".count")
    count = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(count + 1))
    if count < scene["failTimes"]:
        logging.write_text(f"BLOCK {scene.get('failLine', 'entry did not open')} attempt {count}\n")
        sys.exit(3)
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
for index, outcome in enumerate(scene.get("battles", ()), 1):
    # As BattleRecords.Save of the framework does.
    folder = Path(os.environ["GREA_BATTLE_RECORDS"])
    folder.mkdir(exist_ok=True)
    (folder / f"battle-{index:04d}.json").write_text(json.dumps(dict(contract="grea-battle-record/1", game="g", level="17", seed="00000000000000a%d" % index,
                                                                     outcome=outcome, ticks=90, ticksPerSecond=20, config="c")))
if scene.get("hangAfterSave"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(90)
for event in scene.get("events", ()):
    with gateway.open("a") as stream:
        stream.write(json.dumps(event) + "\n")
lines = list(scene.get("log", ()))
if "screenText" in scene and os.environ.get("GREA_STEPS_SCREEN_TEXT") == "1":
    lines.append("GREA-STEPS now scene main screen text=" + scene["screenText"])
now = 0
for index, step in enumerate(scene.get("steps", ())):
    # Like the step runner, on a simulated clock: wait for the window, act, settle, then take the picture.
    limit = step.get("timeout") or (scene.get("startupWait", 80) if index == 0 else 12)
    appears = scene.get("appears", {}).get(step["root"], 0)
    if appears > now + limit:
        lines.append(f"GREA-STEPS now {scene['id']} main blocked step={index} root={step['root']} click= detail=root absent")
        logging.write_text("".join(line + "\n" for line in lines))
        sys.exit(3)
    now = max(now, appears) + step.get("wait", 0.6)
    if step.get("captureViewport"):
        picture = Path(os.environ["GREA_STEPS_CAPTURE_DIR"]) / f"step-{index:02d}.png"
        picture.parent.mkdir(parents=True, exist_ok=True)
        picture.write_bytes(bytes.fromhex(os.environ["SUITE_PNG"]))
        lines.append(f"GREA-STEPS now {scene['id']} main capture step={index} size=2x2 path={picture}")
        for shape in json.loads(Path(os.environ["GREA_STEPS_SCREENS"]).read_bytes())["shapes"] if "GREA_STEPS_SCREENS" in os.environ else ():
            size, page = [shape["width"], shape["height"]], step.get("observe") or step["root"]
            with Path(os.environ["GREA_PROGRESSION_RUN"], "screens.jsonl").open("a") as stream:
                stream.write(json.dumps(dict(contract="grea-screens/1", scenario=scene["id"], step=index, page=page, label="", screen=shape["id"],
                    size=size, picture=str(picture), plates=[], texts=[], buttons=[dict(node="/" + page + "/Tiny", text="", area=[9, 9, 29, 29],
                    seen=[9, 9, 29, 29], hit=9, tries=9, over=None)])) + "\n")
logging.write_text("".join(line + "\n" for line in lines) + "scene done\n")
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
    if os.name != "posix":
        pytest.skip("the suite runs macOS Players from absolute POSIX paths")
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
def test_a_case_without_assertions_passes_but_is_marked(suite, tmp_path):
    _, scene, case, execute, _, _ = suite
    boot = case("boot", role="bootstrap")
    boot["scenario"] = scene("boot", bootstrap=True)
    case("smoke")
    case("checked", ledger=[dict(path="role.credits", equals=10)])
    rows = execute()
    assert {ident: row["status"] for ident, row in rows.items()} == dict(boot="passed", smoke="passed", checked="passed")
    assert [ident for ident, row in rows.items() if row.get("noAssertions")] == ["smoke"]
    result = json.loads((tmp_path.resolve() / "output/results.json").read_text())
    assert result["status"] == "passed" and result["noAssertions"] == ["smoke"]
    assert "Passed without assertions: 1" in (tmp_path.resolve() / "output/summary.md").read_text()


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
    assert "role.credits" in rows["cold"]["cold"]["diagnostic"] and "found 99" in rows["cold"]["cold"]["diagnostic"]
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


def test_places_may_be_relative_to_the_folder_of_the_manifest(suite, tmp_path, monkeypatch):
    manifest, _, case, execute, *_ = suite
    monkeypatch.chdir("/")
    case("upstream")
    case("downstream", seed="./seed")
    shutil.copytree(tmp_path / "profile", tmp_path / "seed")
    manifest["runner"]["app"], manifest["profiles"] = "Fixture.app", {"default": "profile"}
    for row in manifest["cases"]:
        row["scenario"] = "scenes/" + Path(row["scenario"]).name
    assert set(execute()) == {"upstream", "downstream"}
    from grea.features.workflow.to_player import suite_document
    document, _ = suite_document(tmp_path / "suite.json")
    assert document["profiles"] == {"default": str(tmp_path / "profile")}
    assert [row["seed"] for row in document["cases"]] == ["fresh", str(tmp_path / "seed")]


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
    # The public entry point with this test's slots: the machine-wide ones may be held by a real suite run.
    launcher = ("import sys; from pathlib import Path; from grea.development import qa_progression_slots as slots; "
                "slots.SLOT_DIRECTORY = Path(sys.argv.pop(1)); from grea.cli import main; sys.exit(main())")
    process = subprocess.Popen([sys.executable, "-c", launcher, str(qa_progression_slots.SLOT_DIRECTORY),
                                "qa", "progression-suite", "--manifest",
                                str(write()), "--out", str(output), "--only", "hanging"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30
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
    # Long enough for the fake Player to start and save on a busy host; it then hangs until the timeout.
    manifest["runner"]["player"]["timeoutSeconds"] = 4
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
def test_lost_battles_of_a_case_come_with_their_seeds(suite, tmp_path):
    from grea.development import qa_report

    _, scene, case, execute, _, _ = suite
    case("fight", scenario=scene("fight", bootstrap=True, battles=["win", "loss"], exit=3))
    case("quiet", scenario=scene("quiet", bootstrap=True))
    results = execute()
    found = results["fight"]["battles"]
    assert results["fight"]["status"] == "failed" and (found["recorded"], found["won"], found["notWonCount"]) == (2, 1, 1)
    assert found["notWon"] == [dict(file="battles/battle-0002.json", game="g", level="17", seed="00000000000000a2", outcome="loss", seconds=4.5, config="c")]
    assert "battles" not in results["quiet"]
    done = qa_report.report([tmp_path.resolve() / "output/results.json"], tmp_path / "report")
    text = (tmp_path / "report/report.md").read_text(encoding="utf-8")
    assert "Battles not won in failed cases (1)" in text and "`00000000000000a2`" in text and "battles/battle-0002.json" in text, done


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


@requires_posix_processes
def test_player_arguments_drop_batchmode_only_in_the_foreground():
    paths = {name: Path("/") / name for name in ("run", "profile", "data", "scenario")}
    background = qa_progression.player_arguments(["-force-metal"], **paths)
    foreground = qa_progression.player_arguments(["-batchmode", "-force-metal"], True, **paths)
    assert background[0] == "-batchmode" and "-force-metal" in background
    assert "-batchmode" not in foreground and foreground[-2:] == ["-logFile", "/run/player.log"]


@requires_posix_processes
def test_foreground_run_needs_a_visible_player_and_caps_workers(suite, tmp_path):
    manifest, _, case, execute, events, write = suite
    case("visible")
    app = Path(manifest["runner"]["app"])
    with pytest.raises(ValueError, match="without LSBackgroundOnly"):
        qa_progression.run(write(), tmp_path / "rejected", foreground=True)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(dict(CFBundleExecutable="Fixture", LSBackgroundOnly=False)))
    with pytest.raises(ValueError, match="with LSBackgroundOnly=true"):
        qa_progression.run(write(), tmp_path / "background")
    manifest["runner"]["env"]["SUITE_BATCH"] = "0"
    with pytest.raises(ValueError, match="at least 1"):
        qa_progression.run(write(), tmp_path / "zero", foreground=True, workers=0)
    results = execute("visible-run", foreground=True, workers=1)
    assert results["visible"]["status"] == "passed", results["visible"]


@requires_posix_processes
def test_persistent_group_eperm_falls_back_to_the_owned_leader(monkeypatch):
    from grea.development import qa_progression_process as process_module

    class Leader:
        pid = 4242

        def __init__(self, alive):
            self.alive, self.sent = alive, []

        def poll(self):
            return None if self.alive else 0

        def send_signal(self, sig):
            self.sent.append(sig)
            if sig == signal.SIGKILL:
                self.alive = False

    def denied(pid, sig):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(process_module.os, "killpg", denied)
    monkeypatch.setattr(process_module.time, "sleep", lambda seconds: None)
    clock = iter(range(0, 1000))
    monkeypatch.setattr(process_module.time, "monotonic", lambda: next(clock))
    alive = Leader(True)
    assert process_module._signal_group(alive, 0) is True
    assert process_module._signal_group(alive, signal.SIGKILL) is False and alive.sent == [signal.SIGKILL]
    gone = Leader(False)
    assert process_module._signal_group(gone, signal.SIGTERM) is False and gone.sent == []


DRIVER = r"""
import json, os, sys, time
from pathlib import Path

run = Path(os.environ["GREA_PROGRESSION_RUN"])
scene = json.loads(Path(sys.argv[1]).read_text())
assert os.environ["GREA_PROGRESSION_PLAYER_PID"].isdigit()
time.sleep(scene.get("driverSleep", 0))
(run / "driver-result.json").write_text(json.dumps({"phase": os.environ["GREA_PROGRESSION_PHASE"],
                                                     "error": scene.get("driverError")}))
(run / "quit").write_text("")
sys.exit(scene.get("driverExit", 0))
"""

HOOK = r"""
import json, os, sys
from pathlib import Path

Path(sys.argv[1]).write_text(json.dumps({"ready": json.loads(os.environ["SUITE_READY_JSON"]),
                                         "phase": os.environ["GREA_PROGRESSION_PHASE"]}))
"""


@pytest.fixture
def driven(suite, tmp_path):
    manifest = suite[0]
    driver, hook = tmp_path.resolve() / "driver.py", tmp_path.resolve() / "hook.py"
    _script(driver, DRIVER)
    _script(hook, HOOK)
    runner = manifest["runner"]
    runner["beforePlayer"] = {"command": [str(hook), "{run}/route.json"]}
    runner["driver"] = {"command": [str(driver), "{scenario}"], "closeSeconds": 2}
    runner["env"]["SUITE_ROUTE"] = "{run}/route.json"
    return suite


@requires_posix_processes
def test_host_driver_decides_main_and_cold_verdicts(driven):
    manifest, scene, case, execute, _, _ = driven
    manifest["runner"]["player"]["launcher"] = ["/usr/bin/env", "SUITE_LAUNCHED=1"]
    case("driven", scenario=scene("driven", awaitQuit="exit", bootstrap=True, launched=True),
         cold={"scenario": scene("driven-cold", awaitQuit="exit", launched=True)})
    case("refused", scenario=scene("refused", awaitQuit="exit", driverExit=3, driverError="board stayed hidden"))
    rows = execute()
    row = rows["driven"]
    assert row["status"] == "passed" and "noAssertions" not in row, row
    assert row["driverExit"] == 0 and row["playerExit"] == 0 and row["driver"]["phase"] == "main"
    assert row["cold"]["status"] == "passed" and row["cold"]["driver"]["phase"] == "cold"
    route = json.loads((Path(row["runDir"]) / "route.json").read_text())
    assert route["phase"] == "main" and route["ready"]["data"] == row["runDir"] + "/server-data"
    refused = rows["refused"]
    assert refused["status"] == "failed" and refused["driverExit"] == 3
    assert refused["diagnostic"] == "Driver exited with code 3: board stayed hidden"


@requires_posix_processes
def test_host_driver_fails_a_player_that_outlives_it_and_times_out(driven):
    manifest, scene, case, execute, _, _ = driven
    case("lingering", scenario=scene("lingering", awaitQuit="ignore"))
    case("slow", scenario=scene("slow", awaitQuit="exit", driverSleep=5), timeoutSeconds=1)
    rows = execute()
    assert rows["lingering"]["status"] == "failed"
    assert rows["lingering"]["diagnostic"] == "Player was still running 2 seconds after the driver finished"
    _assert_stopped(rows["lingering"]["playerPid"])
    assert rows["slow"]["status"] == "timeout" and rows["slow"]["diagnostic"] == "Driver exceeded 1 seconds"


@requires_posix_processes
def test_failed_before_player_hook_stops_the_scene_before_launch(driven, tmp_path):
    manifest, scene, case, execute, events, _ = driven
    manifest["runner"]["beforePlayer"] = {"command": ["/usr/bin/false"]}
    case("blocked", scenario=scene("blocked", awaitQuit="exit"))
    rows = execute()
    assert rows["blocked"]["status"] == "error"
    assert rows["blocked"]["diagnostic"] == "Before-Player hook exited with code 1"
    assert "playerPid" not in rows["blocked"] and events() == []


@requires_posix_processes
def test_unknown_environment_placeholder_is_rejected(suite):
    manifest, scene, case, execute, _, _ = suite
    manifest["runner"]["env"]["SUITE_BAD"] = "{nowhere}/x"
    case("bad")
    rows = execute()
    assert rows["bad"]["status"] == "error" and "Unknown command placeholder {nowhere}" in rows["bad"]["diagnostic"]


@requires_posix_processes
def test_reruns_separate_flakes_from_defects_and_unblock_dependents(suite):
    manifest, scene, case, execute, _, _ = suite
    manifest["runner"]["rerun"] = {"max": 2}
    manifest["runner"]["player"]["diagnosticPatterns"] = ["BLOCK"]
    manifest["runner"]["failureRules"] = [
        {"id": "no-gear", "class": "known", "pattern": "no equipment", "reason": "new accounts own none"}]
    case("flaky", scenario=scene("flaky", failTimes=1))
    case("after", seed="case:flaky")
    case("broken", scenario=scene("broken", failTimes=9))
    case("known", scenario=scene("known", failTimes=9, failLine="no equipment to wear"))
    case("fine")
    rows = execute()
    found = {ident: row["classification"]["class"] for ident, row in rows.items()}
    assert found == {"flaky": "flaky", "after": "passed", "broken": "consistent", "known": "known", "fine": "passed"}
    assert rows["flaky"]["status"] == "passed" and rows["after"]["status"] == "passed"
    assert [item["status"] for item in rows["flaky"]["reruns"]] == ["failed"]
    assert len(rows["broken"]["reruns"]) == 2 and rows["broken"]["classification"]["reason"] == "same failure in 3 attempts"
    assert "reruns" not in rows["known"] and rows["known"]["classification"]["rule"] == "no-gear"
    assert "reruns" not in rows["fine"] and "reruns" not in rows["after"]
    assert Path(rows["flaky"]["runDir"]).parts[-4] == "rerun-1" and Path(rows["flaky"]["reruns"][0]["runDir"]).is_dir()


@requires_posix_processes
def test_baseline_tells_regressions_from_existing_failures(suite):
    manifest, scene, case, execute, _, write = suite
    manifest["runner"]["player"]["diagnosticPatterns"] = ["BLOCK"]
    case("old", scenario=scene("old", failTimes=9))
    case("new", scenario=scene("new"))
    execute("first")
    baseline = write().parent / "first/results.json"
    Path(scene("new", failTimes=9))
    rows = execute("second", baseline=baseline, only=["old", "new"])
    assert rows["old"]["classification"]["class"] == "existing"
    assert rows["new"]["classification"]["class"] == "regression"
    summary = (write().parent / "second/summary.md").read_text()
    assert "## Needs attention" in summary and "existing 1" in summary and "regression 1" in summary


def test_invalid_failure_rule_is_rejected_before_launch(suite):
    manifest, _, case, execute, events, _ = suite
    manifest["runner"]["failureRules"] = [{"id": "bad", "class": "known", "pattern": "("}]
    case("one")
    with pytest.raises(ValueError, match="Invalid failure rule pattern bad"):
        execute()
    assert not events()


def _closed_now():
    """An opening hour window that does not contain the current UTC hour, and a time of day inside it."""
    start = (time.gmtime().tm_hour + 6) % 22
    return [start, start + 2], f"{start:02d}:30"


@requires_posix_processes
def test_case_clock_is_shared_by_cold_restarts_and_dependents(suite, tmp_path):
    manifest, scene, case, execute, _, _ = suite
    template = tmp_path.resolve() / "template"
    template.mkdir()
    (template / "server.json").write_text(json.dumps({"at": "{{now}}", "second": "{{now|secondOfDayUtc}}",
                                                       "day": "{{now|weekdayUtc}}", "label": "open at {{now}}", "keep": "{{later}}"}))
    manifest["runner"]["server"]["clockEnv"] = "SUITE_CLOCK"
    hours, moment = _closed_now()
    manifest["profiles"]["timed"] = {"template": str(template)}
    # Profile templates render in the case's shifted time, too.
    case("open", scenario=scene("open", openHours=hours, bootstrap=True, profileNow=0), clock={"timeOfDay": moment},
         cold={"scenario": scene("open-cold", openHours=hours, profileNow=0)})["profile"] = "timed"
    case("inherits", scenario=scene("inherits", openHours=hours), seed="case:open")
    case("next-day", scenario=scene("next-day", openHours=hours), seed="case:open", clock={"offsetSeconds": 86400})
    case("backwards", seed="case:open", clock={"offsetSeconds": -60})
    case("wall")
    rows = execute()
    assert {ident: rows[ident]["status"] for ident in rows} == {
        "open": "passed", "inherits": "passed", "next-day": "passed", "backwards": "error", "wall": "passed"}
    offset = rows["open"]["clockOffsetSeconds"]
    assert 0 < offset <= 86400 and rows["open"]["clockStart"][11:16] == moment
    assert json.loads((Path(rows["open"]["runDir"]) / "cold/clock.json").read_text()) == offset
    assert rows["inherits"]["clockOffsetSeconds"] == offset
    assert rows["next-day"]["clockOffsetSeconds"] == pytest.approx(offset + 86400, abs=0.01)
    assert "backwards against the save" in rows["backwards"]["diagnostic"]
    assert "clockOffsetSeconds" not in rows["wall"]


@requires_posix_processes
def test_a_server_that_ignores_the_clock_is_an_error_not_a_result(suite, monkeypatch):
    manifest, scene, case, execute, events, _ = suite
    manifest["runner"]["server"]["clockEnv"] = "SUITE_CLOCK"
    manifest["runner"]["clock"] = {"offsetSeconds": 7200}
    case("deaf", scenario=scene("deaf", ignoresClock=True))
    case("suite-wide")
    monkeypatch.setenv("SUITE_CLOCK", "offset:99s")
    rows = execute()
    assert rows["deaf"]["status"] == "error" and "did not confirm the 7200 s clock shift" in rows["deaf"]["diagnostic"]
    assert rows["suite-wide"]["status"] == "passed" and rows["suite-wide"]["clockOffsetSeconds"] == 7200
    assert [name for name, event, _ in events() if event == "start"] == ["suite-wide"]


@requires_posix_processes
def test_clock_probe_tells_time_of_day_failures_from_defects(suite):
    manifest, scene, case, execute, _, _ = suite
    hours, moment = _closed_now()
    manifest["runner"]["server"]["clockEnv"] = "SUITE_CLOCK"
    manifest["runner"]["player"]["diagnosticPatterns"] = ["BLOCK"]
    manifest["runner"]["rerun"] = {"max": 1, "clockProbe": {"timeOfDay": moment}}
    case("late", scenario=scene("late", openHours=hours))
    case("broken", scenario=scene("broken", failTimes=9))
    rows = execute()
    late, broken = rows["late"], rows["broken"]
    assert late["status"] == "failed" and late["classification"]["class"] == "clock"
    assert late["clockProbe"]["status"] == "passed" and late["clockProbe"]["clockStart"][11:16] == moment
    assert broken["classification"]["class"] == "consistent" and broken["clockProbe"]["status"] == "failed"


def test_clock_needs_a_declared_server_variable(suite):
    manifest, _, case, execute, events, _ = suite
    case("one", clock={"timeOfDay": "10:00"})
    with pytest.raises(ValueError, match="runner.server.clockEnv"):
        execute()
    assert not events()


@requires_posix_processes
def test_text_audit_reports_or_fails_a_passing_case(suite):
    manifest, scene, case, execute, _, _ = suite
    title = scene("title", screenText="Start|1038900017")
    case("title", scenario=title, cold={"scenario": title})
    case("clean", scenario=scene("clean", screenText="Start|99"))
    assert "textIssues" not in execute("off")["title"]
    manifest["runner"]["textAudit"] = {}
    rows = execute("report")
    assert rows["title"]["status"] == "passed" and "textIssues" not in rows["clean"]
    assert rows["title"]["textIssues"] == [dict(rule="raw-id", text="1038900017", root="screen", step=0)]
    assert rows["title"]["cold"]["textIssues"]
    manifest["runner"]["textAudit"] = {"mode": "fail"}
    rows = execute("fail")
    assert rows["title"]["status"] == "failed" and "1038900017" in rows["title"]["blockingLines"][0]["text"]
    assert rows["clean"]["status"] == "passed"
    manifest["runner"]["textAudit"] = {"mode": "fail", "ignore": ["^1038900017$"]}
    assert execute("ignored")["title"]["status"] == "passed"


@requires_posix_processes
def test_capture_windows_photographs_the_selected_cases_and_indexes_them(suite, tmp_path):
    manifest, scene, case, execute, _, write = suite
    picture = tmp_path / "pixel.png"
    Image.new("RGB", (2, 2)).save(picture)
    manifest["runner"]["env"]["SUITE_PNG"] = picture.read_bytes().hex()
    path = scene("shop", id="shop", steps=[{"root": "main", "click": "@Shop", "observe": "shop"},
                                           {"root": "shop", "text": ["Gold"]}, {"root": "/shop/item", "click": "@Buy"}])
    case("shop", scenario=path)
    case("idle", scenario=scene("idle", id="idle", steps=[{"root": "lobby"}]))
    before = Path(path).read_bytes()
    rows = execute("photos", capture_windows=True, only=["shop"])
    assert Path(path).read_bytes() == before and rows["shop"]["scenario"] != path
    index = json.loads((tmp_path / "photos/captures/index.json").read_bytes())
    assert index["counts"] == dict(pictures=2, windows=2, windowsWithPicture=2, missing={})
    assert {row["window"]: row["file"] for row in index["pictures"]} == {"main": "shop/step-00.png", "shop": "shop/step-02.png"}
    assert (tmp_path / "photos/captures/shop/step-00.png").is_file()


@requires_posix_processes
def test_screens_judges_every_window_on_every_screen_without_touching_the_verdict(suite, tmp_path):
    manifest, scene, case, execute, _, write = suite
    picture = tmp_path / "small.png"
    Image.new("RGB", (64, 96)).save(picture)
    manifest["runner"]["env"].update(SUITE_PNG=picture.read_bytes().hex(), GREA_VIEWPORT="1x1")
    manifest["runner"]["screens"] = {"shapes": [dict(id="small", width=64, height=96)], "pages": ["shop", "mail"], "limits": {"buttonPixels": 400}}
    case("shop", scenario=scene("shop", id="shop", steps=[{"root": "main", "click": "@Shop", "observe": "shop"}, {"root": "shop", "text": ["Gold"]}]))
    assert execute("screens", screens=True)["shop"]["status"] == "passed"
    found = json.loads((tmp_path / "screens/screens/screens.json").read_bytes())
    assert {row["page"]: [one["kind"] for one in row["findings"]] for row in found["pages"]} == {"main": ["button-small"], "shop": ["button-small"]}
    assert found["status"] == "partial" and [row["page"] for row in found["missing"]] == ["mail"]
    assert not (tmp_path / "plain").exists() and "GREA_STEPS_SCREENS" not in json.dumps(manifest)
    execute("plain")
    assert not (tmp_path / "plain/screens").exists()


@requires_posix_processes
def test_pictures_do_not_change_the_verdict_of_a_long_settlement(suite, tmp_path):
    manifest, scene, case, execute, _, _ = suite
    picture = tmp_path / "pixel.png"
    Image.new("RGB", (2, 2)).save(picture)
    manifest["runner"]["env"]["SUITE_PNG"] = picture.read_bytes().hex()
    fight = [{"root": "main", "click": "Fight"}, {"root": "settle", "click": "Continue", "timeout": 420}]
    case("won", scenario=scene("won", id="won", startupWait=200, appears={"main": 150, "settle": 460}, steps=fight))
    case("lost", scenario=scene("lost", id="lost", appears={"settle": 9999}, steps=fight))
    plain = {name: row["status"] for name, row in execute("plain").items()}
    photographed = {name: row["status"] for name, row in execute("photos", capture_windows=True).items()}
    assert plain == photographed == {"won": "passed", "lost": "failed"}
    index = json.loads((tmp_path / "photos/captures/index.json").read_bytes())
    assert {"main", "settle"} == {row["window"] for row in index["pictures"]}


@requires_posix_processes
def test_text_audit_names_the_cases_without_texts(suite, tmp_path):
    manifest, scene, case, execute, _, _ = suite
    case("shown", scenario=scene("shown", screenText="Start|99"))
    case("driven", scenario=scene("driven"), cold={"scenario": scene("driven-cold")})
    manifest["runner"]["textAudit"] = {"mode": "fail"}
    rows = execute("mixed")
    assert {row["status"] for row in rows.values()} == {"passed"} and rows["shown"]["textsRead"] == 2
    found = json.loads((tmp_path / "mixed/results.json").read_bytes())["textAudit"]
    assert (found["status"], found["textsRead"], found["casesChecked"], found["casesTotal"]) == ("partly_checked", 2, 1, 2)
    assert [(row["case"], row["phase"]) for row in found["notChecked"]] == [("driven", "main"), ("driven", "cold")]
    assert "Text audit: partly_checked" in (tmp_path / "mixed/summary.md").read_text(encoding="utf-8")


LOCAL_PLAYER = r"""
import hashlib, json, os, sys
from pathlib import Path

assert "SUITE_READY_JSON" not in os.environ
scene = json.loads(Path(os.environ["SUITE_SCENE"]).read_text())
path = Path(os.environ["CFFIXED_USER_HOME"]) / "Library/Application Support/org.example/save.v1"
coins = json.loads(path.read_text().split("\n", 2)[2])["coins"] if path.exists() else 0
Path(sys.argv[sys.argv.index("-logFile") + 1]).write_text(f"coins {coins}\n")
if coins != scene["before"]:
    sys.exit(4)
if "after" in scene:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"coins": scene["after"], "crew": [{"id": "a", "level": 2}]})
    path.write_text("grea-save:1\n" + hashlib.sha256(text.encode()).hexdigest() + "\n" + text)
"""


@requires_posix_processes
def test_a_game_without_a_server_is_checked_by_its_save_file(suite):
    manifest, scene, case, execute, events, write = suite
    for key in ("server", "gateway", "snapshot"):
        del manifest["runner"][key]
    manifest["runner"]["save"] = dict(file="Library/Application Support/org.example/save.v1", format="grea-save")
    _script(Path(manifest["runner"]["app"]) / "Contents/MacOS/Fixture", LOCAL_PLAYER)
    case("play", scenario=scene("play", before=0, after=7), ledger=[dict(path="coins", equals=7), dict(path="crew[id=a].level", equals=2)], cold=dict(scenario=scene("read", before=7), ledgerUnchanged=True))
    case("spend", scenario=scene("spend", before=7, after=4), seed="case:play", ledger=[dict(path="coins", delta=-3)])
    case("wrong", scenario=scene("wrong", before=7, after=5), seed="case:play", ledger=[dict(path="coins", delta=-3)])
    rows = execute()
    assert [rows[name]["status"] for name in ("play", "spend", "wrong")] == ["passed", "passed", "failed"]
    assert rows["play"]["cold"]["status"] == "passed"
    assert json.loads((Path(rows["spend"]["runDir"]) / "after.json").read_text()) == [{"coins": 4, "crew": [{"id": "a", "level": 2}]}]

    # What only a server can answer is refused before a Player starts, and so is a mixture of both kinds.
    manifest["cases"][1]["expect"] = [dict(cmd=1, ret=0)]
    with pytest.raises(Exception, match="needs a server"):
        execute("refused")
    del manifest["cases"][1]["expect"]
    manifest["runner"]["gateway"] = "gateway.jsonl"
    with pytest.raises(Exception, match="QA_PROGRESSION_MANIFEST"):
        execute("mixed")


WALKING_PLAYER = r"""
import json, os, sys
from pathlib import Path

scene = json.loads(Path(os.environ["SUITE_SCENE"]).read_text())
rows = [dict(t=0, kind="start", contract="grea-walk/1", scenario=scene["id"], way=scene["walk"]["way"], walk=scene["walk"]), dict(t=1, kind="begin"),
        *scene["events"], dict(t=9, kind="end", code=0, detail=None)]
(Path(os.environ["GREA_PROGRESSION_RUN"]) / "walk.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
"""


@requires_posix_processes
def test_a_walk_decides_its_case_although_the_player_ended_well(suite):
    manifest, _, case, execute, _, write = suite
    for key in ("server", "gateway", "snapshot"):
        del manifest["runner"][key]
    manifest["runner"]["save"] = dict(file="Library/none.json")
    _script(Path(manifest["runner"]["app"]) / "Contents/MacOS/Fixture", WALKING_PLAYER)
    walk = dict(way="idle", seconds=9, messages=dict(allowed=["login"]))
    for name, message in (("good", "login"), ("bad", "claim")):
        path = write().parent / f"{name}.json"
        path.write_text(json.dumps(dict(id=name, walk=walk, events=[dict(t=2, kind="message", name=message)])))
        case(name, scenario=str(path))
    rows = execute()
    assert rows["good"]["status"] == "passed" and "noAssertions" not in rows["good"]
    assert rows["bad"]["status"] == "failed" and rows["bad"]["classification"]["signature"]["text"].count("Done without a press: claim")
    assert Path(rows["bad"]["walk"]["page"]).is_file()


@requires_posix_processes
def test_a_named_case_that_would_not_run_is_refused(suite, tmp_path):
    _, _, case, execute, _, _ = suite
    case("shop", tags=["economy"])
    case("map")
    for options, message in ((dict(only=["shop", "map"], tags=["economy"]), "none of the selected tags: map"),
                             (dict(tags=["economy", "ecomony"]), "No selected case has the tag: ecomony"),
                             (dict(only=["shop", "gone"]), "Unknown case IDs: gone")):
        with pytest.raises(ValueError, match=message):
            execute("refused", **options)
    assert not (tmp_path.resolve() / "refused").exists()


@requires_posix_processes
def test_results_say_how_many_cases_ran(suite, tmp_path):
    _, scene, case, execute, _, _ = suite
    case("good", scenario=scene("good", bootstrap=True))
    case("bad", scenario=scene("bad", bootstrap=True, exit=4))
    case("after", seed="case:bad")
    case("no-server", scenario=scene("no-server", ready="exit"))
    execute("one")
    result = json.loads((tmp_path.resolve() / "one/results.json").read_text())
    assert result["status"] == "failed" and result["reached"] == dict(selected=4, executed=2, passed=1, reused=0)
    text = (tmp_path.resolve() / "one/summary.md").read_text()
    assert "Selected 4, executed 2, passed 1." in text
    assert "Selected but never executed, which counts as failed: `after`, `no-server`" in text and "grea qa conclude" in text
    execute("two", baseline=tmp_path.resolve() / "one/results.json", only=["bad"])
    assert json.loads((tmp_path.resolve() / "two/results.json").read_text())["reached"] == dict(selected=1, executed=1, passed=0, reused=3)


@requires_posix_processes
@pytest.mark.skipif(not Path("/usr/sbin/lsof").is_file(), reason="needs lsof, as macOS has it")
def test_the_player_is_never_sent_to_a_server_of_somebody_else(suite, tmp_path):
    _, scene, case, execute, events, _ = suite
    other = subprocess.Popen([sys.executable, "-c", "import socket, time; s = socket.create_server(('127.0.0.1', 0)); print(s.getsockname()[1], flush=True); time.sleep(60)"],
                             stdout=subprocess.PIPE, text=True, start_new_session=True)
    try:
        port = int(other.stdout.readline())
        case("foreign", scenario=scene("foreign", readyMore={"url": f"http://127.0.0.1:{port}"}))
        case("taken", scenario=scene("taken", portTaken=True))
        case("unknown")
        rows = execute()
    finally:
        other.kill()
        other.wait()
        other.stdout.close()
    assert rows["foreign"]["status"] == "error" and f"Port {port} is used by another process (PID {other.pid})" in rows["foreign"]["diagnostic"]
    assert rows["taken"]["status"] == "error" and "its port is in use" in rows["taken"]["diagnostic"]
    assert {name for name, _, _ in events()} == {"unknown"}  # The other two Players were never started.
    result = json.loads((tmp_path.resolve() / "output/results.json").read_text())
    assert rows["unknown"]["status"] == "passed" and result["serverNotConfirmed"] == ["unknown"]
    assert "Not confirmed that the Player used the server" in (tmp_path.resolve() / "output/summary.md").read_text()


@requires_posix_processes
def test_the_step_that_stopped_a_scenario_is_the_reason(suite):
    _, scene, case, execute, _, _ = suite
    line = "GREA-STEPS 2026-01-01T00:00:00Z shop main blocked step=0 root=Shop click=Buy detail=root absent"
    names = "GREA-STEPS 2026-01-01T00:00:00Z shop main on screen: roots=Canvas buttons=BuyButton"
    case("shop", scenario=scene("shop", log=[line, names, "memorysetup-allocator-block-count=1", "cleanup failed"], exit=3))
    row = execute()["shop"]
    assert [item["text"] for item in row["blockingLines"]] == [line, names]
    assert row["classification"]["signature"]["text"].endswith("detail=root absent")  # What else was on screen is no part of the fingerprint.


@requires_posix_processes
def test_what_a_killed_suite_had_finished_serves_as_a_baseline(suite, tmp_path, monkeypatch):
    from grea.development import qa_report
    from grea.kernel.errors import DevelopmentError

    manifest, scene, case, execute, events, _ = suite
    manifest["runner"]["workers"] = {"max": 1}
    boot = case("boot", role="bootstrap")
    boot["scenario"] = scene("boot", bootstrap=True)
    case("one")
    case("two")
    original, seen = qa_progression._record, []

    def record(*arguments):
        original(*arguments)
        seen.append(len(arguments[-1]))
        if len(seen) == 2:
            raise RuntimeError("killed")

    monkeypatch.setattr(qa_progression, "_record", record)
    with pytest.raises(RuntimeError):
        execute("first")
    folder = tmp_path.resolve() / "first"
    assert not (folder / "results.json").exists()
    left = json.loads((folder / qa_progression.UNFINISHED).read_text())
    assert left["status"] == "unfinished" and [row["id"] for row in left["cases"]] == ["boot", "one"]
    with pytest.raises(DevelopmentError, match="ended before it finished"):
        qa_report.report([folder / qa_progression.UNFINISHED], tmp_path / "report")
    monkeypatch.setattr(qa_progression, "_record", original)
    rows = execute("second", baseline=folder / qa_progression.UNFINISHED)
    assert {ident: (row["status"], row["source"]["kind"]) for ident, row in rows.items()} == dict(
        boot=("passed", "baseline"), one=("passed", "baseline"), two=("passed", "executed"))
    assert not (tmp_path.resolve() / "second" / qa_progression.UNFINISHED).exists()
