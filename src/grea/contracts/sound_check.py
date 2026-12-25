"""What a sound check asks for: limits for each kind of sound, limits for a recording of the game, and what a person already accepted.

Every number here is an example that worked in one game. A project sets its own after listening."""

CONTRACT = "grea-sound-rules/1"
REPORT = "grea-sound-check/1"
FILENAME = "sound-rules.schema.json"

# Of one sound file. None switches a check off; what a project leaves out keeps the value given here.
LIMITS = {
    "longest": 5,           # seconds
    "loudest": -8,          # decibels of the loudest fifth of a second as an ear weighs it; 0 is full scale
    "quietest": -45,
    "apart": 15,            # decibels louder or quieter than the middle of its group
    "ring": {"spike": 12, "pitch": 0.5, "lowest": 300},
    "clipped": 3,           # places where the wave is cut off at full scale
    "step": 0.05,           # share of full scale at which a sound may begin or end
}
# Of a recording. ``often`` holds stricter limits for sounds that are heard all the time.
RECORDING = {
    "perMinute": 30,        # starts of one sound in its busiest minute
    "row": {"count": 7, "gap": 1.2},   # starts of one sound, each within so many seconds of the one before
    "together": 8,          # sounds at the same time, without loops
    "same": 3,              # the same sound at the same time
    "often": {"perMinute": 10, "spike": 10, "pitch": 0.4, "high": 0.4},
}

_TEXT = {"type": "string", "minLength": 1}
_COUNT = {"type": "integer", "minimum": 1}
_SHARE = {"type": "number", "minimum": 0, "maximum": 1}
_MORE = {"type": "number", "exclusiveMinimum": 0}


def _off(rule):
    return {"anyOf": [rule, {"type": "null"}]}


def _object(properties, required=()):
    return {"type": "object", "additionalProperties": False, "properties": properties, **({"required": list(required)} if required else {})}


_LIMITS = _object({
    "longest": _off(_MORE), "loudest": _off({"type": "number"}), "quietest": _off({"type": "number"}), "apart": _off(_MORE),
    "ring": _off(_object({"spike": _MORE, "pitch": _SHARE, "lowest": {"type": "number", "minimum": 0}})),
    "clipped": _off(_COUNT), "step": _off(_SHARE),
})
RULES = ("unreadable", "empty", "ring", "sharp", "too-often", "in-a-row", "same-together", "together", "clipped", "too-loud", "too-quiet",
         "uneven", "starts-with-step", "ends-with-step", "loop-step", "too-long")
_NAMES = {"type": "array", "items": _TEXT, "minItems": 1}

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    **_object({
        "contract": {"const": CONTRACT},
        "limits": _LIMITS,
        # The first group with a matching pattern takes a sound; its limits replace the general ones.
        "groups": {"type": "array", "items": _object({
            "name": _TEXT, "match": _NAMES, "loop": {"type": "boolean"}, "limits": _LIMITS}, ("name", "match"))},
        "recording": _object({
            "perMinute": _off(_MORE), "together": _off(_COUNT), "same": _off(_COUNT),
            "row": _off(_object({"count": {"type": "integer", "minimum": 2}, "gap": _MORE})),
            "often": _off(_object({"perMinute": _MORE, "spike": _MORE, "pitch": _SHARE, "high": _SHARE}))}),
        # Sounds a person listened to and wants to keep as they are.
        "accepted": {"type": "array", "items": _object({
            "match": _NAMES, "rules": {"type": "array", "items": {"enum": list(RULES)}, "minItems": 1}, "reason": _TEXT}, ("match", "reason"))},
    }, ("contract",)),
}


def documents():
    return {FILENAME: SCHEMA}
