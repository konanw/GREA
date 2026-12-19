"""Gameplay, art and monetization analysis: the evidence GREA extracts and the judgments an analyst writes on it.

``grea-gameplay-evidence/1`` is written by ``grea analyze gameplay-evidence``: interface text, config tables, products,
system terms, content counts and art statistics, each row naming its evidence by id. ``grea-analysis-judgments/1`` is
written by the analyst (a model or a person) following the analysis skill: genre, core loop, progression,
monetization, art style with image prompts, and competitors with their sources. ``grea analyze report`` combines both
with the package analysis; the report shows conclusions only, judgments marked as such.
"""

from .qa_smoke import closed

EVIDENCE_CONTRACT = "grea-gameplay-evidence/1"
JUDGMENTS_CONTRACT = "grea-analysis-judgments/1"
TERMS_CONTRACT = "grea-gameplay-terms/1"
ANIMATIONS_CONTRACT = "grea-analysis-animations/1"
EVIDENCE_FILENAME = "gameplay-evidence.schema.json"
JUDGMENTS_FILENAME = "analysis-judgments.schema.json"
TERMS_FILENAME = "gameplay-terms.schema.json"
ANIMATIONS_FILENAME = "analysis-animations.schema.json"

GROUPS = ("monetization", "currency", "progression", "content", "social", "retention", "meta")
ART_PARTS = ("ui", "scene", "icon", "character", "effect")
PICTURE_SECTIONS = ("overview", "gameplay", "content", "progression", "monetization", "art")
CONTENT_KINDS = ("stage", "dungeon", "versus", "social", "event", "other")
TOPICS = (*GROUPS, "art", "system", "other")

_TEXT = {"type": "string"}
_SHORT = {"type": "string", "minLength": 1, "maxLength": 400}
_LONG = {"type": "string", "minLength": 1, "maxLength": 4000}
_IDS = {"type": "array", "items": _TEXT}
_COUNT = {"type": "integer", "minimum": 0}
_HEX = {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"}
_DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}"}
_PERIOD = {"type": "string", "pattern": r"^\d{4}(-\d{2}){0,2}$"}  # a day, a month or a year
_SHA = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
_NOTE = closed(["item", "reason", "need"], item=_TEXT, reason=_TEXT, need=_TEXT)

_PALETTE = {"type": "array", "items": closed(["hex", "share"], hex=_HEX, share={"type": "number", "minimum": 0, "maximum": 1})}
_PICTURES = closed(
    ["id", "label", "images", "sampled"],
    id=_TEXT, label=_TEXT, images=_COUNT, sampled=_COUNT, placeholders=_COUNT,
    # Median width and height, and the share of pictures by size class.
    size={"type": "array", "items": _COUNT}, sizes={"type": "object"}, transparent={"type": "number"},
    brightness={"type": "number"}, saturation={"type": "number"}, colorfulness={"type": "number"},
    edges={"type": "number"}, palette=_PALETTE, resolutions={"type": "object"},
    # The contact sheet below the output folder, for looking at the style.
    sheet=_TEXT, examples=_IDS, evidence=_IDS)

EVIDENCE_DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": EVIDENCE_CONTRACT,
    **closed(
        ["contract", "greaVersion", "status", "generatedUtc", "source", "texts", "terms", "configs", "products",
         "content", "art", "evidence", "coverage", "limitations"],
        contract={"const": EVIDENCE_CONTRACT}, greaVersion=_TEXT, status={"enum": ["ok", "partial", "not_checked"]},
        generatedUtc=_TEXT,
        source=closed(["name", "sha256"], name=_TEXT, sha256=_SHA, engine=_TEXT, analysisSha256=_SHA),
        texts=closed(["total", "unique", "assets", "code"], total=_COUNT, unique=_COUNT, assets=_COUNT, code=_COUNT,
                     # Texts by asset: [{asset, bundle, kind, texts: [..]}], cut to a budget.
                     byAsset={"type": "array"}, codeStrings=_IDS, data=_COUNT, truncated={"type": "boolean"},
                     evidence=_IDS),
        # System terms found in texts, class names, config names and asset paths.
        terms={"type": "array", "items": closed(
            ["id", "name", "group", "hits", "evidence"], id=_TEXT, name=_TEXT, group={"enum": list(GROUPS)},
            hits=_COUNT, texts=_IDS, classes=_IDS, configs=_IDS, assets=_IDS, evidence=_IDS)},
        configs=closed(["tables"], tables={"type": "array", "items": closed(
            ["name", "topic", "format", "evidence"], name=_TEXT, topic={"enum": list(TOPICS)}, terms=_IDS,
            format={"enum": ["json", "text", "encoded", "binary", "missing", "decoded", "csv", "asset"]}, bytes=_COUNT, files=_COUNT, rows=_COUNT, sheets=_COUNT,
            fields=_IDS, fieldsFrom={"enum": ["table", "code"]}, sample={"type": "array"}, evidence=_IDS)}),
        # total: rows with a price of their own; linked: packs of other tables that are bought through one of them.
        products=closed(["items", "pricePoints", "apis"], total=_COUNT, linked=_COUNT,
                        # Priced rows by price, over every one found (items may be cut to a budget).
                        tiers={"type": "array", "items": closed(["price", "products"], price={"type": "number"}, products=_COUNT)},
                        items={"type": "array", "items": closed(
                            ["id", "table", "evidence"], id=_TEXT, table=_TEXT, sheet=_TEXT, name=_TEXT, price={"type": "number"},
                            # charge: the priced row this product is bought through.
                            kind=_TEXT, charge=_TEXT, fields={"type": "object"}, evidence=_IDS)},
                        pricePoints={"type": "array", "items": closed(["price", "mentions"], price={"type": "number"},
                                                                      mentions=_COUNT, examples=_IDS)},
                        apis={"type": "object"}),
        content=closed(["counts", "modes"],
                       counts={"type": "array", "items": closed(["id", "label", "count", "method", "evidence"], id=_TEXT,
                                                                label=_TEXT, count=_COUNT, method=_TEXT, evidence=_IDS,
                                                                # Chapters, stages or floors: their unit, the highest number,
                                                                # the table, and the rows below the chapters.
                                                                unit=_TEXT, highest=_COUNT, table=_TEXT, entries=_COUNT)},
                       modes={"type": "array", "items": closed(["id", "name", "assets"], id=_TEXT, name=_TEXT, prefabs=_COUNT,
                                                               assets=_IDS, classes=_IDS, evidence=_IDS)}),
        art=closed(["parts", "screens"], parts={"type": "array", "items": _PICTURES},
                   screens={"oneOf": [{"type": "null"}, _PICTURES]}),
        evidence={"type": "array", "items": closed(["id", "location", "kind"], id=_TEXT, location=_TEXT, kind=_TEXT,
                                                    detail=_TEXT)},
        coverage={"type": "array", "items": _NOTE},
        limitations=_IDS),
}

