"""What the objects of a Unity package say: interface text by Prefab and scene, pictures, and config tables.

``unity_files`` counts objects from file headers; this module reads object contents, through the reader the recovery
uses (``grea.recovery.unity.unity_source_formats``), so it runs where UnityPy is installed. Containers are opened one
at a time from the package; nothing is unpacked to disk.

- Text: every component with a text field (uGUI, TextMeshPro, NGUI and game classes derived from them), legacy
  TextMesh, and the tables of Unity Localization and I2 Localization. A component belongs to the Prefab or scene its
  topmost object is in. Player data carries no type information; such a component is read with the layout of the same
  script in a bundle of the package, or as the standard uGUI or TextMeshPro layout when that fits the object exactly.
- Pictures: every texture, except that a sheet or atlas page is replaced by the sprites cut from it. Font textures,
  lightmaps and normal maps are left out. The use of a picture (Spine skeleton, particles, sprite) is kept for those
  whose path does not say what they show.
- Configs: TextAssets that hold JSON or CSV tables, and ScriptableObjects of the game's own classes. Files numbered in
  one series are one table. Other TextAssets are listed as binary; nothing is decoded.
"""

import contextlib
import csv
import hashlib
import io
import json
import re
import struct
import sys
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from . import game_code, unity_editions, unity_textures
from .scan import BUILTIN, LEVEL

CONTAINER_BYTES = 1024 ** 3
OPEN_CONTAINERS = 3
TEXT_FIELDS = ("m_Text", "m_text", "mText")
CONFIG_BYTES, CONFIG_TOTAL = 64 * 1024 ** 2, 1024 ** 3
SERIES = 10                 # this many files that differ only in a number are one table
HASH = re.compile(r"[_-]?[0-9a-f]{16,}(?=\W|_|$)")
NUMBER = re.compile(r"\d+")
IDENTIFIER = re.compile(r"[A-Za-z_][\w.\[\]]*")
TYPE_WORDS = frozenset("int int32 int64 uint long short byte float double bool boolean string str text enum json array list "
                       "number object int[] string[] float[] vector2 vector3".split())
# Scripts of the engine and of common packages; their assets are settings and fonts, not configs of the game.
ENGINE_SCRIPTS = ("Unity", "TMPro", "Spine", "DG.", "Sirenix", "Cinemachine", "Coffee", "FMOD", "Live2D", "I2.", "AmplifyShader",
                  "DragonBones", "YooAsset", "Febucci", "AK.", "Wwise")
# m_LightmapFormat of lightmaps and normal maps; pictures of the interface have 0 or 6 (padded).
NOT_PICTURES = (1, 2, 3, 4, 8, 9)
SKELETON = re.compile(rb"[\x04-\x0c][234]\.\d{1,2}(?:\.\d{1,2})?")  # the version near the start of a binary Spine skeleton
MEDIA_WORDS = frozenset("anim animation animations anims skinning skeleton mesh navmesh terrain shader texture font audio lut".split())
SPINE_FILES = (".atlas", ".atlas.txt", ".skel", ".skel.bytes")


@dataclass
class Table:
    """One config: ``value`` is its parsed content, None when it is binary."""

    name: str
    format: str             # json, csv, asset or binary
    bytes: int
    location: str
    value: object = None
    files: int = 1          # files of a numbered series
    digest: str = ""        # of the content, to tell copies


@dataclass
class Content:
    assets: list = field(default_factory=list)      # (asset, kind, [texts], location)
    prefabs: list = field(default_factory=list)
    pictures: list = field(default_factory=list)    # (name, opener, use: spine, particles, sprite or "")
    tables: list = field(default_factory=list)
    unread: Counter = field(default_factory=Counter)    # reason -> containers
    untyped: Counter = field(default_factory=Counter)   # script class -> text components without a readable layout
    unknown: int = 0        # components of game classes without a layout; some may hold text
    failures: Counter = field(default_factory=Counter)  # kind of object -> objects that could not be read
    empty_textures: int = 0
    elsewhere: int = 0      # textures whose pixels the WeChat texture tool moved to a file that was not given
    undecoded: Counter = field(default_factory=Counter)  # reason -> pictures that failed while sampling


