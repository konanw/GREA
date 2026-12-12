"""Owned server and background Player lifecycles for progression QA."""

from collections import deque
from contextlib import contextmanager, suppress
import os
from pathlib import Path
import plistlib
import re
import signal
import sqlite3
import subprocess
import time

from grea.kernel.io import read, write_json
from .qa_progression_evidence import copy_seed, decode_json, has_role, ledger, responses, snapshot


DEFAULT_ARGS = (
    "-batchmode", "-force-metal", "-screen-fullscreen", "0", "-screen-width", "750",
    "-screen-height", "1334", "-job-worker-count", "4",
)
TEMPLATE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
DIAGNOSTIC = re.compile(r"error|fatal|exception|block|timeout|timed.out|fail", re.IGNORECASE)
POLL_SECONDS = 0.05


class Stopped(Exception):
    def __init__(self, status, message, line=None):
        super().__init__(message)
        self.status = status
        self.line = line


def background_executable(app):
    if os.name == "nt":
        raise ValueError("Progression suite execution requires a macOS Player and POSIX process groups")
    try:
        info = plistlib.loads(read(app / "Contents/Info.plist", 1024**2))
    except plistlib.InvalidFileException as error:
        raise ValueError(f"Invalid Player Info.plist: {app}") from error
    name = info.get("CFBundleExecutable") if isinstance(info, dict) else None
    if (app.suffix != ".app" or not isinstance(name, str) or name in {"", ".", ".."}
            or Path(name).name != name or info.get("LSBackgroundOnly") is not True):
        raise ValueError(f"Expected a macOS .app with LSBackgroundOnly=true and a bundle executable: {app}")
    executable = app / "Contents/MacOS" / name
    if not executable.is_file() or not executable.resolve().is_relative_to(app) or not os.access(executable, os.X_OK):
        raise ValueError(f"Player executable is unavailable inside the bundle: {executable}")
    return executable


def command_arguments(args, **paths):
    def substitute(match):
        name = match[1]
        if name not in paths:
            raise ValueError(f"Unknown command placeholder {{{name}}}")
        return str(paths[name])

    return [TEMPLATE.sub(substitute, word) for word in args]


def player_arguments(args, **paths):
    words = command_arguments(args, **paths)
    log_path = str(paths["run"] / "player.log")
    positions = [index for index, word in enumerate(words) if word.casefold() == "-logfile"]
    if positions:
        if len(positions) != 1 or words[positions[0]+1:positions[0]+2] != [log_path]:
            raise ValueError("Player -logFile must point to {run}/player.log")
    else:
        words.extend(("-logFile", log_path))
    if not any(word.casefold() == "-batchmode" for word in words):
        words.insert(0, "-batchmode")
    return words


def _signal_group(process, sig):
    deadline = time.monotonic() + 0.5
    while True:
        try:
            os.killpg(process.pid, sig)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            # macOS can report EPERM while the final group member is exiting.
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


@contextmanager
def _owned(command, *, run, env, log, server=False):
    with log.open("ab", buffering=0) as stream:
        process = subprocess.Popen(command, cwd=run, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                   stdin=subprocess.PIPE if server else subprocess.DEVNULL, start_new_session=True)
        try:
            yield process
        finally:
            if server:
                with suppress(OSError):
                    process.stdin.close()
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=2)
            if _signal_group(process, signal.SIGTERM):
                deadline = time.monotonic() + 0.5
                while True:
                    process.poll()
                    if not _signal_group(process, 0):
                        break
                    if time.monotonic() >= deadline:
                        _signal_group(process, signal.SIGKILL)
                        break
                    time.sleep(0.02)
            process.wait(timeout=1)


class _LiveLog:
    def __init__(self, path):
        self.path = path
        self.identity = None
        self.offset = 0
        self.carry = b""

    def read(self, *, final=False):
        try:
            with self.path.open("rb") as stream:
                stat = os.fstat(stream.fileno())
                identity = (stat.st_dev, stat.st_ino)
                if identity != self.identity or stat.st_size < self.offset:
                    self.identity, self.offset, self.carry = identity, 0, b""
                stream.seek(self.offset)
                chunk = stream.read(65536)
                self.offset += len(chunk)
        except FileNotFoundError:
            return [], False
        lines = (self.carry + chunk).split(b"\n")
        self.carry = lines.pop()[-65536:]
        more = len(chunk) == 65536
        if final and not more:
            lines.append(self.carry)
        return lines, more


def _check_cancel(cancel):
    if cancel.is_set():
        raise Stopped("error", "Suite interrupted")


