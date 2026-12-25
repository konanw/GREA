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
    ["name", "source", "file", "seconds", "fps", "loop", "channels", "moving", "unbound", "other", "quaternionDeviation"],
    name=_TEXT, source=_TEXT, file=_TEXT, seconds=_NUMBER, fps=_NAME_OR_NULL, loop={"type": "boolean"},
    channels=_COUNT, moving=_COUNT, unbound=_COUNT, other=_COUNT, quaternionDeviation=_NUMBER,
    error=_TEXT,  # present only on a clip that did not add up
)

# One .glb whose rig is the node tree of a prefab, because its package has no Avatar. ``referenced`` of its ``clips`` are
# played by the prefab itself, the others only fit its nodes. ``candidates``: the most rigs that fitted one of the clips.
_PREFAB_RIG = closed(["source", "file", "rigSource", "rig", "clips", "referenced", "candidates"],
                     source=_TEXT, file=_TEXT, rigSource=_TEXT, rig=_TEXT, clips=_COUNT, referenced=_COUNT, candidates=_COUNT)
_WITHOUT_SKELETON = closed(["source", "clips"], source=_TEXT, clips=_rows(_TEXT))
# ``name`` is the clip name for a per-clip failure, and null when a whole package failed to read or write.
_FAILURE = closed(["source", "name", "reason"], source=_TEXT, name=_TEXT_OR_NULL, reason=_TEXT)
# A file that is no readable UnityFS bundle despite its extension, or whose UnityFS header records another size
# than the file has; listed so it is not mistaken for exported. A valid Tuanjie prefix is read, never listed.
_SKIPPED = closed(["source", "reason"], source=_TEXT, reason=_TEXT)
# One skinned mesh considered for attachment. ``reason`` says why it was not attached: ``unused``, nothing in the package
# draws it and the package draws another one; ``otherSkeleton``, its bones matched the rig in too few cases, see
# ``matchedBones``; ``failed``, it is listed in unresolvedMeshes; ``inactive``, its object is switched off in the prefab while
# others are drawn; ``effectLayer``, it is a glow: the body drawn a second time, or a
# blended mesh without a picture, which glTF would show in place of the body or as a white sheet.
# ``meshSource`` is the bundle the mesh is in. ``materialSource`` is the bundle its renderer is in: with ``variants``
# above 0 the package had no renderer for the mesh, and that many bundles of the directory offered one.
_NUMBERS = {"type": ["array", "null"], "items": _NUMBER, "minItems": 4, "maxItems": 4}
# One sub-mesh of an attached mesh. Either ``texture`` (a path below the output directory) or ``reason`` is set.
# ``tiling`` is Unity's scale x, scale y, offset x, offset y. ``tint`` is a colour of the material that is not applied.
_SUBMESH = closed(
    ["material", "materialSource", "property", "texture", "textureSource", "alphaMode", "alphaCutoff", "tiling", "tint", "reason", "detail"],
    material=_TEXT_OR_NULL, materialSource=_TEXT_OR_NULL, property=_TEXT_OR_NULL, texture=_TEXT_OR_NULL,
    textureSource=_TEXT_OR_NULL, alphaMode={"enum": ["OPAQUE", "MASK", "BLEND", None]}, alphaCutoff={"type": ["number", "null"]}, tiling=_NUMBERS, tint=_NUMBERS,
    reason={"enum": [None, "noRenderer", "emptyMaterial", "noMainTexture", "missingReference", "materialFailed",
                     "textureFailed"]},
    detail=_TEXT_OR_NULL)
_MESH = closed(["source", "file", "name", "vertices", "bones", "matchedBones", "attached", "reason", "meshSource", "materialSource",
                "variants", "submeshes"],
               source=_TEXT, file=_TEXT, name=_TEXT, vertices=_COUNT, bones=_COUNT, matchedBones=_COUNT,
               attached={"type": "boolean"}, reason={"enum": [None, "unused", "otherSkeleton", "failed", "inactive", "effectLayer"]},
               meshSource=_TEXT, materialSource=_TEXT_OR_NULL, variants=_COUNT,
               submeshes=_rows(_SUBMESH))
_TEXTURE = closed(["file", "name", "source", "width", "height", "format"],
                  file=_TEXT, name=_TEXT, source=_TEXT, width=_COUNT, height=_COUNT, format=_COUNT)
_FAILED_TEXTURE = closed(["source", "name", "reason"], source=_TEXT, name=_TEXT, reason=_TEXT)
# A serialized file that several bundles hold: references to it were followed into ``chosen``.
_AMBIGUOUS_FILE = closed(["file", "chosen", "bundles"], file=_TEXT, chosen=_TEXT, bundles=_COUNT)
# A mesh that could not be read or used -- most often one in a bundle that was not alongside; the animation exports.
_UNRESOLVED_MESH = closed(["source", "reason"], source=_TEXT, reason=_TEXT)

REPORT_DOCUMENT = {
    "$schema": SCHEMA,
    "title": "Report of exporting Unity/Tuanjie skeletal animation to glTF-binary",
    **closed(
        ["schemaVersion", "contract", "status", "counts", "animations", "packagesWithoutSkeleton", "prefabRigs",
         "ambiguousSkeleton", "clipsWithoutChannels", "quaternionDeviation", "failures", "skippedFiles",
         "meshes", "unresolvedMeshes", "textures", "failedTextures", "ambiguousFiles"],
        schemaVersion={"const": SCHEMA_VERSION},
        contract={"const": CONTRACT},
        status={"enum": ["ok", "partial"]},
        counts={"type": "object", "additionalProperties": _COUNT},
        animations=_rows(_ANIMATION),
        packagesWithoutSkeleton=_rows(_WITHOUT_SKELETON),
        prefabRigs=_rows(_PREFAB_RIG),
        ambiguousSkeleton=_rows(_TEXT),
        clipsWithoutChannels=_rows(_TEXT),
        quaternionDeviation=_rows(_TEXT),
        failures=_rows(_FAILURE),
        skippedFiles=_rows(_SKIPPED),
        meshes=_rows(_MESH),
        unresolvedMeshes=_rows(_UNRESOLVED_MESH),
        textures=_rows(_TEXTURE),
        failedTextures=_rows(_FAILED_TEXTURE),
        ambiguousFiles=_rows(_AMBIGUOUS_FILE),
    ),
}


def documents():
    return {"unity-animation.schema.json": REPORT_DOCUMENT}
