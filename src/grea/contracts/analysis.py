"""Result of the package analysis and the format of its identification rules.

Every conclusion is a Finding and every quantity a Metric. Both name the evidence they rest on by id, and both say
whether they are a fact, an inference or unknown. A quantity that could not be read is ``null`` with a reason, never 0.
"""

from .qa_smoke import closed

CONTRACT = "grea-analysis/1"
RULES = "grea-analysis-rules/1"
FILENAME = "analysis.schema.json"
RULES_FILENAME = "analysis-rules.schema.json"

# ok: the report is complete, open work is in followUps. partial: a main part of the package could not be read.
# not_checked: nothing analysable was found. blocked: the package must be prepared first, for example decrypted.
STATUS = ("ok", "partial", "not_checked", "blocked")
EXIT = {"ok": 0, "partial": 1, "not_checked": 3, "blocked": 3}
BASIS = ("fact", "inference", "unknown")
METRIC_BASIS = ("exact", "estimate", "unknown")
CONFIDENCE = ("high", "medium", "low")
ENGINES = ("unity", "cocos2", "cocos3", "laya", "egret", "unknown")
CATEGORIES = ("engine", "language", "scripting-backend", "ui", "network", "resource-loading", "packing", "hot-update",
              "render-pipeline", "animation", "audio", "sdk.ads", "sdk.analytics", "sdk.payment", "sdk.login",
              "sdk.push", "sdk.crash", "sdk.other", "protection.encryption", "protection.obfuscation",
              "protection.tamper")
PLATFORM_FIELDS = ("packageName", "versionName", "versionCode", "minSdk", "targetSdk", "abis", "permissions",
                   "signatures", "languages", "orientation", "label", "minigame", "buildPlatform", "designResolution",
                   "resourceVersion")
# Where a rule looks. "class" covers DEX classes, IL2CPP and .NET names and Unity script classes.
RULE_SOURCES = ("path", "file", "class", "string", "manifest-component", "manifest-meta", "permission", "native-lib")

_TEXT = {"type": "string"}
_IDS = {"type": "array", "items": _TEXT}
_COUNT = {"type": ["integer", "null"], "minimum": 0}
_ISSUE = closed(["code", "message"], code=_TEXT, message=_TEXT, count={"type": "integer", "minimum": 0}, details={},
                command={"type": "array", "items": _TEXT})

FINDING = closed(
    ["id", "category", "name", "basis", "confidence", "evidence"],
    id=_TEXT, category=_TEXT, name=_TEXT, value={}, version={"type": ["string", "null"]},
    basis={"enum": list(BASIS)}, confidence={"enum": list(CONFIDENCE)}, rule=_TEXT, evidence=_IDS,
    # Why a value is unknown, or what limits an inference.
    reason=_ISSUE, coverage={"enum": ["full", "identify"]})

METRIC = closed(
    ["id", "category", "label", "count", "bytes", "files", "basis", "confidence", "method", "evidence"],
    id=_TEXT, category=_TEXT, label=_TEXT, count=_COUNT, bytes=_COUNT, files=_COUNT,
    basis={"enum": list(METRIC_BASIS)}, confidence={"enum": list(CONFIDENCE)}, method=_TEXT, reason=_ISSUE,
    breakdown={"type": "object"}, evidence=_IDS)

DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    **closed(
        ["contract", "greaVersion", "status", "generatedUtc", "source", "engine", "platform", "stack", "scale",
         "volumes", "evidence", "followUps", "limitations", "sections"],
        contract={"const": CONTRACT}, greaVersion=_TEXT, status={"enum": list(STATUS)}, generatedUtc=_TEXT,
        source=closed(["name", "kind", "bytes", "sha256", "files"], name=_TEXT,
                      kind={"enum": ["apk", "xapk", "wxapkg", "directory"]}, bytes={"type": "integer", "minimum": 0},
                      sha256={"type": "string", "pattern": "^[0-9a-f]{64}$"}, files={"type": "integer", "minimum": 0},
                      members={"type": "array", "items": _TEXT}),
        engine=FINDING,
        platform={"type": "object", "propertyNames": {"enum": list(PLATFORM_FIELDS)}, "additionalProperties": FINDING},
        stack={"type": "array", "items": FINDING},
        scale={"type": "array", "items": METRIC},
        volumes={"type": "array", "items": closed(["kind", "label", "files", "bytes"], kind=_TEXT, label=_TEXT,
                                                   files={"type": "integer", "minimum": 0},
                                                   bytes={"type": "integer", "minimum": 0}, examples=_IDS)},
        # location: package path, "!" for a member inside a nested container, "#" for a field or object.
        evidence={"type": "array", "items": closed(["id", "location", "kind"], id=_TEXT, location=_TEXT, kind=_TEXT,
                                                    detail=_TEXT)},
        followUps={"type": "array", "items": _ISSUE},
        # Small pictures taken from the package, such as the app icon, embedded in the report.
        media={"type": "array", "items": closed(["id", "kind", "mime", "data", "evidence"], id=_TEXT,
                                                 kind={"enum": ["icon", "screenshot"]}, mime=_TEXT, data=_TEXT,
                                                 evidence=_IDS)},
        limitations={"type": "array", "items": _TEXT},
        # Later phases of the analysis add their results here; until then they are not_run.
        sections={"type": "object", "additionalProperties": closed(["status"], status={"enum": ["not_run", "ok", "partial"]},
                                                                   path=_TEXT)},
    ),
}

_MATCHER = {"type": "object", "additionalProperties": False, "required": ["in"],
            "minProperties": 2, "maxProperties": 2,
            "properties": {"in": {"enum": list(RULE_SOURCES)}, "equals": _TEXT, "contains": _TEXT, "prefix": _TEXT, "suffix": _TEXT,
                           "glob": _TEXT, "regex": {"type": "string", "maxLength": 200}}}

RULES_DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": RULES,
    **closed(["contract", "rules"], contract={"const": RULES}, rules={"type": "array", "items": closed(
        ["id", "category", "name", "basis", "confidence"],
        id={"type": "string", "pattern": "^[a-z0-9][a-z0-9.-]*$"}, category={"enum": list(CATEGORIES)}, name=_TEXT,
        # any: one matcher is enough. all: every matcher must hit, for names that are common alone.
        any={"type": "array", "minItems": 1, "items": _MATCHER}, all={"type": "array", "minItems": 2, "items": _MATCHER},
        basis={"enum": ["fact", "inference"]}, confidence={"enum": list(CONFIDENCE)}, note=_TEXT)}),
}


def documents():
    return {FILENAME: DOCUMENT, RULES_FILENAME: RULES_DOCUMENT}
