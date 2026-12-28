"""Read a Unity project's Prefabs as text: hierarchy size, components, pictures and nested Prefabs they use.

Nothing is imported and no Editor runs. A Prefab is a YAML stream of objects, each headed by ``--- !u!<class> &<id>``;
only the few fields needed here are read, with patterns rather than a YAML parser, so large projects stay fast. GUIDs
are resolved to asset paths through the ``.meta`` files. Shared by the interface candidates of the analysis and the
art inventory, which both need "which pictures does this window use".
"""

import json
import os
import re
from collections import Counter
from pathlib import Path

HEADER = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?\s*$", re.M)
GUID = re.compile(r"^guid: ([0-9a-f]{32})\s*$", re.M)
NAME = re.compile(r"^  m_Name: ?(.*)$", re.M)
FATHER = re.compile(r"^  m_Father: \{fileID: (-?\d+)\}", re.M)
OWNER = re.compile(r"^  m_GameObject: \{fileID: (-?\d+)\}", re.M)
SCRIPT = re.compile(r"^  m_Script: \{fileID: -?\d+, guid: ([0-9a-f]{32})", re.M)
SPRITE = re.compile(r"^  m_(?:Sprite|Texture|Material|OverrideSprite): \{fileID: -?\d+, guid: ([0-9a-f]{32})", re.M)
SOURCE = re.compile(r"^  m_SourcePrefab: \{fileID: -?\d+, guid: ([0-9a-f]{32})", re.M)
VECTOR = r"\{x: (-?[\d.eE+-]+), y: (-?[\d.eE+-]+)\}"
SIZE = re.compile(r"^  m_SizeDelta: " + VECTOR, re.M)
ANCHOR_MIN = re.compile(r"^  m_AnchorMin: " + VECTOR, re.M)
ANCHOR_MAX = re.compile(r"^  m_AnchorMax: " + VECTOR, re.M)
TEXT = re.compile(r"^  m_[Tt]ext: (.+)$", re.M)
EMPTY_SPRITE = re.compile(r"^  m_(?:Sprite|Texture): \{fileID: 0\}", re.M)
SLICED = re.compile(r"^  m_Type: 1$", re.M)
PARTICLES = re.compile(r"^--- !u!198 &", re.M)
PICTURE_SLOT = re.compile(r"^  m_(?:Sprite|Texture): \{fileID: -?\d+(?:, guid: ([0-9a-f]{32}))?", re.M)

GAME_OBJECT, RECT_TRANSFORM, TRANSFORM, MONO_BEHAVIOUR, PREFAB_INSTANCE = 1, 224, 4, 114, 1001
# Script classes that put something on screen, and those a person presses.
GRAPHICS = {"Image", "RawImage", "Text", "TextMeshProUGUI", "SkeletonGraphic", "UIParticle"}
TEXTS = {"Text", "TextMeshProUGUI", "TextMeshPro"}
BUTTONS = {"Button", "Toggle"}
DRAWN_PICTURES = {"Image", "RawImage"}


def guid_index(project, roots=("Assets", "Packages", "Library/PackageCache")):
    """{guid: path relative to the project} from every ``.meta`` file under ``roots``."""
    project = Path(project)
    index = {}
    for root in roots:
        top = project / root
        if not top.is_dir():
            continue
        for folder, _, files in os.walk(top):
            for name in files:
                if not name.endswith(".meta"):
                    continue
                path = Path(folder) / name
                try:
                    with open(path, encoding="utf-8", errors="replace") as handle:
                        head = handle.read(256)
                except OSError:
                    continue
                match = GUID.search(head)
                if match:
                    index[match[1]] = path.relative_to(project).as_posix()[:-5]
    return index


# Script GUIDs of uGUI and TextMesh Pro, the same in every Unity version; a project that was never opened has no
# package cache to read them from.
KNOWN_SCRIPTS = {"fe87c0e1cc204ed48ad3b37840f39efc": "Image", "5f7201a12d95ffc409449d95f23cf332": "Text",
                 "1344c3c82d62a2a41a3576d8abb8e3ea": "RawImage", "4e29b1a8efbd4b44bb3f3716e73f07ff": "Button",
                 "9085046f02f69544eb97fd06b6048fe2": "Toggle", "f4688fdb7df04437aeb418b961361dc5": "TextMeshProUGUI",
                 "9541d86e2fd84c1d9990edf0852d74ab": "TextMeshPro"}


def script_names(index):
    """{guid: class name} for the C# scripts in a guid index (the file name is the class name)."""
    return {**KNOWN_SCRIPTS, **{guid: Path(path).stem for guid, path in index.items() if path.endswith(".cs")}}


def _objects(text):
    heads = list(HEADER.finditer(text))
    for i, head in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        yield int(head[1]), head[2], bool(head[3]), text[head.end():end]


def _vector(pattern, body):
    match = pattern.search(body)
    return (float(match[1]), float(match[2])) if match else None


def _text(value):
    value = value.strip()
    if value.startswith('"') and value.endswith('"') and len(value) > 1:
        value = value[1:-1].replace('\\"', '"').replace("\\n", "\n")
    elif value.startswith("'") and value.endswith("'") and len(value) > 1:
        value = value[1:-1].replace("''", "'")
    return value


