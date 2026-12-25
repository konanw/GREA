"""A player without a picture: a small client of the meadow.

usage: guest.py NAME [habit ...]
Without a habit it waves back. push:N pushes the stone N times once everybody is there. drop loses the connection for a
while and comes back, then pushes once more. quit ends its program right after it came, mute never waves, away never
enters, lost loses the connection and never comes back."""
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time

name, habits = sys.argv[1], sys.argv[2:]
folder = Path(os.environ["GREA_PLAYERS"])
own = open(folder / f"{os.environ['GREA_PLAYER']}.jsonl", "a", encoding="utf-8", buffering=1)
heard, seen, body, line = [], [], {}, None
AWAY = 1.5


def note(kind, **more):
    own.write(json.dumps(dict(at=time.time(), kind=kind, **more)) + "\n")


def main_player(kind, what=None):
    """Whether the player with the picture has written this."""
    file = folder / "main.jsonl"
    rows = [json.loads(text) for text in file.read_text(encoding="utf-8").split("\n")[:-1]] if file.exists() else []
    return any(row["kind"] == kind and row.get("name") == what for row in rows)


def until(test):
    while not test():
        time.sleep(0.02)


def send(**message):
    line.sendall((json.dumps(message) + "\n").encode())


def listen(source):
    try:
        for text in source.makefile(encoding="utf-8"):
            message = json.loads(text)
            if message["op"] == "people":
                seen[:] = message["names"]
                note("sees", names=message["names"])
            elif message["op"] == "you":
                body.update(x=message["x"], health=message["health"])
            elif message["op"] == "fell":
                note("fell", target=message["target"], owners=[message["owner"]])
            elif message["op"] == "waved" and message["name"] not in heard:
                heard.append(message["name"])
    except OSError:
        pass        # the connection was cut


def connect():
    global line
    host, port = json.loads(os.environ["MEADOW_READY"])["address"].split(":")
    line = socket.create_connection((host, int(port)))
    body.clear()
    threading.Thread(target=listen, args=(line,), daemon=True).start()
    send(op="enter", name=name)
    until(lambda: body)


def cut():
    note("state", values=body)
    note("away")
    line.shutdown(socket.SHUT_RDWR)
    line.close()


def push():
    before = body["x"]
    send(op="push")
    note("hit", target="stone-1")
    until(lambda: body["x"] != before)


if "away" in habits:
    until(lambda: main_player("left"))
    sys.exit()
connect()
note("here", **{"as": name})
if "quit" in habits:
    time.sleep(0.5)
    sys.exit(3)
if pushing := next((int(habit[5:]) for habit in habits if habit.startswith("push:")), 0):
    until(lambda: len(seen) >= 2 or main_player("left"))
    for _ in range(pushing):
        push()
if "lost" in habits or "drop" in habits:
    cut()
if "drop" in habits:
    time.sleep(AWAY)
    connect()
    note("back")
    note("state", values=body)
    push()
if not {"lost", "mute"} & set(habits) and not pushing:
    until(lambda: main_player("did", "waved") or "Mia" in heard or main_player("left"))
    send(op="wave")
    note("did", name="waved")
until(lambda: main_player("left"))
note("left")
if "lost" not in habits:
    send(op="leave")
