"""Schedule a progression suite over isolated, reusable save directories."""

from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from graphlib import CycleError, TopologicalSorter
import os
from pathlib import Path
import signal
import threading
import time

from jsonschema import Draft202012Validator

from grea.contracts.qa_progression import MANIFEST, RESULT_CONTRACT
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json
from .qa_progression_evidence import parse_path
from .qa_progression_process import DEFAULT_ARGS, background_executable, command_arguments, player_arguments, run_scene
from .qa_progression_slots import PlayerSlots
from .qa_progression_templates import render_profile


STATUSES = ("passed", "failed", "blocked", "timeout", "error")


def _manifest(path):
    document = load(read(path))
    error = next(Draft202012Validator(MANIFEST).iter_errors(document), None)
    if error:
        # Do not include an invalid instance, which could be a credential in runner.env.
        field = ".".join(str(part) for part in error.absolute_path) or "$"
        fail("QA_PROGRESSION_MANIFEST", field, f"Invalid manifest field ({error.validator})")
    return document


def _paths(config):
    gateway = Path(config["gateway"])
    sqlite = Path(config["snapshot"]["sqlite"])
    reserved = (sqlite, *(Path(name) for name in
                          ("before.json", "after.json", "server.log", "player.log", "player-stdout.log", "player-home")))
    if (any(part == ".." for path in (gateway, sqlite) for part in path.parts)
            or gateway in (Path("."), Path("server-data"))
            or any(gateway.is_relative_to(path) or path.is_relative_to(gateway) for path in reserved)):
        raise ValueError("Gateway and SQLite paths must be distinct, isolated run artifacts")
    variables = {config["server"]["readyEnv"], config["player"]["scenarioEnv"], "CFFIXED_USER_HOME"}
    if len(variables) != 3:
        raise ValueError("Server readiness, scenario and Player home environment variables must be distinct")
    # Validate templates before creating evidence directories or starting a process.
    paths = {name: Path("/") / name for name in ("run", "profile", "data", "scenario")}
    command_arguments(config["server"]["command"], **paths)
    player_arguments(config["player"].get("args", DEFAULT_ARGS), **paths)
    parse_path(config["snapshot"].get("rolePath", "role"))


def _graph(document, profiles):
    cases, bootstraps = {}, {}
    for case in document["cases"]:
        ident, profile = case["id"], case["profile"]
        if ident in cases:
            raise ValueError(f"Duplicate case ID: {ident}")
        if profile not in profiles:
            raise ValueError(f"Unknown profile for {ident}: {profile}")
        for assertion in case.get("ledger", ()):
            parse_path(assertion["path"])
        for checks in (case, case.get("cold", {})):
            pairs = [(row["cmd"], row["ret"]) for row in checks.get("expect", ())]
            if len(pairs) != len(set(pairs)):
                raise ValueError(f"Duplicate expected cmd/ret pair for {ident}")
        if "prepare" in case:
            if case["seed"] != "fresh":
                raise ValueError(f"A prepared seed replaces a fresh save: {ident}")
            command_arguments(case["prepare"]["command"], **{name: Path("/") / name for name in ("run", "profile", "data")})
        if case.get("role") == "bootstrap":
            location = profiles[profile]
            if case["seed"] != "fresh" or location in bootstraps:
                raise ValueError(f"Expected one fresh bootstrap per profile directory: {ident}")
            bootstraps[location] = ident
        cases[ident] = case

    dependencies = {}
    for ident, case in cases.items():
        seed = case["seed"]
        if seed.startswith("case:"):
            upstream = seed.removeprefix("case:")
            if upstream not in cases:
                raise ValueError(f"Unknown seed case for {ident}: {upstream}")
        elif seed == "fresh" and case.get("role") != "bootstrap":
            upstream = bootstraps.get(profiles[case["profile"]])
        else:
            upstream = None
        dependencies[ident] = upstream
    try:
        order = tuple(TopologicalSorter({
            ident: (dep,) if dep is not None else () for ident, dep in dependencies.items()
        }).static_order())
    except CycleError as error:
        raise ValueError(f"Seed dependency cycle: {' -> '.join(error.args[1])}") from error
    return cases, dependencies, order


