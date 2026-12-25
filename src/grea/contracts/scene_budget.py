"""How much a 3D scene may cost on each platform. The same budget serves the check of the project files and the measurement.

Every number here is an example for a small phone game with one main character and a fixed camera. A project sets its own."""

CONTRACT = "grea-scene-budget/1"
REPORT = "grea-scene-check/1"
FILENAME = "scene-budget.schema.json"
PLATFORMS = ("Android", "iOS", "WebGL", "MiniGame", "Standalone")

# None switches a check off.
LIMITS = {
    # Everything that stands in a scene file and is switched on, near and far together.
    "scene": {"triangles": 300000, "draws": 300, "materials": 60, "textureMB": 48, "lights": 1, "shadowLights": 0, "effects": 0,
              "transparent": 40, "particles": 1500, "withoutLod": 0},
    # One Prefab, or one mesh that stands in a scene.
    "object": {"triangles": 15000, "materials": 8, "bones": 75, "particles": 300, "lodFrom": 5000},
    "texture": {"side": 1024, "unpackedKB": 256, "mipmapsFrom": 256},
}
RULES = ("triangles", "draws", "materials", "bones", "texture-memory", "texture-size", "texture-unpacked", "texture-no-mipmaps", "lights", "realtime-shadows",
         "effects", "transparent", "particles", "without-lod")

_TEXT = {"type": "string", "minLength": 1}
_TEXTS = {"type": "array", "items": _TEXT, "minItems": 1}
_LIMIT = {"type": ["number", "null"], "minimum": 0}


def _object(properties, required=()):
    return {"type": "object", "additionalProperties": False, "properties": properties, **({"required": list(required)} if required else {})}


_LIMITS = _object({part: _object({name: _LIMIT for name in values}) for part, values in LIMITS.items()})

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": CONTRACT,
    **_object({
        "contract": {"const": CONTRACT},
        # Folder of the Unity project, relative to this file. Default: the folder of this file.
        "project": _TEXT,
        # The platform that is checked when none is given on the command line.
        "platform": {"enum": list(PLATFORMS)},
        # Patterns for paths such as Assets/Game/Scenes/*.unity; * also crosses folders. Default: everything below Assets.
        "scenes": _TEXTS, "prefabs": _TEXTS, "exclude": _TEXTS,
        "limits": _LIMITS,
        "platforms": _object({name: _object({
            "limits": _LIMITS,
            # What Unity packs textures into when their import settings leave it open.
            "packing": {"enum": ["astc", "etc2", "dxt"]}}) for name in PLATFORMS}),
        # Limits for some scenes, Prefabs or textures. The first group with a matching pattern counts.
        "groups": {"type": "array", "items": _object({"name": _TEXT, "match": _TEXTS, "limits": _LIMITS}, ("name", "match", "limits"))},
        # What was over the budget before. It may stay or shrink; more than this fails.
        "allowed": {"type": "array", "items": _object({
            "match": _TEXTS, "rule": {"enum": list(RULES)}, "value": {"type": "number", "minimum": 0}, "reason": _TEXT}, ("match", "rule", "value", "reason"))},
    }, ("contract",)),
}


def documents():
    return {FILENAME: SCHEMA}
