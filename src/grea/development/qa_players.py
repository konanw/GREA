"""Other players of a scene: started beside the Player with the picture, watched, and judged by what everybody wrote.

Every player writes one file of its own (GreaStepPlayers.cs names the lines). A player without a picture is any program
that speaks the game's protocol, so nothing here knows a game. Somebody who does not say whom it sees is a finding too:
silence must not look like success."""

from collections import Counter
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import time

FOLDER, PAGE, MAIN = "players", "players.md", "main"
ENV, OWN, EVERYBODY = "GREA_PLAYERS", "GREA_PLAYER", "GREA_PLAYERS_ALL"
CLOSE_SECONDS = 10      # what the others get to finish once the main Player has ended
KINDS = {"here", "sees", "did", "left", "failed", "gone"}
ROWS = 400
FINDINGS = {
    "record": "A record that cannot be used", "absent": "A player who never came into the game", "gone": "A player who was lost on the way",
    "failed": "A player who reports a problem", "silent": "A player who does not say whom it sees", "apart": "Two players who were never there together",
    "unseen": "A player who was not seen",
}


def environment(folder, players, own):
    return {ENV: str(folder), OWN: own, EVERYBODY: ",".join((MAIN, *(row["id"] for row in players)))}


def _stamp(path, **row):
    with path.open("ab") as stream:
        # The last line may have been cut off when its writer died.
        stream.write(b"" if not path.stat().st_size or path.read_bytes().endswith(b"\n") else b"\n")
        stream.write((json.dumps(dict(at=round(time.time(), 3), **row)) + "\n").encode())


def _said(path, kind):
    try:
        return any(row["kind"] == kind for row in read(path)[0])
    except OSError:
        return False


class Company:
    """The running players without a picture. ``watch`` is called while the main Player runs."""

    def __init__(self, processes, folder):
        self.processes, self.folder, self.ended = processes, folder, {}

    def watch(self):
        for ident, process in self.processes.items():
            if ident not in self.ended and (code := process.poll()) is not None:
                self.ended[ident] = code
                path = self.folder / f"{ident}.jsonl"
                if code or not _said(path, "left"):
                    # The one who waits for it learns at once that this will never happen.
                    _stamp(path, kind="gone", code=code)

    def close(self, code, cancel):
        """Let the others finish by themselves; whoever still runs afterwards is ended by its owner, which is no defect."""
        main = self.folder / f"{MAIN}.jsonl"
        if self.processes and main.is_file() and not _said(main, "left"):
            _stamp(main, kind="gone", code=code)
        deadline = time.monotonic() + CLOSE_SECONDS
        while len(self.ended) < len(self.processes) and time.monotonic() < deadline and not cancel.is_set():
            self.watch()
            cancel.wait(0.05)


@contextmanager
def company(players, run, env, arguments, owned):
    """Start the players of a case. ``arguments`` fills in a command's placeholders, ``owned`` starts and ends a process."""
    folder = run / FOLDER
    if players:
        folder.mkdir()
    with ExitStack() as stack:
        processes = {}
        for row in players:
            home = folder / row["id"]
            home.mkdir()
            names = dict(player=row["id"], home=home)
            own = {**env, **environment(folder, players, row["id"]), "CFFIXED_USER_HOME": str(home),
                   **{key: arguments([value], **names)[0] for key, value in row.get("env", {}).items()}}
            processes[row["id"]] = stack.enter_context(owned(arguments(row["command"], **names), run=run, env=own, log=folder / f"{row['id']}.log"))
        yield Company(processes, folder)


# ---------- what they wrote ----------