def _baseline(path):
    if path is None:
        return {}
    document = load(read(path))
    if (not isinstance(document, dict) or document.get("contract") != RESULT_CONTRACT
            or document.get("schemaVersion") != 1 or not isinstance(document.get("cases"), list)):
        raise ValueError("Baseline must be a progression suite results.json")
    results = {}
    for row in document["cases"]:
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str) or row["id"] in results
                or row.get("status") not in STATUSES or not isinstance(row.get("source"), dict)
                or (row.get("runDir") is not None and not isinstance(row["runDir"], str))):
            raise ValueError("Invalid case record in baseline results.json")
        origin = row["source"].get("originalResults", str(path))
        cold = row.get("cold")
        if (not isinstance(origin, str) or type(row.get("durationSeconds")) not in (int, float)
                or (cold is not None and (not isinstance(cold, dict) or cold.get("status") not in STATUSES))):
            raise ValueError("Invalid evidence or source in baseline results.json")
        run = str((path.parent / row["runDir"]).resolve()) if row.get("runDir") is not None else None
        results[row["id"]] = {**row, "runDir": run,
                              "source": {"kind": "baseline", "results": str(path), "originalResults": origin}}
    return results


def _seed_available(row):
    run = row.get("runDir")
    return row["status"] == "passed" and run and (Path(run) / "server-data").is_dir()


def _seed_age(row):
    finished = row.get("finishedAt")
    if type(finished) not in (int, float):
        finished = (Path(row["runDir"]) / "server-data").stat().st_mtime
    return time.time() - finished


def _selection(cases, dependencies, order, previous, only, tags):
    unknown = set(only or ()) - cases.keys()
    if unknown:
        raise ValueError(f"Unknown case IDs: {', '.join(sorted(unknown))}")
    if only or tags:
        selected = {ident for ident, case in cases.items()
                    if (not only or ident in only) and (not tags or set(tags).intersection(case.get("tags", ())))}
        if not selected:
            raise ValueError("No cases match the selected IDs and tags")
    else:
        selected = {ident for ident in cases if previous.get(ident, {}).get("status") != "passed"}
    for ident in reversed(order):
        upstream = dependencies[ident]
        if ident in selected and upstream is not None and not _seed_available(previous.get(upstream, {"status": None})):
            selected.add(upstream)
    return selected


def _unrun(status, message):
    return dict(status=status, durationSeconds=0, diagnostic=message, runDir=None,
                responses=[], ledger=[], cold=None, blockingLines=[])


def _profile(profile, directory):
    location, template = profile
    return render_profile(location, directory, time.time()) if template else location


def _refresh(config, executable, refresh, directory, cancel):
    """Rebuild an expired seed by running its producing case again, without its cold check."""
    upstream, profile, seed = refresh
    checks = {key: upstream[key] for key in ("expect", "ledger", "timeoutSeconds", "env", "prepare", "snapshot") if key in upstream}
    result = run_scene(config, executable, directory / "seed-refresh",
                       _profile(profile, directory / "seed-refresh-profile"), Path(upstream["scenario"]), seed,
                       checks, cancel, bootstrap=upstream.get("role") == "bootstrap")
    summary = {key: result[key] for key in ("status", "runDir", "durationSeconds", "diagnostic") if key in result}
    return result, {"case": upstream["id"], **summary}


