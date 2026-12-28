"""Schedule a progression suite over isolated, reusable save directories."""

from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from graphlib import CycleError, TopologicalSorter
import os
from pathlib import Path
import re
import signal
import threading
import time

from jsonschema import Draft202012Validator

from grea.contracts.qa_progression import MANIFEST, RESULT_CONTRACT, from_folder
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json
from . import qa_captures, qa_screens
from .scene import measured
from .qa_progression_clock import shift, started as clock_started
from .qa_progression_evidence import parse_path
from .qa_progression_process import DEFAULT_ARGS, INTERRUPTED, background_executable, command_arguments, player_arguments, run_scene
from .qa_progression_slots import PlayerSlots
from .qa_progression_templates import render_profile
from .qa_text_audit import compile_rules, coverage, coverage_lines, group, markdown
from .qa_progression_triage import CLASSES, FAILING, classify, match, rules, signature, summary


STAMP = re.compile(r"^GREA-STEPS \S+ ")
TOGETHER = ("players", "seeEachOther", "targets", "comeBack", "referee")     # keys of a case with several players
STATUSES = ("passed", "failed", "blocked", "timeout", "error")
UNFINISHED = "unfinished.json"  # what a suite that was killed leaves behind; --baseline takes it like a results.json


def _manifest(path):
    document = load(read(path))
    error = next(Draft202012Validator(MANIFEST).iter_errors(document), None)
    if error:
        # Do not include an invalid instance, which could be a credential in runner.env.
        field = ".".join(str(part) for part in error.absolute_path) or "$"
        fail("QA_PROGRESSION_MANIFEST", field, f"Invalid manifest field ({error.validator})")
    return from_folder(document, Path(path).parent)


def _paths(config):
    paths = {name: Path("/") / name for name in ("run", "profile", "data", "scenario")}
    player_arguments(config["player"].get("args", DEFAULT_ARGS), **paths)
    if "save" in config:
        if any(part == ".." for part in Path(config["save"]["file"]).parts):
            raise ValueError("The save file must lie below the Player's home folder")
        return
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
    command_arguments(config["server"]["command"], **paths)
    for path in config["server"].get("addressPaths", ()):
        parse_path(path)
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
        if missed := sorted(set(only or ()) - selected):
            raise ValueError(f"Named cases would not run, because they have none of the selected tags: {', '.join(missed)}")
        if unused := sorted(tag for tag in set(tags or ()) if not any(tag in cases[ident].get("tags", ()) for ident in selected)):
            raise ValueError(f"No selected case has the tag: {', '.join(unused)}")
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


def _profile(profile, directory, offset=0):
    location, template = profile
    return render_profile(location, directory, time.time() + offset) if template else location


def _offset(config, case, upstream):
    """Seconds this case runs off the wall clock: its own clock, the suite's for a new save, or its seed's."""
    inherited = upstream.get("clockOffsetSeconds", 0) if upstream else 0
    spec = case.get("clock") or (None if upstream else config.get("clock"))
    return shift(spec, inherited, time.time(), continues=upstream is not None)


def _refresh(config, executable, refresh, directory, cancel):
    """Rebuild an expired seed by running its producing case again, without its cold check."""
    upstream, profile, seed, producer = refresh
    checks = {key: upstream[key] for key in ("expect", "ledger", "timeoutSeconds", "env", "prepare", "snapshot", "captureSeconds", *TOGETHER) if key in upstream}
    offset = _offset(config, upstream, producer)
    result = run_scene({**config, "clockOffset": offset}, executable, directory / "seed-refresh",
                       _profile(profile, directory / "seed-refresh-profile", offset), Path(upstream["scenario"]), seed,
                       checks, cancel, bootstrap=upstream.get("role") == "bootstrap")
    result["clockOffsetSeconds"] = offset
    summary = {key: result[key] for key in ("status", "runDir", "durationSeconds", "diagnostic") if key in result}
    return result, {"case": upstream["id"], **summary}


