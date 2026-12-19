"""Art replacement: what a project holds, how its original pictures are recognised, and what a build still contains."""

from .qa_smoke import SCHEMA, SHA256, closed

INVENTORY = "grea-art-inventory/1"
LIBRARY = "grea-art-library/1"
DECISIONS = "grea-art-decisions/1"
RELEASE = "grea-release-art/1"
KINDS = ("image", "spine", "audio", "font", "effect")
BATCHES = ("shared", "semi-shared", "feature", "set", "hint", "unplaced", "spine", "effect", "font", "audio")
PURPOSES = ("release", "daily")
BLOCK, REVIEW = 0.85, 0.70  # likeness from which a picture is an original, and from which a person has to look

_TEXT = {"type": "string", "minLength": 1}
_COUNT = {"type": "integer", "minimum": 0}
_STRINGS = {"type": "array", "items": _TEXT}
_NUMBERS = {"type": "array", "items": {"type": "number"}}
_ID = {"type": "string", "pattern": "^art-[0-9a-f]{16}$"}
_SCORE = {"type": "number", "minimum": 0, "maximum": 1}
_ISSUE = closed(["code", "message"], code=_TEXT, message=_TEXT, count=_COUNT, details=_STRINGS)
_SHA = {"type": ["string", "null"], "pattern": "^[0-9a-f]{64}$"}
_SIZES = {"type": "array", "minItems": 1, "items": {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 2, "maxItems": 2}}
CHECK = {"enum": ["likeness", "exact", "none"]}

_PICTURE = closed(
    ["width", "height", "alpha", "visibleBox", "check"], width=_COUNT, height=_COUNT, alpha={"type": "boolean"},
    visibleBox={"type": ["array", "null"], "items": _COUNT, "minItems": 4, "maxItems": 4},
    # How a build can be searched for it: by likeness, only by its exact pixels (small or plain), or not at all (one colour).
    check=CHECK, pixels=SHA256,
    # Sizes the import setting "Non-Power of 2" stretches the picture to in a build.
    builtSizes=_SIZES, border=_NUMBERS, sprites=_COUNT, displaySizes={"type": "array", "items": _NUMBERS}, sliced={"type": "boolean"})
_SPINE = closed([], version={"type": ["string", "null"]}, bones=_COUNT, slots=_COUNT, skins=_STRINGS, animations=_STRINGS,
                events=_STRINGS, regions=_COUNT, pages=_STRINGS, unread=_TEXT)
_USE = closed(["prefabs", "scenes", "assets", "features"], prefabs=_COUNT, scenes=_COUNT, assets=_COUNT, features=_STRINGS,
              common={"type": "boolean"}, examples=_STRINGS,
              # Windows that showed it in a test run, for pictures loaded by name as well.
              windows=_STRINGS)

INVENTORY_DOCUMENT = {"$schema": SCHEMA, "title": INVENTORY, **closed(
    ["contract", "greaVersion", "status", "generatedUtc", "project", "counts", "batches", "items", "missing", "followUps", "limitations"],
    contract={"const": INVENTORY}, greaVersion=_TEXT, status={"enum": ["ok", "partial", "not_checked"]}, generatedUtc=_TEXT,
    project=closed(["path"], path=_TEXT, unityVersion={"type": ["string", "null"]}),
    # files per kind by the rules of the package analysis; package: the analysis' own count of the original, when given.
    counts={"type": "array", "items": closed(
        ["kind", "label", "files", "bytes", "items"], kind=_TEXT, label=_TEXT, files=_COUNT, bytes=_COUNT, items=_COUNT,
        package=closed(["count", "method"], count={"type": ["integer", "null"], "minimum": 0}, method=_TEXT))},
    batches={"type": "array", "items": closed(["id", "kind", "label", "items", "files"], id=_TEXT, kind={"enum": list(BATCHES)}, label=_TEXT,
                                             items=_COUNT, files=_COUNT)},
    # One row per content: the same picture in several files is drawn once and replaced everywhere.
    items={"type": "array", "items": closed(
        ["id", "kind", "batch", "files", "use"], id=_ID, kind={"enum": list(KINDS)}, batch=_TEXT,
        files={"type": "array", "minItems": 1, "items": closed(["path", "bytes", "sha256"], path=_TEXT, bytes=_COUNT, sha256=SHA256,
                                                              guid={"type": ["string", "null"]})},
        use=_USE, set=_TEXT, picture=_PICTURE, spine=_SPINE,
        audio=closed(["seconds"], seconds={"type": ["number", "null"], "minimum": 0}), font=closed(["name"], name={"type": ["string", "null"]}),
        effect=closed(["particleSystems"], particleSystems=_COUNT),
        # Clues for a picture no Prefab or scene names: the feature its folder is called after, its name in code or tables.
        hints=closed([], feature=_TEXT, named={"type": "boolean"}, windows=_STRINGS), review=_STRINGS)},
    # Left out of the batches: blank 1x1 pictures that stand for art the project never received.
    missing=closed(["placeholders"], placeholders=_STRINGS),
    unread={"type": "array", "items": closed(["path", "reason"], path=_TEXT, reason=_TEXT)},
    followUps={"type": "array", "items": _ISSUE}, limitations=_STRINGS, timings={"type": "object", "additionalProperties": {"type": "number"}})}

