"""Report of an executable workflow: one format for every flow, its steps and what is left to do."""

from .qa_smoke import closed

REPORT = "grea-flow-report/1"
STATE = "grea-flow-state/1"
FILENAME = "flow-report.schema.json"

# The command's exit code states only whether the flow's main product is complete.
EXIT = {"ok": 0, "partial": 1, "error": 2, "blocked": 3}
STATUS = {"enum": list(EXIT)}

_TEXT = {"type": "string"}
_COMMAND = {"type": "array", "items": _TEXT}
_COUNT = {"type": "integer", "minimum": 0}
_ISSUE = closed(["code", "message"], code=_TEXT, message=_TEXT, count=_COUNT, details={}, command=_COMMAND)

DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": REPORT,
    **closed(
        ["contract", "flow", "status", "greaVersion", "run", "product", "inferred", "steps", "followUps", "notVerified", "next"],
        contract={"const": REPORT}, flow=_TEXT, status=STATUS, greaVersion=_TEXT, run=_TEXT,
        dryRun={"type": "boolean"},
        # `complete` is true only when the flow's final product exists and passed the flow's own checks.
        product=closed(["complete", "path"], complete={"type": "boolean"}, path={"type": ["string", "null"]},
                       facts={"type": "object"}),
        # Values the flow filled in for the user. `assumed` ones rest on incomplete evidence.
        inferred={"type": "array", "items": closed(
            ["name", "value", "basis"], name=_TEXT, value={}, basis={"enum": ["declared", "evidence", "assumed", "installed"]},
            evidence={"type": "array", "items": _TEXT})},
        steps={"type": "array", "items": closed(
            ["id", "status", "attempts", "command"], id=_TEXT,
            status={"enum": [*EXIT, "planned", "running", "interrupted"]}, attempts=_COUNT, command=_COMMAND,
            seconds={"type": "number", "minimum": 0}, startedUtc=_TEXT, directory=_TEXT,
            inputs={"type": "object"}, outputs={"type": "object"}, failures={"type": "array", "items": _ISSUE})},
        # Work that remains after a completed product, for example resources the source package never contained.
        followUps={"type": "array", "items": _ISSUE},
        notVerified={"type": "array", "items": _TEXT},
        reason=_ISSUE,
        # The command that continues from here, or null when the flow has nothing left to run.
        next={"oneOf": [{"type": "null"}, _COMMAND]},
    ),
}


def documents():
    return {FILENAME: DOCUMENT}
