"""Settings of the style check: which files belong together, and what the project does not want to see in them."""

CONTRACT = "grea-style-check/1"
FILENAME = "style-check.schema.json"

# Every rule, in the order of the report.
RULES = ("file-name", "long-file", "long-function", "long-line", "crowded-line", "forbidden-text", "forbidden-use")

_TEXT = {"type": "string", "minLength": 1}
_TEXTS = {"type": "array", "items": _TEXT, "minItems": 1}
_LIMIT = {"type": "integer", "minimum": 1}

CONFIG = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    "type": "object", "additionalProperties": False, "required": ["contract", "groups"],
    "properties": {
        "contract": {"const": CONTRACT},
        # Folder all paths start from, relative to this file. Default: the folder of this file.
        "root": _TEXT,
        # In every pattern of files * also crosses folders.
        "groups": {"type": "array", "minItems": 1, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "files"],
            "properties": {
                "id": _TEXT, "files": _TEXTS,
                # Generated and third-party files.
                "exclude": _TEXTS,
                # Files of tests: only file names, long lines and crowded lines are looked at.
                "tests": _TEXTS,
                "maxLine": _LIMIT, "maxFile": _LIMIT,
                # Lines from the head of a function to its end; C#, Go and Python.
                "maxFunction": _LIMIT,
                # C#, Go and Python.
                "oneStatementPerLine": {"type": "boolean"},
                # Regular expressions for paths that should not be there, such as temporary programs.
                "forbiddenNames": _TEXTS,
                "forbiddenText": {"type": "array", "minItems": 1, "items": {
                    "type": "object", "additionalProperties": False, "required": ["pattern", "reason"],
                    "properties": {
                        "pattern": _TEXT, "reason": _TEXT,
                        # strings: only inside string literals. code: only outside of strings and comments.
                        "where": {"enum": ["strings", "code", "all"], "default": "all"},
                        "exclude": _TEXTS,
                    }}},
                # Which part may not use which other part. The pattern is compared with what a file imports or names in "using".
                "forbiddenUse": {"type": "array", "minItems": 1, "items": {
                    "type": "object", "additionalProperties": False, "required": ["files", "pattern", "reason"],
                    "properties": {"files": _TEXTS, "pattern": _TEXT, "reason": _TEXT}}},
                # Problems that were there before, by rule. More than this fails; the report says when a number can go down.
                "allowed": {"type": "object", "additionalProperties": False, "properties": {rule: {"type": "integer", "minimum": 0} for rule in RULES}},
            },
        }},
    },
}


def documents():
    return {FILENAME: CONFIG}
