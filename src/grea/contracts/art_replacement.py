"""Replacing original art: what is asked for, what comes back, and what a person accepted."""

from .art import INVENTORY
from .qa_smoke import SCHEMA, SHA256, closed

REQUEST = "grea-art-request/1"
RESULT = "grea-art-result/1"
CHECK = "grea-art-check/1"
COMPARE = "grea-art-compare/1"
REVIEW = "grea-art-review/1"
CONFIRMATIONS = "grea-art-confirmations/1"
KINDS = ("panel", "background", "icon", "picture")
METHODS = ("human", "ai", "purchased", "open-license")
# Without these nothing is imported. GREA checks that they are there, never whether a licence is valid.
PROVENANCE_REQUIRED = ("method", "creator", "license", "licenseReference")

_TEXT = {"type": "string", "minLength": 1, "maxLength": 4096}
_COUNT = {"type": "integer", "minimum": 0}
_SIDE = {"type": "integer", "minimum": 1}
_STRINGS = {"type": "array", "items": _TEXT}
_NUMBERS = {"type": "array", "items": {"type": "number"}}
_FLAG = {"type": "boolean"}
_ID = {"type": "string", "pattern": "^art-[0-9a-f]{16}$"}
_SHARE = {"type": "number", "minimum": 0, "maximum": 1}
_ISSUE = closed(["code", "message"], code=_TEXT, message=_TEXT, count=_COUNT, details=_STRINGS)
_BOX = {"type": ["array", "null"], "items": _COUNT, "minItems": 4, "maxItems": 4}
_BORDER = {"type": "array", "items": {"type": "number", "minimum": 0}, "minItems": 4, "maxItems": 4}
_UTC = {"type": "string", "pattern": r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"}

# One batch to draw. It names no file, path or feature of the game: it may be handed to people outside the project.
REQUEST_DOCUMENT = {"$schema": SCHEMA, "title": REQUEST, **closed(
    ["contract", "batch", "style", "originals", "items"],
    contract={"const": REQUEST}, batch=_TEXT,
    style=closed(["document", "sha256", "references"], document=_TEXT, sha256=SHA256, references=_STRINGS),
    # Originals are left out unless a person allowed it for this batch.
    originals=closed(["included"], included=_FLAG, approvedBy=_TEXT),
    items={"type": "array", "minItems": 1, "items": closed(
        ["id", "kind", "purpose", "width", "height", "alpha", "visibleBox", "border", "displaySizes", "states", "variants", "reference"],
        id=_ID, kind={"enum": list(KINDS)}, purpose={"type": "string", "maxLength": 4096}, width=_SIDE, height=_SIDE, alpha=_FLAG,
        # left, top, right, bottom of the visible part; the nine-slice border is left, bottom, right, top as in Unity.
        visibleBox=_BOX, border=_BORDER, displaySizes={"type": "array", "items": _NUMBERS},
        # The other pictures of the same button: they are accepted or refused together.
        states={"type": "array", "items": closed(["id", "state"], id=_ID, state=_TEXT)},
        set=_TEXT, variants={"type": "integer", "minimum": 1, "maximum": 16}, reference={"type": ["string", "null"]},
        # Why a person sent the last picture back.
        feedback=_STRINGS)})}

# Written by whoever draws. Provenance stays open here: a missing field refuses that picture, not the whole batch.
RESULT_DOCUMENT = {"$schema": SCHEMA, "title": RESULT, **closed(
    ["contract", "batch", "items"], contract={"const": RESULT}, batch=_TEXT,
    items={"type": "array", "minItems": 1, "items": closed(
        ["id", "files"], id=_ID,
        # fit "visible": cut the transparent margin off and place the rest into the visible part of the original.
        files={"type": "array", "minItems": 1, "maxItems": 16, "items": closed(["path", "sha256"], path=_TEXT, sha256=SHA256, fit={"enum": ["canvas", "visible"]})},
        provenance=closed([], method={"type": "string"}, tool={"type": "string"}, toolVersion={"type": "string"}, model={"type": "string"},
                          promptReference={"type": "string"}, references={"type": "array", "items": {"type": "string"}}, creator={"type": "string"},
                          license={"type": "string"}, licenseReference={"type": "string"}, restrictions={"type": "array", "items": {"type": "string"}},
                          sourceUrl={"type": "string"}))})}

_PROVENANCE = {"type": "object"}
_FILE = closed(["path", "guid", "sha256"], path=_TEXT, guid={"type": "string", "pattern": "^[0-9a-f]{32}$"}, sha256=SHA256)
_FINDING = closed(["code", "level", "message"], code=_TEXT, level={"enum": ["reject", "confirm", "remind"]}, message=_TEXT)
_PICKED = closed(["path", "sha256", "source"], path=_TEXT, sha256=SHA256,
                 source=closed(["path", "sha256", "width", "height"], path=_TEXT, sha256=SHA256, width=_SIDE, height=_SIDE))
CHECK_DOCUMENT = {"$schema": SCHEMA, "title": CHECK, **closed(
    ["contract", "greaVersion", "status", "generatedUtc", "batch", "project", "inputs", "counts", "items", "limitations"],
    contract={"const": CHECK}, greaVersion=_TEXT, status={"enum": ["ok", "partial", "rejected"]}, generatedUtc=_UTC, batch=_TEXT,
    project=closed(["path"], path=_TEXT),
    inputs=closed(["inventory", "library", "request", "result"], inventory=SHA256, library=SHA256, request=SHA256, result=SHA256),
    counts=closed(["accepted", "rejected", "missing"], accepted=_COUNT, rejected=_COUNT, missing=_COUNT, confirm=_COUNT, reminders=_COUNT),
    items={"type": "array", "items": closed(
        ["id", "verdict", "files", "tried"], id=_ID, verdict={"enum": ["accepted", "rejected", "missing"]}, purpose={"type": "string"},
        # The project files as they are now: the import refuses them when they change.
        files={"type": "array", "items": _FILE}, picked=_PICKED, provenance=_PROVENANCE,
        tried={"type": "array", "items": closed(["path", "findings"], path=_TEXT, findings={"type": "array", "items": _FINDING}, likeness=_SHARE)},
        findings={"type": "array", "items": _FINDING})},
    limitations=_STRINGS)}

_SHOT = closed(["path", "sha256"], path=_TEXT, sha256=SHA256)
COMPARE_DOCUMENT = {"$schema": SCHEMA, "title": COMPARE, **closed(
    ["contract", "greaVersion", "status", "generatedUtc", "check", "canvas", "interfaces", "items", "followUps", "limitations", "timings"],
    contract={"const": COMPARE}, greaVersion=_TEXT, status={"enum": ["ok", "partial", "not_checked"]}, generatedUtc=_UTC,
    check=closed(["path", "sha256", "batch"], path=_TEXT, sha256=SHA256, batch=_TEXT),
    canvas={"type": "object"},
    interfaces={"type": "array", "items": closed(
        ["prefab", "status", "requested", "items"], prefab=_TEXT, status={"enum": ["ok", "failed"]}, requested=_FLAG, items={"type": "array", "items": _ID},
        before=_SHOT, after=_SHOT, changed=_SHARE, mean={"type": "number"}, error=_TEXT)},
    items={"type": "array", "items": closed(
        ["id", "files", "replacement", "provenance", "shown"], id=_ID, files={"type": "array", "items": _FILE}, replacement=SHA256, provenance=_PROVENANCE,
        source=closed(["sha256"], sha256=SHA256), purpose={"type": "string"},
        # Interfaces whose pictures show it and changed. Without one a person judges the picture itself.
        shown={"type": "array", "items": _TEXT}, before=_TEXT, after=_TEXT, notes=_STRINGS)},
    followUps={"type": "array", "items": _ISSUE}, limitations=_STRINGS, timings={"type": "object", "additionalProperties": {"type": "number"}})}

# Exported by a person from the comparison page.
REVIEW_DOCUMENT = {"$schema": SCHEMA, "title": REVIEW, **closed(
    ["contract", "compareSha256", "confirmedBy", "rows"], contract={"const": REVIEW}, compareSha256=SHA256, confirmedBy=_TEXT,
    rows={"type": "array", "items": closed(
        ["verdict"], prefab=_TEXT, item=_ID, verdict={"enum": ["pass", "return"]}, reason=_TEXT,
        # The pictures that are wrong in a returned interface, its others are accepted; without any, all of them go back.
        items={"type": "array", "items": _ID})})}

CONFIRMATIONS_DOCUMENT = {"$schema": SCHEMA, "title": CONFIRMATIONS, **closed(
    ["contract", "greaVersion", "generatedUtc", "inventoryContract", "items"],
    contract={"const": CONFIRMATIONS}, greaVersion=_TEXT, generatedUtc=_UTC, inventoryContract={"const": INVENTORY},
    items={"type": "array", "items": closed(
        ["id", "state", "replacement", "files", "confirmedBy", "confirmedUtc", "compareSha256", "evidence", "provenance"],
        id=_ID, state={"enum": ["confirmed", "returned"]}, replacement=SHA256, files={"type": "array", "items": _FILE}, confirmedBy=_TEXT,
        confirmedUtc=_UTC, compareSha256=SHA256, reasons=_STRINGS, provenance=_PROVENANCE, source=closed(["sha256"], sha256=SHA256),
        evidence={"type": "array", "items": closed(["before", "after"], prefab=_TEXT, before=SHA256, after=SHA256)})})}


def documents():
    return {"art-request.schema.json": REQUEST_DOCUMENT, "art-result.schema.json": RESULT_DOCUMENT, "art-check.schema.json": CHECK_DOCUMENT,
            "art-compare.schema.json": COMPARE_DOCUMENT, "art-review.schema.json": REVIEW_DOCUMENT,
            "art-confirmations.schema.json": CONFIRMATIONS_DOCUMENT}
