"""Judge a walk: what the Player wrote down while it was played like a person, against the project's own limits.

GreaStepWalk.cs only records. What counts as too long, too often or forbidden is written in the scenario, so a limit
nobody gave is reported as not checked and never as passed.
"""

import json
from pathlib import Path

from grea.contracts.qa_steps import WALK_CONTRACT, WALK_LIMIT_KEYS
from grea.kernel.errors import fail

JOURNAL, PAGE = "walk.jsonl", "walk.md"
PRESS_SECONDS = 2.0      # GreaStepWalk.cs uses the same; both read messages.pressSeconds first.
ROWS = 400
PLACE = "place"          # The fact that says where the player is.
# What one line of the time line may be about. Everything else (pictures, the frame of the record) is shown another way.
SHOWN = ("begin", "fact", "open", "close", "guide", "dots", "press", "press-lost", "message", "stop", "resume", "source", "dot-stays",
         "no-dots", "end")
FINDINGS = {
    "stopped": "The player got stuck", "unfinished": "The goal was not reached", "record": "The record is incomplete",
    "message": "Done without a press", "gap": "Nothing happened for too long", "reopen": "A window keeps coming back by itself",
    "bounce": "Back and forth", "dot-stays": "A red dot that stays", "source": "A source that gives nothing",
}


def rows(path):
    """The events of a journal, in time order. A last line cut off by a crash is left out."""
    found = []
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines, 1):
        try:
            row = json.loads(line)
        except ValueError:
            if number == len(lines):
                break
            fail("QA_WALK_JOURNAL", f"{path}:{number}", "Unreadable line")
        if not isinstance(row, dict) or type(row.get("t")) not in (int, float) or not isinstance(row.get("kind"), str):
            fail("QA_WALK_JOURNAL", f"{path}:{number}", "Expected an event with t and kind")
        found.append(row)
    if not found or found[0]["kind"] != "start" or found[0].get("contract") != WALK_CONTRACT:
        fail("QA_WALK_JOURNAL", str(path), f"Expected a {WALK_CONTRACT} journal")
    return [found[0], *sorted(found[1:], key=lambda row: row["t"])]


def clock(seconds):
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def _allows(allowed, name):
    return any(name.startswith(word[:-1]) if word.endswith("*") else name == word for word in allowed)


def _button(press):
    text, name = press.get("text"), press.get("button")
    return f"{text} ({name})" if text else str(name)


def _names(press, selectors):
    """Whether one of the selectors a scenario uses for buttons fits this press."""
    return any(press.get("text") == word[1:] if word.startswith("@") else press.get("button") == word for word in selectors)


def _messages(events, settings):
    """Messages that need a press and had none, or one on another button."""
    allowed, buttons = settings.get("allowed", ()), settings.get("buttons", {})
    within, last = settings.get("pressSeconds", PRESS_SECONDS), None
    for row in events:
        if row["kind"] == "press":
            last = row
        elif row["kind"] == "message" and not _allows(allowed, row["name"]):
            if last is None or row["t"] - last["t"] > within:
                since = "nothing had been pressed before" if last is None else f"the last press was {row['t'] - last['t']:.1f} s earlier on {_button(last)}"
                yield row["t"], f"{row['name']} was sent without a press: {since}"
            elif row["name"] in buttons and not _names(last, buttons[row["name"]]):
                yield row["t"], (f"{row['name']} was sent after a press on {_button(last)}, not on "
                                 + " or ".join(word.removeprefix("@") for word in buttons[row["name"]]))


def _dense(times, limit):
    """The first moment at which something had happened limit.times within limit.seconds, or None."""
    for index in range(limit["times"] - 1, len(times)):
        if times[index] - times[index - limit["times"] + 1] <= limit["seconds"]:
            return times[index - limit["times"] + 1]
    return None


def _by_itself(events, within):
    """{window: times it opened without the player asking for it}. A press inside the same window does not ask for it."""
    found, last = {}, None
    for row in events:
        if row["kind"] == "press":
            last = row
        elif row["kind"] == "open" and (last is None or row["t"] - last["t"] > within or last.get("window") == row["window"]
                                        or last.get("why") == "leave"):
            found.setdefault(row["window"], []).append(row["t"])
    return found


def _bounces(events):
    """{(kind, name): times it was entered}: the pages by the windows that opened, and the places by the fact of that name."""
    found = {}
    for row in events:
        if row["kind"] == "open":
            found.setdefault(("window", row["window"]), []).append(row["t"])
        elif row["kind"] == "fact" and row["name"] == PLACE:
            found.setdefault((PLACE, row["value"]), []).append(row["t"])
    return found


