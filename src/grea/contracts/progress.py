"""How far players get and how long it takes: the export of a server, the targets, and the report that compares them."""

from .server_release import closed

EXPORT = "grea-progress/1"
PLAN = "grea-progress-plan/1"
REPORT = "grea-progress-report/1"

_MINUTES = {"type": "number", "minimum": 0}
_STEP = {"type": "integer", "minimum": 1}
_TEXT = {"type": "string", "minLength": 1}
_SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema"}

# First line of an export; the others are one player each. Closed on purpose: a line that holds anything else, such as a
# name or an account, is refused.
EXPORT_HEAD = closed("all", contract={"const": EXPORT}, step=_TEXT, idleMinutes=_MINUTES, players={"type": "integer", "minimum": 0}, skipped={"type": "integer", "minimum": 0})
EXPORT_LINE = closed("all", id={"type": "string", "pattern": "^[0-9a-f]{16}$"},
                     steps={"type": "array", "items": closed("all", step=_STEP, played=_MINUTES, elapsed=_MINUTES)}, played=_MINUTES, elapsed=_MINUTES, quiet=_MINUTES)

PLAN_DOCUMENT = {
    **_SCHEMA, "title": PLAN,
    **closed(
        "all",
        contract={"const": PLAN},
        # played: only time with something going on; elapsed: by the clock since the player was created.
        measure={"enum": ["played", "elapsed"]},
        # Minutes from the start of the game to the step, as the game is meant to be. Both rise from step to step.
        steps={"type": "array", "minItems": 1, "items": closed("all", step=_STEP, name=_TEXT, minutes={"type": "number", "exclusiveMinimum": 0})},
        # From when a difference is worth a look. The project decides; there are no defaults.
        limits=closed("all", ratio={"type": "number", "exclusiveMinimum": 1}, stopShare={"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                      quietMinutes={"type": "number", "exclusiveMinimum": 0}, minPlayers={"type": "integer", "minimum": 1}),
    ),
}

FINDINGS = ("slow", "fast", "stops", "simulation")
_PACE = closed(
    "all",
    # Players at the beginning of the stretch, who passed it, who fell silent in it, and who are still in it.
    began={"type": "integer"}, passed={"type": "integer"}, stopped={"type": "integer"}, going={"type": "integer"},
    # Half of the players need at most this long for the stretch; null when fewer than half got through as far as one can see,
    # and then atLeast says how long is certain.
    minutes={"type": ["number", "null"]}, atLeast={"type": ["number", "null"]},
    # The same from the start of the game.
    total={"type": ["number", "null"]},
)
REPORT_DOCUMENT = {
    **_SCHEMA, "title": REPORT,
    **closed(
        "all",
        contract={"const": REPORT},
        # clear: every stretch was judged and none stands out; incomplete: none stands out, but some had too few players.
        verdict={"enum": ["findings", "clear", "incomplete"]},
        measure={"enum": ["played", "elapsed"]},
        limits=PLAN_DOCUMENT["properties"]["limits"],
        data=closed("all", players={"type": "integer"}, skipped={"type": "integer"}, idleMinutes=_MINUTES),
        simulation={"anyOf": [{"type": "null"}, closed("all", players={"type": "integer"}, skipped={"type": "integer"}, idleMinutes=_MINUTES)]},
        stretches={"type": "array", "items": closed(
            "all", step=_STEP, name=_TEXT, target=closed("all", minutes=_MINUTES, total=_MINUTES), real=_PACE, simulated={"anyOf": [{"type": "null"}, _PACE]},
            judged={"type": "boolean"},
            findings={"type": "array", "items": closed("all", kind={"enum": list(FINDINGS)}, message=_TEXT)})},
        notes={"type": "array", "items": _TEXT},
    ),
}


def documents():
    export = {**_SCHEMA, "title": EXPORT, "description": "One line of an export; the first is the head.", "anyOf": [EXPORT_HEAD, EXPORT_LINE]}
    return {"progress-export.schema.json": export, "progress-plan.schema.json": PLAN_DOCUMENT, "progress-report.schema.json": REPORT_DOCUMENT}