def _readiness(server, log, settings, cancel):
    variable = settings["readyEnv"]
    prefix = settings.get("readyPrefix", variable.removesuffix("_JSON") + " ").encode()
    timeout = settings.get("readyTimeoutSeconds", 30)
    deadline = time.monotonic() + timeout
    stream = _LiveLog(log)
    while True:
        _check_cancel(cancel)
        lines, more = stream.read()
        for line in lines:
            if line.startswith(prefix):
                payload = line[len(prefix):].decode("utf-8").strip()
                decode_json(payload)
                return payload
        if server.poll() is not None and not more:
            raise Stopped("error", f"Server exited before readiness (exit {server.returncode})")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Stopped("timeout", f"Server readiness exceeded {timeout:g} seconds")
        if not more:
            cancel.wait(min(POLL_SECONDS, remaining))


def _wait_for_player(player, server, run, settings, cancel):
    timeout = settings.get("timeoutSeconds", 180)
    deadline = time.monotonic() + timeout
    patterns = [pattern.encode() for pattern in settings.get("failFastPatterns", [])]
    logs = [_LiveLog(run / name) for name in ("player.log", "player-stdout.log")] if patterns else []
    while True:
        _check_cancel(cancel)
        if server.poll() is not None:
            raise Stopped("error", f"Server exited during the scene (exit {server.returncode})")
        code = player.poll()
        more = False
        for stream in logs:
            lines, pending = stream.read(final=code is not None)
            more |= pending
            for line in lines:
                if any(pattern in line for pattern in patterns):
                    match = {"file": stream.path.name, "text": line.decode(errors="replace")[:1000]}
                    raise Stopped("failed", "Player emitted a configured blocking line", match)
        if code is not None and not more:
            return code
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Stopped("timeout", f"Player exceeded {timeout:g} seconds")
        if not more:
            cancel.wait(min(POLL_SECONDS, remaining))


def _blocking_lines(run, patterns=()):
    if patterns:
        found = []
        for name in ("player.log", "player-stdout.log", "server.log", "prepare.log"):
            path = run / name
            if not path.is_file():
                continue
            with path.open("rb") as stream:
                for raw in stream:
                    line = raw.decode(errors="replace").rstrip("\r\n")
                    if any(pattern in line for pattern in patterns):
                        found.append({"file": name, "text": line[:1000]})
                        if len(found) == 8:
                            return found
        if found:
            return found
    matches, tails = deque(maxlen=8), deque(maxlen=8)
    for name in ("prepare.log", "server.log", "player-stdout.log", "player.log"):
        path = run / name
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 16384))
            for line in stream.read(16384).decode(errors="replace").splitlines():
                if line.strip():
                    row = {"file": name, "text": line[:1000]}
                    tails.append(row)
                    if DIAGNOSTIC.search(line):
                        matches.append(row)
    return list(matches or tails)


def _launch(config, executable, run, profile, scenario, cancel, result):
    data = run / "server-data"
    home = run / "player-home"
    home.mkdir()
    paths = dict(run=run, profile=profile, data=data, scenario=scenario)
    server = config["server"]
    player = config["player"]
    command = command_arguments(server["command"], **paths)
    args = player_arguments(player.get("args", DEFAULT_ARGS), **paths)
    env = {**os.environ, **config.get("env", {}), player["scenarioEnv"]: str(scenario)}
    env.pop(server["readyEnv"], None)
    server_log = run / "server.log"
    _check_cancel(cancel)
    with _owned(command, run=run, env=env, log=server_log, server=True) as local_server:
        result["serverPid"] = local_server.pid
        payload = _readiness(local_server, server_log, server, cancel)
        _check_cancel(cancel)
        if local_server.poll() is not None:
            raise Stopped("error", f"Server exited after readiness (exit {local_server.returncode})")
        env.update({server["readyEnv"]: payload, "CFFIXED_USER_HOME": str(home)})
        with _owned([str(executable), *args], run=run, env=env, log=run / "player-stdout.log") as player_process:
            result["playerPid"] = player_process.pid
            result["playerExit"] = _wait_for_player(player_process, local_server, run, player, cancel)


def _prepare(config, settings, run, profile, cancel):
    """Run a project-owned command that writes a fresh save to {data} before the scene starts."""
    data = run / "prepared-data"
    command = command_arguments(settings["command"], run=run, profile=profile, data=data)
    env = {**os.environ, **config.get("env", {})}
    env.pop(config["server"]["readyEnv"], None)
    timeout = settings.get("timeoutSeconds", 300)
    deadline = time.monotonic() + timeout
    with _owned(command, run=run, env=env, log=run / "prepare.log") as process:
        while (code := process.poll()) is None:
            _check_cancel(cancel)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Stopped("timeout", f"Seed preparation exceeded {timeout:g} seconds")
            cancel.wait(min(POLL_SECONDS, remaining))
    if code != 0:
        raise Stopped("error", f"Seed preparation exited with code {code}")
    if data.is_symlink() or not data.is_dir():
        raise ValueError("Seed preparation did not create its {data} directory")
    return data