def _attempt(config, executable, case, profile, seed, directory, cancel, refresh=None):
    started = time.monotonic()
    attempts = []
    refreshed = None
    if refresh is not None:
        check, refreshed = _refresh(config, executable, refresh, directory, cancel)
        if check["status"] != "passed":
            return {**_unrun("blocked", f"Seed refresh did not pass: {refreshed['case']}"),
                    "blockingLines": check.get("blockingLines", []), "seedRefresh": refreshed, "attempts": [],
                    "finishedAt": time.time(), "durationSeconds": round(time.monotonic() - started, 3)}
        seed = Path(check["runDir"]) / "server-data"
    for index in range(1, int(config.get("retries", 0)) + 2):
        scene_profile = _profile(profile, directory / f"profile-{index}")
        main = run_scene(config, executable, directory / f"attempt-{index}", scene_profile, Path(case["scenario"]),
                         seed, case, cancel, bootstrap=case.get("role") == "bootstrap")
        result = {**main, "cold": None}
        if main["status"] == "passed" and "cold" in case:
            run = Path(main["runDir"])
            cold = case["cold"]
            result["cold"] = check = run_scene(
                config, executable, run / "cold", scene_profile, Path(cold["scenario"]), run / "server-data",
                {"expect": cold.get("expect", ()), "ledger": case.get("ledger", ()) if cold.get("ledgerUnchanged") else (),
                 **{key: case[key] for key in ("timeoutSeconds", "env", "snapshot") if key in case}},
                cancel, unchanged=cold.get("ledgerUnchanged", False),
            )
            if check["status"] != "passed":
                lines = [{**row, "file": "cold/" + row["file"]} for row in check.get("blockingLines", ())]
                result.update(status=check["status"], diagnostic="Cold readback: " + check["diagnostic"],
                              blockingLines=lines)
        fields = ("status", "runDir", "durationSeconds", "diagnostic", "blockingLines", "playerPid")
        attempts.append({key: result[key] for key in fields if key in result})
        if result["status"] == "passed" or cancel.is_set():
            break
    if refreshed is not None:
        result["seedRefresh"] = refreshed
    result.update(attempts=attempts, finishedAt=time.time(), durationSeconds=round(time.monotonic() - started, 3))
    return result


