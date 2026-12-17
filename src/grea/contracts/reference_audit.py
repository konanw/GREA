"""Request for a static check of identifiers against the tables that define them."""

CONTRACT = "grea-reference-audit/1"
FILENAME = "reference-audit.schema.json"

_TEXT = {"type": "string", "minLength": 1}
_TEXTS = {"type": "array", "items": _TEXT, "minItems": 1, "uniqueItems": True}


def _source(required=(), **extra):
    """Files and one way to read identifiers from them."""
    return {
        "type": "object", "additionalProperties": False, "required": ["id", "files", *required],
        "properties": {
            "id": _TEXT,
            # Globs below root, or absolute ones; ** crosses folders.
            "files": _TEXTS,
            # A regular expression in multiline mode. Group "value" (or the first group) is the identifier, "name" an optional label.
            "pattern": _TEXT,
            # Every value of the fields whose whole name matches this expression, at any depth of a JSON file; lists count per item.
            "jsonField": _TEXT,
            # The keys of the top-level JSON object.
            "jsonKeys": {"const": True},
            # Identifiers that are not references, such as 0 for "none".
            "ignore": _TEXTS,
            **extra,
        },
        "oneOf": [{"required": ["pattern"]}, {"required": ["jsonField"]}, {"required": ["jsonKeys"]}],
    }


REQUEST = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    "type": "object", "additionalProperties": False, "required": ["contract", "root", "definitions", "uses"],
    "properties": {
        "contract": {"const": CONTRACT},
        # Relative to the request file.
        "root": _TEXT,
        "definitions": {"type": "array", "minItems": 1, "items": _source(reportUnused={"type": "boolean", "default": False})},
        "uses": {"type": "array", "minItems": 1, "items": _source(["definedIn"], definedIn=_TEXTS)},
    },
}


def documents():
    return {FILENAME: REQUEST}
