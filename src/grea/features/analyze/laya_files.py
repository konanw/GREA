"""Count what a LayaAir 2.x game holds: 3D trees, meshes, materials, clips, its own atlases and interfaces, and FairyGUI packages.

Files are told apart by their content where the name does not decide; mini games keep many of them packed with Brotli.
"""

import json
from collections import Counter
from pathlib import PurePosixPath

from grea.recovery.fairygui.binary import FormatProblem
from grea.recovery.fairygui.reader import opened
from grea.recovery.laya.files import content
from grea.recovery.laya.materials import BUILTIN

LARGEST = 64 * 1024 ** 2
TREES = (".lh", ".ls")
INTERFACES = (".scene", ".prefab", ".ui", ".json")
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".ktx", ".astc")
WORDS = ("text", "richtext", "inputtext")
PARTICLES = {"ShuriKenParticle3D", "TrailSprite3D"}
LABELS = {"prefab": {"lh": "三维 Prefab（.lh）", "component": "FairyGUI 组件", "interface": "LayaAir 界面"}}


def _document(raw, name):
    try:
        value = json.loads(content(raw, name).decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _walk(node):
    waiting = [node]
    while waiting:
        row = waiting.pop()
        if isinstance(row, dict):
            yield row
            waiting += [child for child in row.get("child") or () if isinstance(child, dict)]


class Census:
    """``counts`` by kind, ``parts`` with the shares of a kind, ``examples`` with up to three files of each."""

    def __init__(self):
        self.counts, self.parts, self.examples, self.bytes = Counter(), {}, {}, Counter()
        self.nodes, self.newer, self.unreadable, self.packages = 0, 0, 0, set()

    def add(self, kind, part, location, count=1, size=0):
        if not count:
            return
        self.counts[kind] += count
        self.bytes[kind] += size
        self.parts.setdefault(kind, Counter())[part] += count
        rows = self.examples.setdefault(kind, [])
        if len(rows) < 3 and location not in rows:
            rows.append(location)

    def file(self, name, location, size, read):
        suffix = PurePosixPath(name).suffix.lower()
        if suffix == ".lm":
            self.add("model", "网格", location, size=size)
        elif suffix == ".lani":
            self.add("animation", "三维动画（.lani）", location, size=size)
        elif suffix in PICTURES:
            self.add("image", "图片文件", location, size=size)
        elif size > LARGEST or name.lower().endswith(".lanit.ls"):
            return
        elif suffix == ".lmat":
            self._material(_document(read(), name), location, size)
        elif suffix in TREES:
            self._tree(_document(read(), name), suffix, location, size)
        elif suffix in INTERFACES or suffix == ".atlas":
            self._interface(_document(read(), name), location, size)
        elif suffix in (".fui", ".bin", ".bytes", ".zb", ".obj", "") and size >= 32:
            self._package(read(), location)

    def _material(self, document, location, size):
        kind = ((document or {}).get("props") or {}).get("type")
        if not kind:
            self.unreadable += 1
            return
        self.add("material", str(kind).removeprefix("Laya."), location, size=size)

    def _tree(self, document, suffix, location, size):
        data = (document or {}).get("data")
        if not isinstance(data, dict) or "type" not in data:
            self.newer += int("_$ver" in (document or {}))
            self.unreadable += int("_$ver" not in (document or {}))
            return
        kinds = Counter(row.get("type") for row in _walk(data))
        self.nodes += sum(kinds.values())
        self.add("scene" if suffix == ".ls" else "prefab", "lh" if suffix == ".lh" else "三维场景（.ls）", location, size=size)
        if PARTICLES & set(kinds):
            self.add("effect", "含粒子或拖尾的文件", location)

    def _interface(self, document, location, size):
        if not document:
            return
        if isinstance(document.get("frames"), dict) and isinstance(document.get("meta"), dict) and document["meta"].get("image"):
            self.add("atlas", "LayaAir 图集", location, size=size)
            self.add("sprite", "LayaAir 图集里的小图", location, len(document["frames"]))
        elif isinstance(document.get("props"), dict) and isinstance(document.get("type"), str) and ("child" in document or "compId" in document):
            self.add("prefab", "interface", location, size=size)
            self.add("text", "LayaAir 界面", location, sum(1 for row in _walk(document) if isinstance(row.get("props"), dict) and row["props"].get("text")))

    def _package(self, raw, location):
        try:
            package = opened(raw)
        except (FormatProblem, ValueError, IndexError):
            self.unreadable += 1
            return
        if package is None or package.id in self.packages:
            return
        self.packages.add(package.id)
        components = [item for item in package.items if item["kind"] == "component"]
        self.add("prefab", "component", location, len(components))
        self.add("sprite", "FairyGUI 图片", location, len(package.sprites))
        self.add("atlas", "FairyGUI 图集", location, len({row["atlas"] for row in package.sprites.values()}))
        self.add("animation", "FairyGUI 帧动画", location, sum(item["kind"] == "movieclip" for item in package.items))
        words = 0
        for item in components:
            try:
                objects = package.component(item).get("objects", ())
            except (FormatProblem, IndexError, KeyError):
                continue
            words += sum(1 for row in objects if row["type"] in WORDS and row.get("text"))
        self.add("text", "FairyGUI", location, words)

    def own_materials(self):
        """The material types of the game itself, each with its own shader."""
        return sorted(name for name in self.parts.get("material", ()) if "Laya." + name not in BUILTIN)

    def share(self, kind):
        names = LABELS.get(kind, {})
        return {names.get(name, name): count for name, count in self.parts.get(kind, Counter()).most_common(12)}


def census(files):
    """``files``: (name, location, size, read) of every file of the package and of the downloads given."""
    found = Census()
    for name, location, size, read in files:
        found.file(name, location, size, read)
    return found
