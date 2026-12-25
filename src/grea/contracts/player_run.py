"""What a run of players without anybody in front of them reports, and two such reports side by side.

The Go framework writes report.json (tools/server-go/framework/players/report.go); the command adds the machine.
"""

CONTRACT = "grea-player-run"
FILENAME = "player-run.schema.json"
COMPARISON = "grea-player-comparison"
COMPARISON_FILENAME = "player-comparison.schema.json"

_COUNT = {"type": "integer", "minimum": 0}
_NUMBER = {"type": "number", "minimum": 0}
_TEXT = {"type": "string", "minLength": 1}


def _object(properties, optional=()):
    return {"type": "object", "additionalProperties": False, "properties": properties, "required": [n for n in properties if n not in optional]}


# A tenth of the players, half of them and nine tenths.
_SPREAD = _object({"low": _NUMBER, "middle": _NUMBER, "high": _NUMBER})
_DID = {"type": "object", "additionalProperties": _SPREAD}
_MACHINE = _object({
    "system": _TEXT, "processors": {"type": "integer", "minimum": 1},
    # How long the run really took.
    "seconds": _NUMBER,
    # Work waiting for a processor, one line for each measurement; absent where the system does not tell.
    "load": {"type": "array", "items": _object({
        "seconds": _NUMBER, "machine": _NUMBER,
        # Processor share of the server in percent of one processor, and its memory.
        "serverPercent": _NUMBER, "serverMegabytes": _NUMBER,
    }, optional=("machine", "serverPercent", "serverMegabytes"))},
})
# live: connected to a running server; fast: the server's rules in virtual time; recorded: real players, written by another tool.
_KIND = {"enum": ["live", "fast", "recorded"]}

RUN = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    **_object({
        "contract": {"const": CONTRACT},
        "schemaVersion": {"const": 1},
        "kind": _KIND,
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
            "did": _DID, "minutes": _SPREAD,
            # The same from the step before: what this step alone took.
            "own": _object({"did": _DID, "minutes": _SPREAD}),
        })},
        "refused": {"type": "array", "items": _object({"what": _TEXT, "code": _TEXT, "count": _COUNT})},
        "errors": {"type": "array", "items": _object({"text": _TEXT, "count": _COUNT})},
        "drops": _COUNT, "rejoins": _COUNT, "rejoinMs": _SPREAD, "requests": _COUNT, "slowestMs": _NUMBER,
        "samples": {"type": "array", "items": _object({
            "seconds": _NUMBER, "joined": _COUNT, "online": _COUNT, "acts": _COUNT, "requests": _COUNT,
            "middleMs": _NUMBER, "highMs": _NUMBER, "rejoins": _COUNT, "errors": _COUNT,
        })},
        "machine": _MACHINE,
    }, optional=("note", "machine")),
}

_TWO = {"type": "array", "minItems": 2, "maxItems": 2}
_WAY = {"enum": [-1, 1]}

SIDE_BY_SIDE = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": COMPARISON,
    **_object({
        "contract": {"const": COMPARISON},
        "schemaVersion": {"const": 1},
        # A change is one of at least this share.
        "share": _NUMBER,
        # The earlier version first.
        "sides": {**_TWO, "items": _object({
            "name": _TEXT, "kind": _KIND, "players": {"type": "integer", "minimum": 1}, "seconds": _NUMBER, "speed": _NUMBER, "seed": _COUNT,
            "refused": _COUNT, "errors": _COUNT, "requests": _COUNT, "note": _TEXT, "machine": _MACHINE, "middleMs": _NUMBER, "highMs": _NUMBER,
        }, optional=("note", "machine", "middleMs", "highMs"))},
        "steps": {"type": "array", "items": _object({
            "name": _TEXT, "reached": {**_TWO, "items": _COUNT},
            "did": {"type": "object", "additionalProperties": {**_TWO, "items": _SPREAD}}, "minutes": {**_TWO, "items": _SPREAD},
            "changes": {"type": "array", "items": _object({"what": {"enum": ["reached", "attempts", "minutes"]}, "kind": {"type": "string"}, "direction": _WAY})},
        })},
        # Names of the steps with a change.
        "changed": {"type": "array", "items": _TEXT},
    }),
}


def documents():
    return {FILENAME: RUN, COMPARISON_FILENAME: SIDE_BY_SIDE}
