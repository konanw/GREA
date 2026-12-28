"""Tells the test what the server decided, from the server's own database."""
import json
import os
from pathlib import Path
import sqlite3
import sys

with sqlite3.connect(Path(sys.argv[1]) / "meadow.db") as base:
    rows = base.execute("select at, json from facts order by at").fetchall()
with open(Path(os.environ["GREA_PLAYERS"]) / "server.jsonl", "a", encoding="utf-8") as out:
    for at, row in rows:
        out.write(json.dumps(dict(at=at, **json.loads(row))) + "\n")
