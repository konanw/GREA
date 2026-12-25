"""Declarative UI step scenarios executed in a uGUI Player by GreaStepRunner.cs.

The key lists below are the single Python source for the runtime's core keys; a test keeps them equal to the
CoreScenarioKeys and CoreStepKeys arrays in targets/GreaStepRunner.cs and to the autoplay arrays in
targets/GreaStepAutoplay.cs and the walk arrays in targets/GreaStepWalk.cs. Project extensions add keys through an
extension declaration; any other key is rejected by both the checker and the Player.
"""

CONTRACT = "grea-steps/1"
EXTENSION_CONTRACT = "grea-steps-extension/1"
RESULT_CONTRACT = "grea-steps-result/1"
AUTOPLAY_RESULT_CONTRACT = "grea-autoplay-result/1"
WALK_CONTRACT = "grea-walk/1"
SCENARIO_FILENAME = "qa-steps-scenario.schema.json"
EXTENSION_FILENAME = "qa-steps-extension.schema.json"

SCENARIO_KEYS = ("id", "phase", "steps", "cases", "startupWait", "assertSeconds", "stripRichText", "note", "autoplay",
                 "platform", "walk")
AUTOPLAY_KEYS = ("tickSeconds", "stallSeconds", "startupStallSeconds", "timeoutSeconds", "rules", "flows", "closeUnknown", "note")
RULE_KEYS = ("id", "when", "do", "capture", "captureAfter", "captureEach", "holdFor", "once", "progress", "cooldown",
             "waitAfter", "max", "note")
FLOW_KEYS = ("id", "kind", "until", "maxSeconds", "note")
CONDITION_KEYS = ("root", "notRoot", "check", "args", "waitPlayer", "text", "absentText", "visible", "hidden", "active", "subtree",
                  "textPath", "textTarget")
CONDITION_CHECKS = CONDITION_KEYS[5:]    # these look at the root
WAIT_PLAYER_KEYS = ("player", "did", "sees", "times")
WALK_KEYS = ("way", "begin", "until", "seconds", "stuckSeconds", "tickSeconds", "lookSeconds", "leave", "sources", "messages",
             "limits", "note")
WALK_WAYS = ("idle", "guide", "dots", "sources")
WALK_SOURCE_KEYS = ("item", "from", "path")
WALK_MESSAGE_KEYS = ("allowed", "pressSeconds", "buttons")
# Every limit is the project's own; one that is not given is reported as not checked.
WALK_LIMIT_KEYS = ("gapSeconds", "guideGapSeconds", "reopen", "bounce", "dotTries")
STEP_KEYS = (
    "root", "label", "note", "observe", "click", "clickText", "clickHidden", "clickGraphic", "clickSprite",
    "clickOffset", "within", "itemText", "sampleClickArea", "scroll", "holdFrames", "occurrence",
    "clickOccurrence", "matchIndex", "waitClosed", "scrollTarget", "wheel", "input", "inputTarget",
    "inputText", "waitClickRoot", "waitClick", "waitClickDelay", "waitClickPriority", "dismissWaitClickRoot",
    "wait", "timeout", "assertSeconds", "waitForText", "captureViewport", "stripRichText", "text",
    "absentText", "textPath", "textTarget", "visible", "hidden", "active", "subtree", "toggle", "toggleOn",
    "slider", "sliderValue", "platform", "waitPlayer", "tell",
)
# The simulated platform SDK of com.grea.framework (SimulatedPlatform.cs); a test keeps these equal to it.
PLATFORM_OPERATIONS = (
    "privacy.state", "privacy.request", "login.login", "payment.pay", "ads.preload", "ads.show", "share.share",
    "subscriptions.request", "orders.create", "orders.query", "orders.list",
)
PLATFORM_WORDS = ("ok", "canceled", "failed", "offline", "unavailable", "unknown", "timeout", "hang", "lostReply")
PLATFORM_STATUSES = ("ok", "canceled", "failed", "unavailable", "unknown")
PLATFORM_ERRORS = ("none", "userCanceled", "callerCanceled", "timedOut", "network", "notSupported", "privacyNotAuthorized",
                   "notLoggedIn", "busy", "noFill", "rateLimited", "invalidArgument", "resultUnknown", "storage",
                   "channelError")
ORDER_STATUSES = ("pending", "paid", "granted", "rejected", "cancelled", "expired")

_TEXT = {"type": "string", "maxLength": 4096}
_NAME = {"type": "string", "minLength": 1, "maxLength": 1024}
_TEXTS = {"type": "array", "items": _TEXT, "maxItems": 256}
_NAMES = {"type": "array", "items": _NAME, "maxItems": 256}
_FLAG = {"type": "boolean"}
_SECONDS = {"type": "number", "minimum": 0, "maximum": 3600}
_COUNT = {"type": "integer", "minimum": 0, "maximum": 10000}

