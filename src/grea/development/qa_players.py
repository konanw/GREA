"""Other players of a scene: started beside the Player with the picture, watched, and judged by what everybody wrote.

Every player writes one file of its own (GreaStepPlayers.cs names the lines). A player without a picture is any program
that speaks the game's protocol, so nothing here knows a game. Somebody who does not say whom it sees is a finding too:
silence must not look like success. Players may also agree on something wrong, so what the server decided goes first where
the project can say it; without it the report tells that nobody asked the server."""

from collections import Counter
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import time

FOLDER, PAGE, MAIN, SERVER = "players", "players.md", "main", "server"
ENV, OWN, EVERYBODY = "GREA_PLAYERS", "GREA_PLAYER", "GREA_PLAYERS_ALL"
CLOSE_SECONDS = 10      # what the others get to finish once the main Player has ended
TEXT = str
# What a line of each kind has to hold, besides "at".
KINDS = {"here": {"as": TEXT}, "sees": {"names": list}, "did": {"name": TEXT}, "hit": {"target": TEXT}, "fell": {"target": TEXT, "owners": list},
         "state": {"values": dict}, "away": {}, "back": {}, "left": {}, "failed": {}, "gone": {}}
ROWS = 400
FINDINGS = {
    "record": "A record that cannot be used", "absent": "A player who never came into the game", "gone": "A player who was lost on the way",
    "failed": "A player who reports a problem", "silent": "A player who does not say whom it sees", "apart": "Two players who were never there together",
    "unseen": "A player who was not seen", "undone": "Something they should have done together", "untold": "A player who was not told",
    "owner": "It belongs to the wrong player", "lost": "A player who did not come back", "state": "A player who came back changed",
    "sight": "A lost connection the others saw differently",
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

def _wrong(row):
    """Why a line says nothing, or None."""
    if not isinstance(row, dict) or type(row.get("at")) not in (int, float) or row.get("kind") not in KINDS:
        return "needs at and a kind: " + ", ".join(KINDS)
    for key, kind in KINDS[row["kind"]].items():
        value = row.get(key)
        if (not isinstance(value, kind) or kind is list and not all(isinstance(one, str) for one in value)
                or kind is dict and not all(type(one) in (int, float) for one in value.values())):
            return f"{row['kind']} needs {key}"
    if "hits" in row and not (isinstance(row["hits"], list) and all(isinstance(one, str) for one in row["hits"])):
        return "hits needs the names of everybody who took part"
    return None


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
        if why := _wrong(row):
            return rows, f"line {number} {why}"
        rows.append(row)
    return rows, None


class Judge:
    """One scene: ``files`` maps every player to (rows, problem), ``server`` holds what the server decided, or None."""

    def __init__(self, files, players, rules, server=None):
        self.rows, self.rules, self.server = {ident: files[ident][0] for ident in players}, rules, server[0] if server else None
        self.found, self.unchecked, self.lost = [], [], set()
        self.end = max((row["at"] for rows in self.rows.values() for row in rows), default=0)
        for ident, (_, problem) in [*((ident, files[ident]) for ident in players), *([(SERVER, server)] if server else [])]:
            if problem:
                self.say("record", ident, f"{ident}: {problem}")
        self.names = {}
        self.present()
        if same := [name for name, count in Counter(self.names.values()).items() if count > 1]:
            self.say("record", None, f"Several players have the name {same[0]}, so nobody can say who was seen")
            return
        if rules.get("seeEachOther", True):
            self.sights()
        self.targets()
        self.returns()

    def say(self, kind, player, text):
        self.found.append(dict(kind=kind, player=player, text=text))

    def of(self, ident, *kinds):
        return [row for row in self.rows[ident] if row["kind"] in kinds]

    def present(self):
        for ident, rows in self.rows.items():
            for row in self.of(ident, "failed"):
                self.say("failed", ident, f"{ident}: {str(row.get('detail') or 'no detail')[:500]}")
            came = self.of(ident, "here")       # a client that connects again may well write it again
            for row in self.of(ident, "gone"):
                self.lost.add(ident)
                if row.get("code") or came:
                    self.say("gone", ident, f"{ident} ended with code {row.get('code')} before it had finished; last: {_last(rows)}")
            if came:
                self.names[ident] = came[0]["as"]
            else:
                self.say("absent", ident, f"{ident} never wrote that it is in the game" + ("" if rows else "; it wrote nothing at all"))

    def stay(self, ident):
        return self.of(ident, "here")[0]["at"], next((row["at"] for row in self.of(ident, "left", "gone")), self.end)

    def sights(self):
        # A lost player is named once; what the others then did not see follows from that.
        names = {ident: name for ident, name in self.names.items() if ident not in self.lost}
        for ident in names:
            sights = self.of(ident, "sees")
            if not sights:
                self.say("silent", ident, f"{ident} never wrote whom it sees" + (" (GreaStepExtension.SeenPlayers)" if ident == MAIN else ""))
                continue
            for other, name in names.items():
                if other == ident or any(name in row["names"] for row in sights):
                    continue
                (came, went), (since, until) = self.stay(ident), self.stay(other)
                if min(went, until) <= max(came, since):
                    if ident < other:
                        self.say("apart", ident, f"{ident} and {other} were never in the game at the same time")
                    continue
                seen = sorted({one for row in sights for one in row["names"]})
                self.say("unseen", ident, f"{ident} never saw {other} ({name}); it saw {', '.join(seen) or 'nobody'}")

    # ---------- what they do together ----------

    def who(self, names):
        """In-game names as the players of the case, where they are."""
        known = {name: ident for ident, name in self.names.items()}
        return sorted(known.get(name, name) for name in names)

    def targets(self):
        wanted = {row["target"]: row for row in self.rules.get("targets", ())}
        named = [row["target"] for ident in self.rows for row in self.of(ident, "hit", "fell")]
        named += [row["target"] for row in self.server or () if row["kind"] == "fell"]
        for target in dict.fromkeys([*wanted, *named]):
            self.target(target, wanted.get(target, {}))

    def target(self, target, rule):
        def falls(rows):
            return [row for row in rows if row["kind"] == "fell" and row["target"] == target]
        shown, twice = {}, False
        for ident, rows in [*self.rows.items(), *([(SERVER, self.server)] if self.server is not None else [])]:
            mine = falls(rows)
            if len(mine) > 1:
                twice = True
                self.say("record", ident, f"{ident} wrote {len(mine)} times that {target} fell; every single target needs a name of its own")
            elif mine:
                shown[ident] = mine[0]
        if twice:
            return
        decided = shown.pop(SERVER, None)
        hit = {ident for ident in self.rows if any(row["target"] == target for row in self.of(ident, "hit"))}
        if not shown and not decided:
            if rule:
                self.say("undone", None, f"{target} never fell; it was hit by {', '.join(sorted(hit)) or 'nobody'}")
            return
        counted = set(self.who(decided["hits"])) if decided and isinstance(decided.get("hits"), list) else None
        for ident in rule.get("by", ()):
            if ident not in hit:
                self.say("undone", ident, f"{ident} took no part in {target}")
            elif counted is not None and ident not in counted:
                self.say("undone", ident, f"{ident} hit {target}, but the server does not count it")
        at = decided["at"] if decided else min(row["at"] for row in shown.values())
        for ident in sorted(hit - shown.keys() - self.lost):
            if not self.is_away(ident, at) and self.stay_covers(ident, at):
                self.say("untold", ident, f"{ident} hit {target}, but was never shown that it fell")
        owners = {ident: self.who(row["owners"]) for ident, row in shown.items()}
        truth = self.who(decided["owners"]) if decided else None
        rightful = sorted(rule["owners"]) if "owners" in rule else None
        if truth is not None:
            for ident, one in owners.items():
                if one != truth:
                    self.say("owner", ident, f"{ident} was shown that {target} belongs to {_all(one)}, but the server gave it to {_all(truth)}")
            if rightful is not None and truth != rightful:
                self.say("owner", None, f"The server gave {target} to {_all(truth)}; by the rules of this case it belongs to {_all(rightful)}")
            return
        if self.server is not None:
            self.say("owner", None, f"The players were shown that {target} fell, but the server never wrote that it did")
            return
        self.unchecked.append(f"{target} fell and its owner was only compared between the players, not with the server")
        if len({tuple(one) for one in owners.values()}) > 1:
            self.say("owner", None, f"The players were shown different owners of {target}: " + ", ".join(f"{ident} {_all(one)}" for ident, one in owners.items()))
        elif rightful is not None and (one := next(iter(owners.values()))) != rightful:
            self.say("owner", None, f"Everybody was shown that {target} belongs to {_all(one)}; by the rules of this case it belongs to {_all(rightful)}")

    # ---------- a lost connection ----------

    def breaks(self, ident):
        """[(away, back or None)] of a player, in seconds."""
        found, since = [], None
        for row in self.of(ident, "away", "back"):
            if row["kind"] == "away":
                since = row["at"] if since is None else since
            elif since is not None:
                found.append((since, row["at"]))
                since = None
        return found + ([(since, None)] if since is not None else [])

    def is_away(self, ident, at):
        return any(since <= at and (until is None or at <= until) for since, until in self.breaks(ident))

    def stay_covers(self, ident, at):
        return ident in self.names and self.stay(ident)[0] <= at < self.stay(ident)[1]

    def returns(self):
        rule = self.rules.get("comeBack", {})
        for ident in self.names:
            breaks = self.breaks(ident)
            if ident in rule.get("players", ()) and not breaks and ident not in self.lost:
                self.say("lost", ident, f"{ident} was to lose its connection, but never did, so its return was not tested")
            for since, until in breaks:
                if until is None:
                    if ident not in self.lost:
                        self.say("lost", ident, f"{ident} lost its connection and never came back")
                    continue
                if until - since > rule.get("withinSeconds", 30):
                    self.say("lost", ident, f"{ident} needed {until - since:.1f} s to come back")
                self.kept(ident, since, until, rule.get("keep"))
                self.watched(ident, since, until, rule)

    def kept(self, ident, since, until, keep):
        if not keep:
            self.unchecked.append(f"whether {ident} came back as it was (comeBack.keep)")
            return
        after = next((row["values"] for row in self.of(ident, "state") if row["at"] >= until), None)
        before = next((row["values"] for row in reversed(self.of(ident, "state")) if row["at"] <= since), None)
        # The world goes on while a player is away, so the server knows better than the player's memory what is right.
        server = next((row["values"] for row in self.server or () if row["kind"] == "state" and row.get("of") == self.names[ident] and row["at"] >= until - 1), None)
        right, source = (server, "the server has") if server is not None else (before, "it was")
        if after is None or right is None:
            self.say("state", ident, f"{ident} wrote no state " + ("after it came back" if after is None else "before it went away") + ", so nobody can compare it")
            return
        if server is None:
            self.unchecked.append(f"the state of {ident} after its return was only compared with what it had before, not with the server")
        for name, most in keep.items():
            if name not in after or name not in right:
                self.say("state", ident, f"{ident} came back without {name}, or nobody wrote it before")
            elif abs(after[name] - right[name]) > most:
                self.say("state", ident, f"{ident} came back with {name} {after[name]:g}, but {source} {right[name]:g}")

    def watched(self, ident, since, until, rule):
        """Whether the others still see a player who is away, and see it again afterwards."""
        name, settle = self.names[ident], rule.get("settleSeconds", 2)
        told, late, still = {}, [], rule.get("stillSeen")
        for other in self.names:
            if other == ident or other in self.lost or not self.stay_covers(other, since) or not (sights := self.of(other, "sees")):
                continue

            def sees(at):
                last = next((row for row in reversed(sights) if row["at"] <= at), None)
                return last is not None and name in last["names"]
            first = sights[0]["at"]     # a game may show the others only in a window; one who has not looked yet knows nothing
            if until - since > settle and not self.is_away(other, until):
                if first > since + settle:
                    late.append(other)
                else:
                    # Not the last moment: the others meet somebody who returns before that player's own game is ready.
                    told[other] = sees(since + settle)
                    if still and told[other]:
                        told[other] = all(name in row["names"] for row in sights if since + settle < row["at"] < until)
            if self.stay(other)[1] - until > settle and first <= until + settle and not sees(until + settle):
                self.say("sight", other, f"{other} no longer sees {ident} after its return")
        if late:
            self.unchecked.append(f"whether {', '.join(late)} saw {ident} while it was away: the first look around came later")
        if not told:
            if not late:
                self.unchecked.append(f"whether the others saw {ident} while it was away: it was back within {settle:g} s (comeBack.settleSeconds)")
        elif still is None:
            facts = ", ".join(f"{other} {'still saw it' if one else 'did not see it'}" for other, one in told.items())
            self.unchecked.append(f"whether the others should see {ident} while it is away (comeBack.stillSeen): {facts}")
        for other, one in told.items() if still is not None else ():
            if one != still:
                self.say("sight", other, f"{other} {'still saw' if one else 'no longer saw'} {ident} while it was away; by the rules of this case it should {'' if still else 'not '}be seen")


def _all(names):
    return ", ".join(names) or "nobody"


def judge(files, players, rules, server=None):
    """([{kind, player, text}], [what was not checked]) of a scene."""
    done = Judge(files, players, rules, server)
    return done.found, list(dict.fromkeys(done.unchecked))


def _last(rows):
    rows = [row for row in rows if row["kind"] != "gone"]
    return say(rows[-1]) if rows else "nothing"


def say(row):
    return {"here": lambda: f"came into the game as {row['as']}", "sees": lambda: "sees " + (", ".join(row["names"]) or "nobody"),
            "did": lambda: f"did {row['name']}", "hit": lambda: f"hit {row['target']}", "away": lambda: "lost its connection", "back": lambda: "is back",
            "fell": lambda: f"{row['target']} fell and belongs to {_all(row['owners'])}",
            "state": lambda: (f"{row['of']}: " if row.get("of") else "") + ", ".join(f"{name} {value:g}" for name, value in row["values"].items()), "left": lambda: "left", "failed": lambda: f"reports a problem: {row.get('detail')}",
            "gone": lambda: f"was lost, exit code {row.get('code')}"}[row["kind"]]()


def _page(files, found, unchecked):
    rows = sorted(((row["at"], ident, row) for ident, (own, _) in files.items() for row in own), key=lambda one: one[:2])
    start = rows[0][0] if rows else 0
    lines = ["# Players", "", *([f"- **{FINDINGS[one['kind']]}**: {one['text']}" for one in found] or ["Nothing was found."]), "",
             *(["Not checked: " + "; ".join(unchecked) + ".", ""] if unchecked else []), "| Time | Player | What happened |", "| --- | --- | --- |"]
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
    path = run / FOLDER / f"{SERVER}.jsonl"
    server = read(path) if path.is_file() else ([], "its file was not written") if "referee" in checks else None
    found, unchecked = judge(files, ids, checks, server)
    (run / PAGE).write_text(_page({**files, **({SERVER: server} if server else {})}, found, unchecked), encoding="utf-8", newline="\n")
    result["players"] = dict(status="failed" if found else "passed", players=ids, findings=found, notChecked=unchecked, page=str(run / PAGE))
    if found and result["status"] in ("passed", "failed"):
        texts = [f"{FINDINGS[one['kind']]}: {one['text']}" for one in found]
        first = result.get("blockingLines", ()) if result["status"] == "failed" else ()
        result.update(status="failed", diagnostic=f"Players: {len(found)} findings",
                      blockingLines=[*(dict(file=PAGE, text=text[:1000]) for text in texts[:8]), *first])
