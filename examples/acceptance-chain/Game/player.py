#!/usr/bin/env python3
"""A market stall without a picture: it buys what the scenario names and keeps its save like a game does."""
import json
import os
from pathlib import Path
import time

scene = json.loads(Path(os.environ["STALL_SCENE"]).read_text(encoding="utf-8"))
prices = dict(line.split("=") for line in Path(__file__).with_name("prices.txt").read_text(encoding="utf-8").splitlines())
place = Path(os.environ["CFFIXED_USER_HOME"]) / "save.json"
save = json.loads(place.read_text(encoding="utf-8")) if place.is_file() else {"coins": 60, "goods": []}
time.sleep(float(os.environ.get("STALL_SECONDS", 0)))
for name in scene["buy"]:
    price = int(prices[name])
    if price > save["coins"]:
        print(f"failed: {name} costs {price}, only {save['coins']} coins left", flush=True)
        raise SystemExit(3)
    save["coins"] -= price
    save["goods"].append(name)
place.write_text(json.dumps(save), encoding="utf-8")
print("scene done", flush=True)
