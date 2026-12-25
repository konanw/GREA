"""A player without a picture: a small client of the meadow that waves back.

usage: guest.py NAME [quit | mute | away]
quit: its program ends right after it came. mute: it never waves. away: it never enters."""
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time

name, habit = sys.argv[1], (sys.argv[2:] or [""])[0]
folder = Path(os.environ["GREA_PLAYERS"])
heard = []      # who waved
own = open(folder / f"{os.environ['GREA_PLAYER']}.jsonl", "a", encoding="utf-8", buffering=1)


def note(kind, **more):
    own.write(json.dumps(dict(at=time.time(), kind=kind, **more)) + "\n")


def main_player(kind, what=None):
    """Whether the player with the picture has written this."""
    file = folder / "main.jsonl"
    rows = [json.loads(line) for line in file.read_text(encoding="utf-8").split("\n")[:-1]] if file.exists() else []
    return any(row["kind"] == kind and row.get("name") == what for row in rows)


def until(test):
    while not test():
        time.sleep(0.05)


if habit == "away":
    until(lambda: main_player("left"))
    sys.exit()
host, port = json.loads(os.environ["MEADOW_READY"])["address"].split(":")
line = socket.create_connection((host, int(port)))


def send(**message):
    line.sendall((json.dumps(message) + "\n").encode())


def listen():
    for text in line.makefile(encoding="utf-8"):
        message = json.loads(text)
        if message["op"] == "people":
            note("sees", names=message["names"])
        elif message["name"] not in heard:
            heard.append(message["name"])


send(op="enter", name=name)
note("here", **{"as": name})
threading.Thread(target=listen, daemon=True).start()
if habit == "quit":
    time.sleep(0.5)
    sys.exit(3)
until(lambda: main_player("did", "waved") or "Mia" in heard or main_player("left"))
if habit != "mute":
    send(op="wave")
    note("did", name="waved")
until(lambda: main_player("left"))
note("left")
