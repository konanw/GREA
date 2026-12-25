"""What people decided about failed test cases: a project file that grows from run to run."""

from .qa_smoke import closed

CONTRACT = "grea-qa-conclusions/1"
FILENAME = "qa-conclusions.schema.json"

# defect: the game is wrong. false-alarm: the game was right and the test was not reliable.
# outdated: the game was changed on purpose and the test still expects the old behaviour.
CONCLUSIONS = ("defect", "false-alarm", "outdated")

_TEXT = {"type": "string", "minLength": 1, "maxLength": 4000}
ENTRY = closed(
    ["case", "failedAt", "conclusion", "reason", "concludedUtc"],
    case=_TEXT, conclusion={"enum": list(CONCLUSIONS)}, reason=_TEXT,
    # When the failed run of the case ended (seconds since 1970). Together with the case it names one failure.
    failedAt={"type": "number", "exclusiveMinimum": 0},
    concludedUtc={"type": "string", "format": "date-time"},
    signature={"type": ["string", "null"]}, failure={"type": ["string", "null"]},
)
DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    **closed(["contract", "entries"], contract={"const": CONTRACT},
             entries={"type": "array", "items": ENTRY, "maxItems": 100000}),
}


def documents():
    return {FILENAME: DOCUMENT}