# -- standard text layouts ------------------------------------------------------------------------------------------


def _string(data, at, order):
    """(text, end) of a length-prefixed, 4-aligned string at ``at``, or None."""
    if at + 4 > len(data):
        return None
    size = struct.unpack_from(order + "i", data, at)[0]
    if not 0 <= size <= len(data) - at - 4:
        return None
    try:
        text = bytes(data[at + 4:at + 4 + size]).decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text, (at + 4 + size + 3) // 4 * 4


def scene_paths(data, order="<"):
    """Paths of the scenes in the build, the first field of BuildSettings. Regional editions of Unity append fields, so
    the object as a whole may not fit the layout of the version."""
    count, at, paths = struct.unpack_from(order + "i", data)[0], 4, []
    for _ in range(count if 0 <= count < 10_000 else 0):
        found = _string(data, at, order)
        if not found or not found[0].endswith(".unity"):
            return []
        paths.append(found[0])
        at = found[1]
    return paths


def standard_text(data, textmeshpro, big=False):
    """The text of a uGUI ``Text`` or a TextMeshPro component without type information, or None.

    Fields before the text: the component's header, then those of MaskableGraphic (``m_RaycastPadding`` exists since
    Unity 2020.1; Tuanjie has one more field there). uGUI's text is the last field, so it must end the object; after
    TextMeshPro's text come a flag and the reference to a font."""
    order = ">" if big else "<"
    name = _string(data, 28, order)  # m_GameObject 12, m_Enabled 4, m_Script 12
    if not name:
        return None
    for padding in (16, 20, 0):
        calls = name[1] + 12 + 16 + 4 + padding + 4  # material, colour, raycast target, padding, maskable
        if calls + 4 > len(data) or struct.unpack_from(order + "i", data, calls)[0] != 0:
            continue  # listeners on the cull event make the length unknown
        at = calls + 4
        if not textmeshpro:
            found = _string(data, at + 12 + 11 * 4, order)  # FontData: font, then eleven numbers
            # Tuanjie writes up to two empty fields after the text.
            if found and len(data) - found[1] in (0, 4, 8) and not any(data[found[1]:]):
                return found[0]
            continue
        found = _string(data, at, order)
        if found and found[1] + 16 <= len(data):
            flag, file_index = struct.unpack_from(order + "ii", data, found[1])
            if flag in (0, 1) and 0 <= file_index < 4096:
                return found[0]
    return None


# -- tables ---------------------------------------------------------------------------------------------------------


def csv_rows(text):
    """Rows of a CSV or TSV table as objects, or None. Game tables often have description and type lines around the
    line of field names; the first line of unique identifiers that are not all type names is taken as the names."""
    lines = text.splitlines()
    if len(lines) < 2:
        return None
    sample = "\n".join(lines[:50])
    mark = max(("\t", ",", ";", "|"), key=sample.count)
    if sample.count(mark) < min(len(lines), 50) - 1:
        return None
    try:
        rows = [row for row in csv.reader(io.StringIO(text), delimiter=mark) if any(cell.strip() for cell in row)]
    except csv.Error:
        return None
    width = Counter(len(row) for row in rows).most_common(1)
    if len(rows) < 2 or width[0][0] < 2 or width[0][1] < 0.8 * len(rows):
        return None
    width = width[0][0]
    rows = [row for row in rows if len(row) == width]
    head = next((index for index, row in enumerate(rows[:8]) if _names(row)), None)
    if head is None:
        return None
    names = [cell.strip().lstrip("#") for cell in rows[head]]
    body = [row for index, row in enumerate(rows) if index > head and not _types(row)]
    return [{name: cell for name, cell in zip(names, row) if name} for row in body] or None