def _verdict(result, after, bootstrap, snapshot_settings):
    if bootstrap and result["status"] in ("failed", "timeout") and not result.get("evidenceErrors") and after is not None:
        # A bootstrap only has to persist a role; the newcomer flow may keep the Player busy or exit non-zero.
        if has_role(after, snapshot_settings.get("rolePath", "role")):
            result.update(roleCreated=True, playerOutcome=result["status"], status="passed")
            result.pop("blockingLines", None)
    if result["status"] != "passed":
        return
    if result.get("evidenceErrors"):
        result.update(status="error", diagnostic="Could not read or record required evidence")
        return
    if bootstrap:
        result["roleCreated"] = has_role(after, snapshot_settings.get("rolePath", "role"))
        if not result["roleCreated"]:
            result.update(status="failed", diagnostic="Bootstrap did not persist a role")
            return
    elif result["playerExit"] != 0:
        result.update(status="failed", diagnostic=f"Player exited with code {result['playerExit']}")
        return
    if not all(row["passed"] for row in (*result["responses"], *result["ledger"])):
        result.update(status="failed", diagnostic="Gateway or ledger assertions failed")


def run_scene(config, executable, run, profile, scenario, seed, checks, cancel, *, bootstrap=False, unchanged=False):
    started = time.monotonic()
    if "timeoutSeconds" in checks:
        config = {**config, "player": {**config["player"], "timeoutSeconds": checks["timeoutSeconds"]}}
    if "env" in checks:
        config = {**config, "env": {**config.get("env", {}), **checks["env"]}}
    if "snapshot" in checks:
        config = {**config, "snapshot": {**config["snapshot"], **checks["snapshot"]}}
    run.mkdir(parents=True)
    gateway_path = Path(config["gateway"])
    gateway = run / gateway_path
    result = dict(status="passed", runDir=str(run), responses=[], ledger=[], scenario=str(scenario),
                  gateway=str(gateway), gatewayPresent=False)
    before = after = None
    evidence_errors = {}
    for name in ("server.log", "player.log", "player-stdout.log", *(("prepare.log",) if "prepare" in checks else ())):
        (run / name).touch()
    try:
        _check_cancel(cancel)
        if not scenario.is_file() or not profile.is_dir():
            raise ValueError(f"Expected an existing scene file and profile directory: {scenario}, {profile}")
        if "prepare" in checks:
            seed = _prepare(config, checks["prepare"], run, profile, cancel)
        copy_seed(seed, run / "server-data", gateway_path)
        before = snapshot(run, "before", config["snapshot"])
        _launch(config, executable, run, profile, scenario, cancel, result)
    except Stopped as error:
        result.update(status=error.status, diagnostic=str(error))
        if error.line:
            result["blockingLines"] = [error.line]
    except (OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        result.update(status="error", diagnostic=str(error))

    if before is None:
        write_json(run / "before.json", None)
    try:
        after = snapshot(run, "after", config["snapshot"])
    except (OSError, ValueError, sqlite3.Error) as error:
        evidence_errors["afterSnapshot"] = str(error)
        write_json(run / "after.json", None)
    if before is not None and after is not None:
        result["ledger"] = ledger(before, after, checks.get("ledger", ()), unchanged=unchanged)
    try:
        if not gateway.resolve().is_relative_to(run):
            raise ValueError("Gateway trace escapes the run directory")
        result["gatewayPresent"] = gateway.is_file()
        if not result["gatewayPresent"]:
            gateway.parent.mkdir(parents=True, exist_ok=True)
            with gateway.open("xb"):
                pass
        result["responses"] = responses(gateway, checks.get("expect", ()))
    except (OSError, ValueError) as error:
        evidence_errors["gateway"] = str(error)

    if evidence_errors:
        result["evidenceErrors"] = evidence_errors
    try:
        _verdict(result, after, bootstrap, config["snapshot"])
    except ValueError as error:
        result.update(status="error", diagnostic=str(error))

    if result["status"] != "passed" and "blockingLines" not in result:
        result["blockingLines"] = _blocking_lines(run, config["player"].get("diagnosticPatterns", ()))
    result["durationSeconds"] = round(time.monotonic() - started, 3)
    return result
