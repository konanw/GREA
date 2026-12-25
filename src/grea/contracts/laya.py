"""The AI-readable export a LayaAir resource cache is turned into."""

from .qa_smoke import SCHEMA, closed

SCHEMA_VERSION = 1
CONTRACT = "grea-recovery-laya-export/1"

_TEXT = {"type": "string"}
_NAME = {"type": ["string", "null"]}
_COUNT = {"type": "integer", "minimum": 0}
_TRIPLE = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}


def _rows(item):
    return {"type": "array", "items": item}


_MODEL = closed(
    ["name", "source", "bytes", "meshName", "vertices", "triangles", "declaration", "bones", "bounds"],
    name=_TEXT, source=_TEXT, bytes=_COUNT, meshName=_NAME, vertices=_COUNT, triangles=_COUNT,
    declaration=_TEXT, bones=_COUNT,
    bounds={"oneOf": [{"type": "null"}, closed(["min", "max"], min=_TRIPLE, max=_TRIPLE)]},
)

_ARCHIVE = closed(["name", "source", "bytes", "files"], name=_TEXT, source=_TEXT, bytes=_COUNT, files=_COUNT)

_KTX = closed(
    ["name", "source", "bytes", "internalFormat", "width", "height"],
    name=_TEXT, source=_TEXT, bytes=_COUNT, internalFormat=_COUNT, width=_COUNT, height=_COUNT,
)

_UNSUPPORTED = closed(["source", "kind", "reason"], source=_TEXT, kind=_TEXT, reason=_TEXT)
_FAILURE = closed(["source", "error"], source=_TEXT, error=_TEXT)
_SKIPPED = closed(["source", "reason"], source=_TEXT, reason=_TEXT)
# A prefab that resolved but produced no character file (e.g. an animator that drove nothing).
_DROPPED = closed(["source", "reason"], source=_TEXT, reason=_TEXT)

# One reassembled character (skeleton + skinned mesh + bound textures + clips).
# Every referenced clip lands in exactly one bucket:
# clipsReferenced == clips + clipsWithoutChannels + clipsMissing + clipsFailed.
# skinsDropped/jointFallbacks record meshes whose skin was lost or partly pinned to
# the root, so a missing bone or scope is never silent.
_CHARACTER = closed(
    ["name", "source", "nodes", "meshes", "skinned", "baked", "clipsReferenced", "clips",
     "clipsWithoutChannels", "clipsMissing", "clipsFailed", "bakedInvalidFrames",
     "textures", "effectMeshesSkipped", "hiddenMeshesSkipped", "primitivesWithoutTexture",
     "missing", "clipIssues", "skinsDropped", "jointFallbacks"],
    name=_TEXT, source=_TEXT, nodes=_COUNT, meshes=_COUNT, skinned=_COUNT, baked=_COUNT,
    clipsReferenced=_COUNT, clips=_COUNT, clipsWithoutChannels=_COUNT, clipsMissing=_COUNT,
    clipsFailed=_COUNT, bakedInvalidFrames=_COUNT, textures=_COUNT,
    effectMeshesSkipped=_COUNT, hiddenMeshesSkipped=_COUNT, primitivesWithoutTexture=_COUNT,
    missing={"type": "array", "items": {"type": "object"}},
    clipIssues={"type": "array", "items": {"type": "object"}},
    skinsDropped={"type": "array", "items": {"type": "object"}},
    jointFallbacks={"type": "array", "items": {"type": "object"}},
)

# input files == exported + skipped + failed, so nothing is silently dropped.
_RECONCILIATION = closed(
    ["inputFiles", "exported", "skipped", "failed", "balanced"],
    inputFiles=_COUNT, exported=_COUNT, skipped=_COUNT, failed=_COUNT, balanced={"type": "boolean"},
)

EXPORT_DOCUMENT = {
    "$schema": SCHEMA,
    "title": "AI-readable export of a LayaAir resource cache",
    **closed(
        ["schemaVersion", "contract", "status", "source", "counts", "models",
         "configArchives", "ktxTextures", "characters", "charactersDropped",
         "unsupported", "skipped", "failures", "reconciliation", "index"],
        schemaVersion={"const": SCHEMA_VERSION},
        contract={"const": CONTRACT},
        status={"enum": ["ok", "partial"]},
        source=_TEXT,
        counts={"type": "object", "additionalProperties": _COUNT},
        models=_rows(_MODEL),
        configArchives=_rows(_ARCHIVE),
        ktxTextures=_rows(_KTX),
        characters=_rows(_CHARACTER),
        charactersDropped=_rows(_DROPPED),
        unsupported=_rows(_UNSUPPORTED),
        skipped=_rows(_SKIPPED),
        failures=_rows(_FAILURE),
        reconciliation=_RECONCILIATION,
        index=_TEXT,
    ),
}


def documents():
    return {"laya-export.schema.json": EXPORT_DOCUMENT}
