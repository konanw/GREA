"""The report produced when exporting Unity/Tuanjie skeletal animation to glTF-binary."""

from .qa_smoke import SCHEMA, closed

SCHEMA_VERSION = 1
CONTRACT = "grea-recovery-unity-animation/1"

_TEXT = {"type": "string"}
_TEXT_OR_NULL = {"type": ["string", "null"]}
_COUNT = {"type": "integer", "minimum": 0}
_NUMBER = {"type": "number"}
_NAME_OR_NULL = {"type": ["string", "number", "null"]}


def _rows(item):
    return {"type": "array", "items": item}


_ANIMATION = closed(
    ["name", "source", "seconds", "fps", "loop", "channels", "moving", "unbound", "other", "quaternionDeviation"],
    name=_TEXT, source=_TEXT, seconds=_NUMBER, fps=_NAME_OR_NULL, loop={"type": "boolean"},
    channels=_COUNT, moving=_COUNT, unbound=_COUNT, other=_COUNT, quaternionDeviation=_NUMBER,
    error=_TEXT,  # present only on a clip that did not add up
)

_WITHOUT_SKELETON = closed(["source", "clips"], source=_TEXT, clips=_rows(_TEXT))
# ``name`` is the clip name for a per-clip failure, and null when a whole package failed to read or write.
_FAILURE = closed(["source", "name", "reason"], source=_TEXT, name=_TEXT_OR_NULL, reason=_TEXT)
# A file with a bundle extension that could not be read as UnityFS (a non-bundle, or a Tuanjie .ab still
# carrying its prefix); listed so it is not mistaken for exported. ``reason`` may hint at normalize-tuanjie.
_SKIPPED = closed(["source", "reason"], source=_TEXT, reason=_TEXT)
# One skinned mesh considered for attachment. ``attached`` is false for a mesh dropped as a different
# character's (its bones matched the rig in too few cases); ``matchedBones`` of ``bones`` records that test.
_MESH = closed(["source", "name", "vertices", "bones", "matchedBones", "attached"],
               source=_TEXT, name=_TEXT, vertices=_COUNT, bones=_COUNT, matchedBones=_COUNT,
               attached={"type": "boolean"})
# A renderer whose mesh could not be read -- most often an external mesh whose bundle was not alongside it.
_UNRESOLVED_MESH = closed(["source", "reason"], source=_TEXT, reason=_TEXT)

REPORT_DOCUMENT = {
    "$schema": SCHEMA,
    "title": "Report of exporting Unity/Tuanjie skeletal animation to glTF-binary",
    **closed(
        ["schemaVersion", "contract", "status", "counts", "animations", "packagesWithoutSkeleton",
         "ambiguousSkeleton", "clipsWithoutChannels", "quaternionDeviation", "failures", "skippedFiles",
         "meshes", "unresolvedMeshes"],
        schemaVersion={"const": SCHEMA_VERSION},
        contract={"const": CONTRACT},
        status={"enum": ["ok", "partial"]},
        counts={"type": "object", "additionalProperties": _COUNT},
        animations=_rows(_ANIMATION),
        packagesWithoutSkeleton=_rows(_WITHOUT_SKELETON),
        ambiguousSkeleton=_rows(_TEXT),
        clipsWithoutChannels=_rows(_TEXT),
        quaternionDeviation=_rows(_TEXT),
        failures=_rows(_FAILURE),
        skippedFiles=_rows(_SKIPPED),
        meshes=_rows(_MESH),
        unresolvedMeshes=_rows(_UNRESOLVED_MESH),
    ),
}


def documents():
    return {"unity-animation.schema.json": REPORT_DOCUMENT}
