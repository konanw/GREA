"""Settings of the merge gate: the project's own checks, and the branch that only moves when all of them pass."""

CONTRACT = "grea-merge-gate/1"
FILENAME = "merge-gate.schema.json"

_TEXT = {"type": "string", "minLength": 1}
_TEXTS = {"type": "array", "items": _TEXT, "minItems": 1}

CONFIG = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    "type": "object", "additionalProperties": False, "required": ["contract", "branch", "checks"],
    "properties": {
        "contract": {"const": CONTRACT},
        # Local branch that others build on. It is only ever moved forward, and never while it is checked out.
        "branch": _TEXT,
        "parallel": {"type": "integer", "minimum": 1, "maximum": 16, "default": 4},
        "checks": {"type": "array", "minItems": 1, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "command"],
            "properties": {
                "id": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"},
                # Program and arguments, no shell.
                "command": _TEXTS,
                # Working folder below the root of the working tree.
                "folder": _TEXT,
                "timeoutSeconds": {"type": "integer", "minimum": 1, "maximum": 14400, "default": 900},
                # For tools that end with exit code 0 although they found something: regular expressions for their output.
                "mustSay": _TEXTS,
                "mustNotSay": _TEXTS,
            },
        }},
    },
}


def documents():
    return {FILENAME: CONFIG}
