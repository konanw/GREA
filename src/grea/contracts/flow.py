"""Report of an executable workflow: one format for every flow, its steps and what is left to do."""

from .qa_smoke import closed

REPORT = "grea-flow-report/1"
STATE = "grea-flow-state/1"
PROGRESS = "grea-flow-status/1"
FILENAME = "flow-report.schema.json"
PROGRESS_FILENAME = "flow-status.schema.json"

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
        # `files` names the product's other files by role, for example the archive of a report folder.
        product=closed(["complete", "path"], complete={"type": "boolean"}, path={"type": ["string", "null"]},
                       facts={"type": "object"}, files={"type": "object", "additionalProperties": _TEXT}),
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

_OPTIONAL_TEXT = {"type": ["string", "null"]}
PROGRESS_DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": PROGRESS,
    **closed(
        ["contract", "flow", "run", "greaVersion", "state", "product", "step", "steps", "process", "updatedUtc", "report",
         "log", "next"],
        contract={"const": PROGRESS}, flow=_TEXT, run=_TEXT, greaVersion=_TEXT,
        # `running` only while the recorded process really exists; the other values are the result of the last run.
        state={"enum": ["running", "interrupted", *EXIT]},
        product=closed(["complete", "path"], complete={"type": "boolean"}, path=_OPTIONAL_TEXT),
        # The step that is running now. `lastWriteUtc` shows that a long step still produces output.
        step={"oneOf": [{"type": "null"}, closed(
            ["id", "number", "total", "attempt", "seconds"], id=_TEXT, number=_COUNT, total=_COUNT, attempt=_COUNT,
            seconds={"type": "number", "minimum": 0}, startedUtc=_TEXT, lastWriteUtc=_TEXT, directory=_TEXT)]},
        steps={"type": "array", "items": closed(
            ["id", "status", "attempts", "seconds"], id=_TEXT, status={"enum": [*EXIT, "planned", "running", "interrupted"]},
            attempts=_COUNT, seconds={"type": "number", "minimum": 0})},
        # `independent` false: on Windows the calling program may still end the run together with itself.
        # `leftover`: the run has ended abnormally, but a program of its last step is still there.
        process={"oneOf": [{"type": "null"}, closed(
            ["pid", "alive", "detached", "independent", "startedUtc"], pid=_COUNT, alive={"type": "boolean"},
            detached={"type": "boolean"}, independent={"type": "boolean"}, startedUtc=_TEXT, leftover={"type": "boolean"})]},
        updatedUtc=_OPTIONAL_TEXT, reason=_ISSUE, report=_OPTIONAL_TEXT, log=_OPTIONAL_TEXT,
        next={"oneOf": [{"type": "null"}, _COMMAND]},
    ),
}


def documents():
    return {FILENAME: DOCUMENT, PROGRESS_FILENAME: PROGRESS_DOCUMENT}
