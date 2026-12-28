"""FairyGUI interface packages: what a source holds, what their conversion made of them, and how alike the two look."""

from .qa_smoke import SCHEMA, closed

PACKAGES = "grea-fairygui-packages/1"
CONVERSION = "grea-fairygui-conversion/1"
COMPARISON = "grea-fairygui-comparison/1"

_TEXT = {"type": "string", "minLength": 1}
_NAME = {"type": ["string", "null"]}
_COUNT = {"type": "integer", "minimum": 0}
_FLAG = {"type": "boolean"}
_STRINGS = {"type": "array", "items": _TEXT}
_SIZE = {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}


def _rows(item):
    return {"type": "array", "items": item}


_PACKAGE = closed(
    ["id", "name", "format", "version", "file", "originalPath", "counts", "components", "atlases", "sounds", "dependencies", "missingItems", "problems"],
    id=_TEXT, name=_TEXT, format={"enum": ["binary", "xml"]}, version={"type": ["integer", "null"], "minimum": 1},  # The XML packages of early editors have no version.
    file=_TEXT,
    originalPath=_TEXT,  # The path the game uses; differs from file in caches and bundles that rename files.
    counts={"type": "object", "additionalProperties": _COUNT},
    components=_rows(closed(["id", "name", "path", "size", "exported", "extension", "objects"], id=_TEXT, name=_NAME, path=_NAME, size=_SIZE, exported=_FLAG, extension=_NAME, objects={"type": ["integer", "null"]})),
    atlases=_rows(closed(["file", "size", "found"], file=_TEXT, size=_SIZE, found=_FLAG, separateAlpha=_FLAG, actualSize=_SIZE, problem=_TEXT)),
    sounds=_rows(closed(["name", "file", "found"], name=_NAME, file=_NAME, found=_FLAG)), dependencies=_rows(closed(["id", "name", "found"], id=_TEXT, name=_NAME, found=_FLAG)),
    missingItems=_rows(closed(["package", "item", "usedBy"], package=_TEXT, item=_TEXT, usedBy=_STRINGS)), problems=_STRINGS)

PACKAGES_DOCUMENT = {"$schema": SCHEMA, "title": "FairyGUI packages of a source", **closed(
    ["schemaVersion", "contract", "status", "counts", "packages", "duplicates", "unreadable", "indexes"], schemaVersion={"const": 1}, contract={"const": PACKAGES}, status={"enum": ["ok", "partial", "not_checked"]},
    counts={"type": "object", "additionalProperties": _COUNT}, packages=_rows(_PACKAGE),
    duplicates=_rows(closed(["id", "name", "used", "ignored", "same"], id=_TEXT, name=_TEXT, used=_TEXT, ignored=_TEXT, same=_FLAG)),
    unreadable=_rows(closed(["file", "problem"], file=_TEXT, problem=_TEXT)), indexes=_rows(closed(["file", "entries"], file=_TEXT, entries=_COUNT)))}

_RUN = {"type": "object", "required": ["status", "unity", "prefabs", "nodes", "missingScripts", "missingReferences", "problems"]}
CONVERSION_DOCUMENT = {"$schema": SCHEMA, "title": "Conversion of FairyGUI packages to Unity", **closed(
    ["schemaVersion", "contract", "status", "project", "counts", "gaps", "defaultFont", "native"], schemaVersion={"const": 1}, contract={"const": CONVERSION}, status={"enum": ["ok", "partial"]}, project=_TEXT,
    counts={"type": "object", "additionalProperties": _COUNT},
    # Features of the source without a counterpart in the project, most frequent first.
    gaps=_rows(closed(["code", "count", "note", "examples"], code=_TEXT, count=_COUNT, note=_TEXT, examples=_rows({"type": "object", "additionalProperties": _TEXT}))),
    defaultFont={"enum": ["given", "system"]},
    # not_run until an Editor built the Prefabs; completed_with_problems when it logged errors or lost references.
    native={"enum": ["not_run", "completed", "completed_with_problems"]}, unity=closed(["import", "verification"], **{"import": _RUN, "verification": _RUN}), nextStep=_TEXT)}


_SHARE = {"type": "number", "minimum": 0}
_VIEW = dict(source=_TEXT, package=_TEXT, component=_NAME, prefab=_TEXT)
_SIZES = {"enum": ["own", "stretched"]}
_SPREAD = closed(["pictures"], pictures=_COUNT, mean=_SHARE, median=_SHARE, largest=_SHARE, below1Percent=_COUNT, below3Percent=_COUNT, below10Percent=_COUNT)
COMPARISON_DOCUMENT = {"$schema": SCHEMA, "title": "FairyGUI components beside their converted Prefabs", **closed(
    ["schemaVersion", "contract", "status", "project", "runtime", "counts", "summary", "rows", "failed", "skipped", "unityErrors"], schemaVersion={"const": 1}, contract={"const": COMPARISON},
    status={"enum": ["ok", "partial", "not_checked"]}, project=_TEXT,
    # turnedClockwise: the runtime was changed in the copy to read atlases of publishers for Cocos.
    runtime=closed(["path", "turnedClockwise"], path=_TEXT, turnedClockwise=_FLAG), counts={"type": "object", "additionalProperties": _COUNT},
    summary=closed(["own", "stretched", "pages"], own=_SPREAD, stretched=_SPREAD, pages=_SPREAD),
    # Largest difference first. share is different / drawn; null when neither side draws anything, which proves nothing.
    rows=_rows(closed([*_VIEW, "size", "pixels", "cropped", "share", "different", "drawn", "pictures"], **_VIEW, size=_SIZES, pixels=_SIZE, cropped=_FLAG,
                      state=closed(["controller", "page"], controller=_TEXT, page=_TEXT), share={"type": ["number", "null"], "minimum": 0}, different=_COUNT, drawn=_COUNT,
                      pictures={**_STRINGS, "minItems": 2, "maxItems": 2})),
    failed=_rows(closed([*_VIEW, "size", "reason"], **_VIEW, size=_SIZES, reason=_TEXT)), skipped=_rows(closed([*_VIEW, "reason"], **_VIEW, reason=_TEXT)),
    unityErrors=_STRINGS, sheet=_TEXT, stopped=_TEXT)}


def documents():
    return {"fairygui-comparison.schema.json": COMPARISON_DOCUMENT, "fairygui-packages.schema.json": PACKAGES_DOCUMENT, "fairygui-conversion.schema.json": CONVERSION_DOCUMENT}
