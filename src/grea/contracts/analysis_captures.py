"""Results of the second analysis phase: interface pictures, recording keyframes and their pairing.

Keyframes come from cutting a recording into scenes; pairs score each recorded screen against rendered interface
pictures. Scores are computed, never judged by a model; a person (or, marked as such, a model) confirms a pair by a
decision that is recorded next to the scores.
"""

from .qa_smoke import closed

CAPTURES = "grea-analysis-captures/1"
CANDIDATES = "grea-analysis-ui-candidates/1"
SHOTS = "grea-analysis-prefab-shots/1"
KEYFRAMES = "grea-analysis-keyframes/1"
PAIRS = "grea-analysis-pairs/1"
DECISIONS = "grea-analysis-pair-decisions/1"
STATUS = ("ok", "partial", "not_checked")
VERDICTS = ("confident", "ambiguous", "unmatched")
DECIDERS = ("human", "model")

_TEXT = {"type": "string"}
_SECONDS = {"type": "number", "minimum": 0}
_SCORE = {"type": "number", "minimum": 0, "maximum": 1}
_SHA = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
_SIZE = {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 2, "maxItems": 2}
_ISSUE = closed(["code", "message"], code=_TEXT, message=_TEXT, count={"type": "integer", "minimum": 0}, details={},
                command={"type": "array", "items": _TEXT})


def _document(contract, required, **properties):
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": contract,
            **closed(["contract", "greaVersion", "status", "generatedUtc", *required], contract={"const": contract},
                     greaVersion=_TEXT, status={"enum": list(STATUS)}, generatedUtc=_TEXT,
                     followUps={"type": "array", "items": _ISSUE}, limitations={"type": "array", "items": _TEXT},
                     **properties)}


