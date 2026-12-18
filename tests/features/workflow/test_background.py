"""Background runs with real processes on every system: start, watch, stop, crash and continue.

The conversion is the real command. The Unity import is replaced inside its own process: a sitecustomize module on
PYTHONPATH starts a long-lived stand-in for Unity and waits, or finishes when the test allows it.
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from grea.contracts.flow import PROGRESS_DOCUMENT
from grea.features.workflow import background, flow_runner, flows
from grea.host import processes

from .sample import generate
from .test_to_project import cli, write

STAND_IN = '''
import sys
if "native-import" in sys.orig_argv:
    import json, pathlib, subprocess, time
    output = pathlib.Path(sys.orig_argv[sys.orig_argv.index("--output") + 1])
    here = pathlib.Path(__file__).parent
    unity = subprocess.Popen([sys.executable, "-S", "-c", "import time; time.sleep(600)", str(output)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (here / "unity.tmp").write_text(str(unity.pid), encoding="utf-8")
    (here / "unity.tmp").replace(here / "unity.pid")
    while not (here / "finish").exists():
        time.sleep(0.1)
    unity.kill()
    unity.wait()
    (output / "UnityProject/Assets").mkdir(parents=True)
    (output / "Verification").mkdir()
    (output / "execution-result.json").write_text(json.dumps(
        {"processExitCode": 0, "nativeProgress": {"status": "completed"}}), encoding="utf-8")
    (output / "Verification/verification.json").write_text('{"blockingDiagnostics": []}', encoding="utf-8")
    (output / "import.redacted.log").write_text("", encoding="utf-8")
    print('{"status": "partial", "exit_code": 1, "result": {}}', flush=True)
    import os
    os._exit(1)
'''


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """A package, an Editor path and the stand-in; whatever a failed test leaves running is ended."""
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "Unity").write_text("", encoding="utf-8")
    generate(tmp_path / "package")
    original = flow_runner.environment
    path = os.pathsep.join([str(tools), original()["PYTHONPATH"]])
    monkeypatch.setattr(flow_runner, "environment", lambda: dict(original(), PYTHONPATH=path))
    monkeypatch.setattr(background, "environment", flow_runner.environment)
    # A flow in a process of its own replaces PYTHONPATH for its steps as well, so it needs the same change.
    (tools / "sitecustomize.py").write_text(STAND_IN + f'''
if "grea.features.workflow.background" in sys.orig_argv or "to-project" in sys.orig_argv:
    import grea.features.workflow.flow_runner as runner
    known = runner.environment
    runner.environment = lambda: dict(known(), PYTHONPATH={path!r})
''', encoding="utf-8")
    yield tmp_path
    session = json.loads((tmp_path / "run/state.json").read_bytes()).get("session") if (tmp_path / "run/state.json").is_file() else None
    if session and session["pid"] != os.getpid():
        processes.end_all([(session["pid"], session["started"])], grace=1)
    if (tools / "unity.pid").is_file():
        pid = int((tools / "unity.pid").read_text(encoding="utf-8"))
        if os.name != "nt" and str(tmp_path) in processes.command_line(pid):
            processes.end_all([(pid, processes.started(pid))], grace=1)


def start_arguments(bench):
    return ["to-project", "--source", str(bench / "package"), "--output", str(bench / "run"),
            "--editor-path", str(bench / "tools/Unity"), "--detach"]


def start(bench):
    code, receipt = cli("workflow", *start_arguments(bench))
    assert code == 0, receipt
    return check(receipt["result"])


def check(view):
    Draft202012Validator(PROGRESS_DOCUMENT).validate(view)
    return view


def query(bench, *extra):
    code, receipt = cli("workflow", "run-status", "--run", bench / "run", *extra)
    assert code == 0, receipt
    return check(receipt["result"])


def until(condition, seconds=60):
    deadline = time.monotonic() + seconds
    while not (value := condition()):
        assert time.monotonic() < deadline, "The expected state was not reached"
        time.sleep(0.05)
    return value


def importing(bench):
    """Wait for the stand-in Unity; returns its process id and start time."""
    marker = bench / "tools/unity.pid"
    until(marker.is_file)
    pid = int(marker.read_text(encoding="utf-8"))
    marker.unlink()
    identity = processes.started(pid)
    assert identity
    return pid, identity


def attempts(view):
    return {row["id"]: (row["status"], row["attempts"]) for row in view["steps"]}


def test_a_background_run_is_watched_stopped_and_continued(bench):
    begun = time.monotonic()
    view = start(bench)
    assert view["state"] == "running" and view["process"]["detached"] and time.monotonic() - begun < 60
    assert view["next"] == ["grea", "workflow", "run-status", "--run", str(bench / "run")]
    unity = importing(bench)
    view = query(bench)
    assert view["step"]["id"] == "import" and (view["step"]["number"], view["step"]["total"]) == (3, 4)
    assert view["process"]["pid"] != os.getpid() and not view["product"]["complete"] and view["report"] is None
    # One directory has one run, whichever way the second one is started.
    for extra in ((), ("--detach",)):
        code, receipt = cli("workflow", "run-resume", "--run", bench / "run", *extra)
        assert code == 2 and "FLOW_RUNNING" in receipt["diagnostics"]
    assert query(bench)["state"] == "running"

    code, receipt = cli("workflow", "run-stop", "--run", bench / "run")
    view = check(receipt["result"])
    assert (code, view["state"], view["reason"]["code"]) == (0, "interrupted", "STOPPED")
    assert not view["process"]["alive"] and not view["process"]["leftover"] and not processes.same(*unity)
    assert attempts(view) == {"identify": ("ok", 1), "convert": ("ok", 1), "import": ("interrupted", 1), "check": ("planned", 0)}
    assert view["next"] == ["grea", "workflow", "run-resume", "--run", str(bench / "run")]
    # Stopping a run that has ended changes nothing.
    assert cli("workflow", "run-stop", "--run", bench / "run")[1]["result"] == view

    code, receipt = cli("workflow", "run-resume", "--run", bench / "run", "--detach")
    assert code == 0 and receipt["result"]["state"] == "running"  # The old stop request does not count any more.
    importing(bench)
    (bench / "tools/finish").touch()
    view = until(lambda: (seen := query(bench, "--wait-seconds", 30))["state"] != "running" and seen)
    assert attempts(view)["convert"] == ("ok", 1) and attempts(view)["import"] == ("ok", 2)
    assert view["state"] in ("ok", "partial", "error") and Path(view["report"]).is_file()
    # The stand-in project is empty, so the health check has nothing to read; it is the only step that may not pass.
    assert view["state"] == "ok" or view["reason"] and attempts(view)["check"][0] in ("partial", "error")


def test_waiting_ends_with_the_next_step(bench):
    view = start(bench)
    if view["step"] and view["step"]["id"] == "convert":
        begun = time.monotonic()
        view = query(bench, "--wait-seconds", 100)
        assert time.monotonic() - begun < 90 and attempts(view)["convert"][0] == "ok"
    importing(bench)
    begun = time.monotonic()
    assert query(bench, "--wait-seconds", 1)["state"] == "running" and time.monotonic() - begun >= 1
    assert cli("workflow", "run-stop", "--run", bench / "run")[0] == 0


def test_a_killed_run_reads_as_interrupted_and_can_be_cleaned_up(bench):
    start(bench)
    unity = importing(bench)
    state = json.loads((bench / "run/state.json").read_bytes())
    worker = state["session"]["pid"], state["session"]["started"]
    assert processes.stop(*worker, getattr(signal, "SIGKILL", signal.SIGTERM))
    until(lambda: not processes.same(*worker))
    view = until(lambda: (seen := query(bench))["state"] == "interrupted" and seen)
    assert view["reason"]["code"] == "PROCESS_GONE" and attempts(view)["import"] == ("interrupted", 1) and view["report"] is None
    if os.name == "nt":  # The job of the step ended together with the run.
        until(lambda: not processes.same(*unity), 10)
    else:
        assert view["process"]["leftover"] and view["next"][2] == "run-stop"
        code, receipt = cli("workflow", "run-resume", "--run", bench / "run")
        assert code == 2 and "FLOW_RUNNING" in receipt["diagnostics"]
    code, receipt = cli("workflow", "run-stop", "--run", bench / "run")
    assert code == 0 and not receipt["result"]["process"]["leftover"] and receipt["result"]["next"][2] == "run-resume"
    assert not processes.same(*unity)


@pytest.mark.skipif(os.name == "nt", reason="A Windows job leaves no program behind")
def test_unity_left_behind_by_a_killed_step_is_found(bench):
    start(bench)
    unity = importing(bench)
    state = json.loads((bench / "run/state.json").read_bytes())
    step = state["steps"]["import"]["process"]
    for row in ((state["session"]["pid"], state["session"]["started"]), (step["pid"], step["started"])):
        assert processes.stop(*row, signal.SIGKILL)
        until(lambda row=row: not processes.same(*row))
    view = query(bench)
    assert view["state"] == "interrupted" and view["process"]["leftover"] and processes.same(*unity)
    assert cli("workflow", "run-stop", "--run", bench / "run")[0] == 0 and not processes.same(*unity)


def test_a_reused_process_id_is_neither_running_nor_stopped(bench):
    start(bench)
    importing(bench)
    assert cli("workflow", "run-stop", "--run", bench / "run")[0] == 0
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    try:
        state = json.loads((bench / "run/state.json").read_bytes())
        del state["session"]["endedUtc"]
        state["session"]["pid"] = other.pid  # The recorded start time belongs to the process that has gone.
        state["steps"]["import"].update(status="running", process=dict(pid=other.pid, started=state["session"]["started"]))
        write(bench / "run/state.json", state)
        view = query(bench)
        assert view["state"] == "interrupted" and not view["process"]["alive"] and not view["process"]["leftover"]
        assert cli("workflow", "run-stop", "--run", bench / "run")[0] == 0 and other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_a_run_outlives_the_mcp_call_that_started_it(bench, monkeypatch):
    """run_tool ends everything a tool started, by process group or by Windows job, except a background run."""
    from grea.runner import execute

    monkeypatch.setenv("PYTHONPATH", flow_runner.environment()["PYTHONPATH"])
    result, _, error = execute("workflow", start_arguments(bench), str(bench / "attempt"), timeout_seconds=100)
    assert error is None, (bench / "attempt/stdout.log").read_text(encoding="utf-8")
    assert result["parsed_stdout"]["result"]["state"] == "running"
    unity = importing(bench)
    time.sleep(1)
    view = query(bench)
    assert view["state"] == "running" and processes.same(*unity)
    assert cli("workflow", "run-stop", "--run", bench / "run")[0] == 0 and not processes.same(*unity)


def test_a_run_in_a_terminal_can_be_stopped_from_another_process(bench):
    command = [sys.executable, "-m", "grea.cli", "workflow", *start_arguments(bench)[:-1]]
    terminal = subprocess.Popen(command, env=flow_runner.environment(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        importing(bench)
        view = query(bench)
        assert view["state"] == "running" and not view["process"]["detached"]
        code, receipt = cli("workflow", "run-stop", "--run", bench / "run")
        assert code == 0 and receipt["result"]["reason"]["code"] == "STOPPED"
        output = json.loads(terminal.communicate(timeout=60)[0])
        assert terminal.returncode == 2 and output["result"]["reason"]["code"] == "STOPPED"
    finally:
        if terminal.poll() is None:
            terminal.kill()
            terminal.communicate()


def test_a_background_process_that_cannot_start_is_reported(bench, monkeypatch):
    monkeypatch.setattr(background, "environment", lambda: dict(os.environ, PYTHONPATH=str(bench / "absent"), PYTHONSAFEPATH="1",
                                                                PYTHONNOUSERSITE="1", PYTHONHOME=str(bench / "absent")))
    code, receipt = cli("workflow", *start_arguments(bench))
    assert code == 2 and "FLOW_START" in receipt["diagnostics"] and (bench / "run/worker.log").stat().st_size
    assert query(bench)["state"] != "running"


def test_status_needs_a_run_directory(tmp_path):
    for name in ("run-status", "run-stop"):
        code, receipt = cli("workflow", name, "--run", tmp_path)
        assert code == 2 and "FLOW_NOT_FOUND" in receipt["diagnostics"]


def test_a_run_of_another_version_can_still_be_read(bench, monkeypatch):
    start(bench)
    importing(bench)
    assert cli("workflow", "run-stop", "--run", bench / "run")[0] == 0

    def other(flow):
        raise KeyError("a field this version of the run does not have")

    steps = flows.module_of("to-project").steps()
    for step in steps:
        step.inputs = other
    monkeypatch.setattr(flows.module_of("to-project"), "steps", lambda *document: steps)
    assert attempts(query(bench))["import"] == ("interrupted", 1)


def test_process_identity(tmp_path):
    own = processes.started(os.getpid())
    assert own and own == processes.started(os.getpid()) and processes.same(os.getpid(), own)
    assert processes.started(0) is None and not processes.same(os.getpid(), None)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    identity = processes.started(child.pid)
    assert identity and not processes.stop(child.pid, identity + "0") and child.poll() is None
    if os.name != "nt":
        assert child.pid in processes.group(os.getpgrp())
    child.kill()
    until(lambda: processes.started(child.pid) is None)  # Ended, although its parent has not collected it yet.
    child.wait()
    assert processes.end_all([(child.pid, identity)]) == []


def test_a_command_that_ignores_the_interrupt_is_ended(tmp_path):
    code = ("import pathlib, signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); "
            "pathlib.Path('ready').touch(); time.sleep(600)")
    with (tmp_path / "out").open("wb") as out, (tmp_path / "err").open("wb") as err:
        child = processes.Child([sys.executable, "-c", code], tmp_path, dict(os.environ), out, err)
        until((tmp_path / "ready").is_file)
        identity = processes.started(child.pid)
        assert child.wait(0.1) is None
        child.interrupt(0.5)
        child.close()
    assert not processes.same(child.pid, identity)