def _gaps(events, limit):
    """Stretches in which nothing changed, nothing was sent and nothing was pressed."""
    before = None
    for row in events:
        if row["kind"] not in SHOWN and row["kind"] != "progress":
            continue
        if before is not None and row["t"] - before["t"] > limit:
            yield before["t"], f"{row['t'] - before['t']:.0f} s without anything, after: {say(before)}"
        before = row


def judge(events):
    """{way, status, findings: [{kind, t, text}], notChecked: {limit: why}, seconds} of one walk."""
    head = events[0]
    walk, way = head.get("walk") or {}, head.get("way")
    limits, missing, found = walk.get("limits", {}), {}, []
    # What happened while the game was starting is in the time line, but only what follows is the player's walk.
    begun = next((index for index, row in enumerate(events) if row["kind"] == "begin"), len(events))
    played = events[begun:]
    end = next((row for row in events if row["kind"] == "end"), None)

    def add(kind, items):
        found.extend(dict(kind=kind, t=at, text=text) for at, text in items)

    add("stopped", ((row["t"], row["detail"]) for row in events if row["kind"] == "stop" and row["why"] != "time"))
    add("unfinished", ((row["t"], row["detail"]) for row in events if row["kind"] == "stop" and row["why"] == "time"))
    add("source", ((row["t"], f"{row['item']} from {row['from']}: " + (f"step {row['link'] + 1:g} of {row['of']:g}: " if row.get("button") else "")
                    + row["detail"]) for row in events if row["kind"] == "source" and not row["ok"]))
    if end is None:
        add("record", [(events[-1]["t"], "the walk has no end; the Player stopped or was stopped before it")])
    elif end["code"] == 2:
        add("record", [(end["t"], end.get("detail") or "the walk could not be set up")])
    if "messages" not in walk:
        missing["messages"] = "the scenario has no walk.messages"
    elif not any(row["kind"] == "message" for row in events):
        missing["messages"] = "the project reported no message (GreaStepRunner.Sent)"
    else:
        add("message", _messages(events, walk["messages"]))
    if limit := limits.get("gapSeconds"):
        add("gap", _gaps(played, limit))
    within = walk.get("messages", {}).get("pressSeconds", PRESS_SECONDS)
    if limit := limits.get("reopen"):
        add("reopen", ((at, f"{name} opened {len(times)} times by itself, {limit['times']} of them within {limit['seconds']:g} s")
                       for name, times in _by_itself(played, within).items() if (at := _dense(times, limit)) is not None))
    if limit := limits.get("bounce"):
        add("bounce", ((at, f"{kind} {name} was entered {len(times)} times, {limit['times']} of them within {limit['seconds']:g} s")
                       for (kind, name), times in _bounces(played).items() if (at := _dense(times, limit)) is not None))
    if limits.get("dotTries"):
        add("dot-stays", ((row["t"], f"{row['dot']} was pressed {row['times']:g} times and still shows a dot") for row in played if row["kind"] == "dot-stays"))
    applies = dict(guideGapSeconds=way == "guide", dotTries=way == "dots")
    missing.update({name: "no limit given" for name in WALK_LIMIT_KEYS if name not in limits and applies.get(name, way != "sources")})
    if not any(row["kind"] == "open" for row in events):
        for name in ("reopen", "bounce"):
            if name in limits:
                missing[name] = "the project named no window (GreaStepExtension.OpenWindows)"
    if way == "sources" and "messages" not in walk:
        del missing["messages"]
    found.sort(key=lambda row: row["t"])
    return dict(way=way, status="failed" if found else "passed", seconds=events[-1]["t"], findings=found, notChecked=missing,
                sources=dict(tried=sum(row["kind"] == "source" for row in events), ok=sum(row["kind"] == "source" and row["ok"] for row in events)))


def say(row):
    """One event in words."""
    kind = row["kind"]
    if kind == "progress":
        return f"the game goes on: {row['token']}"
    if kind == "fact":
        return f"{row['name']}: {row['value']}"
    if kind in ("open", "close"):
        return f"window {row['window']} {'opened' if kind == 'open' else 'closed'}"
    if kind == "guide":
        return f"the guide points at {row['at']} in {row['window']}" if row.get("at") else "the guide points at nothing"
    if kind == "dots":
        return "red dots: " + (", ".join(row["lit"]) or "none")
    if kind == "press":
        return f"**pressed {_button(row)}** in {row['window']} ({row['why']})"
    if kind == "message":
        return f"sent {row['name']}"
    if kind == "stop":
        return f"**stopped**: {row['detail']}"
    if kind == "source":
        return f"{row['item']} from {row['from']}: {'received' if row['ok'] else '**nothing**'} ({row['detail']})"
    if kind == "end":
        return "the walk ends" + (f": {row['detail']}" if row.get("detail") else "")
    if kind == "dot-stays":
        return f"{row['dot']} was pressed {row['times']:g} times and still shows a dot"
    return {"begin": "the walk begins", "press-lost": "the control moved away under the finger", "resume": "the game goes on",
            "no-dots": "no dot is left to press"}.get(kind, kind)


