"""The server of the meadow: who is there, who waved, and a stone that only falls when several push it.

One JSON object per line over TCP. The stone belongs to whoever pushed it most. A player who loses the connection stays
in the meadow and finds everything as it was. FIXTURE_FAULT breaks one of these rules:
  hide:Cleo:Ben  Ben is not told that Cleo is there      forget  pushes from before a lost connection do not count for the owner
  lie            everybody is told a wrong owner         mix     Ben is told another owner than the rest
  reset          whoever comes back stands at the start  vanish  whoever loses the connection is gone at once"""
import json
import os
from pathlib import Path
import socketserver
import sqlite3
import sys
import threading
import time

fault = os.environ.get("FIXTURE_FAULT", "").split(":")
lock, lines, people, pushes, done = threading.RLock(), {}, {}, {}, []     # people stay when their line is lost
NEEDED, STONE, WAY = 6, "stone-1", 3
data = Path(sys.argv[1])
data.mkdir(parents=True, exist_ok=True)


def tell(message, name):
    try:
        lines[name].write((json.dumps(message) + "\n").encode())
    except (KeyError, OSError):
        pass


def show():
    for name in lines:
        others = [one for one in people if one != name and fault != ["hide", one, name]]
        tell(dict(op="people", names=others), name)


def store(sql, *values):
    with sqlite3.connect(data / "meadow.db") as base:
        base.execute("create table if not exists roles (name text primary key, json text)")
        base.execute("create table if not exists facts (at real, json text)")
        base.execute(sql, values)


def fact(**row):
    """What the server decided. The test reads it from here afterwards (referee.py)."""
    store("insert into facts values (?, ?)", time.time(), json.dumps(row))


def enter(name):
    known = people.get(name)
    if known is None or fault == ["reset"]:
        people[name] = dict(x=0.0, health=100.0)
    store("insert or replace into roles values (?, ?)", name, json.dumps(dict(role=dict(name=name))))
    if known:
        fact(kind="state", of=name, values=known)
    tell(dict(op="you", **people[name]), name)
    show()


def push(name):
    if len(done) >= NEEDED:
        return
    done.append(name)
    pushes[name] = pushes.get(name, 0) + 1
    people[name].update(x=people[name]["x"] + WAY, health=people[name]["health"] - 5)
    tell(dict(op="you", **people[name]), name)
    if len(done) == NEEDED:
        owner = max(pushes, key=pushes.get)
        fact(kind="fell", target=STONE, owners=[owner], hits=list(pushes))
        for one in list(lines):
            wrong = fault == ["lie"] or fault == ["mix"] and one == "Ben"
            tell(dict(op="fell", target=STONE, owner="Mia" if wrong else owner), one)


class Guest(socketserver.StreamRequestHandler):
    def handle(self):
        name = None
        try:
            for line in self.rfile:
                message = json.loads(line)
                with lock:
                    if message["op"] == "enter":
                        name = message["name"]
                        lines[name] = self.wfile
                        enter(name)
                    elif message["op"] == "push":
                        push(name)
                    elif message["op"] == "leave":
                        people.pop(name, None)
                        show()
                    elif message["op"] == "wave":
                        for one in list(lines):
                            tell(dict(op="waved", name=name), one)
        except OSError:
            pass
        finally:
            with lock:
                if lines.get(name) is self.wfile:
                    del lines[name]
                    if fault == ["forget"]:
                        pushes.pop(name, None)
                    if fault == ["vanish"]:
                        people.pop(name, None)
                        show()


class Meadow(socketserver.ThreadingTCPServer):
    daemon_threads = True


with Meadow(("127.0.0.1", 0), Guest) as server:     # port 0: every scene gets a free port of its own
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("MEADOW_READY " + json.dumps(dict(address=f"127.0.0.1:{server.server_address[1]}")), flush=True)
    sys.stdin.read()    # the suite closes it when the scene is over