LIBRARY_DOCUMENT = {"$schema": SCHEMA, "title": LIBRARY, **closed(
    ["contract", "greaVersion", "generatedUtc", "fingerprint", "pictures", "originals"],
    contract={"const": LIBRARY}, greaVersion=_TEXT, generatedUtc=_TEXT,
    fingerprint=closed(["version", "side"], version={"const": 1}, side=_COUNT),
    # The small pictures, xz-compressed, in the order of the rows that have any.
    pictures=closed(["path", "sha256", "bytes"], path=_TEXT, sha256=SHA256, bytes=_COUNT),
    originals={"type": "array", "items": closed(
        ["id", "kind", "files"], id=_ID, kind={"enum": list(KINDS)},
        files={"type": "array", "minItems": 1, "items": closed(["path", "sha256"], path=_TEXT, sha256=SHA256)},
        picture=closed(["width", "height", "box", "pixels", "check", "views"], width=_COUNT, height=_COUNT,
                       box={"type": "array", "items": _COUNT, "minItems": 4, "maxItems": 4}, pixels=SHA256, check=CHECK,
                       builtSizes=_SIZES, views={"enum": [0, 1, 2]}))})}

# Written by a person and kept in the game project.
DECISIONS_DOCUMENT = {"$schema": SCHEMA, "title": DECISIONS, **closed(
    ["contract"], contract={"const": DECISIONS},
    # original alone: this original may stay in the build. With picture: this picture of the build is not that original.
    pictures={"type": "array", "items": closed(["original", "reason", "confirmedBy"], original=_ID, picture=SHA256, reason=_TEXT, confirmedBy=_TEXT)},
    # Built files in an unknown format that hold no pictures; path may use * and ?.
    files={"type": "array", "items": closed(["path", "reason", "confirmedBy"], path=_TEXT, reason=_TEXT, confirmedBy=_TEXT)})}

_PLACE = closed(["file"], file=_TEXT, name=_TEXT, type=_TEXT, atlas=_TEXT, loadPath=_TEXT, sources=_STRINGS, scenes=_STRINGS,
                size={"type": "array", "items": _COUNT}, picture=SHA256, thumbnail=_TEXT)
_FINDING = closed(["original", "kind", "originalPaths", "foundBy", "places"], original=_ID, kind={"enum": ["residue", "review"]},
                  originalPaths=_STRINGS, foundBy={"type": "array", "items": {"enum": ["file", "pixels", "likeness"]}},
                  score=_SCORE, thumbnail=_TEXT, places={"type": "array", "minItems": 1, "items": _PLACE},
                  action=_TEXT)
RELEASE_DOCUMENT = {"$schema": SCHEMA, "title": RELEASE, **closed(
    ["contract", "purpose", "verdict", "contentSha256", "library", "thresholds", "checked", "residue", "review", "notChecked", "accepted",
     "problems", "warnings", "notes"],
    contract={"const": RELEASE}, purpose={"enum": list(PURPOSES)},
    # residue: an original is in the build. review: only unresolved likenesses. not_checked: part of the build could not be read.
    verdict={"enum": ["clean", "residue", "review", "not_checked"]}, contentSha256=SHA256,
    library=closed(["sha256", "originals", "likeness", "exact", "none"], sha256=SHA256, originals=_COUNT, likeness=_COUNT, exact=_COUNT, none=_COUNT),
    thresholds=closed(["block", "review"], block=_SCORE, review=_SCORE),
    checked=closed(["files", "textures", "sprites", "images", "distinct", "onlyExact", "plain"], files=_COUNT, textures=_COUNT, sprites=_COUNT,
                   images=_COUNT, distinct=_COUNT, onlyExact=_COUNT, plain=_COUNT),
    residue={"type": "array", "items": _FINDING}, review={"type": "array", "items": _FINDING},
    notChecked={"type": "array", "items": closed(["file", "reason"], file=_TEXT, reason=_TEXT, name=_TEXT)},
    accepted={"type": "array", "items": closed(["original", "reason", "confirmedBy"], original=_ID, picture=_SHA, reason=_TEXT, confirmedBy=_TEXT)},
    # Original files of other kinds that went into the build unchanged. They do not affect the verdict.
    otherOriginals={"type": "object", "additionalProperties": _COUNT},
    problems={"type": "array", "items": _ISSUE}, warnings={"type": "array", "items": _ISSUE}, notes=_STRINGS)}


def documents():
    return {"art-inventory.schema.json": INVENTORY_DOCUMENT, "art-library.schema.json": LIBRARY_DOCUMENT,
            "art-decisions.schema.json": DECISIONS_DOCUMENT, "release-art.schema.json": RELEASE_DOCUMENT}