def read_prefab(path, scripts=None):
    """Facts of one Prefab: root name and rectangle, node count, components by class, pictures, nested Prefabs, texts."""
    scripts = scripts or {}
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    names, fathers, owners, rects = {}, {}, {}, {}
    components, pictures, nested, texts = Counter(), Counter(), Counter(), []
    empty_images, image_pictures = 0, Counter()
    for klass, ident, stripped, body in _objects(text):
        if stripped:
            continue
        if klass == GAME_OBJECT:
            match = NAME.search(body)
            names[ident] = match[1].strip() if match else ""
        elif klass in (RECT_TRANSFORM, TRANSFORM):
            father, owner = FATHER.search(body), OWNER.search(body)
            fathers[ident] = int(father[1]) if father else 0
            owners[ident] = int(owner[1]) if owner else 0
            if klass == RECT_TRANSFORM:
                rects[ident] = dict(size=_vector(SIZE, body), anchorMin=_vector(ANCHOR_MIN, body),
                                    anchorMax=_vector(ANCHOR_MAX, body))
        elif klass == MONO_BEHAVIOUR:
            script = SCRIPT.search(body)
            name = scripts.get(script[1], script[1]) if script else "missing"
            components[name] += 1
            if name in TEXTS:
                for match in TEXT.finditer(body):
                    value = _text(match[1])
                    if value:
                        texts.append(value)
            for match in SPRITE.finditer(body):
                pictures[match[1]] += 1
            if name in DRAWN_PICTURES:
                # An Image without a picture draws nothing here; the game sets it at run time.
                if EMPTY_SPRITE.search(body):
                    empty_images += 1
                for match in PICTURE_SLOT.finditer(body):
                    if match[1]:
                        image_pictures[match[1]] += 1
        elif klass == PREFAB_INSTANCE:
            match = SOURCE.search(body)
            if match:
                nested[match[1]] += 1
        else:
            for match in SPRITE.finditer(body):
                pictures[match[1]] += 1
    roots = [ident for ident, father in fathers.items() if father == 0]
    root = roots[0] if len(roots) == 1 else None
    rect = rects.get(root) if root is not None else None
    stretch = bool(rect and rect["anchorMin"] and rect["anchorMax"] and rect["anchorMin"] != rect["anchorMax"])
    return dict(name=names.get(owners.get(root), Path(path).stem) if root is not None else Path(path).stem,
                rect=root in rects if root is not None else False, size=list(rect["size"]) if rect and rect["size"] else None,
                stretch=stretch, nodes=len(names), components=dict(components), pictures=dict(pictures),
                nested=dict(nested), texts=texts[:200], emptyImages=empty_images, imagePictures=dict(image_pictures))


def node_paths(path):
    """(paths of the nodes below the root, whether nested Prefabs hide further nodes)."""
    names, fathers, owners, nested = {}, {}, {}, False
    for klass, ident, stripped, body in _objects(Path(path).read_text(encoding="utf-8", errors="replace")):
        nested |= klass == PREFAB_INSTANCE
        if stripped:
            continue
        if klass == GAME_OBJECT:
            match = NAME.search(body)
            value = match[1].strip() if match else ""
            try:  # Unity writes other than Latin letters as \uXXXX between double quotes.
                names[ident] = json.loads(value) if value.startswith('"') else _text(value)
            except ValueError:
                names[ident] = _text(value)
        elif klass in (RECT_TRANSFORM, TRANSFORM):
            father, owner = FATHER.search(body), OWNER.search(body)
            fathers[ident], owners[ident] = father[1] if father else "0", owner[1] if owner else "0"
    paths = set()
    for ident in fathers:
        way, at = [], ident
        while fathers.get(at, "0") != "0" and len(way) < 512:
            way.append(names.get(owners[at], ""))
            at = fathers[at]
        if way:
            paths.add("/".join(reversed(way)))
    return paths, nested


def picture_uses(text):
    """[(picture GUID, shown size or None, drawn sliced)] of every component in a Prefab or scene that names a sprite or
    texture. The size is None where the rectangle stretches with its parent or belongs to a nested Prefab."""
    rects, uses = {}, []
    for klass, _, stripped, body in _objects(text):
        if stripped or klass not in (RECT_TRANSFORM, MONO_BEHAVIOUR):
            continue
        owner = OWNER.search(body)
        if klass == RECT_TRANSFORM:
            if owner and _vector(ANCHOR_MIN, body) == _vector(ANCHOR_MAX, body):
                rects[owner[1]] = _vector(SIZE, body)
        else:
            uses += [(match[1], owner[1] if owner else None, bool(SLICED.search(body))) for match in PICTURE_SLOT.finditer(body) if match[1]]
    return [(guid, rects.get(owner), sliced) for guid, owner, sliced in uses]


TARGET = re.compile(r"^  m_TargetGraphic: \{fileID: (-?[1-9]\d*)\}", re.M)
STATE = re.compile(r"^    m_(Highlighted|Pressed|Selected|Disabled)Sprite: \{fileID: -?\d+, guid: ([0-9a-f]{32})", re.M)


def state_pictures(text):
    """[(GUID of a button's normal picture, {state: GUID})] of every control that changes its sprite with its state."""
    sprites, controls = {}, []
    for klass, ident, stripped, body in _objects(text):
        if stripped or klass != MONO_BEHAVIOUR:
            continue
        if slot := PICTURE_SLOT.search(body):
            sprites[ident] = slot[1]
        states = {name.lower(): guid for name, guid in STATE.findall(body)}
        if states and "\n  m_Transition: 2" in body and (target := TARGET.search(body)):
            controls.append((target[1], states))
    return [(sprites[target], states) for target, states in controls if sprites.get(target)]