_NETWORK = {"enum": ["online", "offline"]}
_OUTCOME = {"$ref": "#/$defs/platformOutcome"}
PLATFORM_OUTCOME = {"oneOf": [
    {"enum": [*PLATFORM_WORDS, *ORDER_STATUSES]},
    {"type": "object", "required": ["status"], "additionalProperties": False,
     "properties": {"status": {"enum": list(PLATFORM_STATUSES)}, "error": {"enum": list(PLATFORM_ERRORS)},
                    "channelCode": _TEXT, "message": _TEXT, "network": _NETWORK}},
    {"type": "object", "required": ["orderStatus"], "additionalProperties": False,
     "properties": {"orderStatus": {"enum": list(ORDER_STATUSES)}, "network": _NETWORK}},
]}
PLATFORM = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "privacy": {"enum": ["notRequired", "authorized", "notAuthorized"]},
        "network": _NETWORK,
        "results": {"type": "object", "additionalProperties": False, "properties": {
            name: {"oneOf": [_OUTCOME, {"type": "array", "items": _OUTCOME, "maxItems": 200}]}
            for name in PLATFORM_OPERATIONS}},
    },
}

STEP_TYPES = {
    "root": _NAME, "label": _TEXT, "note": _TEXT, "observe": _NAME,
    "click": _NAME, "clickText": _TEXT, "clickHidden": _NAME, "clickGraphic": _NAME, "clickSprite": _NAME,
    "clickOffset": {"type": "object", "properties": {"x": {"type": "number", "minimum": -1, "maximum": 1},
                                                     "y": {"type": "number", "minimum": -1, "maximum": 1}},
                    "additionalProperties": False},
    "within": _NAME, "itemText": _TEXT, "sampleClickArea": _FLAG, "scroll": _FLAG, "holdFrames": _COUNT,
    "occurrence": _COUNT, "clickOccurrence": _COUNT, "matchIndex": _COUNT, "waitClosed": _FLAG,
    "scrollTarget": _NAME, "wheel": {"type": "number", "minimum": -1000, "maximum": 1000},
    "input": _NAME, "inputTarget": _NAME, "inputText": _TEXT,
    "waitClickRoot": _NAME, "waitClick": _NAME, "waitClickDelay": _SECONDS, "waitClickPriority": _TEXTS,
    "dismissWaitClickRoot": _FLAG, "wait": _SECONDS, "timeout": _SECONDS, "assertSeconds": _SECONDS,
    "waitForText": _FLAG, "captureViewport": _FLAG, "stripRichText": _FLAG,
    "text": _TEXTS, "absentText": _TEXTS, "textPath": _NAME, "textTarget": _NAME,
    "visible": _NAMES, "hidden": _NAMES, "active": _NAMES, "subtree": _NAME,
    "toggle": _NAME, "toggleOn": _FLAG, "slider": _NAME, "sliderValue": {"type": "number", "minimum": 0, "maximum": 1},
    "platform": {"$ref": "#/$defs/platform"},
    # What another player of the scene has done or sees before this step begins, and what the others are told after it.
    "waitPlayer": {"type": "object", "additionalProperties": False, "required": ["player"],
                   "properties": {"player": {**_NAME, "not": {"const": "main"}}, "did": _NAME, "sees": _NAME,
                                  "times": {"type": "integer", "minimum": 1, "maximum": 10000}},
                   "oneOf": [{"required": ["did"]}, {"required": ["sees"], "not": {"required": ["times"]}}]},
    "tell": _NAME,
}

assert tuple(STEP_TYPES) == STEP_KEYS


_POSITIVE = {"type": "number", "exclusiveMinimum": 0, "maximum": 86400}
_ID = {"type": "string", "minLength": 1, "maxLength": 200}
_ROOTS = {"oneOf": [_NAME, {**_NAMES, "minItems": 1}]}
CONDITION = {
    "type": "object",
    "properties": {"root": _ROOTS, "notRoot": _ROOTS, "check": _NAME, "args": {"type": "object"},
                   "waitPlayer": STEP_TYPES["waitPlayer"],
                   **{key: STEP_TYPES[key] for key in CONDITION_CHECKS}},
    "additionalProperties": False,
    "anyOf": [{"required": ["root"]}, {"required": ["notRoot"]}, {"required": ["check"]}, {"required": ["waitPlayer"]}],
}
AUTOPLAY = {
    "type": "object",
    "properties": {
        "tickSeconds": _POSITIVE, "stallSeconds": _POSITIVE, "startupStallSeconds": _POSITIVE, "timeoutSeconds": _POSITIVE,
        "rules": {"type": "array", "maxItems": 500, "items": {
            "type": "object",
            "properties": {"id": _ID, "when": {"$ref": "#/$defs/condition"}, "do": {"$ref": "#/$defs/step"},
                           "capture": _NAME, "captureAfter": {"type": "array", "minItems": 1, "maxItems": 20,
                                                             "items": {"type": "number", "exclusiveMinimum": 0, "maximum": 3600}},
                           "captureEach": _FLAG, "holdFor": _SECONDS, "once": _FLAG, "progress": _FLAG, "cooldown": _SECONDS,
                           "waitAfter": _SECONDS, "max": _COUNT, "note": _TEXT},
            "required": ["id", "when"], "additionalProperties": False}},
        "flows": {"type": "array", "minItems": 1, "maxItems": 200, "items": {
            # Project flow kinds carry their own parameters; the built-in "until" kind is closed by the checker.
            "type": "object",
            "properties": {"id": _ID, "kind": _NAME, "until": {"$ref": "#/$defs/condition"}, "maxSeconds": _SECONDS,
                           "note": _TEXT},
            "required": ["id"]}},
        "closeUnknown": _NAMES, "note": _TEXT,
    },
    "required": ["flows"],
    "additionalProperties": False,
}

