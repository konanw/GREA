"""Run a flow apart from the program that started it, and watch or stop it from any other process.

The run directory is the only connection. Whoever holds its lock is running; the state names that process by id and
start time, so a process that has gone is reported as interrupted even when its id belongs to another program now.
"""

import contextlib
import os
import signal
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from grea import __version__
from grea.contracts.flow import PROGRESS, PROGRESS_DOCUMENT
from grea.host import processes
from grea.kernel.errors import fail
from grea.kernel.io import encoded

from .flow_runner import Flow, environment, issue

START_SECONDS = 60
# A stopped step may take a minute to close Unity; the run then ends what is left of its own process group.
STOP_SECONDS = 90


def launch(flow, start=None, stop_after=None):
    """Continue this run in its own process and return its first status once it owns the directory."""
    token, log = uuid.uuid4().hex, flow.root / "worker.log"
    with log.open("ab") as stream:
        worker = processes.spawn_background(
            [sys.executable, "-m", __name__, str(flow.root), token, start or "", stop_after or ""],
            flow.root, environment(), stream)
    deadline = time.monotonic() + START_SECONDS
    while True:
        ended = worker.poll() is not None
        if flow.stored().get("session", {}).get("token") == token:
            return status(flow.root)
        if ended or time.monotonic() > deadline:
            if not ended:
                worker.kill()
            lines = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            fail("FLOW_START", flow.root, "后台进程没有启动起来：" + (lines[-1] if lines else "没有输出") + "。完整输出见 worker.log。")
        time.sleep(0.1)


def main(argv):
    """The background process itself."""
    from .flows import opened

    root, token, start, stop_after = argv
    flow = opened(Path(root))

    def ask(number, frame):
        flow.stop_signal = True

    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), ask)
    return flow.run(start=start or None, stop_after=stop_after or None, token=token, detached=True)[1]


# -- watching ----------------------------------------------------------------------------------------------------


def observe(root):
    """What the directory and the recorded process prove right now."""
    from .flows import opened

    Flow.document_at(root)
    for remaining in reversed(range(10)):
        busy = Flow.busy(root)  # First, so that a run ending in between is read with its final state.
        flow = opened(root)
        session = flow.state.get("session") or {}
        alive = processes.same(session.get("pid"), session.get("started"))
        ended = "endedUtc" in session
        if not session:  # Written by a version that did not record the process.
            return flow, session, busy, False
        running = busy and alive and not ended
        # Anything else is a run that is just starting or ending, or a step that outlived its run.
        if running or not busy and (ended or not alive) or not remaining:
            break
        time.sleep(0.1)
    leftover = not running and (busy and not alive or not ended and bool(remains(root, session, flow.state)))
    return flow, session, running, leftover


def remains(root, session, state):
    """Live (pid, start time) pairs that the run left behind after its own process had gone.

    The group of a background run is only its own while its first process, or the directory in a command line, says so.
    """
    step = next((row["process"] for row in state["steps"].values() if row.get("status") == "running" and "process" in row), None)
    rows = [(step["pid"], step["started"])] if step and processes.same(step["pid"], step["started"]) else []
    if os.name == "nt" or not session.get("detached"):
        return rows
    for pid in processes.group(session["pid"]):
        row = pid, processes.started(pid)
        if pid != session["pid"] and row not in rows and str(root) in processes.command_line(pid):
            rows.append(row)
    return rows


