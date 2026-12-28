"""The report produced by normalizing Tuanjie AssetBundles into standard UnityFS packages."""

from .qa_smoke import SCHEMA, closed

SCHEMA_VERSION = 1
CONTRACT = "grea-recovery-tuanjie-normalize/1"

_TEXT = {"type": "string"}
_COUNT = {"type": "integer", "minimum": 0}


def _rows(item):
    return {"type": "array", "items": item}


_NORMALIZED = closed(
    ["source", "output", "prefix", "bytes"],
    source=_TEXT, output=_TEXT, prefix=_COUNT, bytes=_COUNT,
)

_FAILURE = closed(["source", "reason"], source=_TEXT, reason=_TEXT)

REPORT_DOCUMENT = {
    "$schema": SCHEMA,
    "title": "Report of normalizing Tuanjie AssetBundles into standard UnityFS packages",
    **closed(
        ["schemaVersion", "contract", "status", "source", "output", "counts", "offsets",
         "normalized", "failures"],
        schemaVersion={"const": SCHEMA_VERSION},
        contract={"const": CONTRACT},
        status={"enum": ["ok", "partial"]},
        source=_TEXT,
        output=_TEXT,
        counts={"type": "object", "additionalProperties": _COUNT},
        # How many files carried each prefix length, keyed by the length as a string.
        offsets={"type": "object", "additionalProperties": _COUNT},
        normalized=_rows(_NORMALIZED),
        failures=_rows(_FAILURE),
    ),
}


def documents():
    return {"tuanjie-normalize.schema.json": REPORT_DOCUMENT}
