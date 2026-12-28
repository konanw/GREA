"""Pairs to look at next to each other: a reference and our own picture or recording of the same moment."""

CONTRACT = "grea-side-by-side/1"
FILENAME = "side-by-side.schema.json"

_TEXT = {"type": "string", "minLength": 1}
_SIDE = {
    "type": "object", "additionalProperties": False, "required": ["file"],
    "properties": {
        # Relative to the plan.
        "file": _TEXT,
        # Recordings only: second in which the event begins. Both sides start there, so equal columns are equal times.
        "at": {"type": "number", "minimum": 0},
        # left, top, right, bottom in source pixels
        "crop": {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 4, "maxItems": 4},
    },
}

PLAN = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    "type": "object", "additionalProperties": False, "required": ["contract", "pairs"],
    "properties": {
        "contract": {"const": CONTRACT},
        "names": {"type": "array", "items": _TEXT, "minItems": 2, "maxItems": 2},
        "pairs": {"type": "array", "minItems": 1, "maxItems": 400, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "title", "reference", "candidate"],
            "properties": {
                "id": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"},
                "title": _TEXT,
                # What to look at, or what the state is.
                "note": _TEXT,
                "reference": _SIDE, "candidate": _SIDE,
                "seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 120, "default": 2},
                "frames": {"type": "integer", "minimum": 2, "maximum": 24, "default": 8},
            },
        }},
    },
}


def documents():
    return {FILENAME: PLAN}
