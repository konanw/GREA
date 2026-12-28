"""Launch background Players and resume a window journal across process exits."""

import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import plistlib
import queue
import re
import signal
import subprocess
import threading
import time

from grea.contracts.ui_smoke import CONTRACT, IDENTIFIER
from grea.host.files import atomic_write, lock_descriptor
from grea.host.processes import signal_group
from grea.kernel.errors import fail
from grea.kernel.io import encoded, read, safe, sha
from .play_probe import PlayerSession
from .qa_server_identity import ForeignServer, verify
from .ui_smoke import configuration, runtime_config
from .ui_smoke_report import journal, record

VIEWPORT = (750, 1334)


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _atomic(path, value):
    atomic_write(path, encoded(value), durable=True)


def _stop(proc, *, server=False):
    if proc is None:
        return None
    if server and proc.stdin:
        with contextlib.suppress(OSError):
            proc.stdin.close()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=3)
    if proc.poll() is None:
        signal_group(proc.pid, signal.SIGTERM)
        try:
            return proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            signal_group(proc.pid, signal.SIGKILL)
    return proc.wait()


def _server_lines(stream, log, prefix, result):
    ready = False
    try:
        for line in iter(lambda: stream.readline(65537), b""):
            if prefix and not ready and line.startswith(prefix) and line.endswith(b"\n"):
                result.put(line[len(prefix):].strip().decode("utf-8"))
                ready = True
            elif not (prefix and line.startswith(prefix)):
                log.write(line)
                log.flush()
    except (OSError, UnicodeError) as error:
        if not ready:
            result.put(error)
            ready = True
    finally:
        if not ready:
            result.put(None)


@contextlib.contextmanager
def _server(command, prefix, variable, timeout, log_dir, lock_fd):
    if not command:
        yield {}, None
        return
    with (log_dir / "server.log").open("wb") as log, (log_dir / "server-stderr.log").open("wb") as stderr:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                start_new_session=True, pass_fds=(lock_fd,))
        result = queue.Queue()
        reader = threading.Thread(target=_server_lines, args=(proc.stdout, log, prefix.encode() if prefix else None, result),
                                  daemon=True)
        reader.start()
        try:
            extra = {}
            if prefix:
                try:
                    value = result.get(timeout=timeout)
                except queue.Empty:
                    value = None
                if not isinstance(value, str) or not value or "\x00" in value:
                    fail("UI_SMOKE_SERVER_TIMEOUT", command[0], "Server did not provide the configured readiness line")
                extra[variable] = value
                with contextlib.suppress(json.JSONDecodeError):  # A project may report its readiness in another form.
                    try:
                        verify(json.loads(value), proc.pid)
                    except ForeignServer as error:
                        fail("UI_SMOKE_SERVER_FOREIGN", command[0], str(error))
            yield extra, proc
        finally:
            _stop(proc, server=True)
            reader.join(timeout=2)
            proc.stdout.close()


def _options(a):
    for name, maximum in (("duration", 86400), ("attempts", 10000), ("idle_timeout", 3600),
                          ("server_ready_timeout", 900), ("cases_per_process", 10000)):
        value = getattr(a, name)
        minimum = 0 if name == "cases_per_process" else 1
        if type(value) is not int or not minimum <= value <= maximum:
            fail("UI_SMOKE_RUN_OPTION", name, f"Expected {minimum}..{maximum}")
    app = safe(a.app)
    info = plistlib.loads(read(app / "Contents/Info.plist", 1024**2))
    executable_name = info.get("CFBundleExecutable")
    if (info.get("LSBackgroundOnly") is not True or not isinstance(executable_name, str)
            or Path(executable_name).name != executable_name or executable_name in (".", "..")):
        fail("UI_SMOKE_BACKGROUND", app, "Expected a well-formed macOS LSBackgroundOnly Player bundle")
    executable = safe(app / "Contents/MacOS" / executable_name)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        fail("UI_SMOKE_PLAYER", executable, "Player executable is unavailable")
    server = a.server_bin or os.environ.get("GREA_SERVER_BIN")
    args = a.server_arg or []
    if bool(a.server_ready_prefix) != bool(a.server_ready_env) or ((args or a.server_ready_prefix) and not server):
        fail("UI_SMOKE_SERVER", "arguments", "Server readiness prefix and env are paired and require a server")
    if a.server_ready_env and (not re.fullmatch(IDENTIFIER, a.server_ready_env)
                               or a.server_ready_env.startswith("GREA_UI_SMOKE_")
                               or a.server_ready_env in {"GREA_DEVELOPMENT_PLAY_PROBE", "CFFIXED_USER_HOME"}):
        fail("UI_SMOKE_SERVER", a.server_ready_env, "Invalid or reserved readiness environment variable")
    if server:
        server = safe(server)
        if not server.is_file() or not os.access(server, os.X_OK):
            fail("UI_SMOKE_SERVER", server, "Server executable is unavailable")
    return app, executable, ([str(server), *args] if server else [])