def _names(row):
    cells = [cell.strip().lstrip("#") for cell in row]
    named = [cell for cell in cells if cell]
    return (len(named) >= max(2, 0.6 * len(cells)) and all(IDENTIFIER.fullmatch(cell) for cell in named)
            and len(set(named)) == len(named) and not _types(row))


def _types(row):
    cells = [cell.strip().lower() for cell in row if cell.strip()]
    return bool(cells) and all(cell in TYPE_WORDS for cell in cells)


def skeleton(raw):
    """Whether these bytes are a binary Spine skeleton: a hash, then the version of the Spine editor."""
    return bool(SKELETON.search(raw[:48])) and not raw[:1].isspace() and b"\0" in raw[:4096]


def text_table(name, raw):
    """(format, value) of a TextAsset: ("json" or "csv", parsed), ("binary", None), or None for what is no config."""
    lower = name.lower()
    if not raw or lower.endswith(SPINE_FILES) or lower.endswith((".lua", ".lua.txt", ".lua.bytes", ".js", ".hlsl", ".dll")):
        return None
    if raw.startswith((b"\x1bLua", b"\x1bLJ", b"MZ")) or skeleton(raw):
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "binary", None
    if "\0" in text:
        return "binary", None
    if text.lstrip()[:1] in ("{", "["):
        try:
            value = json.loads(text)
        except (ValueError, RecursionError):
            return None
        if isinstance(value, dict) and ("bones" in value and "skeleton" in value or "m_LocatorId" in value):
            return None  # a Spine skeleton, or the catalog of Addressables
        return ("json", value) if value else None
    rows = csv_rows(text)
    return ("csv", rows) if rows else None


def is_media(name):
    """Whether the name of a binary file says animation, mesh or picture data rather than a config."""
    return not MEDIA_WORDS.isdisjoint(word for part in re.split(r"[\W_]+", name) for word in game_code.words(part))


def localized_texts(value):
    """Texts of a Unity Localization string table or an I2 Localization source, or None."""
    rows = value.get("m_TableData")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict) and "m_Localized" in rows[0]:
        return [row["m_Localized"] for row in rows if isinstance(row.get("m_Localized"), str)]
    source = value.get("mSource") if isinstance(value.get("mSource"), dict) else value
    terms = source.get("mTerms")
    if isinstance(terms, list) and terms and isinstance(terms[0], dict) and "Languages" in terms[0]:
        return [text for term in terms for text in term.get("Languages") or () if isinstance(text, str)]
    return None


def merge_series(tables):
    """Tables whose names differ only in numbers become one, from SERIES files on."""
    groups = OrderedDict()
    for table in tables:
        groups.setdefault((NUMBER.sub("#", table.name), table.format), []).append(table)
    merged = []
    for (pattern, kind), rows in groups.items():
        rows = list({(row.name, row.digest or index): row for index, row in enumerate(rows)}.values())  # the same file twice
        if len(rows) < SERIES or "#" not in pattern:
            merged += rows
            continue
        value = None if kind == "binary" else {row.name: row.value for row in rows}
        merged.append(Table(re.sub(r"[\W_]*#[\W_]*", "_", pattern).strip("_") or rows[0].name, kind,
                            sum(row.bytes for row in rows), rows[0].location, value, len(rows)))
    return merged


# -- reading --------------------------------------------------------------------------------------------------------


def plain_bundle_name(location):
    """A bundle's name without folder, hash and extension, for assets that have no path of their own."""
    name = location.split("!")[0 if location.count("!") == 0 else -1].rsplit("/", 1)[-1]
    return HASH.sub("", PurePosixPath(name).stem).strip("_-") or PurePosixPath(name).stem


