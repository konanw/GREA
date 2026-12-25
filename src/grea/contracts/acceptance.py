"""Settings of an acceptance chain: what a project runs one after the other, from the merge to the finished acceptance."""

from .merge_gate import CONFIG as GATE

CONTRACT = "grea-acceptance-chain/1"
STEP_CONTRACT = "grea-acceptance-step/1"
FILENAME = "acceptance-chain.schema.json"
REPORT_STEP = "report"  # added by the chain itself after its suites

_TEXT = {"type": "string", "minLength": 1}
_TEXTS = {"type": "array", "items": _TEXT, "minItems": 1}
_CHECK = GATE["properties"]["checks"]["items"]["properties"]


def _step(required, **properties):
    return {
        "type": "object", "additionalProperties": False, "required": ["id", *required],
        "properties": {
            "id": {**_CHECK["id"], "not": {"const": REPORT_STEP}},
            # What happens after this step failed: "stop" leaves the later steps out, "go-on" runs them all the same.
            # Default: "go-on" for a suite, "stop" for everything else.
            "onFailure": {"enum": ["stop", "go-on"]},
            **properties,
        },
    }


# Where a command leaves the result of its single tests. Without it the command counts as a whole.
RESULTS = {"oneOf": [
    {"type": "object", "additionalProperties": False, "required": ["nunit"], "properties": {"nunit": _TEXT}},
    {"type": "object", "additionalProperties": False, "required": ["junit"], "properties": {"junit": _TEXT}},
    # Regular expressions for the output of the command, each with a group named id; failed may name a group text as well.
    {"type": "object", "additionalProperties": False, "required": ["passed", "failed"], "properties": {"passed": _TEXT, "failed": _TEXT}},
]}

CONFIG = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    "type": "object", "additionalProperties": False, "required": ["contract", "steps"],
    "properties": {
        "contract": {"const": CONTRACT},
        # Files under version control, or not ignored, that the steps write themselves. * also matches folders below.
        # Any other change of the working tree counts as a failure of the step that made it.
        "generated": _TEXTS,
        # Every place is relative to the root of the working tree; mergeGate and suite may be absolute.
        "steps": {"type": "array", "minItems": 1, "items": {"oneOf": [
            # Settings for grea project merge-gate. --take goes to the first of these steps.
            _step(["mergeGate"], mergeGate=_TEXT, advance={"type": "boolean", "default": False}),
            # Program and arguments, no shell. {tree}, {output}, {commit} and {product} are filled in, in "env" too.
            # An argument that is exactly {segments} becomes the segments to run, or nothing for all of them.
            _step(["command"], command=_TEXTS, folder=_TEXT, mustSay=_CHECK["mustSay"], mustNotSay=_CHECK["mustNotSay"],
                  timeoutSeconds={"type": "integer", "minimum": 1, "maximum": 86400, "default": 3600},
                  env={"type": "object", "additionalProperties": {"type": "string"}},
                  # The segments of a whole run. With them a run that was killed repeats only what had not passed.
                  segments={**_TEXTS, "uniqueItems": True},
                  results=RESULTS,
                  # File or folder this step makes, for example the package that later steps test.
                  product=_TEXT),
            # Manifest of grea qa progression-suite. Its Player is replaced by the product of an earlier step.
            _step(["suite"], suite=_TEXT, tags={**_TEXTS, "uniqueItems": True}),
        ]}},
    },
}


def documents():
    return {FILENAME: CONFIG}