_JUDGED = {"evidence": _IDS}
_ITEM = closed(["name", "detail"], name=_SHORT, detail=_LONG, kind=_SHORT, evidence=_IDS)
_SOURCE = closed(["title", "url", "accessed"], title=_SHORT, url={"type": "string", "pattern": "^https?://"},
                 accessed=_DATE, publisher=_SHORT)
_FIGURE = {"oneOf": [{"type": "null"}, closed(["value", "source"], value=_SHORT, source={"type": "integer", "minimum": 0},
                                              asOf=_PERIOD)]}

# Moving diagrams of the report: nodes and the links between them.
_NODE_ID = {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]*$"}


def _loop(node_kinds, link_kinds=None):
    link = {"from": _NODE_ID, "to": _NODE_ID, "label": _SHORT, "detail": _LONG, "evidence": _IDS}
    if link_kinds:
        link["kind"] = {"enum": list(link_kinds)}
    return closed(["nodes", "links"], summary=_LONG, nodes={"type": "array", "minItems": 3, "items": closed(
        ["id", "name", "kind"], id=_NODE_ID, name={"type": "string", "minLength": 1, "maxLength": 24}, kind={"enum": list(node_kinds)},
        # A figure the material states, such as "20 章".
        amount={"type": "string", "minLength": 1, "maxLength": 40}, detail=_LONG, evidence=_IDS)},
        links={"type": "array", "items": closed(["from", "to", *(["kind"] if link_kinds else [])], **link)}, **_JUDGED)


