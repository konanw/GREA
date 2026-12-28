"""Owned server and background Player lifecycles for progression QA."""

from collections import deque
from contextlib import contextmanager, nullcontext, suppress
import json
import os
from pathlib import Path
import plistlib
import re
import signal
import sqlite3
import subprocess
import time

from grea.kernel.io import read, write_json
from .battle.records import VARIABLE as BATTLE_RECORDS, collect as collect_battles
from .qa_progression_clock import confirmed, environment_value
from .qa_progression_evidence import copy_seed, decode_json, has_role, ledger, responses, saved, snapshot
from .qa_server_identity import ForeignServer, taken, verify
from .qa_text_audit import compile_rules, read_log
from . import qa_players, qa_walk


PLAYER_SECONDS, DRIVER_SECONDS = 180, 600  # default scene timeouts
INTERRUPTED = "Suite interrupted"
DEFAULT_ARGS = (
    "-batchmode", "-force-metal", "-screen-fullscreen", "0", "-screen-width", "750",
    "-screen-height", "1334", "-job-worker-count", "4",
)
TEMPLATE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
DIAGNOSTIC = re.compile(r"error|fatal|exception|block|timeout|timed.out|fail", re.IGNORECASE)
POLL_SECONDS = 0.05
# How GreaStepRunner names the step that stopped a scenario; the lines around it are consequences.
STEP_FAILURE = re.compile(r"^GREA-STEPS \S+ .*?\b(?:blocked|assertion) (?:step|scenario|case|detail)\b|^GREA-STEPS \S+ setup |^GREA-STEPS \S+ .*? on screen: ")
SCREEN_TEXT = "GREA_STEPS_SCREEN_TEXT"  # GreaStepRunner.ScreenTextEnv


class Stopped(Exception):
    def __init__(self, status, message, line=None):
        super().__init__(message)
        self.status = status
        self.line = line


def background_executable(app, foreground=False):
    """Bundle executable of a background Player, or of a visible one when ``foreground`` is set."""
    if os.name == "nt":
        raise ValueError("Progression suite execution requires a macOS Player and POSIX process groups")
    try:
        info = plistlib.loads(read(app / "Contents/Info.plist", 1024**2))
    except plistlib.InvalidFileException as error:
        raise ValueError(f"Invalid Player Info.plist: {app}") from error
    name = info.get("CFBundleExecutable") if isinstance(info, dict) else None
    if (app.suffix != ".app" or not isinstance(name, str) or name in {"", ".", ".."}
            or Path(name).name != name or (info.get("LSBackgroundOnly") is True) is foreground):
        expected = "without LSBackgroundOnly" if foreground else "with LSBackgroundOnly=true"
        raise ValueError(f"Expected a macOS .app {expected} and a bundle executable: {app}")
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


def player_arguments(args, foreground=False, **paths):
    words = command_arguments(args, **paths)
    if foreground:
        words = [word for word in words if word.casefold() != "-batchmode"]
    log_path = str(paths["run"] / "player.log")
    positions = [index for index, word in enumerate(words) if word.casefold() == "-logfile"]
    if positions:
        if len(positions) != 1 or words[positions[0]+1:positions[0]+2] != [log_path]:
            raise ValueError("Player -logFile must point to {run}/player.log")
    else:
        words.extend(("-logFile", log_path))
    if not foreground and not any(word.casefold() == "-batchmode" for word in words):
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
            # macOS can report EPERM while the final group member is exiting, and a visible
            # (foreground) Player's group can keep reporting it. Fall back to the leader we own.
            if time.monotonic() >= deadline:
                if process.poll() is not None:
                    return False
                if sig == 0:
                    return True
                with suppress(ProcessLookupError):
                    process.send_signal(sig)
                return process.poll() is None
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
        raise Stopped("error", INTERRUPTED)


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


def _wait_for_player(player, server, run, settings, cancel, company):
    timeout = settings.get("timeoutSeconds", PLAYER_SECONDS)
    deadline = time.monotonic() + timeout
    patterns = [pattern.encode() for pattern in settings.get("failFastPatterns", [])]
    logs = [_LiveLog(run / name) for name in ("player.log", "player-stdout.log")] if patterns else []
    while True:
        _check_cancel(cancel)
        if server.poll() is not None:
            raise Stopped("error", f"Server exited during the scene (exit {server.returncode})")
        company.watch()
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