def _attempt(config, executable, case, profile, seed, directory, cancel, refresh=None, upstream=None):
    started = time.monotonic()
    attempts = []
    refreshed = None
    if refresh is not None:
        check, refreshed = _refresh(config, executable, refresh, directory, cancel)
        upstream = check
        if check["status"] != "passed":
            return {**_unrun("blocked", f"Seed refresh did not pass: {refreshed['case']}"),
                    "blockingLines": check.get("blockingLines", []), "seedRefresh": refreshed, "attempts": [],
                    "finishedAt": time.time(), "durationSeconds": round(time.monotonic() - started, 3)}
        seed = Path(check["runDir"]) / "server-data"
    try:
        offset = _offset(config, case, upstream)
    except ValueError as error:
        return {**_unrun("error", f"{error}"), "attempts": [], "finishedAt": time.time(),
                "durationSeconds": round(time.monotonic() - started, 3)}
    config = {**config, "clockOffset": offset}
    clock = {"clockOffsetSeconds": round(offset, 3), "clockStart": clock_started(offset, time.time())} if offset else {}
    for index in range(1, int(config.get("retries", 0)) + 2):
        scene_profile = _profile(profile, directory / f"profile-{index}", offset)
        main = run_scene(config, executable, directory / f"attempt-{index}", scene_profile, Path(case["scenario"]),
                         seed, case, cancel, bootstrap=case.get("role") == "bootstrap")
        result = {**main, "cold": None}
        if main["status"] == "passed" and "cold" in case:
            run = Path(main["runDir"])
            cold = case["cold"]
            result["cold"] = check = run_scene(
                config, executable, run / "cold", scene_profile, Path(cold["scenario"]), run / "server-data",
                {"expect": cold.get("expect", ()), "ledger": case.get("ledger", ()) if cold.get("ledgerUnchanged") else (),
                 "captureSeconds": cold.get("captureSeconds", 0),
                 **{key: case[key] for key in ("timeoutSeconds", "env", "snapshot") if key in case}},
                cancel, unchanged=cold.get("ledgerUnchanged", False), phase="cold",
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
    result.update(clock)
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


def _record(output, manifest_path, cases, dependencies, results):
    """Save the cases finished so far, so that ending the suite in the middle does not lose them."""
    rows = [{"id": ident, "profile": cases[ident]["profile"], "dependency": dependencies[ident],
             "source": {"kind": "executed" if row["runDir"] else "unrun"}, **row} for ident, row in results.items()]
    pending = output / ".unfinished.tmp"
    write_json(pending, dict(schemaVersion=1, contract=RESULT_CONTRACT, manifest=str(manifest_path), status="unfinished", cases=rows))
    pending.replace(output / UNFINISHED)


def cut_off(row):
    """The suite was told to stop before this case had come to its end."""
    return row["status"] == "error" and INTERRUPTED in (row.get("diagnostic") or "")


def _execute(config, executable, output, cases, dependencies, order, profiles, selected, results, cancel, record=lambda: None):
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
        if upstream is None or limit is None:
            return None
        # The case's own clock may start later than its seed ended; the save ages by that gap too.
        try:
            later = _offset(config, cases[ident], results[upstream]) - results[upstream].get("clockOffsetSeconds", 0)
        except ValueError:
            return None
        if _seed_age(results[upstream]) + later <= limit:
            return None
        producer = dependencies[upstream]
        if producer is not None and not _seed_available(results.get(producer, {"status": None})):
            return False
        return (cases[upstream], profiles[cases[upstream]["profile"]], seed_of(upstream),
                results[producer] if producer is not None else None)

    try:
        while pending or active:
            for ident, index in sorted(pending.items(), key=urgency):
                upstream = dependencies[ident]
                if cancel.is_set():
                    results[ident] = _unrun("error", f"{INTERRUPTED} before execution")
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
                                             seed, directory, cancel, refresh,
                                             results[upstream] if upstream is not None else None)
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
                if done:
                    record()
            elif pending:
                cancel.wait(0.2)
    except BaseException:
        cancel.set()
        raise
    finally:
        pool.shutdown(wait=True)
        for _, fd in active.values():
            os.close(fd)


