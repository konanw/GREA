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
    # What a camera sees at once in the running game. "layers" is how often a point of the screen is drawn over by see-through
    # things on average, "layersPeak" what a twentieth of the screen exceeds. Times depend on the computer, so no limit is set.
    "view": {"triangles": 150000, "draws": 150, "passes": 50, "layers": 2, "layersPeak": 8, "shadowCasters": 0, "textureMB": 48, "meshMB": 16,
             "drawMs": None, "graphicsMs": None},
    # Frames a second while nobody touches the game.
    "idle": {"framesPerSecond": 30},
}
SETTLE, SAMPLES = 1, 20    # seconds before a view is measured, and frames that are measured
RULES = ("triangles", "draws", "materials", "bones", "texture-memory", "texture-size", "texture-unpacked", "texture-no-mipmaps", "lights", "realtime-shadows",
         "effects", "transparent", "particles", "without-lod")
VIEW_RULES = ("view-triangles", "view-draws", "view-passes", "view-layers", "view-layers-peak", "view-shadows", "view-textures", "view-meshes", "view-draw-time",
              "view-graphics-time", "idle-frames")
RULES += VIEW_RULES
MEASURED = "grea-scene-views/1"    # one line for each view, written by GreaSceneMeter.cs

_TEXT = {"type": "string", "minLength": 1}
_TEXTS = {"type": "array", "items": _TEXT, "minItems": 1}
_LIMIT = {"type": ["number", "null"], "minimum": 0}


def _object(properties, required=()):
    return {"type": "object", "additionalProperties": False, "properties": properties, **({"required": list(required)} if required else {})}


_LIMITS = _object({part: _object({name: _LIMIT for name in values}) for part, values in LIMITS.items()})
_VIEW_LIMITS = _LIMITS["properties"]["view"]
_PLACE = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}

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
        # Looks at the scene that are measured in a running Player, each at a step of a scenario or once a scene is loaded.
        "views": {"type": "array", "items": {**_object({
            "id": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"}, "title": _TEXT,
            # Label of the step with "captureViewport" at which the view is measured. "scene" serves a device without a step runner.
            "at": _TEXT, "scene": _TEXT, "after": {"type": "number", "minimum": 0},
            # Name of the camera (default: the main one), and where it is put; without a place it stays where the game has it.
            "camera": _TEXT, "position": _PLACE, "rotation": _PLACE, "fieldOfView": {"type": "number", "exclusiveMinimum": 0, "maximum": 179},
            "limits": _VIEW_LIMITS}, ("id",)), "anyOf": [{"required": ["at"]}, {"required": ["scene"]}]}},
        # Frames a second when nothing is touched, counted for so many seconds after so many quiet ones.
        "idle": {**_object({"at": _TEXT, "scene": _TEXT, "after": {"type": "number", "minimum": 0, "default": 10},
                            "seconds": {"type": "number", "minimum": 1, "maximum": 600, "default": 10}}), "anyOf": [{"required": ["at"]}, {"required": ["scene"]}]},
        "settleSeconds": {"type": "number", "minimum": 0, "maximum": 60, "default": SETTLE},
        "samples": {"type": "integer", "minimum": 3, "maximum": 600, "default": SAMPLES},
        "platforms": _object({name: _object({
            "limits": _LIMITS,
            # What Unity packs textures into when their import settings leave it open. Default: the project's choice for
            # Android, astc for iOS and MiniGame, dxt for the others.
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