def _step_failures(log):
    found = []
    if log.is_file():
        with log.open("rb") as stream:
            for raw in stream:
                if raw.startswith(b"GREA-STEPS ") and STEP_FAILURE.search(line := raw.decode(errors="replace").rstrip("\r\n")):
                    found.append({"file": log.name, "text": line[:1000]})
                    if len(found) == 8:
                        break
    return found


def _blocking_lines(run, patterns=()):
    if not patterns and (named := _step_failures(run / "player.log")):
        return named
    if patterns:
        found = []
        for name in ("player.log", "player-stdout.log", "server.log", "prepare.log", "before-player.log", "driver.log"):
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
    for name in ("prepare.log", "server.log", "before-player.log", "player-stdout.log", "player.log", "driver.log"):
        path = run / name
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 16384))
            for line in stream.read(16384).decode(errors="replace").splitlines():
                if line.strip():
                    row = {"file": name, "text": line[:1000]}
                    tails.append(row)
                    if DIAGNOSTIC.search(line) and "capture skipped step=" not in line:
                        matches.append(row)
    return list(matches or tails)


def _environment(values, paths):
    """Project variables may name the scene's own paths with the command placeholders."""
    return {name: command_arguments([value], **paths)[0] for name, value in values.items()}


def _clock(env, config):
    """Give every process of the scene the case's clock shift, and none an inherited one."""
    if variable := config.get("server", {}).get("clockEnv"):
        env.pop(variable, None)
        if offset := config.get("clockOffset", 0):
            env[variable] = environment_value(offset)
    return env


def _hook(settings, *, run, env, log, cancel, label):
    timeout = settings.get("timeoutSeconds", 60)
    deadline = time.monotonic() + timeout
    with _owned(settings["command"], run=run, env=env, log=log) as process:
        while (code := process.poll()) is None:
            _check_cancel(cancel)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Stopped("timeout", f"{label} exceeded {timeout:g} seconds")
            cancel.wait(min(POLL_SECONDS, remaining))
    if code != 0:
        raise Stopped("error", f"{label} exited with code {code}")


def _drive(settings, driver, player, server, run, player_settings, cancel, company):
    """Wait for the host driver; the Player stays up until the driver has finished with it."""
    timeout = settings.get("timeoutSeconds", DRIVER_SECONDS)
    deadline = time.monotonic() + timeout
    patterns = [pattern.encode() for pattern in player_settings.get("failFastPatterns", [])]
    logs = [_LiveLog(run / name) for name in ("player.log", "player-stdout.log")] if patterns else []
    while True:
        _check_cancel(cancel)
        if server.poll() is not None:
            raise Stopped("error", f"Server exited during the scene (exit {server.returncode})")
        for stream in logs:
            lines, _ = stream.read()
            for line in lines:
                if any(pattern in line for pattern in patterns):
                    match = {"file": stream.path.name, "text": line.decode(errors="replace")[:1000]}
                    raise Stopped("failed", "Player emitted a configured blocking line", match)
        company.watch()
        player.poll()  # reap an exited Player so the driver sees its PID disappear
        code = driver.poll()
        if code is not None:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Stopped("timeout", f"Driver exceeded {timeout:g} seconds")
        cancel.wait(min(POLL_SECONDS, remaining))
    close = settings.get("closeSeconds", 30)
    closing = time.monotonic() + close
    while player.poll() is None:
        _check_cancel(cancel)
        if time.monotonic() >= closing:
            raise Stopped("failed", f"Player was still running {close:g} seconds after the driver finished")
        cancel.wait(POLL_SECONDS)
    return code, player.returncode


class _NoServer:
    """Stands for the server of a game that has none: always there, with nothing to say."""
    pid = None

    def poll(self):
        return None


def _account(run, name, config):
    return saved(run, name, config["save"]) if "save" in config else snapshot(run, name, config["snapshot"])


