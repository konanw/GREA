"""Count Cocos Creator assets from bundle configs and import files, as published (2.x and 3.x).

The asset type of an import file is the class of its root object; packed import files hold one asset per section.
The documents are decoded with the converter's own reader (``recovery.sources.compiled``), called from here so the
signed recovery files stay unchanged. Label text is counted from the decoded Prefabs and scenes.
"""

import json
import re
from pathlib import PurePosixPath

from grea.recovery.sources.compiled import ADAPTERS, ParseError, decode_document

CONFIG = re.compile(r"(^|/)config(\.[0-9a-f]{5,})?\.json$")
UUID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-zA-Z+/]{22,23})(@[0-9a-f]+)?")
# Asset class -> analysis kind.
TYPES = {"cc.Prefab": "prefab", "cc.SceneAsset": "scene", "cc.AudioClip": "audio", "cc.Texture2D": "image",
         "cc.SpriteFrame": "sprite", "cc.SpriteAtlas": "atlas", "cc.ImageAsset": "image", "cc.TextureCube": "image",
         "sp.SkeletonData": "spine", "dragonBones.DragonBonesAsset": "dragonbones",
         "dragonBones.DragonBonesAtlasAsset": "dragonbones-atlas", "cc.JsonAsset": "config", "cc.TextAsset": "config",
         "cc.Material": "material", "cc.EffectAsset": "shader", "cc.AnimationClip": "animation",
         "cc.ParticleAsset": "effect", "cc.VideoClip": "video", "cc.TTFFont": "font", "cc.BitmapFont": "font",
         "cc.LabelAtlas": "font", "cc.Mesh": "model", "cc.Skeleton": "model", "cc.TiledMapAsset": "config",
         "cc.AnimationGraph": "animation", "cc.Asset": "other", "cc.BufferAsset": "other", "cc.RenderTexture": "image"}
LABELS = ("cc.Label", "cc.RichText", "cc.EditBox")
TEXT_FIELDS = ("_string", "_N$string", "string", "_placeholder", "_N$placeholder")


def configs(members):
    """(bundle folder, config) for every Creator bundle config of the package."""
    found = []
    for member in members:
        if not CONFIG.search(member.path) or member.size > 64 * 1024 * 1024:
            continue
        try:
            value = json.loads(member.read())
        except (ValueError, UnicodeError, RecursionError):
            continue
        if isinstance(value, dict) and isinstance(value.get("uuids"), list) and ("paths" in value or "types" in value):
            found.append((member, str(PurePosixPath(member.path).parent), value))
    return found


def _instances(document):
    """(root class, instances) of one import document or pack section."""
    if isinstance(document, list) and document and isinstance(document[0], dict) and "__type__" in document[0]:
        return document[0]["__type__"], document  # editor-style serialization
    if isinstance(document, dict) and "__type__" in document:
        return document["__type__"], [document]
    decoded = decode_document(document, ADAPTERS[0])
    instances = decoded.get("instances", [])
    root = decoded.get("root", 0)
    kind = instances[root].get("__type__") if isinstance(root, int) and 0 <= root < len(instances) and isinstance(
        instances[root], dict) else None
    return kind, instances


def _texts(instances):
    count = 0
    for item in instances:
        if isinstance(item, dict) and item.get("__type__") in LABELS:
            if any(isinstance(item.get(name), str) and item[name].strip() for name in TEXT_FIELDS):
                count += 1
    return count


def census(members):
    """Asset counts by kind, label texts, scenes and the reasons why some import files could not be classified."""
    by_path = {member.path: member for member in members}
    result = dict(bundles=[], kinds={}, texts=0, textFiles=0, unread=[], scenes=0, packed=0, imports=0)
    for config_member, folder, config in configs(members):
        prefix = folder + "/" if folder not in ("", ".") else ""
        base = config.get("importBase", "import")
        name = config.get("name") or PurePosixPath(folder).name
        result["bundles"].append(dict(name=name, location=config_member.location, assets=len(config["uuids"]),
                                      version=config.get("engineVersion")))
        scenes = config.get("scenes")
        result["scenes"] += len(scenes) if isinstance(scenes, dict) else 0
        packs = config.get("packs") if isinstance(config.get("packs"), dict) else {}
        for path, member in by_path.items():
            if not path.startswith(prefix + base + "/") or not path.endswith(".json"):
                continue
            stem = PurePosixPath(path).name.split(".")[0]
            result["imports"] += 1
            try:
                document = json.loads(member.read())
                if stem in packs or (isinstance(document, list) and len(document) == 6 and isinstance(document[0], int)):
                    sections = decode_document(document, ADAPTERS[1])["sections"]
                    rows = [(row["document"].get("instances", [])[row["document"].get("root", 0)].get("__type__"),
                             row["document"].get("instances", [])) for row in sections]
                    result["packed"] += len(rows)
                elif isinstance(document, dict) and document.get("type") == "cc.Texture2D":
                    rows = [("cc.Texture2D", [])] * len(str(document.get("data", "")).split("|"))
                    result["packed"] += len(rows)
                else:
                    rows = [_instances(document)]
            except (ParseError, ValueError, UnicodeError, RecursionError, KeyError, IndexError, TypeError,
                    AttributeError) as error:
                result["unread"].append(dict(location=member.location, reason=type(error).__name__ + ": " + str(error)[:200]))
                continue
            for kind, instances in rows:
                result["kinds"][kind or "unknown"] = result["kinds"].get(kind or "unknown", 0) + 1
                if kind in ("cc.Prefab", "cc.SceneAsset"):
                    texts = _texts(instances)
                    result["texts"] += texts
                    result["textFiles"] += 1
    return result


def kind_counts(kinds):
    """Asset counts per analysis kind, with the classes behind each kind."""
    counts, classes = {}, {}
    for name, count in kinds.items():
        kind = TYPES.get(name, "other")
        counts[kind] = counts.get(kind, 0) + count
        classes.setdefault(kind, {})[name] = count
    return counts, classes