def _pending(root, attempt, outcome):
    pending = record(attempt / "pending.json")
    if pending is None:
        return False
    ids, rows = journal(root)
    index = pending.get("index")
    if type(index) is not int or not 0 <= index < len(ids) or ids[index] != pending.get("window"):
        fail("UI_SMOKE_PENDING", attempt, "Pending case does not match the plan")
    if ids[index] in rows:
        return False
    row = dict(window=ids[index], startUtc=pending.get("startUtc"), endUtc=_utc(),
               status=outcome, diagnostic="Player stopped before the window observation was committed",
               created=False, callbackReceived=False, hasRoot=False, baselineRestored=False)
    _atomic(root / "cases" / f"{index:05d}.json", row)
    return True


def _mtime(path):
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return None


def _runtime_identity(runtime, process):
    if (runtime.get("contract") != CONTRACT or runtime.get("pid") != process.pid
            or runtime.get("batchMode") is not True or runtime.get("graphics") != "Metal"
            or type(runtime.get("frontmostPid")) is not int or runtime["frontmostPid"] <= 0
            or runtime["frontmostPid"] == process.pid):
        fail("UI_SMOKE_RUNTIME_FAILED", process.pid, "Invalid background Player runtime observation")


def _attempt(app, root, stage, options, deadline, extra, server, lock_fd):
    env = dict(extra, GREA_UI_SMOKE_DIR=str(root), GREA_UI_SMOKE_ATTEMPT=str(stage),
               GREA_UI_SMOKE_CONFIG=str(root / "config.runtime.json"), GREA_UI_SMOKE_WIDTH=str(VIEWPORT[0]),
               GREA_UI_SMOKE_HEIGHT=str(VIEWPORT[1]), GREA_UI_SMOKE_CASE_LIMIT=str(options.cases_per_process))
    session = PlayerSession(app, stage, viewport=VIEWPORT, home=root / "player-home", cwd=app, env=env)
    environment = session.environment()
    for name in ("GREA_DEVELOPMENT_PLAY_PROBE", "GREA_QA_SMOKE_MODE", "GREA_SMOKE_DIR", "GREA_ENTRY_SMOKE_DIR"):
        environment.pop(name, None)
    command = session.command()
    receipt = dict(startedUtc=_utc(), arguments=command, viewport=dict(width=VIEWPORT[0], height=VIEWPORT[1]),
                   state="launching", endReason="runner_interrupted")
    _atomic(stage / "process.json", receipt)
    proc = None
    try:
        with (stage / "console.log").open("wb") as log:
            proc = subprocess.Popen(command, cwd=app, env=environment, stdout=log, stderr=subprocess.STDOUT,
                                    start_new_session=True, pass_fds=(lock_fd,))
        receipt.update(pid=proc.pid, state="running")
        _atomic(stage / "process.json", receipt)
        activity = time.monotonic()
        last_progress = None
        while proc.poll() is None:
            if server is not None and server.poll() is not None:
                receipt["endReason"] = "server_exited"
                break
            paths = (stage / "runtime.json", stage / "pending.json", root / "cases")
            progress = tuple(_mtime(path) for path in paths)
            now = time.monotonic()
            if progress != last_progress:
                last_progress, activity = progress, now
            if now >= deadline or now - activity >= options.idle_timeout:
                receipt["endReason"] = "budget" if now >= deadline else "idle_timeout"
                break
            time.sleep(min(0.25, deadline - now))
        else:
            receipt["endReason"] = "player_exit"
        runtime = record(stage / "runtime.json")
        if runtime:
            _runtime_identity(runtime, proc)
            receipt["runtime"] = str(stage / "runtime.json")
    finally:
        receipt.update(exitCode=_stop(proc), finishedUtc=_utc(), state="stopped")
        _atomic(stage / "process.json", receipt)
    return receipt