def _launch(config, executable, run, profile, scenario, cancel, result, phase="main", checks=None):
    checks = checks or {}
    data = run / "server-data"
    local = "save" in config
    home = data if local else run / "player-home"
    if not local:
        home.mkdir()
    paths = dict(run=run, profile=profile, data=data, scenario=scenario, phase=phase)
    server = config.get("server", {})
    player = config["player"]
    foreground = config.get("foreground", False)
    args = player_arguments(player.get("args", DEFAULT_ARGS), foreground, **paths)
    launcher = command_arguments(player.get("launcher", ()), **paths)
    env = {**os.environ, **_environment(config.get("env", {}), paths), player["scenarioEnv"]: str(scenario),
           "GREA_PROGRESSION_RUN": str(run), "GREA_PROGRESSION_PHASE": phase, BATTLE_RECORDS: str(run / "battles")}
    env.pop(server.get("readyEnv"), None)
    # A case with one player must not inherit the folder of another one's scene.
    for name in (qa_players.ENV, qa_players.OWN, qa_players.EVERYBODY):
        env.pop(name, None)
    _clock(env, config)
    players = checks.get("players", ()) if phase == "main" else ()
    server_env = env
    if players:
        (run / qa_players.FOLDER).mkdir()
        server_env = {**env, **qa_players.environment(run / qa_players.FOLDER, players, qa_players.SERVER)}
    server_log = run / "server.log"
    _check_cancel(cancel)
    with (nullcontext(_NoServer()) if local else
          _owned(command_arguments(server["command"], **paths), run=run, env=server_env, log=server_log, server=True)) as local_server:
        if not local:
            result["serverPid"] = local_server.pid
            try:
                payload = _readiness(local_server, server_log, server, cancel)
            except Stopped as error:
                if taken(server_log):
                    raise Stopped("error", f"The server could not start because its port is in use; nothing was tested. {error}") from error
                raise
            _check_cancel(cancel)
            if (offset := config.get("clockOffset", 0)) and not confirmed(decode_json(payload), offset):
                raise Stopped("error", f"Server did not confirm the {offset:.0f} s clock shift in its ready line "
                                       f"(clockOffsetSeconds); it would test the wrong time")
            if local_server.poll() is not None:
                raise Stopped("error", f"Server exited after readiness (exit {local_server.returncode})")
            try:
                result["serverIdentity"] = verify(decode_json(payload), local_server.pid, server.get("addressPaths", ()))
            except ForeignServer as error:
                raise Stopped("error", str(error)) from error
            env[server["readyEnv"]] = payload
        env["CFFIXED_USER_HOME"] = str(home)
        if "beforePlayer" in config:
            hook = config["beforePlayer"]
            _hook({**hook, "command": command_arguments(hook["command"], **paths)}, run=run, env=env,
                  log=run / "before-player.log", cancel=cancel, label="Before-Player hook")

        def fill(words, **names):
            return command_arguments(words, **paths, **names)
        with qa_players.company(players, run, env, fill, _owned) as company:
            if players:
                env.update(qa_players.environment(run / qa_players.FOLDER, players, qa_players.MAIN))
            _play(config, [*launcher, str(executable), *args], run, env, paths, local_server, company, cancel, result)
            company.close(result["playerExit"], cancel)
        if players and "referee" in checks:
            hook = checks["referee"]
            _hook({**hook, "command": command_arguments(hook["command"], **paths)}, run=run,
                  env={**env, **qa_players.environment(run / qa_players.FOLDER, players, qa_players.SERVER)},
                  log=run / "referee.log", cancel=cancel, label="Referee")


def _play(config, command, run, env, paths, local_server, company, cancel, result):
    player = config["player"]
    with _owned(command, run=run, env=env, log=run / "player-stdout.log") as player_process:
        result["playerPid"] = player_process.pid
        if "driver" not in config:
            result["playerExit"] = _wait_for_player(player_process, local_server, run, player, cancel, company)
            return
        driver = config["driver"]
        driver_env = {**env, "GREA_PROGRESSION_PLAYER_PID": str(player_process.pid)}
        with _owned(command_arguments(driver["command"], **paths), run=run, env=driver_env,
                    log=run / "driver.log") as driver_process:
            result["driverExit"], result["playerExit"] = _drive(
                driver, driver_process, player_process, local_server, run, player, cancel, company)