def written(directory):
    """The last time a file directly in the step's folders changed. The folders below can hold a whole project."""
    times = []
    for folder in (directory, directory / "output"):
        with contextlib.suppress(OSError), os.scandir(folder) as entries:
            times += [entry.stat().st_mtime for entry in entries if entry.is_file()]
    return stamp(max(times)) if times else None


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def status(root):
    root = Path(root).expanduser().resolve()
    flow, session, running, leftover = observe(root)
    result = flow.summary()
    rows = result["steps"]
    active = next((row for row in rows if row["status"] == "running"), None)
    ended = not running and "endedUtc" in session
    if running:
        state = "running"
    elif active or session and not ended or any(row["status"] == "interrupted" for row in rows):
        state = "interrupted"
    else:
        state = result["status"]
    step = None
    if running and active:
        directory = root / active["directory"]
        begun = datetime.fromisoformat(active["startedUtc"].replace("Z", "+00:00"))
        step = dict(id=active["id"], number=rows.index(active) + 1, total=len(rows), attempt=active["attempts"],
                    seconds=max(0.0, round((datetime.now(timezone.utc) - begun).total_seconds(), 1)),
                    startedUtc=active["startedUtc"], directory=active["directory"])
        if last := written(directory):
            step["lastWriteUtc"] = last
    process = None
    if session:
        process = dict(pid=session["pid"], alive=running, startedUtc=session["startedUtc"], detached=session["detached"],
                       independent=session["independent"], leftover=leftover)
    view = dict(
        contract=PROGRESS, flow=result["flow"], run=str(root), greaVersion=__version__, state=state,
        product=dict(complete=result["product"]["complete"] and not running, path=result["product"]["path"]), step=step,
        steps=[dict(id=row["id"], attempts=row["attempts"], seconds=row.get("seconds", 0),
                    status="interrupted" if row["status"] == "running" and not running else row["status"]) for row in rows],
        process=process, updatedUtc=flow.state.get("updatedUtc"),
        report=str(root / "report.md") if ended and (root / "report.md").is_file() else None,
        log=str(root / "worker.log") if (root / "worker.log").is_file() else None,
        next=["grea", "workflow", "run-status", "--run", str(root)] if running else result["next"])
    if state == "interrupted":
        view["next"] = ["grea", "workflow", "run-stop" if leftover else "run-resume", "--run", str(root)]
    if state == "interrupted" and not ended:
        view["reason"] = issue("PROCESS_GONE", "流程的进程已经不在，没有做完。" + (
            "它启动的程序还在运行，先用 run-stop 结束。" if leftover else "可以用 run-resume 继续。"))
    elif not running and "reason" in result:
        view["reason"] = result["reason"]
    Draft202012Validator(PROGRESS_DOCUMENT).validate(view)
    return view


def watch(root, seconds):
    """The status as soon as the run ends or reaches another step, at the latest after the given time."""
    def place(view):
        return view["state"], [(row["id"], row["status"], row["attempts"]) for row in view["steps"]]

    first = view = status(root)
    deadline = time.monotonic() + seconds
    while view["state"] == "running" and place(view) == place(first) and (left := deadline - time.monotonic()) > 0:
        time.sleep(min(1, left))
        view = status(root)
    return view


# -- stopping ----------------------------------------------------------------------------------------------------


def halt(root):
    """Stop the run and everything it started, and nothing else. Finished steps stay usable."""
    root = Path(root).expanduser().resolve()
    flow, session, running, leftover = observe(root)
    if running and session:
        flow.write("stop.json", encoded(dict(token=session["token"])))
        _, _, running, leftover = settled(root, session, STOP_SECONDS)
        if running:  # The run does not react: end it, and below what it started.
            if session["detached"] and os.name != "nt":
                processes.end_all([(pid, processes.started(pid)) for pid in processes.group(session["pid"])])
            else:
                processes.end_all([(session["pid"], session["started"])])
            _, _, running, leftover = settled(root, session, 10)
    if leftover:
        # A command that is still there closes its Unity itself when it is interrupted.
        commands = [row for row in remains(root, session, flow.state) if os.name != "nt"
                    and "grea.cli" in processes.command_line(row[0]) and processes.stop(*row, signal.SIGINT)]
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline and any(processes.same(*row) for row in commands):
            time.sleep(0.2)
        processes.end_all(remains(root, session, flow.state))
        _, _, running, leftover = settled(root, session, 10)
    if running or leftover:
        fail("FLOW_STOP", root, "流程还有进程没有退出，请稍后用 run-status 查看。")
    return status(root)


def settled(root, session, seconds):
    """Wait until that very run no longer holds its directory."""
    deadline = time.monotonic() + seconds
    while True:
        seen = observe(root)
        if not seen[2] or seen[1].get("token") != session["token"] or time.monotonic() > deadline:
            return seen
        time.sleep(0.2)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
