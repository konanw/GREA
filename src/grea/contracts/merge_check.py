"""Settings of the merge check: accepted findings, and generated files with the command that makes them."""

CONTRACT = "grea-merge-check/1"
FILENAME = "merge-check.schema.json"

# Every rule, in the order of the report.
RULES = ("conflict", "duplicate-field", "duplicate-id", "broken-structure", "missing-object", "torn-override",
         "duplicate-override", "stale-override", "broken-meta", "duplicate-guid", "meta-without-asset", "asset-without-meta",
         "generated-differs", "generator-failed")

_TEXT = {"type": "string", "minLength": 1}
_TEXTS = {"type": "array", "items": _TEXT, "minItems": 1}

CONFIG = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    "type": "object", "additionalProperties": False, "required": ["contract"],
    "properties": {
        "contract": {"const": CONTRACT},
        # Findings that were looked at and are right. * also crosses folders; paths are relative to the Unity project.
        "ignore": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["files", "reason"],
            "properties": {"files": _TEXTS, "rules": {"type": "array", "items": {"enum": list(RULES)}, "minItems": 1}, "reason": _TEXT},
        }},
        # Folder that the paths of "generated" start from, relative to this file. Default: the folder of this file.
        "root": _TEXT,
        "generated": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "files", "inputs", "command"],
            "properties": {
                "id": _TEXT,
                # Globs below root; ** crosses folders. The generated files that are kept in version control.
                "files": _TEXTS,
                # Everything the command reads, its own scripts included. Only these files are copied for the run.
                "inputs": _TEXTS,
                # Program and arguments, no shell. It runs in a temporary copy laid out like root and writes there.
                "command": _TEXTS,
                "timeoutSeconds": {"type": "integer", "minimum": 1, "maximum": 7200, "default": 600},
            },
        }},
    },
}


def documents():
    return {FILENAME: CONFIG}