JUDGMENTS_DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": JUDGMENTS_CONTRACT,
    **closed(
        ["contract", "analyst", "judgedUtc"],
        contract={"const": JUDGMENTS_CONTRACT}, analyst=_SHORT, judgedUtc=_DATE,
        # Names of the original game and its makers. Not shown; image prompts must not contain them.
        names={"type": "array", "items": _SHORT},
        # The gameplay evidence the judgments were made on: the file itself (sha256), or the package it was extracted
        # from (source, its source.sha256), which stays the same when the evidence is extracted again.
        gameplayEvidence={**closed([], sha256=_SHA, source=_SHA), "minProperties": 1},
        # The first page: what the game is in one sentence, how it plays, how it earns, and the overall verdict.
        overview=closed(["positioning"], name=_SHORT, theme=_SHORT, platform=_SHORT, positioning=_SHORT, gameplay=_LONG,
                        business=_LONG, verdict=_LONG, conclusions={"type": "array", "items": _LONG}, **_JUDGED),
        # Screens of the recording (by id) or main windows (by feature name) that stand for a section of the report.
        pictures={"type": "array", "items": {**closed(
            ["section"], section={"enum": list(PICTURE_SECTIONS)}, screen=_SHORT, window=_SHORT, caption=_SHORT),
            "oneOf": [{"required": ["screen"]}, {"required": ["window"]}]}},
        genre=closed(["primary", "summary"], primary=_SHORT, secondary={"type": "array", "items": _SHORT},
                     tags={"type": "array", "items": _SHORT}, summary=_LONG, audience=_LONG, **_JUDGED),
        coreLoop=closed(["summary", "steps"], summary=_LONG, steps={"type": "array", "minItems": 2, "items": _ITEM},
                        session=_LONG, **_JUDGED),
        # The core steps in order (the last leads to the first) and the outer systems with their way back to the core.
        playLoop=_loop(("core", "outer")),
        content=closed(["summary"], summary=_LONG, systems={"type": "array", "items": closed(
            ["name", "kind", "detail"], name=_SHORT, kind={"enum": list(CONTENT_KINDS)}, amount=_SHORT, detail=_LONG, evidence=_IDS)},
                       **_JUDGED),
        # Where resources come from (play, pay), where they are spent (sink), and what the spending leads back to.
        resourceLoop=_loop(("play", "pay", "resource", "sink"), ("produce", "consume", "exchange", "back")),
        progression=closed(["summary"], summary=_LONG, lines={"type": "array", "items": _ITEM},
                           currencies={"type": "array", "items": _ITEM}, **_JUDGED),
        monetization=closed(["summary", "model"], summary=_LONG, model=_SHORT,
                            systems={"type": "array", "items": _ITEM}, **_JUDGED),
        art=closed(["summary", "parts"], summary=_LONG, palette={"type": "array", "items": _HEX},
                   parts={"type": "array", "items": closed(["part", "style", "prompt"], part={"enum": list(ART_PARTS[:4])},
                                                           style=_LONG, prompt=_LONG, negative=_LONG, evidence=_IDS)}),
        competitors=closed(["searched", "items"], searched=_DATE, summary=_LONG, queries={"type": "array", "items": _SHORT},
                           items={"type": "array", "items": closed(
                               ["name", "similarity", "sources"], name=_SHORT, developer=_SHORT, platform=_SHORT,
                               similarity=_LONG, difference=_LONG,
                               # A market figure is shown only with the index of the source it comes from.
                               market=closed([], downloads=_FIGURE, revenue=_FIGURE, rank=_FIGURE, rating=_FIGURE),
                               sources={"type": "array", "minItems": 1, "items": _SOURCE})}),
        highlights=closed([], strengths={"type": "array", "items": _ITEM}, weaknesses={"type": "array", "items": _ITEM},
                          lessons={"type": "array", "items": _ITEM}),
        notCovered={"type": "array", "items": _NOTE}),
}

TERMS_DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": TERMS_CONTRACT,
    **closed(["contract", "systems", "art"], contract={"const": TERMS_CONTRACT},
             systems={"type": "array", "items": closed(
                 ["id", "name", "group"], id={"type": "string", "pattern": "^[a-z0-9][a-z0-9-]*$"}, name=_TEXT,
                 group={"enum": list(GROUPS)},
                 # Words looked for in interface text, matched as substrings.
                 text={"type": "array", "items": _TEXT},
                 # English words matched against the words of class, config and asset names ("month card").
                 names={"type": "array", "items": _TEXT},
                 # A config of this system that lists products.
                 mode={"type": "boolean"})},
             # Words of asset paths that tell the art part of a picture, tried in this order.
             art={"type": "array", "items": closed(["part", "words"], part={"enum": list(ART_PARTS)},
                                                   words={"type": "array", "items": _TEXT})}),
}

# Animated previews (GIF) of a sample of the Spine skeletons and particle effects; paths are relative to the document.
_ISSUE = closed(["code", "message"], code=_TEXT, message=_TEXT, count=_COUNT, details={})
ANIMATIONS_DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": ANIMATIONS_CONTRACT,
    **closed(["contract", "greaVersion", "status", "generatedUtc", "items", "totals", "coverage"],
             contract={"const": ANIMATIONS_CONTRACT}, greaVersion=_TEXT, status={"enum": ["ok", "partial", "not_checked"]},
             generatedUtc=_TEXT,
             items={"type": "array", "items": closed(
                 ["id", "path", "kind", "part", "gif", "still", "size", "bytes", "frames", "seconds"], id=_TEXT, path=_TEXT,
                 kind={"enum": ["spine", "particles"]}, part={"enum": ["character", "effect"]}, gif=_TEXT, still=_TEXT,
                 size={"type": "array", "items": _COUNT, "minItems": 2, "maxItems": 2}, bytes=_COUNT, frames=_COUNT,
                 seconds={"type": "number", "minimum": 0},
                 # Names of the animations played, and how many the skeleton has.
                 played=_IDS, animations=_COUNT)},
             totals={"type": "object", "additionalProperties": _COUNT},
             project=closed(["path"], path=_TEXT, copy=_TEXT), coverage={"type": "array", "items": _NOTE},
             followUps={"type": "array", "items": _ISSUE}, limitations=_IDS,
             timings={"type": "object", "additionalProperties": {"type": "number"}}),
}


def documents():
    return {EVIDENCE_FILENAME: EVIDENCE_DOCUMENT, JUDGMENTS_FILENAME: JUDGMENTS_DOCUMENT, TERMS_FILENAME: TERMS_DOCUMENT,
            ANIMATIONS_FILENAME: ANIMATIONS_DOCUMENT}