def _rerun(config, executable, output, cases, dependencies, order, profiles, executed, results, compiled, cancel, record):
    """Run failed cases again after the first pass; every replaced attempt stays in the row's "reruns"."""
    policy = config.get("rerun", {})
    limited = {**config, "workers": {**config.get("workers", {}), "max": policy.get("workers", 1)}}
    for index in range(1, policy.get("max", 0) + 1):
        failing = set()
        for ident in executed:
            rule = match(compiled, ident, results[ident]) if results[ident]["status"] in FAILING else None
            # A declared known failure stays as it is; rerunning it only costs time.
            if results[ident]["status"] in FAILING and (rule is None or rule["class"] != "known"):
                failing.add(ident)
        if not failing or cancel.is_set():
            return
        again = set(failing)
        for ident in order:
            if ident in executed and results[ident]["status"] == "blocked" and dependencies[ident] in again:
                again.add(ident)
        replaced = {ident: results.pop(ident) for ident in again}
        _execute(limited, executable, output / f"rerun-{index}", cases, dependencies, order, profiles, again, results, cancel, record)
        for ident, row in replaced.items():
            # A case blocked by its seed never ran, so it is no failed attempt of its own.
            earlier = row.get("reruns", []) + ([] if row["status"] == "blocked" else [summary(row)])
            if earlier:
                results[ident] = {**results[ident], "reruns": earlier}


def _clock_probe(config, executable, output, cases, dependencies, order, profiles, executed, results, compiled, cancel):
    """Run each remaining unexplained failure once more at the reference time; passing there makes it clock-dependent."""
    reference = config.get("rerun", {}).get("clockProbe")
    if reference is None:
        return
    limited = {**config, "retries": 0, "workers": {**config.get("workers", {}), "max": config["rerun"].get("workers", 1)}}
    failing = [ident for ident in order if ident in executed and results[ident]["status"] in FAILING
               and match(compiled, ident, results[ident]) is None]
    for ident in failing:
        if cancel.is_set():
            return
        trial = dict(results)
        del trial[ident]
        _execute(limited, executable, output / "clock-probe", {**cases, ident: {**cases[ident], "clock": reference}},
                 dependencies, order, profiles, {ident}, trial, cancel)
        row = trial[ident]
        results[ident]["clockProbe"] = {**summary(row), "clockStart": row.get("clockStart")}


def first_failure(row):
    """The failure in words for a reader: the lines that name it, without the marks every log line carries."""
    said = [STAMP.sub("", line["text"]) for line in (row.get("blockingLines") or ())[:2]]
    return " / ".join(said or [(signature(row) or {}).get("text") or row.get("diagnostic") or ""])[:400]


def _asserted(case, driven, walked=None):
    """Whether the suite checks more than exit codes: gateway replies, the ledger, a cold restart, a role, other players or a driver."""
    return driven or bool(walked) or case.get("role") == "bootstrap" or any(case.get(key) for key in ("expect", "ledger", "cold", "players"))