def _prepare(config, settings, run, profile, cancel):
    """Run a project-owned command that writes a fresh save to {data} before the scene starts."""
    data = run / "prepared-data"
    command = command_arguments(settings["command"], run=run, profile=profile, data=data)
    env = {**os.environ, **config.get("env", {})}
    env.pop(config.get("server", {}).get("readyEnv"), None)
    _clock(env, config)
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
    elif result.get("driverExit", 0) != 0:
        detail = (result.get("driver") or {}).get("error")
        result.update(status="failed", diagnostic=f"Driver exited with code {result['driverExit']}"
                      + (f": {str(detail)[:500]}" if detail else ""))
        return
    elif result["playerExit"] != 0:
        result.update(status="failed", diagnostic=f"Player exited with code {result['playerExit']}")
        return
    if not all(row["passed"] for row in (*result["responses"], *result["ledger"])):
        missed = [f"{row['path']} {row['check']} {json.dumps(row.get('expected'), ensure_ascii=False)[:80]}, found {json.dumps(row.get('after'), ensure_ascii=False)[:80]}"
                  for row in result["ledger"] if not row["passed"]]
        result.update(status="failed", diagnostic="Gateway or ledger assertions failed" + (": " + "; ".join(missed[:5]) if missed else ""))


def run_scene(config, executable, run, profile, scenario, seed, checks, cancel, *, bootstrap=False, unchanged=False,
              phase="main"):
    started = time.monotonic()
    if "timeoutSeconds" in checks:
        config = {**config, "player": {**config["player"], "timeoutSeconds": checks["timeoutSeconds"]}}
        if "driver" in config:
            config["driver"] = {**config["driver"], "timeoutSeconds": checks["timeoutSeconds"]}
    if extra := checks.get("captureSeconds"):
        # The time planned pictures take is not the case's, so it must not run the case into its timeout.
        for name, default in (("player", PLAYER_SECONDS), ("driver", DRIVER_SECONDS)):
            if name in config:
                config = {**config, name: {**config[name], "timeoutSeconds": config[name].get("timeoutSeconds", default) + extra}}
    if "env" in checks:
        config = {**config, "env": {**config.get("env", {}), **checks["env"]}}
    if "snapshot" in checks:
        config = {**config, "snapshot": {**config["snapshot"], **checks["snapshot"]}}
    audit = config.get("textAudit")
    if audit is not None:
        config = {**config, "env": {SCREEN_TEXT: "1", **config.get("env", {})}}
    run.mkdir(parents=True)
    # Without a server there is no trace of requests; the file stays empty.
    gateway_path = Path(config.get("gateway", "gateway.jsonl"))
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
        before = _account(run, "before", config)
        _launch(config, executable, run, profile, scenario, cancel, result, phase, checks)
    except Stopped as error:
        result.update(status=error.status, diagnostic=str(error))
        if error.line:
            result["blockingLines"] = [error.line]
    except (OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        result.update(status="error", diagnostic=str(error))

    if before is None:
        write_json(run / "before.json", None)
    try:
        after = _account(run, "after", config)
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

    report = run / "driver-result.json"
    if "driver" in config and report.is_file():
        try:
            document = decode_json(report.read_bytes().decode("utf-8"))
            if not isinstance(document, dict):
                raise ValueError("driver-result.json must hold a JSON object")
            result["driver"] = document
        except (OSError, ValueError, UnicodeError) as error:
            evidence_errors["driverResult"] = str(error)
    if evidence_errors:
        result["evidenceErrors"] = evidence_errors
    try:
        _verdict(result, after, bootstrap, config.get("snapshot", {}))
    except ValueError as error:
        result.update(status="error", diagnostic=str(error))

    if battles := collect_battles(run / "battles"):
        result["battles"] = battles

    qa_walk.settle(result, run, scenario)
    if phase == "main" and checks.get("players"):
        if result["status"] == "failed":        # what stopped the main Player stays readable below what the others say
            result.setdefault("blockingLines", _blocking_lines(run, config["player"].get("diagnosticPatterns", ())))
        qa_players.settle(result, run, checks)
    if audit is not None:
        issues, result["textsRead"], missing = read_log(run / "player.log", compile_rules(audit))
        if missing:
            result["textsMissing"] = missing
        if issues:
            result["textIssues"] = issues
        if issues and audit.get("mode") == "fail" and result["status"] == "passed":
            first = issues[0]
            result.update(status="failed", diagnostic=f"Text audit: {len(issues)} texts a player should not see",
                          blockingLines=[{"file": "player.log", "text": f"{first['rule']} in {first['root']}: {first['text']}"}])
    if result["status"] != "passed" and "blockingLines" not in result:
        result["blockingLines"] = _blocking_lines(run, config["player"].get("diagnosticPatterns", ()))
    result["durationSeconds"] = round(time.monotonic() - started, 3)
    return result
