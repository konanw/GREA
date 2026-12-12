"""Run a test Player through PlayerSession and preserve crash-safe smoke evidence."""

from datetime import datetime, timezone
import json
import subprocess
import time

from grea.kernel.io import load, read, write_json
from .play_probe import PlayerSession
from .qa_smoke import _result_row

CONTRACT = "grea-qa-player-smoke/1"


def _record(path):
    if not path.exists():
        return None
    value = load(read(path, max_bytes=2 * 1024**2))
    if not isinstance(value, dict):
        raise ValueError(f"Expected an object in {path}")
    return value


def _runtime_identity(hello, session):
    foreground = hello.get("frontmostPid")
    if (hello.get("contract") != CONTRACT or hello.get("pid") != session.proc.pid
            or type(foreground) is not int or foreground <= 0 or foreground == session.proc.pid):
        raise ValueError("Smoke handshake failed to confirm the owned background Player")


def _results(stage, mode, previous, plan):
    """Match atomic per-case observations and the interrupted attempt to the published plan."""
    published = _record(stage / "plan.json")
    if published is None:
        return plan, {}, None
    ids = published.get("ids")
    if (not isinstance(ids, list) or not 0 < len(ids) <= 10000
            or any(not isinstance(case, str) or not case or len(case) > 512 for case in ids)
            or len(set(ids)) != len(ids) or (plan and ids != plan)):
        raise ValueError("Invalid or changed Player smoke plan")
    kind = "button" if mode == "entry" else "window"
    completed = {}
    for path in sorted((stage / "cases").glob("*.json")):
        if len(path.stem) != 5 or not path.stem.isascii() or not path.stem.isdigit():
            raise ValueError(f"Unexpected Player smoke result {path}")
        index = int(path.stem) - 1
        row = _record(path)
        if not 0 <= index < len(ids) or row.get("kind") != kind or row.get("id") != ids[index] or ids[index] in previous:
            raise ValueError(f"Player smoke result does not match its plan at {path}")
        _result_row(row, "grea-smoke-v1", path)
        if row.get("screenshot") and row["screenshot"] != f"cases/{path.stem}.png":
            raise ValueError(f"Unexpected screenshot path in {path}")
        if row.get("screenshot"):
            row["screenshot"] = str((stage / row["screenshot"]).relative_to(stage.parent))
        completed[row["id"]] = row
    pending = _record(stage / "pending.json")
    if pending is not None:
        if pending.get("kind") != kind or pending.get("id") not in ids or pending["id"] in previous:
            raise ValueError("Interrupted case does not match the Player smoke plan")
        if pending["id"] in completed:  # crash between the atomic result write and pending marker removal
            pending = None
        else:
            pending = dict(pending, status="crashed", endUtc=None, screenshot=None)
            # A missing end time is intentional. The report does not correlate an open-ended interval.
    return ids, completed, pending


def _run_attempt(app, stage, mode, deadline, plan, previous):
    stage.mkdir()
    session = PlayerSession(app, stage, home=stage / "home", cwd=app,
                            env={"GREA_QA_SMOKE_MODE": mode}, console_log=stage / "console.log")

    def remaining():
        duration = deadline - time.monotonic()
        if duration <= 0:
            raise TimeoutError("Smoke time budget elapsed")
        return duration

    receipt = dict(directory=str(stage), arguments=session.command(), startedUtc=_utc(),
                   consoleLog=str(stage / "console.log"), unityLog=str(stage / "editor.log"),
                   requestedViewport=dict(width=session.viewport[0], height=session.viewport[1]))
    try:
        hello = session.start(timeout=remaining())
        _runtime_identity(hello, session)
        receipt["hello"] = hello
        session.send("smoke-start", remaining(), excludedIds=sorted(previous), expectedIds=plan or [])
        session.proc.wait(timeout=remaining())
    except (TimeoutError, subprocess.TimeoutExpired):
        receipt["stoppedByBudget"] = True
        receipt["diagnostic"] = "Smoke time budget elapsed"
    except (OSError, ValueError, RuntimeError) as error:
        receipt["diagnostic"] = str(error)
    finally:
        exit_code = session.stop()
        pid = session.proc.pid if session.proc is not None else None
        receipt.update(exitCode=exit_code, pid=pid, owned=pid is not None, exited=exit_code is not None,
                       finishedUtc=_utc())
        write_json(stage / "process.json", receipt)
    return receipt


def _utc():
    return datetime.now(timezone.utc).isoformat()


def run_background_smoke(app, stage, mode, duration, attempts, verify):
    deadline = time.monotonic() + duration
    receipts, rows, plan = [], {}, None
    finished = False
    diagnostic = None
    for index in range(1, attempts + 1):
        attempt = stage / f"attempt-{index:02d}"
        try:
            if index > 1:
                verify()
            process = _run_attempt(app, attempt, mode, deadline, plan, rows)
            receipts.append(process)
            plan, completed, pending = _results(attempt, mode, rows, plan)
            rows.update(completed)
            terminal = _record(attempt / "smoke-completion.json")
        except (OSError, ValueError, RuntimeError) as error:
            diagnostic = str(error)
            break

        if pending is not None:
            if process.get("stoppedByBudget"):
                pending.update(status="failed", reason="Time budget elapsed during this case")
            elif terminal and terminal.get("status") == "failed":
                pending.update(status="failed", reason=terminal.get("error") or "Smoke runtime failed")
            elif process.get("exitCode") not in (None, 0):
                pending["reason"] = "Player exited with this case in progress"
            else:
                pending.update(status="failed", reason="Case has no completed observation")
            rows[pending["id"]] = pending

        if terminal is not None:
            finished = (terminal.get("status") == "completed" and process["exitCode"] == 0
                        and pending is None and bool(plan) and set(plan) == rows.keys())
            if not finished:
                diagnostic = terminal.get("error") or "Player exited without covering the full smoke plan"
            break
        diagnostic = process.get("diagnostic") or "Missing Player smoke completion"
        if pending is None or pending["status"] != "crashed" or not process.get("hello"):
            break

    results = stage / "smoke.jsonl"
    with results.open("wb") as stream:
        for key in plan or ():
            if key in rows:
                # The line format is independent of the pretty-printed attempt files.
                stream.write(json.dumps(rows[key], ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n")
    findings = sum(row["status"] != "observed" or bool(row["errors"]) or bool(row["missing"]) for row in rows.values())
    return dict(status=("partial" if findings else "ok") if finished else "failed",
                smoke=dict(contract=CONTRACT, mode=mode, completedPlan=finished,
                           budgetSeconds=duration, maxAttempts=attempts,
                           plannedCases=len(plan or ()), reportedCases=len(rows), casesWithFindings=findings,
                           results=str(results), attempts=receipts),
                diagnostic=None if finished else diagnostic)
