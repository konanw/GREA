"""The index of a directory of exported assets: the user's configuration, and the record of what was taken from it."""

from .art_replacement import METHODS
from .qa_smoke import SCHEMA, SHA256, closed

CONFIG = "grea-asset-library/1"
SOURCES = "grea-asset-sources/1"
SOURCES_FILE = "asset-sources.json"
# What kind of file an entry is. ``other`` is everything that is not recognised.
KINDS = ("image", "sprite", "model", "animation", "clip", "prefab", "scene", "material", "shader", "controller", "audio", "video", "font", "text", "data", "spine", "other")

_TEXT = {"type": "string", "minLength": 1, "maxLength": 4096}
_PATTERNS = {"type": "array", "items": _TEXT, "minItems": 1, "maxItems": 1000}
_STRINGS = {"type": "array", "items": _TEXT}

# Who made it and on what terms. The required four are those of ``art_replacement``; a missing one is reported, not refused here.
PROVENANCE = closed([], method={"enum": list(METHODS)}, creator=_TEXT, license=_TEXT, licenseReference=_TEXT, tool=_TEXT, toolVersion=_TEXT, model=_TEXT,
                    promptReference=_TEXT, references=_STRINGS, restrictions=_STRINGS, sourceUrl=_TEXT)

CONFIG_DOCUMENT = {"$schema": SCHEMA, "title": CONFIG, **closed(
    ["contract"], contract={"const": CONFIG},
    # The first rule that fits gives the category. The patterns are regular expressions, searched in the path, the name, the package and the path in the original
    # project without regard to case.
    categories={"type": "array", "maxItems": 1000, "items": closed(
        ["category", "match"], category=_TEXT, match=_PATTERNS, notMatch=_PATTERNS,
        kinds={"type": "array", "items": {"enum": list(KINDS)}, "minItems": 1, "uniqueItems": True})},
    # Other words that mean the same, for example a word and how the files spell it.
    synonyms={"type": "object", "maxProperties": 20000, "additionalProperties": _PATTERNS},
    # The first rule that fits an asset gives its source and licence.
    sources={"type": "array", "maxItems": 1000, "items": closed(["match", "provenance"], match=_PATTERNS, provenance=PROVENANCE)})}

SOURCES_DOCUMENT = {"$schema": SCHEMA, "title": SOURCES, **closed(
    ["contract", "files"], contract={"const": SOURCES},
    files={"type": "array", "items": closed(
        ["file", "sha256", "origin", "reason", "provenance"],
        # Relative to this record; ``origin`` is relative to the directory it was taken from.
        file=_TEXT, sha256=SHA256, origin=_TEXT,
        # The package the asset was exported from, and where it was in the original project.
        package={"type": ["string", "null"]}, originalPath={"type": ["string", "null"]},
        # selected: asked for. used: a selected asset refers to it.
        reason={"enum": ["selected", "used"]}, provenance=PROVENANCE)})}


def documents():
    return {"asset-library.schema.json": CONFIG_DOCUMENT, "asset-sources.schema.json": SOURCES_DOCUMENT}
