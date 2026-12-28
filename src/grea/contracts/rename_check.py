"""Settings of the rename check: names that were replaced, and the places whose text a player can see."""

CONTRACT = "grea-rename-check/1"
FILENAME = "rename-check.schema.json"

_TEXT = {"type": "string", "minLength": 1}
_TEXTS = {"type": "array", "items": _TEXT, "minItems": 1}

CONFIG = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    "type": "object", "additionalProperties": False, "required": ["contract", "places"],
    "properties": {
        "contract": {"const": CONTRACT},
        # Folder all paths start from, relative to this file. Default: the folder of this file.
        "root": _TEXT,
        # Old name: new name. An old name inside a new one, such as "guild" in "guild hall", is not reported there.
        "renamed": {"type": "object", "additionalProperties": _TEXT},
        # Names that must not appear at all, for example those of another game.
        "banned": _TEXTS,
        # In every pattern of files * also crosses folders.
        "places": {"type": "array", "minItems": 1, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "files"],
            "properties": {
                "id": _TEXT, "files": _TEXTS, "exclude": _TEXTS,
                # Default by the file's ending: json; unity for .prefab, .unity and .asset; code for .cs, .go and .py; otherwise text.
                "kind": {"enum": ["json", "unity", "code", "text"]},
                # json: names of the fields to look at, default all. unity: default m_text and m_Text.
                "fields": _TEXTS,
            },
        }},
        "accepted": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["files", "names", "reason"],
            "properties": {"files": _TEXTS, "fields": _TEXTS, "names": _TEXTS, "reason": _TEXT},
        }},
    },
    "anyOf": [{"required": ["renamed"]}, {"required": ["banned"]}],
}


def documents():
    return {FILENAME: CONFIG}