def windows(events):
    return {row["window"] for row in events if row["kind"] == "open"}


def _where(picture, folder):
    """The picture as a link target from folder, or its full path when it lies elsewhere."""
    path = Path(picture)
    try:
        return path.resolve().relative_to(Path(folder).resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def lines(events, verdict, folder, level="#", name=None):
    """The walk as Markdown: what was found, then the time line with its pictures. Links are relative to folder."""
    allowed = (events[0].get("walk") or {}).get("messages", {}).get("allowed", ())
    out = [f"{level} {name or events[0]['scenario']} · {events[0]['way']}: {verdict['status']} after {clock(verdict['seconds'])}", ""]
    out += [f"- **{FINDINGS[row['kind']]}** at {clock(row['t'])}: {row['text']}" for row in verdict["findings"]] or ["Nothing was found."]
    if verdict["sources"]["tried"]:
        out += ["", f"Sources that gave their item: {verdict['sources']['ok']} of {verdict['sources']['tried']}."]
    if verdict["notChecked"]:
        out += ["", "Not checked: " + "; ".join(f"{name} ({why})" for name, why in verdict["notChecked"].items()) + "."]
    pictures = [row for row in events if row["kind"] == "picture"]
    # Heartbeats and the like would bury the walk; they are counted instead.
    routine = sum(row["kind"] == "message" and _allows(allowed, row["name"]) for row in events)
    shown = [row for row in events if row["kind"] in SHOWN and not (row["kind"] == "message" and _allows(allowed, row["name"]))]
    out += ["", "| Time | What happened | Picture |", "| --- | --- | --- |"]
    merged = sorted([*shown[:ROWS], *pictures], key=lambda row: row["t"])
    for row in merged:
        cell = say(row) if row["kind"] != "picture" else f"picture: {row['of']}"
        link = f"[{Path(row['file']).stem.split('-20')[0]}](<{_where(row['file'], folder)}>)" if row["kind"] == "picture" else ""
        out.append(f"| {clock(row['t'])} | {' '.join(cell.split()).replace('|', chr(92) + '|')} | {link} |")
    if len(shown) > ROWS:
        out += ["", f"{len(shown) - ROWS} later events are only in {JOURNAL}."]
    if routine:
        out += ["", f"{routine} messages the scenario allows at any time are left out."]
    return out


def collect(run, scenario):
    """The verdict of a scene, written next to its journal; None when its scenario is no walk."""
    run, path = Path(run), Path(run) / JOURNAL
    try:
        document = json.loads(Path(scenario).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(document, dict) or "walk" not in document:
        return None
    if not path.is_file():
        return dict(way=(document["walk"] or {}).get("way"), status="failed", seconds=0, notChecked={}, journal=None, page=None, sources=dict(tried=0, ok=0),
                    findings=[dict(kind="record", t=0, text="the Player wrote no walk.jsonl; is GreaStepWalk.cs in it?")])
    events = rows(path)
    verdict = judge(events)
    (run / PAGE).write_text("\n".join(lines(events, verdict, run)) + "\n", encoding="utf-8", newline="\n")
    return dict(verdict, journal=str(path), page=str(run / PAGE))


def settle(result, run, scenario):
    """Add the verdict of a walk to a scene's result, and fail a scene that passed although the walk did not."""
    try:
        verdict = collect(run, scenario)
    except (OSError, ValueError) as error:  # A DevelopmentError is a ValueError.
        verdict = dict(way=None, status="failed", seconds=0, notChecked={}, journal=str(Path(run) / JOURNAL), page=None,
                       sources=dict(tried=0, ok=0), findings=[dict(kind="record", t=0, text=str(error))])
    if verdict is None:
        return
    result["walk"] = verdict
    if verdict["findings"] and result["status"] in ("passed", "failed"):
        said = [f"{FINDINGS[row['kind']]}: {row['text']}" for row in verdict["findings"]]
        result.update(status="failed", diagnostic=f"Walk ({verdict['way']}): {len(said)} findings",
                      blockingLines=[dict(file=JOURNAL, text=text[:1000]) for text in said[:8]])
