"""Count Cocos Creator assets from bundle configs and import files, as published (2.x and 3.x).

The asset type of an import file is the class of its root object; packed import files hold one asset per section.
The documents are decoded with the converter's own reader (``recovery.sources.compiled``), called from here so the
signed recovery files stay unchanged. Label text is counted from the decoded Prefabs and scenes.
"""

import json
import re
import tempfile
from collections import Counter
from pathlib import Path, PurePosixPath

from grea.recovery.sources.compiled import ADAPTERS, CompiledV1, ParseError, budget, decode_document

CONFIG = re.compile(r"(^|/)config(\.[0-9a-f]{5,})?\.json$")
UUID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-zA-Z+/]{22,23})(@[0-9a-f]+)?")
# Asset class -> analysis kind.
TYPES = {"cc.Prefab": "prefab", "cc.SceneAsset": "scene", "cc.AudioClip": "audio", "cc.Texture2D": "texture",
         "cc.SpriteFrame": "sprite", "cc.SpriteAtlas": "atlas", "cc.ImageAsset": "image", "cc.TextureCube": "texture",
         "sp.SkeletonData": "spine", "dragonBones.DragonBonesAsset": "dragonbones",
         "dragonBones.DragonBonesAtlasAsset": "dragonbones-atlas", "cc.JsonAsset": "config", "cc.TextAsset": "config",
         "cc.Material": "material", "cc.EffectAsset": "shader", "cc.AnimationClip": "animation",
         "cc.ParticleAsset": "effect", "cc.VideoClip": "video", "cc.TTFFont": "font", "cc.BitmapFont": "font",
         "cc.LabelAtlas": "font", "cc.Mesh": "model", "cc.Skeleton": "model", "cc.TiledMapAsset": "config",
         "cc.AnimationGraph": "animation", "cc.Asset": "other", "cc.BufferAsset": "other", "cc.RenderTexture": "texture"}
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
    if isinstance(document, dict) and isinstance(document.get("document"), list):
        document = document["document"]  # an asset kept in the editor's form, below its version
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
    """Text components with text: Label, RichText and EditBox, and project components derived from them, which keep
    the same serialized text field under a class id of their own."""
    count = 0
    for item in instances:
        if isinstance(item, dict) and (item.get("__type__") in LABELS or "_string" in item or "_N$string" in item):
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
        kinds = {}
        result["bundles"].append(dict(name=name, location=config_member.location, assets=len(config["uuids"]),
                                      version=config.get("engineVersion"), kinds=kinds))
        scenes = config.get("scenes")
        result["scenes"] += len(scenes) if isinstance(scenes, dict) else 0
        packs = config.get("packs") if isinstance(config.get("packs"), dict) else {}
        for path, member in by_path.items():
            if not path.startswith(prefix + base + "/") or not path.endswith(".json"):
                continue
            stem = PurePosixPath(path).name.split(".")[0]
            result["imports"] += 1
            try:
                rows, packed = import_rows(member.read(), stem in packs)
                result["packed"] += packed
            except (ParseError, ValueError, UnicodeError, RecursionError, KeyError, IndexError, TypeError,
                    AttributeError) as error:
                result["unread"].append(dict(location=member.location, reason=type(error).__name__ + ": " + str(error)[:200]))
                continue
            for kind, instances in rows:
                result["kinds"][kind or "unknown"] = result["kinds"].get(kind or "unknown", 0) + 1
                kinds[kind or "unknown"] = kinds.get(kind or "unknown", 0) + 1
                if kind in ("cc.Prefab", "cc.SceneAsset"):
                    texts = _texts(instances)
                    result["texts"] += texts
                    result["textFiles"] += 1
    return result


def import_rows(raw, packed=False):
    """([(root class, instances)], packed members) of one import file; a pack file holds several assets."""
    document = json.loads(raw)
    if isinstance(document, dict) and document.get("type") == "cc.Texture2D":  # the textures of one pack in 2.x
        rows = [("cc.Texture2D", [])] * len(str(document.get("data", "")).split("|"))
        return rows, len(rows)
    if packed or (isinstance(document, list) and len(document) == 6 and isinstance(document[0], int)):
        # One section at a time, so a large pack stays within the reader's per-document budget. The header they share is
        # checked once: a pack of a whole game has thousands of sections under a header of tens of thousands of values.
        header, sections, rows = document[:5], document[5] if isinstance(document[5], list) else [], []
        budget(header)
        for section in sections:
            if not isinstance(section, list):
                raise ValueError("a pack section must be an array")
            budget(section)
            decoded = CompiledV1(header + section).decode()
            instances = decoded.get("instances", [])
            root = decoded.get("root", 0)
            rows.append((instances[root].get("__type__") if isinstance(root, int) and 0 <= root < len(instances)
                         and isinstance(instances[root], dict) else None, instances))
        return rows, len(rows)
    return [_instances(document)], 0


def import_texts(files):
    """Label texts of the Prefabs and scenes in import files [(location, bytes)]: (texts, prefabs read, unread)."""
    texts = prefabs = 0
    unread = []
    for location, raw in files:
        try:
            rows, _ = import_rows(raw)
        except (ParseError, ValueError, UnicodeError, RecursionError, KeyError, IndexError, TypeError, AttributeError) as error:
            unread.append(dict(location=location, reason=type(error).__name__))
            continue
        for kind, instances in rows:
            if kind in ("cc.Prefab", "cc.SceneAsset"):
                prefabs += 1
                texts += _texts(instances)
    return texts, prefabs, unread


