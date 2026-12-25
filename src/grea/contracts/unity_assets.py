"""The report of exporting everything in Unity/Tuanjie bundles, and the rows of its two lists."""

from .qa_smoke import SCHEMA, closed

SCHEMA_VERSION = 1
CONTRACT = "grea-recovery-unity-assets/1"

_TEXT = {"type": "string"}
_COUNT = {"type": "integer", "minimum": 0}
_COUNTS = {"type": "object", "additionalProperties": _COUNT}

# ``results`` of a class: how many objects were exported to files of their own, written inside a prefab or scene, read for facts only, skipped, or failed.
# ``skipped`` and ``failed`` give the reasons with their numbers.
_TYPE = closed(["objects", "exported", "inside", "read", "skipped", "failed", "skippedBecause", "failedBecause"],
               objects=_COUNT, exported=_COUNT, inside=_COUNT, read=_COUNT, skipped=_COUNT, failed=_COUNT, skippedBecause=_COUNTS, failedBecause=_COUNTS)
_FILES = closed(["input", "exported", "unreadable", "failed", "tooLarge", "damaged", "notBundles", "notBundlesByExtension"],
                input=_COUNT, exported=_COUNT, unreadable=_COUNT, failed=_COUNT, tooLarge=_COUNT, damaged=_COUNT, notBundles=_COUNT, notBundlesByExtension=_COUNTS)
_REFERENCES = closed(["followed", "missing", "broken", "missingFiles", "brokenFiles"], followed=_COUNT, missing=_COUNT, broken=_COUNT, missingFiles=_COUNTS,
                     brokenFiles={"type": "array", "items": _TEXT})
_PROBLEM = {"type": "object", "required": ["source", "type", "name", "reason"], "additionalProperties": False,
            "properties": {"source": _TEXT, "type": _TEXT, "name": _TEXT, "reason": _TEXT, "part": _TEXT}}

REPORT_DOCUMENT = {
    "$schema": SCHEMA,
    "title": "Report of exporting everything in Unity/Tuanjie bundles to common formats",
    **closed(
        ["schemaVersion", "contract", "status", "files", "objects", "types", "assets", "references", "animations", "problemCount", "problems"],
        schemaVersion={"const": SCHEMA_VERSION}, contract={"const": CONTRACT}, status={"enum": ["ok", "partial"]}, files=_FILES,
        objects=closed(["total", "exported", "inside", "read", "skipped", "failed"], total=_COUNT, exported=_COUNT, inside=_COUNT, read=_COUNT, skipped=_COUNT, failed=_COUNT),
        types={"type": "object", "additionalProperties": _TYPE}, assets=_COUNTS, references=_REFERENCES,
        animations=closed(["requested", "clips", "moving", "files", "withoutSkeleton", "failed"], requested={"type": "boolean"}, clips=_COUNT, moving=_COUNT, files=_COUNT,
                          withoutSkeleton=_COUNT, failed=_COUNT),
        problemCount=_COUNT, problems={"type": "array", "items": _PROBLEM}),
}


def documents():
    return {"unity-assets.schema.json": REPORT_DOCUMENT}
