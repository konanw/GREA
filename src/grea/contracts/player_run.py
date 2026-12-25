"""What a run of players without anybody in front of them reports.

The Go framework writes report.json (tools/server-go/framework/players/report.go); the command adds the machine.
"""

CONTRACT = "grea-player-run"
FILENAME = "player-run.schema.json"

_COUNT = {"type": "integer", "minimum": 0}
_NUMBER = {"type": "number", "minimum": 0}
_TEXT = {"type": "string", "minLength": 1}


def _object(properties, optional=()):
    return {"type": "object", "additionalProperties": False, "properties": properties, "required": [n for n in properties if n not in optional]}


# A tenth of the players, half of them and nine tenths.
_SPREAD = _object({"low": _NUMBER, "middle": _NUMBER, "high": _NUMBER})

RUN = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    **_object({
        "contract": {"const": CONTRACT},
        "schemaVersion": {"const": 1},
        "kind": {"enum": ["live"]},
        # What the numbers do not say, in the words of the game's behaviour.
        "note": _TEXT,
        "seed": _COUNT,
        "players": {"type": "integer", "minimum": 1},
        "ended": _COUNT,
        "seconds": _NUMBER,
        "speed": {"type": "number", "exclusiveMinimum": 0},
        "steps": {"type": "array", "items": _object({
            "name": _TEXT, "reached": _COUNT, "stopped": _COUNT,
            # Attempts of each kind and minutes online when the step was reached.
            "did": {"type": "object", "additionalProperties": _SPREAD}, "minutes": _SPREAD,
        })},
        "refused": {"type": "array", "items": _object({"what": _TEXT, "code": _TEXT, "count": _COUNT})},
        "errors": {"type": "array", "items": _object({"text": _TEXT, "count": _COUNT})},
        "drops": _COUNT, "rejoins": _COUNT, "rejoinMs": _SPREAD, "requests": _COUNT, "slowestMs": _NUMBER,
        "samples": {"type": "array", "items": _object({
            "seconds": _NUMBER, "joined": _COUNT, "online": _COUNT, "acts": _COUNT, "requests": _COUNT,
            "middleMs": _NUMBER, "highMs": _NUMBER, "rejoins": _COUNT, "errors": _COUNT,
        })},
        "machine": _object({
            "system": _TEXT, "processors": {"type": "integer", "minimum": 1},
            # Work waiting for a processor, one line for each measurement; absent where the system does not tell.
            "load": {"type": "array", "items": _object({
                "seconds": _NUMBER, "machine": _NUMBER,
                # Processor share of the server in percent of one processor, and its memory.
                "serverPercent": _NUMBER, "serverMegabytes": _NUMBER,
            }, optional=("machine", "serverPercent", "serverMegabytes"))},
        }),
    }, optional=("note", "machine")),
}


def documents():
    return {FILENAME: RUN}