def read(path):
    """([rows], problem) of one player's file; a last line without its end was being written."""
    rows = []
    for number, line in enumerate(Path(path).read_bytes().split(b"\n")[:-1], 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            return rows, f"line {number} is not JSON"
        names = row.get("names") if isinstance(row, dict) else None
        if (not isinstance(row, dict) or type(row.get("at")) not in (int, float) or row.get("kind") not in KINDS
                or row["kind"] == "sees" and not (isinstance(names, list) and all(isinstance(name, str) for name in names))
                or row["kind"] in ("here", "did") and not isinstance(row.get("as" if row["kind"] == "here" else "name"), str)):
            return rows, f"line {number} is none of: here with as, sees with names, did with name, left, failed with detail (each with at)"
        rows.append(row)
    return rows, None


def judge(files, players, see):
    """[{kind, player, text}] of a scene. ``files`` maps every player to (rows, problem)."""
    found = []

    def say(kind, player, text):
        found.append(dict(kind=kind, player=player, text=text))
    ends = [row["at"] for rows, _ in files.values() for row in rows]
    names, stay, lost = {}, {}, set()
    for ident in players:
        rows, problem = files[ident]
        if problem:
            say("record", ident, f"{ident}: {problem}")
        for row in rows:
            if row["kind"] == "failed":
                say("failed", ident, f"{ident}: {str(row.get('detail') or 'no detail')[:500]}")
            if row["kind"] == "gone":
                lost.add(ident)
            if row["kind"] == "gone" and (row.get("code") or any(one["kind"] == "here" for one in rows)):
                say("gone", ident, f"{ident} ended with code {row.get('code')} before it had finished; last: {_last(rows)}")
        came = next((row for row in rows if row["kind"] == "here"), None)
        if came is None:
            say("absent", ident, f"{ident} never wrote that it is in the game" + ("" if rows else "; it wrote nothing at all"))
            continue
        names[ident] = came["as"]
        stay[ident] = came["at"], next((row["at"] for row in rows if row["kind"] in ("left", "gone")), max(ends))
    if same := [name for name, count in Counter(names.values()).items() if count > 1]:
        say("record", None, f"Several players have the name {same[0]}, so nobody can say who was seen")
        return found
    # A lost player is named once; what the others then did not see follows from that.
    names = {ident: name for ident, name in names.items() if ident not in lost}
    for ident in names if see else ():
        sights = [row for row in files[ident][0] if row["kind"] == "sees"]
        if not sights:
            say("silent", ident, f"{ident} never wrote whom it sees" + (" (GreaStepExtension.SeenPlayers)" if ident == MAIN else ""))
            continue
        for other, name in names.items():
            if other == ident or any(name in row["names"] for row in sights):
                continue
            if min(stay[ident][1], stay[other][1]) <= max(stay[ident][0], stay[other][0]):
                if ident < other:
                    say("apart", ident, f"{ident} and {other} were never in the game at the same time")
                continue
            seen = sorted({one for row in sights for one in row["names"]})
            say("unseen", ident, f"{ident} never saw {other} ({name}); it saw {', '.join(seen) or 'nobody'}")
    return found


def _last(rows):
    rows = [row for row in rows if row["kind"] != "gone"]
    return say(rows[-1]) if rows else "nothing"


def say(row):
    return {"here": lambda: f"came into the game as {row['as']}", "sees": lambda: "sees " + (", ".join(row["names"]) or "nobody"),
            "did": lambda: f"did {row['name']}", "left": lambda: "left", "failed": lambda: f"reports a problem: {row.get('detail')}",
            "gone": lambda: f"was lost, exit code {row.get('code')}"}[row["kind"]]()


def _page(files, found):
    rows = sorted(((row["at"], ident, row) for ident, (own, _) in files.items() for row in own), key=lambda one: one[:2])
    start = rows[0][0] if rows else 0
    lines = ["# Players", "", *([f"- **{FINDINGS[one['kind']]}**: {one['text']}" for one in found] or ["Nothing was found."]), "",
             "| Time | Player | What happened |", "| --- | --- | --- |"]
    lines += [f"| {at - start:.1f} s | {ident} | {' '.join(say(row).split()).replace('|', chr(92) + '|')} |" for at, ident, row in rows[:ROWS]]
    if len(rows) > ROWS:
        lines += ["", f"{len(rows) - ROWS} later lines are only in {FOLDER}/."]
    return "\n".join(lines) + "\n"


def settle(result, run, checks):
    """Judge a scene with several players; one that passed for the main Player still fails when the others say otherwise."""
    if not checks.get("players"):
        return
    run, ids = Path(run), [MAIN, *(row["id"] for row in checks["players"])]
    files = {}
    for ident in ids:
        path = run / FOLDER / f"{ident}.jsonl"
        files[ident] = read(path) if path.is_file() else ([], None)
    found = judge(files, ids, checks.get("seeEachOther", True))
    (run / PAGE).write_text(_page(files, found), encoding="utf-8", newline="\n")
    result["players"] = dict(status="failed" if found else "passed", players=ids, findings=found, page=str(run / PAGE))
    if found and result["status"] in ("passed", "failed"):
        texts = [f"{FINDINGS[one['kind']]}: {one['text']}" for one in found]
        first = result.get("blockingLines", ()) if result["status"] == "failed" else ()
        result.update(status="failed", diagnostic=f"Players: {len(found)} findings",
                      blockingLines=[*(dict(file=PAGE, text=text[:1000]) for text in texts[:8]), *first])