def _report(output, manifest_path, base, cases, dependencies, results, previous=None, compiled=(), audited=False,
            driven=False):
    previous = previous or {}
    rows = []
    for ident, case in cases.items():
        if ident not in results:
            continue
        row = {"id": ident, "profile": case["profile"], "dependency": dependencies[ident],
               "source": {"kind": "executed" if results[ident]["runDir"] else "unrun"}, **results[ident]}
        # A reused baseline row keeps the classification it was given when it ran.
        if row["source"]["kind"] != "baseline" or "classification" not in row:
            row["classification"] = classify(ident, row, row.get("reruns", ()),
                                             previous.get(ident) if row["source"]["kind"] != "baseline" else None, compiled)
        # A smoke case may mean to check only that the Player starts and quits; it still passes, but says so.
        row.pop("noAssertions", None)
        if row["status"] == "passed" and not _asserted(case, driven, row.get("walk")):
            row["noAssertions"] = True
        rows.append(row)
    counts = Counter(row["status"] for row in rows)
    fresh = [row for row in rows if row["source"]["kind"] != "baseline"]
    # Executed means that the Player was started for the case, not only that its folder was prepared.
    executed = [row for row in fresh if any("playerPid" in attempt for attempt in row.get("attempts", ()))]
    reached = dict(selected=len(fresh), executed=len(executed),
                   passed=sum(row["status"] == "passed" for row in executed),
                   reused=len(rows) - len(fresh))
    unchecked = [row["id"] for row in executed if (row.get("serverIdentity") or {}).get("status") == "not_checked"]
    classes = Counter(row["classification"]["class"] for row in rows)
    status = "passed" if all(row["status"] == "passed" for row in rows) else "failed"
    lines = ["# Progression suite", "", f"**{status}** · " + " · ".join(f"{key} {counts[key]}" for key in STATUSES),
             "", f"Selected {reached['selected']}, executed {reached['executed']}, passed {reached['passed']}"
             + (f"; {reached['reused']} results reused from the baseline" if reached["reused"] else "") + "."]
    if never := [row["id"] for row in fresh if row not in executed]:
        lines += ["", f"Selected but never executed, which counts as failed: {', '.join(f'`{ident}`' for ident in never)}"]
    if unchecked:
        lines += ["", f"Not confirmed that the Player used the server this run started ({len(unchecked)} cases): "
                  + executed[[row["id"] for row in executed].index(unchecked[0])]["serverIdentity"]["reason"] + "."]
    unasserted = [row["id"] for row in rows if row.get("noAssertions")]
    if unasserted:
        lines += ["", f"Passed without assertions: {len(unasserted)} (no expect, ledger, cold check or driver; only the "
                  "exit codes were checked): " + ", ".join(f"`{ident}`" for ident in unasserted[:20])
                  + (" …" if len(unasserted) > 20 else "")]
    attention = [row for row in rows if row["classification"]["class"] != "passed"]
    if attention:
        lines += ["", "## Needs attention", "",
                  " · ".join(f"{name} {classes[name]}" for name in CLASSES if name != "passed" and classes[name]), "",
                  "| Case | Class | Reason | First failure |", "| --- | --- | --- | --- |"]
        for row in attention:
            found = row["classification"]
            first = (row.get("reruns") or [row])[0]
            text = first_failure(first).replace("|", "\\|")
            name = found["class"] + (f" ({found['rule']})" if found.get("rule") else "")
            lines.append(f"| `{row['id']}` | {name} | {found.get('reason') or '—'} | {text} |")
        lines += ["", "Look into each one, then record what it was: `grea qa conclude --results <this folder> --case <id> "
                  "--as defect|false-alarm|outdated --reason <what you found> --log <project file>`."]
    lines += ["", "## Cases", "", "| Case | Status | Time (s) | Cold | Source |", "| --- | --- | ---: | --- | --- |"]
    for row in rows:
        cold = (row.get("cold") or {}).get("status", "—")
        lines.append(f"| `{row['id']}` | {row['status']} | {row['durationSeconds']:.3f} | {cold} | {row['source']['kind']} |")
    if walks := [row for row in rows if row.get("walk")]:
        lines += ["", "## Walks", "", "| Case | Way | Result | Not checked | Time line |", "| --- | --- | --- | --- | --- |"]
        lines += [f"| `{row['id']}` | {row['walk']['way']} | {row['walk']['status']}, {len(row['walk']['findings'])} findings | "
                  f"{', '.join(row['walk']['notChecked']) or '—'} | {row['walk']['page'] or '—'} |" for row in walks]
    if met := [row for row in rows if row.get("players")]:
        lines += ["", "## Several players", "", "| Case | Players | Result | Time line |", "| --- | --- | --- | --- |"]
        lines += [f"| `{row['id']}` | {', '.join(row['players']['players'])} | {row['players']['status']}, {len(row['players']['findings'])} findings | "
                  f"{row['players']['page']} |" for row in met]
        lines += [f"\nNot checked in `{row['id']}`: {'; '.join(row['players']['notChecked'])}." for row in met if row["players"]["notChecked"]]
    texts = group({row["id"]: issues for row in rows
                   if (issues := [*row.get("textIssues", ()), *(row.get("cold") or {}).get("textIssues", ())])})
    read = dict(textAudit=coverage(rows)) if audited else {}
    if audited:
        lines += ["", *coverage_lines(read["textAudit"])]
    if texts:
        lines += ["", f"## Texts a player should not see ({len(texts)})", "", *markdown(texts, 60)]
    omitted = [ident for ident in cases if ident not in results]
    if omitted:
        lines.extend(("", f"Outside selection: {len(omitted)} cases (listed in results.json)."))
    outcomepath = output / "summary.md"
    outcomepath.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    report = output / "results.json"
    pending_report = output / ".results.tmp"
    totals = {key: counts[key] for key in STATUSES}
    write_json(pending_report, dict(schemaVersion=1, contract=RESULT_CONTRACT, manifest=str(manifest_path),
                                    baseline=str(base) if base else None, status=status,
                                    counts=totals, reached=reached, serverNotConfirmed=unchecked,
                                    classes={name: classes[name] for name in CLASSES if classes[name]},
                                    omitted=omitted, noAssertions=unasserted, textIssues=texts, **read, cases=rows))
    pending_report.replace(report)
    player_started = any(
        "playerPid" in attempt for row in rows if row["source"]["kind"] == "executed" for attempt in row["attempts"]
    )
    return dict(status=status, report=str(report), summary=str(outcomepath), counts=totals, reached=reached, serverNotConfirmed=len(unchecked),
                classes={name: classes[name] for name in CLASSES if classes[name]}, noAssertions=len(unasserted),
                textIssues=len(texts),
                **(dict(textAudit=read["textAudit"]["status"], textsRead=read["textAudit"]["textsRead"]) if audited else {}),
                playerStarted=player_started)