class Stream:
    """A .resS file beside Player data, as the library reads it: only the part of one picture at a time."""

    def __init__(self, member):
        self.member, self.Position = member, 0

    def read_bytes(self, size):
        with self.member.open() as source:
            source.seek(self.Position)
            return source.read(size)


class Reader:
    def __init__(self, scan, revision=None):
        self.scan, self.revision = scan, revision
        self.content = Content()
        self.sources = {}           # location -> callable returning bytes
        self.loose = set()          # locations that are one serialized file, not a container
        self.streams = {}           # base name of a .resS file outside bundles -> member
        self.pictures = {name: member.read for name, member in scan.unity_pictures.items()}
        self.opened = OrderedDict()
        self.layouts = {}           # (namespace, class) -> type tree of a script
        self.grouped = {}           # script class -> [(asset name, scalar fields, bytes, location)]
        self.levels = []            # scene paths by build index
        self.seen = set()
        self.config_bytes = 0

    # containers ----------------------------------------------------------------------------------------------------

    def collect(self):
        for location, source, _ in self.scan.serialized_members():
            if not any(part in location for part in BUILTIN):
                self.loose.add(location)
                self.sources[location] = (lambda source=source: source) if isinstance(source, (bytes, bytearray)) else source.read
        for member in self.scan.package.members:
            if member.superseded:
                continue
            if member.head.startswith(b"UnityFS") or (member.size > 32 and member.name.lower().endswith(
                    (".unity3d", ".ab", ".assetbundle", ".bundle")) and member.read(8).startswith(b"UnityFS")):
                if member.size > CONTAINER_BYTES:
                    self.content.unread["资源包超过 1 GB，没有读取内容"] += 1
                else:
                    self.sources[member.location] = member.read
            elif member.name.lower().endswith(".ress"):
                self.streams[member.name.lower()] = member

    def open(self, location):
        from grea.recovery.unity.unity_source_formats import load

        if location in self.opened:
            self.opened.move_to_end(location)
            return self.opened[location]
        environment = load(bytes(self.sources[location]()), self.revision)
        for file in environment.assets:
            unity_editions.apply(file)
        if location in self.loose:
            for name, member in self.streams.items():
                environment.register_cab(name, Stream(member))
        self.opened[location] = environment
        while len(self.opened) > OPEN_CONTAINERS:
            self.opened.popitem(last=False)
        return environment

    def read(self):
        self.collect()
        later = []
        for location in self.sources:
            for file in self.files(location):
                if file._enable_type_tree:
                    self.file(location, file)
                else:
                    later.append((location, file.name))
        # Files without type information come last: the layouts of the others help to read them.
        names = {}
        for location, name in later:
            names.setdefault(location, set()).add(name)
        for location, wanted in names.items():
            files = [file for file in self.files(location, report=False) if file.name in wanted]
            for file in files:
                self.scenes(file)
            for file in files:
                self.file(location, file)
        self.group_assets()
        self.content.tables = merge_series(self.content.tables)
        return self.content

    def files(self, location, report=True):
        try:
            environment = self.open(location)
            files = list(environment.assets)
        except Exception as error:  # noqa: BLE001 - one damaged container must not end the analysis
            if report:
                reason = str(getattr(error, "reason", error)) or type(error).__name__
                self.content.unread["文件没有写引擎版本，也没能从别的文件得知" if "GREA_UNITY_VERSION" in reason else reason.split(": ")[0][:120]] += 1
            return []
        return [file for file in files if not any(part in str(file.name) for part in BUILTIN)]

    def value(self, obj, nodes=None):
        try:
            return obj.read_typetree(nodes) if nodes is not None else obj.read_typetree()
        except Exception:  # noqa: BLE001 - the library raises many kinds for one unreadable object
            self.content.failures[obj.type.name] += 1
            return None

    def scenes(self, file):
        for obj in file.objects.values():
            if obj.type.name == "BuildSettings" and not self.levels:
                self.levels = scene_paths(obj.get_raw_data(), ">" if file.header.endian == ">" else "<")

    # one serialized file -------------------------------------------------------------------------------------------

    def file(self, location, file):
        name = location.rsplit("!", 1)[-1] if location in self.loose else str(file.name)
        name = name.replace("\\", "/").rsplit("/", 1)[-1]
        objects = file.objects
        key = (name, len(objects), file.header.file_size)
        if key in self.seen:  # the same file delivered twice, such as in the package and in its cache
            return
        self.seen.add(key)
        by_type = {}
        for path_id, obj in objects.items():
            by_type.setdefault(obj.type.name, []).append((path_id, obj))
        view = File(self, location, file, name, by_type)
        view.texts()
        view.assets()
        view.pictures()

    def script(self, file, name, pointer):
        """(class, namespace, assembly) of a script reference, or None."""
        index, path_id = pointer.get("m_FileID", 0), pointer.get("m_PathID", 0)
        if index:
            if not 0 < index <= len(file.externals):
                return None
            name = file.externals[index - 1].path.replace("\\", "/").rsplit("/", 1)[-1]
        return self.scan.unity_state["scripts"].get((name, path_id))

    def group_assets(self):
        """ScriptableObjects of one class are one table, named after the class; one or two of them are tables of their
        own when they hold rows, and settings otherwise."""
        for script, rows in self.grouped.items():
            if len(rows) >= 3:
                value = {}
                for index, (name, fields, _, _) in enumerate(rows):
                    value[name if name not in value else f"{name}#{index}"] = fields
                self.content.tables.append(Table(script, "asset", sum(size for _, _, size, _ in rows), rows[0][3], value))
                continue
            self.content.tables += [Table(name, "asset", size, where, fields) for name, fields, size, where in rows
                                    if any(isinstance(item, list) and len(item) >= 2 and isinstance(item[0], dict) for item in fields.values())]