_TIMES = {"type": "object", "properties": {"times": {"type": "integer", "minimum": 2, "maximum": 10000}, "seconds": _POSITIVE},
          "required": ["times", "seconds"], "additionalProperties": False}
WALK = {
    "type": "object",
    "properties": {
        "way": {"enum": list(WALK_WAYS)},
        "begin": {"$ref": "#/$defs/condition"}, "until": {"$ref": "#/$defs/condition"},
        "seconds": _POSITIVE, "stuckSeconds": _POSITIVE, "tickSeconds": _POSITIVE, "lookSeconds": _SECONDS, "leave": _NAMES,
        "sources": {"type": "array", "minItems": 1, "maxItems": 5000, "items": {
            "type": "object", "properties": {"item": _NAME, "from": _NAME, "path": {**_NAMES, "minItems": 1}},
            "required": list(WALK_SOURCE_KEYS), "additionalProperties": False}},
        "messages": {"type": "object", "properties": {
            "allowed": _NAMES, "pressSeconds": _POSITIVE,
            "buttons": {"type": "object", "propertyNames": _NAME, "additionalProperties": {**_NAMES, "minItems": 1}}},
            "additionalProperties": False},
        "limits": {"type": "object", "properties": {
            "gapSeconds": _POSITIVE, "guideGapSeconds": _POSITIVE, "reopen": _TIMES, "bounce": _TIMES,
            "dotTries": {"type": "integer", "minimum": 1, "maximum": 10000}}, "additionalProperties": False},
        "note": _TEXT,
    },
    "required": ["way", "seconds"],
    "additionalProperties": False,
}
assert tuple(WALK["properties"]) == WALK_KEYS and tuple(WALK["properties"]["limits"]["properties"]) == WALK_LIMIT_KEYS


def _scenario(depth):
    properties = {
        "id": {"type": "string", "minLength": 1, "maxLength": 200},
        "phase": {"type": "string", "maxLength": 200},
        "steps": {"type": "array", "items": {"$ref": "#/$defs/step"}, "maxItems": 2000},
        "startupWait": _SECONDS, "assertSeconds": _SECONDS, "stripRichText": _FLAG, "note": _TEXT,
        "platform": {"$ref": "#/$defs/platform"},
    }
    if depth == 0:
        properties["cases"] = {"type": "array", "items": {"$ref": "#/$defs/case"}, "minItems": 1, "maxItems": 500}
        properties["autoplay"] = {"$ref": "#/$defs/autoplay"}
        properties["walk"] = {"$ref": "#/$defs/walk"}
    # Extension keys are open here and closed by the checker against the declared extension keys.
    return {"type": "object", "properties": properties, "required": ["id"]}


def documents():
    scenario = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": CONTRACT,
        **_scenario(0),
        "$defs": {
            "step": {"type": "object", "properties": STEP_TYPES, "required": ["root"]},
            "case": {**_scenario(1), "required": ["id", "steps"]},
            "condition": CONDITION,
            "autoplay": AUTOPLAY,
            "walk": WALK,
            "platform": PLATFORM,
            "platformOutcome": PLATFORM_OUTCOME,
        },
    }
    key = {"type": "string", "pattern": r"^[A-Za-z][A-Za-z0-9_]*$", "maxLength": 80}
    name = {"type": "string", "pattern": r"^[A-Za-z][A-Za-z0-9_.-]*$", "maxLength": 80}
    extension = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": EXTENSION_CONTRACT,
        "type": "object",
        "properties": {
            "contract": {"const": EXTENSION_CONTRACT},
            "scenarioKeys": {"type": "array", "items": key, "uniqueItems": True, "maxItems": 200},
            "stepKeys": {"type": "array", "items": key, "uniqueItems": True, "maxItems": 400},
            "phases": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 200},
                       "uniqueItems": True, "maxItems": 100},
            "flowKinds": {"type": "array", "items": name, "uniqueItems": True, "maxItems": 100},
            "checks": {"type": "array", "items": name, "uniqueItems": True, "maxItems": 400},
        },
        "required": ["contract"],
        "additionalProperties": False,
    }
    return {SCENARIO_FILENAME: scenario, EXTENSION_FILENAME: extension}
