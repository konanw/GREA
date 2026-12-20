"""Battle simulation: what a project declares, the record of one battle, and the result of many."""

from .qa_smoke import SCHEMA, SHA256, closed

SPEC, RECORD, RESULT, REPLAY = "grea-battle-spec/1", "grea-battle-record/1", "grea-battle-simulation/1", "grea-battle-replay/1"
SPEC_FILE, RECORD_FILE, RESULT_FILE = "battle-spec.schema.json", "battle-record.schema.json", "battle-simulation.schema.json"
OUTCOMES = ("running", "win", "loss", "timeout", "error")

_TEXT = {"type": "string", "minLength": 1}
_MAYBE = {"type": ["string", "null"]}
_COUNT = {"type": "integer", "minimum": 0}
_WORD = {"type": "string", "pattern": "^[0-9a-f]{16}$"}
_NAME = {"type": "string", "pattern": r"^[^\s/\\][^/\\]{0,63}$"}
_AMOUNTS = {"type": "object", "additionalProperties": {"type": "integer"}}
_MEANS = {"type": "object", "additionalProperties": {"type": "number"}}
_RATE = {"type": "number", "minimum": 0, "maximum": 1}

SPEC_DOCUMENT = {
    "$schema": SCHEMA, "title": SPEC,
    **closed(
        ["contract", "game", "sources", "config", "profiles", "levels"], contract={"const": SPEC},
        # Full name of the class that implements Grea.Game.Battle.IBattleGame, e.g. MyGame.Battle.Rules.
        game={"type": "string", "pattern": r"^[A-Za-z_][\w.+]*$"},
        # Files and folders of the project with the battle code. It is compiled without Unity.
        sources={"type": "array", "items": _TEXT, "minItems": 1, "uniqueItems": True},
        # The texts handed to the class, by name: the files the game itself reads.
        config={"type": "object", "minProperties": 1, "additionalProperties": _TEXT},
        # Named states of an account, in the form the game defines: heroes, equipment, levels.
        profiles={"type": "object", "minProperties": 1, "propertyNames": _NAME, "additionalProperties": {"type": "object"}},
        # In the order in which players meet them; the difficulty curve compares neighbours.
        levels={"oneOf": [{"type": "array", "items": _NAME, "minItems": 1, "uniqueItems": True},
                          closed(["first", "last"], first=_COUNT, last=_COUNT)]},
        battles={"type": "integer", "minimum": 1, "maximum": 1_000_000},
        # Battle time, not computing time. A battle that takes longer is a timeout.
        maxSeconds={"type": "integer", "minimum": 1, "maximum": 86_400},
        # A level whose win rate is this many points below (or above) the one before is pointed out.
        jumpPoints={"type": "integer", "minimum": 1, "maximum": 100},
    ),
}

# Written by Grea.Game.Battle.BattleRecord, in the game as well as in a simulation.
RECORD_DOCUMENT = {
    "$schema": SCHEMA, "title": RECORD,
    **closed(
        ["contract", "game", "config", "level", "seed", "account", "ticksPerSecond", "outcome", "ticks", "inputs", "gains", "costs", "facts", "events", "draws",
         "checkpoints", "log"],
        contract={"const": RECORD}, game=_TEXT, config={"type": "string"}, level={"type": "string"}, seed=_WORD, account={"type": "object"},
        ticksPerSecond={"type": "integer", "minimum": 1}, outcome={"enum": list(OUTCOMES)}, ticks=_COUNT,
        # [tick, command, argument]
        inputs={"type": "array", "items": {"type": "array", "prefixItems": [_COUNT, {"type": "string"}, {"type": "string"}], "minItems": 3, "maxItems": 3}},
        gains=_AMOUNTS, costs=_AMOUNTS, facts=_AMOUNTS, events=_COUNT,
        # How many numbers each random stream gave.
        draws=_AMOUNTS,
        # [tick, hash of every event so far], once per second and at the end.
        checkpoints={"type": "array", "items": {"type": "array", "prefixItems": [_COUNT, _WORD], "minItems": 2, "maxItems": 2}},
        # The first events as text: "<tick> <name> <values>".
        log={"type": "array", "items": {"type": "string"}}, error=_TEXT,
    ),
}

_SECONDS = closed(["mean", "p10", "median", "p90"], mean={"type": "number"}, p10={"type": "number"}, median={"type": "number"}, p90={"type": "number"})
RESULT_DOCUMENT = {
    "$schema": SCHEMA, "title": RESULT,
    **closed(
        ["contract", "verdict", "createdUtc", "game", "config", "codeSha256", "seed", "battlesPerCell", "maxSeconds", "jumpPoints", "reproducible", "cells", "jumps", "notes"],
        contract={"const": RESULT},
        # unstable: the same battle gave another result when repeated. errors: the battle code threw.
        verdict={"enum": ["ok", "errors", "unstable"]}, createdUtc=_TEXT, game=_TEXT, config=SHA256, codeSha256=SHA256, seed=_COUNT, battlesPerCell=_COUNT,
        maxSeconds=_COUNT, jumpPoints=_COUNT,
        reproducible=closed(["repeated", "different", "examples"], repeated=_COUNT, different=_COUNT, examples={"type": "array", "items": closed(
            ["profile", "level", "seed", "before", "after"], profile=_TEXT, level=_TEXT, seed=_WORD, before=_TEXT, after=_TEXT)}),
        cells={"type": "array", "minItems": 1, "items": closed(
            ["profile", "level", "battles", "wins", "losses", "timeouts", "errors", "winRate", "winRateRange", "seconds", "gains", "costs", "facts", "errorTexts", "seeds", "record"],
            profile=_TEXT, level=_TEXT, battles=_COUNT, wins=_COUNT, losses=_COUNT, timeouts=_COUNT, errors=_COUNT,
            winRate=_RATE,
            # 95% confidence (Wilson): the true rate lies in here 19 times out of 20.
            winRateRange={"type": "array", "items": _RATE, "minItems": 2, "maxItems": 2}, seconds=_SECONDS,
            # Mean per battle, lost ones included.
            gains=_MEANS, costs=_MEANS, facts=_MEANS, errorTexts={"type": "array", "items": _TEXT},
            seeds={"type": "object", "additionalProperties": {"type": "array", "items": _WORD}},
            # One battle that was lost or broke, for battle-replay.
            record=_MAYBE)},
        jumps={"type": "array", "items": closed(["profile", "kind", "before", "level", "after", "winRates"], profile=_TEXT,
            # spike, dip: only this level is harder or easier than both neighbours. harder, easier: the levels after it stay so.
            kind={"enum": ["spike", "dip", "harder", "easier"]}, before=_TEXT, level=_TEXT, after=_MAYBE,
            # Of before, level and, for a spike or dip, after.
            winRates={"type": "array", "items": _RATE, "minItems": 2, "maxItems": 3})},
        notes={"type": "array", "items": _TEXT},
    ),
}


def documents():
    return {SPEC_FILE: SPEC_DOCUMENT, RECORD_FILE: RECORD_DOCUMENT, RESULT_FILE: RESULT_DOCUMENT}