def _run_locked(app, executable, root, options, command, config, lock_fd):
    identity = dict(contract=CONTRACT, player=str(app), executableSha256=sha(read(executable, 1024**3)),
                    plistSha256=sha(read(app / "Contents/Info.plist", 1024**2)), configSha256=sha(config),
                    serverCommandSha256=sha(encoded(command)) if command else None,
                    serverReadyPrefix=options.server_ready_prefix, serverReadyEnv=options.server_ready_env)
    prior = record(root / "identity.json")
    runtime_config_path = root / "config.runtime.json"
    if prior is None:
        if any(file.name != ".run.lock" for file in root.iterdir()):
            fail("UI_SMOKE_OUTPUT", root, "Expected an empty directory or a resumable window journal")
        runtime_config_path.write_bytes(config)
        _atomic(root / "identity.json", identity)
    elif prior != identity or read(runtime_config_path, 3 * 1024**2) != config:
        fail("UI_SMOKE_RESUME_IDENTITY", root, "Player, config or server launch contract changed")

    attempts = sorted(root.glob("attempt-*"))
    for attempt in attempts:
        process = record(attempt / "process.json")
        completion = record(attempt / "completion.json")
        if process and not completion:
            reason = process.get("endReason")
            if reason in {"player_exit", "idle_timeout"} or (process["state"] == "running" and reason == "runner_interrupted"):
                _pending(root, attempt, "process_timeout" if reason == "idle_timeout" else "crashed")
    ids, rows = journal(root)
    finished = bool(ids) and set(ids) == rows.keys() and any(
        (record(path / "completion.json") or {}).get("status") == "completed" and
        (record(path / "process.json") or {}).get("runtime") and
        (record(path / "process.json") or {}).get("exitCode") == 0 for path in attempts)
    diagnostic = None
    deadline = time.monotonic() + options.duration
    if not finished:
        sequence = len(attempts) + 1
        server_logs = root / f"launch-{sequence:05d}"
        # Each invocation gets a log directory even if its server fails before the first Player.
        while server_logs.exists():
            sequence += 1
            server_logs = root / f"launch-{sequence:05d}"
        server_logs.mkdir()
        server_wait = min(options.server_ready_timeout, options.duration)
        with _server(command, options.server_ready_prefix, options.server_ready_env, server_wait, server_logs, lock_fd) as (extra, server):
            for index in range(len(attempts) + 1, len(attempts) + options.attempts + 1):
                if time.monotonic() >= deadline:
                    diagnostic = "Run budget elapsed"
                    break
                stage = root / f"attempt-{index:05d}"
                stage.mkdir()
                process = _attempt(app, root, stage, options, deadline, extra, server, lock_fd)
                terminal = record(stage / "completion.json")
                ids, rows = journal(root)
                if terminal:
                    status = terminal.get("status")
                    confirmed_exit = process["exitCode"] == 0 and process.get("runtime")
                    if confirmed_exit and status == "completed" and ids and set(ids) == rows.keys():
                        finished = True
                        break
                    if confirmed_exit and status == "restart":
                        continue
                    diagnostic = terminal.get("reason") or "Unexpected runtime completion"
                    break
                reason = process["endReason"]
                diagnostic = reason
                if reason not in {"player_exit", "idle_timeout"} or not _pending(
                    root, stage, "process_timeout" if reason == "idle_timeout" else "crashed"
                ):
                    break
            else:
                diagnostic = "Player attempt limit reached"
    ids, rows = journal(root)
    result = dict(status="ok" if finished else "partial", contract=CONTRACT, completed=finished, planned=len(ids),
                  observed=len(rows), diagnostic=diagnostic if not finished else None,
                  report=str(root / "run.json"), attempts=len(list(root.glob("attempt-*"))))
    _atomic(root / "run.json", result)
    return result


def run(options):
    app, executable, command = _options(options)
    config_path, root = safe(options.config), safe(options.out)
    if any(root.is_relative_to(source) or source.is_relative_to(root) for source in (app, config_path)):
        fail("UI_SMOKE_OUTPUT", root, "Output overlaps the Player or configuration")
    config = runtime_config(configuration(config_path))
    root.mkdir(parents=True, exist_ok=True)
    with safe(root / ".run.lock").open("a", newline="\n") as lock:
        try:
            lock_descriptor(lock.fileno(), write=True, blocking=False)
        except BlockingIOError:
            fail("UI_SMOKE_BUSY", root, "The journal is owned by another runner or live child")
        return _run_locked(app, executable, root, options, command, config, lock.fileno())
