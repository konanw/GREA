"""Where each system stands, and which step may come next.

The order is fixed: specification, code, comparison with the original, someone who did not write it plays it, the switch. No
system besides the pilots starts before the pilots were played, and repeated failures stop the roll-out until the method was
looked at. The user is asked once per version: finished systems are delivered together and accepted or rejected. The state is a
list of events that only ``mark`` and ``version`` append to; stages are worked out from it and never stored.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import tempfile

from grea.contracts.port import COMPARISON, EVENTS, STATE, VERSION_EVENTS
from grea.host.files import atomic_write, file_lock
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, safe, sha
from .check import ownership, system_problems
from .plan import MEGABYTE, Plan

STAGES = ("planned", "writing", "compared", "played", "switched")
LIMIT = 3


def state_path(plan):
    return plan.folder / (plan.path.stem + ".state.json")


def events(plan):
    path = state_path(plan)
    if not path.is_file():
        return []
    value = load(read(path, 64 * MEGABYTE))
    if value.get("contract") != STATE or not all(row.get("event") in (*EVENTS, *VERSION_EVENTS) for row in value.get("events", [])):
        fail("PORT_STATE", str(path), "Not a state file of this version")
    return value["events"]


@contextmanager
def _turn(plan):
    """One at a time from reading the list to writing it, or an event of somebody else gets lost. The lock lies outside of the project."""
    guard = Path(tempfile.gettempdir()) / f"grea-port-{sha(str(state_path(plan).resolve()).encode())[:16]}.lock"
    guard.touch()
    with file_lock(guard):
        yield


def _add(plan, rows, entry):
    atomic_write(state_path(plan), encoded(dict(contract=STATE, events=[*rows, entry])))


def standing(plan, name, rows):
    """Stage of one system; "stale" when its code or Prefabs changed after the result that counts."""
    stage, rework, hours, digest = "planned", 0, 0.0, None
    for row in rows:
        if row["event"] == "rejected" and name in row["systems"]:
            stage, rework = "writing", rework + 1
        if row.get("system") != name:
            continue
        event, hours = row["event"], hours + row.get("hours", 0)
        if event in ("rework", "reverted"):
            rework += 1
        if event == "resumed":
            rework = 0
        elif event in ("started", "rework", "reverted"):
            stage = "writing"
        else:
            stage, digest = event, row.get("codeSha256")
    stale = stage in ("compared", "played") and digest != plan.digest(name)
    return dict(stage=stage, stale=stale, rework=rework, hours=round(hours, 2))


def _all(plan, rows):
    return {name: standing(plan, name, rows) for name in plan.systems}


def rollout(plan, now):
    """Why no further system may start; empty when the way is free."""
    limit = plan.rules.get("reworkLimit", LIMIT)
    waiting = [name for name in plan.pilots if now[name]["stage"] not in ("played", "switched") or now[name]["stale"]]
    reasons = ["pilots not played yet: " + ", ".join(waiting)] if waiting else []
    stopped = [name for name, row in now.items() if row["rework"] >= limit and row["stage"] != "switched"]
    if stopped:
        reasons.append(f"{limit} or more failed tries: {', '.join(stopped)}; look at the specification, the scenarios and the method, then mark resumed")
    return reasons


def _first(plan):
    """The pilots and everything their code calls, such as shared pop-ups: these may start before the roll-out."""
    found, waiting = set(), list(plan.pilots)
    while waiting:
        name = waiting.pop()
        if name not in found:
            found.add(name)
            waiting += plan.systems[name].get("dependsOn", [])
    return found


def _started(plan, name, now):
    system, row = plan.system(name), now[name]
    if row["stage"] != "planned":
        fail("PORT_ORDER", name, f"Already {row['stage']}")
    if system["phase"] in ("later", "out"):
        fail("PORT_SCOPE", name, f"Not in the current scope: {system['phase']}")
    reasons = rollout(plan, now)
    if name in _first(plan):
        reasons = [reason for reason in reasons if not reason.startswith("pilots")]
    if reasons:
        fail("PORT_ROLLOUT", name, "; ".join(reasons))
    problems = system_problems(plan, name, code=False)
    if problems:
        fail("PORT_SPECIFICATION", name, "; ".join(f"{row['kind']}: {row['found']}" for row in problems[:10]))


def _compared(plan, name, now, evidence):
    system, row = plan.system(name), now[name]
    if row["stage"] == "planned" or row["stage"] == "switched":
        fail("PORT_ORDER", name, f"Is {row['stage']}; a comparison counts after started" + (" or reverted" if row["stage"] == "switched" else ""))
    problems = system_problems(plan, name) + [one for one in ownership(plan) if one["system"] == name]
    if problems:
        fail("PORT_CHECK", name, f"{len(problems)} problems, see port-check: " + "; ".join(f"{one['kind']}: {one['found']}" for one in problems[:5]))
    late = [other for other in system.get("dependsOn", []) if now[other]["stage"] not in ("compared", "played", "switched")]
    if late:
        fail("PORT_DEPENDENCY", name, "Its code calls systems that were not compared yet: " + ", ".join(late))
    if not evidence:
        fail("PORT_EVIDENCE", name, "Give the comparison of every scenario of the system")
    digest, seen, kept, by_click, compared = plan.digest(name), set(), [], False, 0
    for path in evidence:
        path = safe(path)
        path = path / "comparison.json" if path.is_dir() else path
        raw = read(path, 64 * MEGABYTE)
        report = load(raw)
        if report.get("contract") != COMPARISON or report.get("status") != "passed":
            fail("PORT_EVIDENCE", str(path), "Not a passed comparison")
        if report.get("system") != name:
            fail("PORT_EVIDENCE", str(path), f"Made for {report.get('system')}; read the Player log with --plan and --system")
        if report.get("codeSha256") != digest:
            fail("PORT_EVIDENCE", str(path), "The code or a Prefab changed since this run; build and play again")
        seen.add(report["scenarioSha256"])
        by_click |= report["clicks"] > 0 and not report["requests"]
        compared += report["messagesCompared"]
        kept.append(dict(path=str(path), sha256=sha(raw), scenario=report["scenario"], picturesToLookAt=report["picturesToLookAt"]))
    missing = [entry for entry in system["scenarios"] if sha(read(plan.beside(entry))) not in seen]
    if missing:
        fail("PORT_EVIDENCE", name, "No comparison with the present file of: " + ", ".join(missing))
    if not by_click:
        fail("PORT_EVIDENCE", name, "No comparison plays the player's way by clicks alone")
    if system.get("messages") and not compared:
        fail("PORT_EVIDENCE", name, "The system sends messages, but none was compared; record them on both sides")
    return kept


def mark(plan_path, name, event, **details):
    """Add one event of a system when it may come next."""
    plan = Plan(plan_path)
    with _turn(plan):
        return _mark(plan, name, event, **details)


def _mark(plan, name, event, *, evidence=(), note=None, by=None, hours=None):
    plan.system(name)
    rows = events(plan)
    now = _all(plan, rows)
    row, kept = now[name], []
    if hours is not None and hours < 0:
        fail("PORT_HOURS", name, "Hours cannot be negative")
    if event in ("rework", "played", "reverted", "resumed") and not note:
        fail("PORT_NOTE", name, f"{event} needs --note: what was seen or decided")
    if event in ("played", "resumed") and not by:
        fail("PORT_PERSON", name, f"{event} needs --by: who played or decided. Not the one who wrote the code")
    if evidence and event != "compared":
        fail("PORT_EVIDENCE", name, "Only compared takes --evidence")
    if event == "started":
        _started(plan, name, now)
    elif event == "compared":
        kept = _compared(plan, name, now, evidence)
    elif event == "rework":
        if row["stage"] not in ("writing", "compared", "played"):
            fail("PORT_ORDER", name, f"Is {row['stage']}")
    elif event == "resumed":
        if not row["rework"]:
            fail("PORT_ORDER", name, "There is nothing to resume")
    else:
        before = {"played": "compared", "switched": "played", "reverted": "switched"}[event]
        if row["stage"] != before:
            fail("PORT_ORDER", name, f"Is {row['stage']}; {event} follows {before}")
        if row["stale"]:
            fail("PORT_STALE", name, "The code or a Prefab changed since the comparison; compare again")
        if event == "switched" and not plan.data.get("switchFile"):
            fail("PORT_SWITCH", name, "The plan needs switchFile, so that the original can be chosen again")
    entry = dict(at=datetime.now(timezone.utc).isoformat(timespec="seconds"), system=name, event=event, codeSha256=plan.digest(name),
                 **{key: value for key, value in (("note", note), ("by", by), ("hours", hours), ("evidence", kept)) if value})
    _add(plan, rows, entry)
    look = sum(one["picturesToLookAt"] for one in kept)
    return dict(status="ok", system=name, event=event, **({"picturesToLookAt": look} if look else {}), report=str(state_path(plan)), **standing(plan, name, [*rows, entry]))


NEXT = dict(planned="write the specification and scenarios, then mark started",
            writing="write the code, run port-check, compare every scenario, then mark compared",
            compared="let someone who did not write it play old and new, then mark played",
            played="choose the new system in the switch file, then mark switched", switched="ready for its version; the original stays selectable")


def _estimate(plan, now):
    """Hours for the rest from what the pilots really took. A range, because two systems are a small sample."""
    rates = [now[name]["hours"] / plan.systems[name]["characters"] for name in plan.pilots
             if now[name]["stage"] in ("played", "switched") and now[name]["hours"] and plan.systems[name].get("characters")]
    left = [name for name, system in plan.systems.items() if isinstance(system["phase"], int) and now[name]["stage"] == "planned"]
    if len(rates) < len(plan.pilots):
        return dict(known=False, reason="needs the hours and the size of every pilot")
    unsized = [name for name in left if not plan.systems[name].get("characters")]
    size = sum(plan.systems[name].get("characters", 0) for name in left)
    return dict(known=True, systems=len(left), withoutSize=unsized, hoursLow=round(size * min(rates), 1), hoursHigh=round(size * max(rates), 1))


def _versions(plan, rows, now):
    """Stage of every version: planned, ready, delivered, accepted or rejected."""
    result = {}
    for name, version in plan.versions.items():
        last = next((row for row in reversed(rows) if row.get("version") == name), None)
        missing = [system for system in version["systems"] if now[system]["stage"] != "switched"]
        stage = last["event"] if last else "planned"
        if stage in ("planned", "rejected") and not missing:
            stage = "ready"
        result[name] = dict(title=version["title"], stage=stage, missing=missing,
                            **{key: last[key] for key in ("build", "note") if last and last.get(key)})
    return result


def version(plan_path, name, event, **details):
    """Hand a version to the user, or record the answer."""
    plan = Plan(plan_path)
    with _turn(plan):
        return _version(plan, name, event, **details)


def _version(plan, name, event, *, build=None, note=None, by=None, systems=()):
    if name not in plan.versions:
        fail("PORT_VERSION", str(name), "Not in the plan. Known: " + (", ".join(plan.versions) or "none"))
    rows = events(plan)
    now = _all(plan, rows)
    stage, own = _versions(plan, rows, now)[name]["stage"], plan.versions[name]["systems"]
    if not note:
        fail("PORT_NOTE", name, "Needs --note: " + ("what is new, how to try it, what is known to be missing" if event == "delivered" else "the user's words"))
    if event == "delivered":
        if stage != "ready":
            fail("PORT_ORDER", name, f"Is {stage}; every system has to be switched first: " + ", ".join(_versions(plan, rows, now)[name]["missing"]))
        if not build:
            fail("PORT_BUILD", name, "Needs --build: what the user starts")
        played = {row["system"]: row.get("codeSha256") for row in rows if row["event"] == "played"}
        changed = [system for system in own if played.get(system) != plan.digest(system)]
        if changed:
            fail("PORT_STALE", name, "Changed after it was played: " + ", ".join(changed))
    else:
        if stage != "delivered":
            fail("PORT_ORDER", name, f"Is {stage}; the user answers to a delivered version")
        if not by:
            fail("PORT_PERSON", name, "Needs --by: the user who tried the version. An agent cannot accept or reject for them")
        if event == "rejected" and (not systems or set(systems) - set(own)):
            fail("PORT_SYSTEM", name, "Name with --system what has to be done again. In this version: " + ", ".join(own))
    if systems and event != "rejected":
        fail("PORT_SYSTEM", name, "Only rejected takes --system")
    entry = dict(at=datetime.now(timezone.utc).isoformat(timespec="seconds"), version=name, event=event, note=note,
                 **{key: value for key, value in (("build", build), ("by", by), ("systems", list(dict.fromkeys(systems)))) if value})
    _add(plan, rows, entry)
    rows = [*rows, entry]
    return dict(status="ok", version=name, event=event, report=str(state_path(plan)), **_versions(plan, rows, _all(plan, rows))[name])


def status(plan_path):
    plan = Plan(plan_path)
    rows = events(plan)
    now = _all(plan, rows)
    systems = {}
    for name, row in now.items():
        system = plan.systems[name]
        todo = NEXT[row["stage"]] if isinstance(system["phase"], int) else f"{system['phase']}: {system['reason']}"
        if row["stale"]:
            todo = "code or a Prefab changed since the comparison: compare again"
        systems[name] = dict(title=system["title"], phase=system["phase"], pilot=name in plan.pilots, **row, next=todo)
    reasons = rollout(plan, now)
    return dict(contract=STATE, status="ok", plan=str(plan.path), stages={stage: sum(row["stage"] == stage for row in now.values()) for stage in STAGES},
                rollout=dict(open=not reasons, reasons=reasons), estimate=_estimate(plan, now), systems=systems, versions=_versions(plan, rows, now),
                unknownSystems=sorted({row["system"] for row in rows if "system" in row} - set(plan.systems)))