@contextmanager
def _cancellation():
    cancel = threading.Event()
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, lambda *_: cancel.set())
    try:
        yield cancel
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _execute(config, executable, output, cases, dependencies, order, profiles, selected, results, cancel):
    slots = PlayerSlots(config.get("workers", {}))
    pending = {ident: index for index, ident in enumerate(order, 1) if ident in selected}
    active = {}
    pool = ThreadPoolExecutor(max_workers=slots.maximum)

    def urgency(item):
        # Start seed-sensitive cases as soon as their seed exists, before it ages.
        ident, index = item
        return (0 if "seedMaxAgeSeconds" in cases[ident] and dependencies[ident] in results else 1, index)

    def seed_of(ident):
        upstream = dependencies[ident]
        if upstream is not None:
            return Path(results[upstream]["runDir"]) / "server-data"
        seed = cases[ident]["seed"]
        return Path(seed).resolve() if seed != "fresh" else None

    def refresh_for(ident):
        upstream, limit = dependencies[ident], cases[ident].get("seedMaxAgeSeconds")
        if upstream is None or limit is None or _seed_age(results[upstream]) <= limit:
            return None
        producer = dependencies[upstream]
        if producer is not None and not _seed_available(results.get(producer, {"status": None})):
            return False
        return cases[upstream], profiles[cases[upstream]["profile"]], seed_of(upstream)

    try:
        while pending or active:
            for ident, index in sorted(pending.items(), key=urgency):
                upstream = dependencies[ident]
                if cancel.is_set():
                    results[ident] = _unrun("error", "Suite interrupted before execution")
                elif upstream is not None and upstream not in results:
                    continue
                elif upstream is not None and results[upstream]["status"] != "passed":
                    results[ident] = _unrun("blocked", f"Seed dependency did not pass: {upstream}")
                elif (refresh := refresh_for(ident)) is False:
                    results[ident] = _unrun("blocked", f"Expired seed cannot be rebuilt: {upstream}")
                else:
                    case = cases[ident]
                    seed = seed_of(ident)
                    fd = slots.acquire() if len(active) < slots.maximum else None
                    if fd is None:
                        continue
                    directory = output / "cases" / f"{index:04d}-{ident.rsplit('/', 1)[-1][:80]}"
                    try:
                        future = pool.submit(_attempt, config, executable, case, profiles[case["profile"]],
                                             seed, directory, cancel, refresh)
                    except BaseException:
                        os.close(fd)
                        raise
                    active[future] = (ident, fd)
                del pending[ident]

            if active:
                done, _ = wait(active, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    ident, fd = active.pop(future)
                    os.close(fd)
                    results[ident] = future.result()
            elif pending:
                cancel.wait(0.2)
    finally:
        cancel.set()
        pool.shutdown(wait=True)
        for _, fd in active.values():
            os.close(fd)


def _report(output, manifest_path, base, cases, dependencies, results):
    rows = [{
        "id": ident, "profile": case["profile"], "dependency": dependencies[ident],
        "source": {"kind": "executed" if results[ident]["runDir"] else "unrun"},
        **results[ident],
    } for ident, case in cases.items() if ident in results]
    counts = Counter(row["status"] for row in rows)
    status = "passed" if all(row["status"] == "passed" for row in rows) else "failed"
    summary = ["# Progression suite", "", f"**{status}** · " + " · ".join(f"{key} {counts[key]}" for key in STATUSES),
               "", "| Case | Status | Time (s) | Cold | Source |", "| --- | --- | ---: | --- | --- |"]
    for row in rows:
        cold = (row.get("cold") or {}).get("status", "—")
        summary.append(f"| `{row['id']}` | {row['status']} | {row['durationSeconds']:.3f} | {cold} | {row['source']['kind']} |")
    omitted = [ident for ident in cases if ident not in results]
    if omitted:
        summary.extend(("", f"Outside selection: {len(omitted)} cases (listed in results.json)."))
    summary_path = output / "summary.md"
    summary_path.write_text("\n".join(summary) + "\n", encoding="utf-8", newline="\n")
    report = output / "results.json"
    pending_report = output / ".results.tmp"
    totals = {key: counts[key] for key in STATUSES}
    write_json(pending_report, dict(schemaVersion=1, contract=RESULT_CONTRACT, manifest=str(manifest_path),
                                    baseline=str(base) if base else None, status=status,
                                    counts=totals, omitted=omitted, cases=rows))
    pending_report.replace(report)
    player_started = any(
        "playerPid" in attempt for row in rows if row["source"]["kind"] == "executed" for attempt in row["attempts"]
    )
    return dict(status=status, report=str(report), summary=str(summary_path), counts=totals, playerStarted=player_started)


def run(manifest, output, *, only=None, tags=None, baseline=None):
    manifest_path = Path(manifest).resolve()
    baseline_path = Path(baseline).resolve() if baseline else None
    document = _manifest(manifest_path)
    config = document["runner"]
    _paths(config)
    profiles = {key: (Path(value["template"] if isinstance(value, dict) else value).resolve(), isinstance(value, dict))
                for key, value in document["profiles"].items()}
    cases, dependencies, order = _graph(document, {key: path for key, (path, _) in profiles.items()})
    for case in cases.values():
        if "snapshot" in case:
            _paths({**config, "snapshot": {**config["snapshot"], **case["snapshot"]}})
    for path, template in profiles.values():
        for source in sorted(path.rglob("*.json")) if template else ():
            try:
                load(read(source))
            except (OSError, ValueError) as error:
                raise ValueError(f"Invalid JSON in profile template: {source}") from error
    previous = _baseline(baseline_path)
    selected = _selection(cases, dependencies, order, previous, only, tags)
    results = {ident: row for ident, row in previous.items() if ident in cases and ident not in selected}
    app = Path(config["app"]).resolve()
    inputs = [manifest_path, app, *(path for path, _ in profiles.values())]
    if baseline_path is not None:
        inputs.append(baseline_path)
    inputs.extend(Path(row["runDir"]) for row in results.values() if row["runDir"] is not None)
    for case in cases.values():
        inputs.append(Path(case["scenario"]).resolve())
        if "cold" in case:
            inputs.append(Path(case["cold"]["scenario"]).resolve())
        if case["seed"].startswith("/"):
            inputs.append(Path(case["seed"]).resolve())
    executable = background_executable(app) if selected else None
    root = new_output(Path(output).absolute().parent.resolve() / Path(output).name, inputs)
    if selected:
        with _cancellation() as cancel:
            _execute(config, executable, root, cases, dependencies, order, profiles, selected, results, cancel)
    return _report(root, manifest_path, baseline_path, cases, dependencies, results)