def kind_counts(kinds):
    """Asset counts per analysis kind, with the classes behind each kind."""
    counts, classes = {}, {}
    for name, count in kinds.items():
        kind = TYPES.get(name, "other")
        counts[kind] = counts.get(kind, 0) + count
        classes.setdefault(kind, {})[name] = count
    return counts, classes


class LooseBundle:
    """The index of a bundle config that the converter's reader refuses: pack members written as strings or as UUIDs, an
    asset in two packs of a 2.x bundle, or an identity of an unknown form. An inventory needs less certainty than a
    conversion, so such a table is read as far as it goes."""

    def __init__(self, value):
        from grea.recovery.sources.compiled import asset_key
        from grea.recovery.sources.creator38_debug_config import normalize

        try:
            value = normalize(value)
        except (ParseError, ValueError, KeyError, TypeError):
            pass
        uuids = value.get("uuids")
        if not isinstance(uuids, list) or not all(isinstance(key, str) for key in uuids):
            raise ValueError("the bundle config has no table of identities")
        if any(len(key) > 128 for key in uuids):
            raise ValueError("the game packs its bundle configs in a format of its own")
        self.keys = []
        for key in uuids:
            try:
                self.keys.append(asset_key(key))
            except ParseError:
                self.keys.append(key)
        self.lookup = {key: index for index, key in enumerate(self.keys)}
        packs = value.get("packs") if isinstance(value.get("packs"), dict) else {}
        self.config = dict(value, packs={pack: [int(item) if isinstance(item, str) and item.isdigit() else item for item in members]
                                         for pack, members in packs.items() if isinstance(members, list)})
        self.bases = {}
        for kind in ("import", "native"):
            base = value.get(kind + "Base", kind)
            if not isinstance(base, str) or not base or ".." in PurePosixPath(base).parts or base.startswith("/"):
                raise ValueError("the bundle config names no usable resource folder")
            self.bases[kind] = base.rstrip("/")


def open_bundle(raw, version=None):
    """(bundle index, None) of one config, or (None, the reason why it cannot be read)."""
    from grea.recovery.sources.bundle import Bundle
    from grea.recovery.sources.creator_versions import DEFAULT

    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError) as error:
        return None, f"{type(error).__name__}: {error}"[:200]
    if not isinstance(value, dict):
        return None, "not a bundle config"
    profile = f"cocos-{version}-bundle" if version else DEFAULT["3" if "importBase" in value or "nativeBase" in value else "2"]
    with tempfile.TemporaryDirectory(prefix="grea-bundle-") as folder:
        path = Path(folder).resolve() / "bundle" / "config.json"
        path.parent.mkdir()
        path.write_bytes(raw if isinstance(raw, bytes) else raw.encode())
        try:
            return Bundle(path, profile), None
        except (ParseError, ValueError, KeyError, TypeError) as error:
            try:
                return LooseBundle(value), None
            except (ParseError, ValueError, KeyError, TypeError) as loose:
                return None, f"{type(error).__name__}: {error}（{loose}）"[:300]


def config_tables(raw, version=None):
    """Asset counts of one bundle config by its paths and types, read with the converter's bundle reader.

    Returns dict(assets, scenes, natives, packs, types) or dict(error=...). Only the config is read."""
    bundle, error = open_bundle(raw, version)
    if bundle is None:
        return dict(error=error)
    config = bundle.config
    types = config.get("types") or []
    counted, data = Counter(), []
    for key, entry in (config.get("paths") or {}).items():
        if isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[1], int) and 0 <= entry[1] < len(types):
            counted[types[entry[1]]] += 1
            if types[entry[1]] in DATA_TYPES and str(key).isdigit() and int(key) < len(bundle.keys):
                data.append(dict(path=str(entry[0]), type=types[entry[1]], uuid=str(bundle.keys[int(key)]),
                                 role=data_role(str(entry[0]), types[entry[1]])))
    natives = (config.get("versions") or {}).get("native") or []
    return dict(assets=len(bundle.keys), scenes=len(config.get("scenes") or {}), natives=len(natives) // 2,
                packs=len(config.get("packs") or {}), types=dict(counted), data=data)


DATA_TYPES = ("cc.JsonAsset", "cc.TextAsset", "cc.BufferAsset")
PROTOCOL_WORDS = re.compile(r"(?i)(^|[/_.-])(proto|protos|protocol|protobuf|pb|message|messages|msgdef)([/_.-]|$)")
CONFIG_WORDS = re.compile(r"(?i)(^|[/_.-])(config|configs|cfg|conf|table|tables|data|json|i18n|lang|language|text|texts|locale)([/_.-]|$)")


def data_role(path, kind):
    """What a data asset is, judged by its path: a protocol definition, a config, or other data."""
    if PROTOCOL_WORDS.search(path):
        return "protocol"
    if CONFIG_WORDS.search(path) or kind in ("cc.JsonAsset", "cc.TextAsset"):
        return "config"
    return "other"


def sniff(raw):
    """Format of a data file from its first bytes: json, text, protobuf-descriptor or encoded (not directly readable)."""
    head = raw[:4096]
    stripped = head.lstrip()
    if stripped[:1] in (b"{", b"["):
        try:
            json.loads(raw)
            return "json"
        except (ValueError, UnicodeError):
            pass
    if b".proto" in head and head[:1] == b"\n":
        return "protobuf-descriptor"
    text = head.decode("utf-8", errors="replace")
    if sum(ch != "\ufffd" and (ch.isprintable() or ch in "\r\n\t") for ch in text) >= 0.95 * max(1, len(text)):
        return "text"
    return "encoded"


def images(counts):
    """Pictures of a bundle: image assets in 3.x, textures in 2.x (where every texture is one picture)."""
    return counts.get("image") or counts.get("texture", 0)
