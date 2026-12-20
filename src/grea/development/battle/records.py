"""The battles a Player recorded during a test run: BattleRecords.Save of com.grea.framework writes them."""

import json

from grea.contracts.battle import OUTCOMES, RECORD

VARIABLE = "GREA_BATTLE_RECORDS"
LISTED = 20


def collect(folder):
    """How many battles were recorded, and those that were not won with what it takes to repeat them. None without records."""
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    if not files:
        return None
    won, rest, unreadable = 0, [], 0
    for path in files:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record["contract"] != RECORD or record["outcome"] not in OUTCOMES:
                raise ValueError(path.name)
            row = dict(file=f"{folder.name}/{path.name}", game=record["game"], level=record["level"], seed=record["seed"], outcome=record["outcome"],
                       seconds=round(record["ticks"] / record["ticksPerSecond"], 2), config=record["config"])
            if error := record.get("error"):
                row["error"] = str(error)[:300]
        except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
            unreadable += 1
            continue
        if row["outcome"] == "win":
            won += 1
        else:
            rest.append(row)
    return dict(recorded=len(files), won=won, notWon=rest[:LISTED], notWonCount=len(rest), **(dict(unreadable=unreadable) if unreadable else {}))
