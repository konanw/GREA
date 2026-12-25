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
# A file that is no readable UnityFS bundle despite its extension, or whose UnityFS header records another size
# than the file has; listed so it is not mistaken for exported. A valid Tuanjie prefix is read, never listed.
_SKIPPED = closed(["source", "reason"], source=_TEXT, reason=_TEXT)

REPORT_DOCUMENT = {
    "$schema": SCHEMA,
    "title": "Report of exporting Unity/Tuanjie skeletal animation to glTF-binary",
    **closed(
        ["schemaVersion", "contract", "status", "counts", "animations", "packagesWithoutSkeleton",
         "ambiguousSkeleton", "clipsWithoutChannels", "quaternionDeviation", "failures", "skippedFiles"],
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
    ),
}


def documents():
    return {"unity-animation.schema.json": REPORT_DOCUMENT}