# Rendered interface pictures. image is relative to the document; transparent pixels are outside the interface.
SHOTS_DOCUMENT = _document(
    SHOTS, ["shots"],
    canvas=closed(["size"], size=_SIZE, reference=_SIZE),
    project=closed(["path"], path=_TEXT, copy={"enum": ["clone", "copy"]}, kept={"type": "boolean"}),
    shots={"type": "array", "items": closed(
        ["id", "status"], id=_TEXT, image=_TEXT, status={"enum": ["ok", "failed"]}, prefab=_TEXT, size=_SIZE,
        opaqueShare=_SCORE, error=_ISSUE, rank={"type": "integer", "minimum": 1}, key={"type": "boolean"},
        score={"type": "number"}, nodes={"type": "integer", "minimum": 0},
        missingScripts={"type": "integer", "minimum": 0},
        # Root rectangle on the picture as fractions (left, top, right, bottom).
        bounds={"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
        texts={"type": "array", "items": _TEXT}, feature=_TEXT,
        # Share of the opaque part on an edge (little for a plain panel or a bare frame) and a top or bottom bar.
        detail={"type": "number", "minimum": 0}, spread={"type": "number", "minimum": 0, "maximum": 1},
        # Image slots without a picture (set at run time) and pictures the project does not hold.
        emptyImages={"type": "integer", "minimum": 0}, missingPictures={"type": "integer", "minimum": 0},
        band={"enum": ["top", "bottom"]})},
    features={"type": "array", "items": {"$ref": "#/$defs/feature"}},
    selection=closed([], windows={"type": ["integer", "null"]}, every={"type": "boolean"}, recording={"type": "boolean"}),
    coreMissing={"type": "array", "items": {"enum": ["login", "mainCity", "navBar"]}},
    timings={"type": "object", "additionalProperties": {"type": "number"}})

# One row per feature (a folder of interfaces): its main window, or why it has none.
FEATURE = closed(["feature", "system", "prefabs", "selected"], feature=_TEXT, system=_TEXT,
                 prefabs={"type": "integer", "minimum": 1}, main={"type": ["string", "null"]},
                 best=_TEXT, score={"type": "number"}, selected={"type": "boolean"},
                 # role: a core screen fixed by structure; why: how it was told; seen: recorded screens it matched;
                 # replaced: the higher-scored picture that came out almost empty.
                 role={"enum": ["login", "mainCity", "navBar"]}, why=_TEXT, seen={"type": "integer", "minimum": 0},
                 replaced=_TEXT, reason={"enum": ["limit", "noCredibleMain", "emptyOnly"]},
                 # classes: distinct game classes on the feature's Prefabs; doubts: signs the pick may be no main window.
                 classes={"type": "integer", "minimum": 0},
                 doubts={"type": "array", "items": {"enum": ["replacedEmpty", "subFolder", "subWindowName"]}})
SHOTS_DOCUMENT["$defs"] = {"feature": FEATURE}

# Interface Prefabs of a converted project grouped into features, with one credible main window chosen per feature by
# written-down reasons; the choice never decides a pairing.
CANDIDATES_DOCUMENT = _document(
    CANDIDATES, ["project", "canvas", "prefabs"],
    project=closed(["path", "prefabs", "interfaces"], path=_TEXT, prefabs={"type": "integer", "minimum": 0},
                   interfaces={"type": "integer", "minimum": 0}, other={"type": "integer", "minimum": 0}),
    canvas=closed(["reference", "method"], reference=_SIZE, match={"type": "number", "minimum": 0, "maximum": 1},
                  method={"enum": ["scene CanvasScaler", "default"]}),
    parameters={"type": "object"},
    root=_TEXT, features={"type": "array", "items": FEATURE}, startScene={"type": ["string", "null"]},
    core=closed([], login={"type": ["string", "null"]}, mainCity={"type": ["string", "null"]},
                navBar={"type": ["string", "null"]}),
    coreMissing={"type": "array", "items": {"enum": ["login", "mainCity", "navBar"]}},
    prefabs={"type": "array", "items": closed(
        ["path", "guid", "name", "score", "reasons", "rank", "key"], path=_TEXT, guid=_TEXT, name=_TEXT,
        feature=_TEXT, common={"type": "boolean"}, credible={"type": "boolean"}, startup={"type": "boolean"},
        classes={"type": "array", "items": _TEXT}, emptyImages={"type": "integer", "minimum": 0},
        missingPictures={"type": "integer", "minimum": 0},
        empty={"type": "boolean"}, depth={"type": "integer", "minimum": 0},
        size={"type": ["array", "null"], "items": {"type": "number"}}, stretch={"type": "boolean"},
        nodes={"type": "integer", "minimum": 0}, buttons={"type": "integer", "minimum": 0},
        labels={"type": "integer", "minimum": 0}, images={"type": "integer", "minimum": 0},
        texts={"type": "array", "items": _TEXT}, pictures={"type": "array", "items": _TEXT},
        missingScripts={"type": "integer", "minimum": 0},
        references=closed(["code", "nested"], code={"type": "integer", "minimum": 0}, nested={"type": "integer", "minimum": 0}),
        score={"type": "number"}, reasons={"type": "array", "items": closed(["reason", "points"], reason=_TEXT, points={"type": "number"})},
        rank={"type": "integer", "minimum": 1}, key={"type": "boolean"})},
    timings={"type": "object", "additionalProperties": {"type": "number"}})

KEYFRAMES_DOCUMENT = _document(
    KEYFRAMES, ["recordings", "parameters", "segments", "screens"],
    recordings={"type": "array", "items": closed(
        ["name", "sha256", "bytes", "offset", "duration", "size", "crop", "samples"],
        name=_TEXT, sha256=_SHA, bytes={"type": "integer", "minimum": 0}, offset=_SECONDS, duration=_SECONDS,
        # size: decoded picture size; crop: the game area inside it (left, top, right, bottom).
        size=_SIZE, crop={"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 4, "maxItems": 4},
        cropMethod={"enum": ["none", "given", "auto"]}, samples={"type": "integer", "minimum": 0})},
    parameters={"type": "object"},
    # Times are seconds on one timeline over all recordings, at the nominal sample times.
    segments={"type": "array", "items": closed(
        ["index", "recording", "start", "end", "transition"],
        index={"type": "integer", "minimum": 0}, recording={"type": "integer", "minimum": 0}, start=_SECONDS,
        end=_SECONDS, transition={"type": "boolean"}, screen=_TEXT,
        # Left out on request (--exclude): no keyframe is kept.
        excluded={"type": "boolean"},
        keyframe=closed(["time", "image", "stability"], time=_SECONDS, image=_TEXT, stability={"type": "number"}))},
    screens={"type": "array", "items": closed(
        ["id", "image", "firstSeen", "seconds", "segments"], id=_TEXT, image=_TEXT, firstSeen=_SECONDS,
        seconds=_SECONDS, segments={"type": "array", "items": {"type": "integer", "minimum": 0}})},
    timings={"type": "object", "additionalProperties": {"type": "number"}})

_CANDIDATE = closed(["shot", "score", "parts"], shot=_TEXT, score=_SCORE, prefab=_TEXT,
                    parts=closed(["ssim", "edges", "colour", "hash"], ssim=_SCORE, edges=_SCORE, colour=_SCORE,
                                 hash=_SCORE, coverage=_SCORE),
                    shift={"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2})
_DECISION = closed(["shot", "by"], shot={"type": ["string", "null"]}, by={"enum": list(DECIDERS)}, note=_TEXT)

PAIRS_DOCUMENT = _document(
    PAIRS, ["keyframes", "shots", "parameters", "screens", "summary"],
    keyframes=closed(["path", "sha256"], path=_TEXT, sha256=_SHA),
    shots=closed(["path", "sha256", "count"], path=_TEXT, sha256=_SHA, count={"type": "integer", "minimum": 0}),
    parameters={"type": "object"},
    screens={"type": "array", "items": closed(
        ["screen", "image", "verdict", "candidates"], screen=_TEXT, image=_TEXT, firstSeen=_SECONDS,
        seconds=_SECONDS, verdict={"enum": list(VERDICTS)}, candidates={"type": "array", "items": _CANDIDATE},
        decision=_DECISION)},
    # The best recorded screen of every picture, to list interfaces never seen in the recording.
    shotsBest={"type": "array", "items": closed(["shot", "score"], shot=_TEXT, score=_SCORE,
                                                screen={"type": ["string", "null"]}, prefab=_TEXT)},
    summary={"type": "object", "additionalProperties": {"type": "integer", "minimum": 0}},
    timings={"type": "object", "additionalProperties": {"type": "number"}})

DECISIONS_DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": DECISIONS,
    **closed(["contract", "pairsSha256", "decisions"], contract={"const": DECISIONS}, pairsSha256=_SHA,
             decisions={"type": "array", "items": closed(["screen", "shot", "by"], screen=_TEXT,
                                                         shot={"type": ["string", "null"]},
                                                         by={"enum": list(DECIDERS)}, note=_TEXT)}),
}


_STEP = closed(["status"], status={"enum": ["ok", "partial", "not_checked", "not_covered", "not_run", "blocked"]},
               path=_TEXT, reason=_ISSUE, seconds={"type": "number", "minimum": 0},
               timings={"type": "object", "additionalProperties": {"type": "number"}})

# The second phase as one step: which parts ran, which are not covered, and the main result the report reads.
CAPTURES_DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": CAPTURES,
    **closed(["contract", "greaVersion", "status", "generatedUtc", "steps", "main"], contract={"const": CAPTURES},
             greaVersion=_TEXT, status={"enum": ["ok", "partial", "not_checked", "not_covered", "blocked"]},
             generatedUtc=_TEXT, engine={"type": ["string", "null"]}, main={"type": ["string", "null"]},
             steps=closed(["project", "candidates", "shots", "keyframes", "pairs"], project=_STEP, candidates=_STEP,
                          shots=_STEP, keyframes=_STEP, pairs=_STEP),
             followUps={"type": "array", "items": _ISSUE}, timings={"type": "object", "additionalProperties": {"type": "number"}}),
}


def documents():
    return {"analysis-captures.schema.json": CAPTURES_DOCUMENT, "analysis-ui-candidates.schema.json": CANDIDATES_DOCUMENT, "analysis-prefab-shots.schema.json": SHOTS_DOCUMENT, "analysis-keyframes.schema.json": KEYFRAMES_DOCUMENT,
            "analysis-pairs.schema.json": PAIRS_DOCUMENT, "analysis-pair-decisions.schema.json": DECISIONS_DOCUMENT}