def scene_views(budget):
    """What a Player needs to know to measure the views of a scene budget."""
    from .scene.budget import read_budget
    from .scene.files import Project
    from .scene.look import Look

    rules = read_budget(budget)
    project = (Path(budget).resolve().parent / rules["project"]).resolve()
    return measured.settings(rules, Look(Project(project)).solid() if (project / "Assets").is_dir() else ())


def run(manifest, output, *, only=None, tags=None, baseline=None, foreground=False, workers=None, rerun=None, capture_windows=False,
        screens=False, font=None, scene_budget=None):
    """Run the suite; ``foreground`` launches visible Players (no -batchmode), ``workers`` caps parallel Players and
    ``rerun`` runs failed cases again that many times after the first pass. ``capture_windows`` photographs every window
    the selected cases open, with the settings of runner.captureWindows. ``screens`` does that on every screen of
    runner.screens and judges the pictures; ``font`` writes titles that are not ASCII on the sheets.
    ``scene_budget`` measures the views of that budget at the steps it names."""
    manifest_path = Path(manifest).resolve()
    baseline_path = Path(baseline).resolve() if baseline else None
    document = _manifest(manifest_path)
    config = document["runner"]
    if foreground:
        config["foreground"] = True
    if workers is not None:
        if workers < 1:
            raise ValueError("--workers must be at least 1")
        config["workers"] = {**config.get("workers", {}), "max": workers}
    if rerun is not None:
        if not 0 <= rerun <= 5:
            raise ValueError("--rerun must be between 0 and 5")
        config["rerun"] = {**config.get("rerun", {}), "max": rerun}
    turned = qa_screens.settings(config.get("screens")) if screens or config.get("screens", {}).get("always") else None
    if font is not None:
        qa_screens.check_font(font)
    views = scene_views(scene_budget) if scene_budget else None
    compiled = rules(config.get("failureRules"))
    compile_rules(config.get("textAudit"))  # reject a bad pattern before any Player starts
    clocks = [config.get("clock"), config.get("rerun", {}).get("clockProbe"), *(case.get("clock") for case in document["cases"])]
    if any(clocks) and "clockEnv" not in config.get("server", {}):
        raise ValueError("A clock needs runner.server.clockEnv, the variable the server reads its shift from")
    _paths(config)
    profiles = {key: (Path(value["template"] if isinstance(value, dict) else value).resolve(), isinstance(value, dict))
                for key, value in document["profiles"].items()}
    cases, dependencies, order = _graph(document, {key: path for key, (path, _) in profiles.items()})
    for case in cases.values():
        if "save" in config and (used := [key for key in ("snapshot", "expect") if key in case or key in case.get("cold", {})]):
            raise ValueError(f"{case['id']}: {used[0]} needs a server; a game with runner.save has none")
        if "save" in config and case.get("role"):
            raise ValueError(f"{case['id']}: a game with runner.save starts every fresh case from an empty save; it needs no bootstrap")
        if idle := [key for key in TOGETHER[1:] if key in case and not case.get("players")]:
            raise ValueError(f"{case['id']}: {idle[0]} needs players")
        if used := case.get("players"):
            if "save" in config:
                raise ValueError(f"{case['id']}: players needs a server; a game with runner.save has none")
            if len({row["id"] for row in used}) != len(used):
                raise ValueError(f"{case['id']}: two players have the same id")
            named = {name for row in case.get("targets", ()) for key in ("by", "owners") for name in row.get(key, ())} | set(case.get("comeBack", {}).get("players", ()))
            if unknown := sorted(named - {"main", *(row["id"] for row in used)}):
                raise ValueError(f"{case['id']}: there is no player {unknown[0]}")
            if len({row["target"] for row in case.get("targets", ())}) != len(case.get("targets", ())):
                raise ValueError(f"{case['id']}: two targets have the same name")
            if "referee" in case:
                command_arguments(case["referee"]["command"], **{name: Path("/") / name for name in ("run", "profile", "data", "scenario", "phase")})
            for row in used:
                for word in (row["command"], row.get("env", {}).values()):
                    command_arguments(word, **{name: Path("/") / name for name in ("run", "profile", "data", "scenario", "phase", "player", "home")})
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
    inputs = [manifest_path, app]
    if "save" not in config:  # Without a server nobody reads the profile folder, so the results may lie below it.
        inputs.extend(path for path, _ in profiles.values())
    if baseline_path is not None:
        inputs.append(baseline_path)
    inputs.extend(Path(row["runDir"]) for row in results.values() if row["runDir"] is not None)
    for case in cases.values():
        inputs.append(Path(case["scenario"]).resolve())
        if "cold" in case:
            inputs.append(Path(case["cold"]["scenario"]).resolve())
        if case["seed"].startswith("/"):
            inputs.append(Path(case["seed"]).resolve())
    executable = background_executable(app, foreground) if selected else None
    photos = None
    if turned or capture_windows or config.get("captureWindows", {}).get("always"):
        # One moment of a window is enough to see it on every screen; a project that wants more says so.
        photos = qa_captures.settings({**({"perWindow": 1} if turned and not capture_windows else {}), **config.get("captureWindows", {})})
    root = new_output(Path(output).absolute().parent.resolve() / Path(output).name, inputs)
    if photos and selected:
        copies = qa_captures.plan(list(cases.values()), root / "scenarios", root / "captures", photos, selected)
        if turned:
            copies = qa_screens.prepare(copies, root / "screen-settings", turned)
        cases = {case["id"]: case for case in copies}
    if views and selected:
        cases.update({case["id"]: case for case in measured.prepare([cases[ident] for ident in selected], root / "scene-settings", views)})
    if selected:
        def record():
            _record(root, manifest_path, cases, dependencies, results)

        with _cancellation() as cancel:
            _execute(config, executable, root, cases, dependencies, order, profiles, selected, results, cancel, record)
            _rerun(config, executable, root, cases, dependencies, order, profiles, selected, results, compiled, cancel, record)
            _clock_probe(config, executable, root, cases, dependencies, order, profiles, selected, results, compiled, cancel)
    outcome = _report(root, manifest_path, baseline_path, cases, dependencies, results, previous, compiled,
                      audited=config.get("textAudit") is not None, driven="driver" in config)
    (root / UNFINISHED).unlink(missing_ok=True)
    if photos and selected:
        outcome["captures"] = qa_captures.index(root, [{"id": ident, **results[ident]} for ident in cases if ident in selected], photos)
        if turned:
            index = load(read(root / "captures/index.json"))
            outcome["screens"] = qa_screens.report([root], root / "screens", turned, font=font, extra=index["missing"])
    if views and selected:
        rows, _ = measured.collect(root)
        outcome["scene"] = dict(views=len(views["views"]), measured=len({row["view"] for row in rows if "view" in row and "problem" not in row}),
                                next=["grea", "project", "scene-check", "--budget", str(Path(scene_budget).resolve()), "--measured", str(root), "--output", str(root.parent / f"{root.name}-scene")])
    return outcome