class File:
    """One serialized file while it is read."""

    def __init__(self, reader, location, file, name, by_type):
        self.reader, self.location, self.file, self.name, self.by_type = reader, location, file, name, by_type
        self.content = reader.content
        self.objects = file.objects
        self.label = plain_bundle_name(location)
        self.paths = {}
        for _, obj in by_type.get("AssetBundle", ()):
            for path, info in (reader.value(obj) or {}).get("m_Container") or ():
                pointer = info.get("asset") or {}
                if not pointer.get("m_FileID"):
                    self.paths.setdefault(pointer.get("m_PathID"), path)
        for path, target, path_id, _ in reader.scan.unity_state["resources"]:
            if target == name:
                self.paths.setdefault(path_id, "Resources/" + path)
        self.roots, self.names = {}, {}
        self.scene = self.scene_name()
        for path_id, path in self.paths.items():
            if path_id in self.objects and self.objects[path_id].type.name == "GameObject" \
                    and PurePosixPath(path).suffix.lower() in (".prefab", ""):
                self.content.prefabs.append(self.asset(path_id, self.object_name(path_id)))

    def scene_name(self):
        if LEVEL.search(self.name):
            index = int(NUMBER.findall(self.name)[-1])
            return self.reader.levels[index] if index < len(self.reader.levels) else self.name
        if self.name.startswith("BuildPlayer-") and not self.name.endswith(".sharedAssets"):
            return self.name[len("BuildPlayer-"):]
        # A scene bundle names its scene in the container, without pointing at an object of the file.
        return None if self.by_type.get("AssetBundle") or not self.by_type.get("RenderSettings") else self.label

    def asset(self, path_id, name):
        """Where an asset is: its path, or the bundle and the object's name when the path was shortened or left out."""
        path = self.paths.get(path_id)
        if path and (len(path) > 5 or "/" in path):
            return path
        return f"{self.label}/{name}" if name else self.label

    # objects -------------------------------------------------------------------------------------------------------

    def object_name(self, path_id):
        if path_id not in self.names:
            obj = self.objects.get(path_id)
            value = self.reader.value(obj) if obj is not None and obj.type.name == "GameObject" else None
            self.names[path_id] = (str((value or {}).get("m_Name") or ""), value or {})
        return self.names[path_id][0]

    def root(self, path_id):
        """The topmost GameObject above one, following the parents of its transform."""
        trail = []
        while path_id not in self.roots:
            if path_id in trail or len(trail) > 256:
                break
            trail.append(path_id)
            self.object_name(path_id)
            parent = 0
            for part in self.names[path_id][1].get("m_Component") or ():
                part = part.get("component", part) if isinstance(part, dict) else part[-1]
                obj = self.objects.get(part.get("m_PathID")) if not part.get("m_FileID") else None
                if obj is not None and obj.type.name in ("Transform", "RectTransform"):
                    above = ((self.reader.value(obj) or {}).get("m_Father") or {}).get("m_PathID", 0)
                    above = self.objects.get(above)
                    parent = ((self.reader.value(above) or {}).get("m_GameObject") or {}).get("m_PathID", 0) if above is not None else 0
                    break
            if not parent:
                self.roots[path_id] = path_id
                break
            path_id = parent
        top = self.roots.get(path_id, path_id)
        for step in trail:
            self.roots[step] = top
        return top

    # text ----------------------------------------------------------------------------------------------------------

    def texts(self):
        found = OrderedDict()

        def add(value, text):
            owner = (value.get("m_GameObject") or {}).get("m_PathID", 0)
            if not text.strip():
                return
            if self.scene:
                key = (self.scene, "scene")
            elif owner in self.objects:
                top = self.root(owner)
                key = (self.asset(top, self.object_name(top)), "prefab")
            else:
                key = (self.label, "prefab")
            found.setdefault(key, []).append(text)

        for _, obj in self.by_type.get("TextMesh", ()):
            value = self.reader.value(obj)
            if value and isinstance(value.get("m_Text"), str):
                add(value, value["m_Text"])
        kinds = {}
        for path_id, obj in self.by_type.get("MonoBehaviour", ()):
            kind = obj.serialized_type
            if id(kind) not in kinds:
                kinds[id(kind)] = self.layout(kind)
            names, nodes, script = kinds[id(kind)]
            typed = getattr(kind, "node", None) is not None
            if typed or nodes is not None:
                if names or self.is_asset(obj):
                    value = self.reader.value(obj, None if typed else nodes)
                    if value is None:
                        continue
                    if names:
                        text = next((value[name] for name in names if isinstance(value.get(name), str)), None)
                        if text is not None and value.get("m_GameObject", {}).get("m_PathID"):
                            add(value, text)
                            continue
                    if not value.get("m_GameObject", {}).get("m_PathID"):
                        self.scriptable(path_id, obj, value, script)
            elif script and (script[0] == "Text" and script[1] == "UnityEngine.UI" or script[1] == "TMPro" and script[0] in (
                    "TextMeshProUGUI", "TextMeshPro")):
                data = obj.get_raw_data()
                big = self.file.header.endian == ">"
                text = standard_text(data, script[1] == "TMPro", big)
                if text is None:
                    self.content.untyped[script[0]] += 1
                else:
                    owner = struct.unpack_from((">" if big else "<") + "iq", data)[1]
                    add(dict(m_GameObject=dict(m_PathID=owner)), text)
            elif script is None or not _of_engine(script):
                self.content.unknown += 1
        for (asset, kind), texts in found.items():
            if (asset, tuple(texts)) in self.reader.seen:  # the same Prefab in another bundle
                continue
            self.reader.seen.add((asset, tuple(texts)))
            self.content.assets.append((asset, kind, texts, f"{self.location}#{self.name}"))

    def layout(self, kind):
        """(text fields, type tree, script) of one MonoBehaviour type; the tree is another file's when this has none."""
        index = getattr(kind, "script_type_index", -1)
        script = None
        if index is not None and 0 <= index < len(self.file.script_types or ()):
            pointer = self.file.script_types[index]
            script = self.reader.script(self.file, self.name, dict(m_FileID=pointer.local_serialized_file_index,
                                                                   m_PathID=pointer.local_identifier_in_file))
        node = getattr(kind, "node", None)
        # Text Mesh Pro and game code can be compiled into different assemblies; the class decides the layout.
        key = (script[1], script[0]) if script else None
        if node is not None:
            if key:
                self.reader.layouts.setdefault(key, node)
        else:
            node = self.reader.layouts.get(key)
        fields = {child.m_Name for child in node.m_Children} if node is not None else set()
        return [name for name in TEXT_FIELDS if name in fields], node, script

    def is_asset(self, obj):
        """Whether a MonoBehaviour is a ScriptableObject: it belongs to no GameObject."""
        return not any(obj.get_raw_data()[:12])

    def scriptable(self, path_id, obj, value, script):
        name = str(value.get("m_Name") or "")
        where = f"{self.location}#{self.asset(path_id, name)}"
        texts = localized_texts(value)
        if texts is not None:
            self.content.assets.append((self.asset(path_id, name), "localization", [text for text in texts if text.strip()], where))
            return
        if script is None or _of_engine(script):
            return
        fields = {key: _plain(item) for key, item in value.items()
                  if key not in ("m_GameObject", "m_Enabled", "m_Script", "m_Name", "m_EditorHideFlags", "m_EditorClassIdentifier")}
        fields = {key: item for key, item in fields.items() if item is not None}
        if fields:
            self.reader.grouped.setdefault(script[0], []).append((name or script[0], fields, obj.byte_size, where))

    # configs -------------------------------------------------------------------------------------------------------

    def assets(self):
        self.spines = set()
        for path_id, obj in self.by_type.get("TextAsset", ()):
            value = self.reader.value(obj)
            if value is None:
                continue
            name, raw = str(value.get("m_Name") or ""), value.get("m_Script")
            raw = raw.encode("utf-8", errors="surrogateescape") if isinstance(raw, str) else bytes(raw or b"")
            path = self.asset(path_id, name)
            suffix = PurePosixPath(path).suffix.lower()
            full = name if PurePosixPath(name).suffix else name + (suffix if suffix in (".lua", ".skel", ".atlas") else "")
            if full.lower().endswith(SPINE_FILES) or skeleton(raw):
                self.spines.add(name.split(".")[0].lower())
            if len(raw) > CONFIG_BYTES or self.reader.config_bytes + len(raw) > CONFIG_TOTAL:
                self.content.unread["配置数据超出读取上限"] += 1
                continue
            self.reader.config_bytes += len(raw)
            found = text_table(full, raw)
            if found and not (found[0] == "binary" and is_media(name)):
                self.content.tables.append(Table(PurePosixPath(name).stem or name, found[0], len(raw), f"{self.location}#{path}", found[1],
                                                 digest=hashlib.sha256(raw).hexdigest()))

    # pictures ------------------------------------------------------------------------------------------------------

    def pictures(self):
        textures, pages, atlas_keys = {}, set(), {}
        for path_id, obj in self.by_type.get("SpriteAtlas", ()):
            for key, data in (self.reader.value(obj) or {}).get("m_RenderDataMap") or ():
                pointer = data.get("texture") or {}
                if not pointer.get("m_FileID"):
                    pages.add(pointer.get("m_PathID"))
                    atlas_keys[repr(key)] = pointer.get("m_PathID")
        fonts = {((self.reader.value(obj) or {}).get("m_Texture") or {}).get("m_PathID") for _, obj in self.by_type.get("Font", ())}
        for path_id, obj in self.by_type.get("Texture2D", ()):
            value = self.reader.value(obj)
            if value is None:
                continue
            name = str(value.get("m_Name") or "")
            if path_id in fonts or name.endswith((" Atlas", "Font Texture")) or value.get("m_LightmapFormat") in NOT_PICTURES:
                continue
            stream = value.get("m_StreamData") or {}
            name_only = unity_textures.stub(value.get("image data") or b"")
            if name_only and name_only not in self.reader.pictures:
                self.content.elsewhere += 1
                continue
            if len(value.get("image data") or b"") <= 1 and not (stream.get("path") and stream.get("size")):
                self.content.empty_textures += 1
                continue
            if max(value.get("m_Width", 0), value.get("m_Height", 0)) <= 2:
                continue
            textures[path_id] = name
        sprites = {}
        for path_id, obj in self.by_type.get("Sprite", ()):
            value = self.reader.value(obj)
            if value is None:
                continue
            texture = atlas_keys.get(repr(value.get("m_RenderDataKey"))) if atlas_keys else None
            if texture is None:
                pointer = (value.get("m_RD") or {}).get("texture") or {}
                texture = pointer.get("m_PathID") if not pointer.get("m_FileID") else None
            if texture in textures:  # a sprite of another file's texture is counted as that texture
                sprites.setdefault(texture, []).append((path_id, str(value.get("m_Name") or "")))
        particles = self.particle_textures()
        for path_id, name in textures.items():
            cut = sprites.get(path_id, [])
            use = ("spine" if name.lower() in self.spines or re.sub(r"_?\d+$", "", name.lower()) in self.spines
                   else "particles" if path_id in particles else "sprite" if cut else "")
            for id, label in (cut if len(cut) >= 2 or path_id in pages and cut else [(path_id, name)]):
                self.content.pictures.append((self.asset(id, label), self.opener(id), use))

    def particle_textures(self):
        """Textures of the materials that the particle systems of this file draw with."""
        found, done = set(), set()
        for _, obj in self.by_type.get("ParticleSystemRenderer", ()):
            for pointer in (self.reader.value(obj) or {}).get("m_Materials") or ():
                material = self.objects.get(pointer.get("m_PathID")) if not pointer.get("m_FileID") else None
                if material is None or material.path_id in done:
                    continue
                done.add(material.path_id)
                for _, slot in ((self.reader.value(material) or {}).get("m_SavedProperties") or {}).get("m_TexEnvs") or ():
                    if not slot["m_Texture"].get("m_FileID"):
                        found.add(slot["m_Texture"].get("m_PathID"))
        return found

    def opener(self, path_id):
        reader, location, name = self.reader, self.location, self.file.name

        def run():
            try:
                file = next(item for item in reader.open(location).assets if item.name == name)
                picture = file.objects[path_id].read()
                with contextlib.redirect_stdout(sys.stderr), unity_textures.safe_decoding(reader.pictures):
                    image = picture.image
                out = io.BytesIO()
                image.save(out, "PNG", compress_level=1)
                return out.getvalue()
            except Exception as error:  # noqa: BLE001 - reported with the sample, the next picture takes its place
                reader.content.undecoded[type(error).__name__] += 1
                raise ValueError(str(error)) from error
        return run


def _of_engine(script):
    return (script[1] or script[2]).startswith(ENGINE_SCRIPTS) or script[2].startswith("Unity")


def _plain(value):
    """A field without references to other objects, or None when nothing else is in it."""
    if isinstance(value, dict):
        if set(value) == {"m_FileID", "m_PathID"}:
            return None
        return {key: kept for key, item in value.items() if (kept := _plain(item)) is not None} or None
    if isinstance(value, (list, tuple)):
        return [kept for item in value if (kept := _plain(item)) is not None] or None
    return value if isinstance(value, (str, int, float, bool)) else None


def read(scan, revision=None):
    """Content of every Unity container in the package of ``scan``, whose ``unity()`` pass has run."""
    with contextlib.redirect_stdout(sys.stderr):
        return Reader(scan, revision).read()
