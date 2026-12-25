"""The server of the meadow: tells everybody who is there and who waved. One JSON object per line over TCP.

FIXTURE_FAULT=hide:Cleo:Ben keeps Cleo out of what Ben is told."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading

import socketserver

hidden = os.environ.get("FIXTURE_FAULT", "").split(":")
lock, people = threading.RLock(), {}
data = Path(sys.argv[1])
data.mkdir(parents=True, exist_ok=True)


def tell(message, name):
    try:
        people[name].write((json.dumps(message) + "\n").encode())
    except OSError:
        pass            # that player's own thread takes it out


def show():
    for name in list(people):
        others = [one for one in people if one != name and hidden != ["hide", one, name]]
        tell(dict(op="people", names=others), name)


def keep(name):
    with sqlite3.connect(data / "meadow.db") as base:
        base.execute("create table if not exists roles (name text primary key, json text)")
        base.execute("insert or replace into roles values (?, ?)", (name, json.dumps(dict(role=dict(name=name)))))


class Guest(socketserver.StreamRequestHandler):
    def handle(self):
        name = None
        try:
            for line in self.rfile:
                message = json.loads(line)
                with lock:
                    if message["op"] == "enter":
                        name = message["name"]
                        people[name] = self.wfile
                        keep(name)
                        show()
                    elif message["op"] == "wave":
                        for one in list(people):
                            tell(dict(op="waved", name=name), one)
        except OSError:
            pass
        finally:
            with lock:
                if people.pop(name, None):
                    show()


class Meadow(socketserver.ThreadingTCPServer):
    daemon_threads = True


with Meadow(("127.0.0.1", 0), Guest) as server:     # port 0: every scene gets a free port of its own
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("MEADOW_READY " + json.dumps(dict(address=f"127.0.0.1:{server.server_address[1]}")), flush=True)
    sys.stdin.read()    # the suite closes it when the scene is over
