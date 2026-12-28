"""Find every FairyGUI package under a source folder, together with the picture and sound files that belong to it.

A publisher writes ``<package>_<file>`` beside the package. Platforms move these files: a cache may rename all of them and
keep the old paths in a JSON index, and Cocos bundles store them by uuid. All three are looked up here through one table
from original paths to the files that exist.
"""

import json
import os
import re
import zlib
from pathlib import Path, PurePosixPath

from .binary import FormatProblem
from .pictures import PictureProblem, open_picture
from .reader import opened
from .xml_reader import SPRITES, XmlPackage, is_package

MAX_PACKAGE = 64 * 1024**2
MAX_INDEX = 64 * 1024**2
SOUNDS = (".mp3", ".ogg", ".wav", ".m4a", ".aac")
_BASE64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def long_uuid(short):
    """The 36-character form of a uuid that a Cocos bundle shortened to 22 characters."""
    short = short.split("@")[0]
    if len(short) != 22 or any(char not in _BASE64 for char in short[2:]):
        return short
    digits = short[:2]
    for left, right in zip(short[2::2], short[3::2]):
        digits += f"{_BASE64.index(left) << 6 | _BASE64.index(right):03x}"
    return "-".join((digits[:8], digits[8:12], digits[12:16], digits[16:20], digits[20:]))


def _document(path):
    try:
        if path.stat().st_size > MAX_INDEX:
            return None
        raw = path.read_bytes()
        return json.loads(raw.decode("utf-8-sig")) if raw.lstrip()[:1] == b"{" else None
    except (OSError, ValueError, RecursionError):
        return None


def _cocos(folder, document):
    """Original path -> file for one Cocos Creator bundle (``config.json`` with short uuids)."""
    uuids, paths = document.get("uuids"), document.get("paths")
    if not isinstance(uuids, list) or not isinstance(paths, dict):
        return
    stored = {}
    for file in (folder / str(document.get("nativeBase") or "native")).rglob("*"):
        if file.is_file() and (match := _UUID.match(file.name)):
            stored.setdefault(match[0], file)
    for key, entry in paths.items():
        if not str(key).isdigit() or int(key) >= len(uuids) or not isinstance(entry, list) or not entry or not isinstance(entry[0], str):
            continue
        file = stored.get(long_uuid(str(uuids[int(key)])))
        if file:
            name = entry[0]
            yield name[: -len("/texture")] if name.endswith("/texture") else name[: -len("/spriteFrame")] if name.endswith("/spriteFrame") else name, file


def _cache(folder, document, siblings):
    """Original path -> file for a cache index: entries whose key is a path and whose value names a file beside the index."""
    for key, entry in document.items():
        if not isinstance(key, str) or "/" not in key:
            continue
        values = entry.values() if isinstance(entry, dict) else (entry,)
        file = next((siblings[name] for value in values if isinstance(value, str) and (name := value.rsplit("/", 1)[-1]) in siblings), None)
        if file:
            yield re.sub(r"^[a-z]+://[^/]+/", "", key).split("?")[0], file


class Files:
    """Every file below the source folder, reachable by the path the game knows it by."""

    def __init__(self, root):
        self.root = Path(root)
        self.all, folders = [], {}
        for base, names, files in os.walk(self.root):
            names.sort()
            for name in sorted(files):
                path = Path(base, name)
                if path.is_file() and not path.is_symlink():
                    self.all.append(path)
                    folders.setdefault(path.parent, {})[name] = path
        self.names = {path.relative_to(self.root).as_posix(): path for path in self.all}
        self.indexes = []
        for path in self.all:
            if path.suffix.lower() not in (".json", ".txt", "") or not (document := _document(path)):
                continue
            base = path.relative_to(self.root).parent
            found = dict(_cocos(path.parent, document)) or dict(_cache(path.parent, document, folders[path.parent]))
            if found:
                self.indexes.append(dict(file=path.relative_to(self.root).as_posix(), entries=len(found)))
                for name, file in found.items():
                    self.names.setdefault((base / name).as_posix(), file)
        self.original = {}
        for name, path in self.names.items():
            if path not in self.original or name != path.relative_to(self.root).as_posix():
                self.original[path] = name
        self.by_stem = {}
        for name in self.names:
            self.by_stem.setdefault(PurePosixPath(name).with_suffix("").name.casefold(), []).append(name)

    def relative(self, path):
        return path.relative_to(self.root).as_posix()

    def beside(self, package_path, stems, file, mark="_"):
        """The file ``<package>_<file>`` next to the package; failing that, the only one of that name anywhere. Early packages use ``@``."""
        home = PurePosixPath(self.original[package_path]).parent
        wanted, suffix = PurePosixPath(file).with_suffix("").name, PurePosixPath(file).suffix.lower()
        for stem in stems:
            names = [name for name in self.by_stem.get(f"{stem}{mark}{wanted}".casefold(), ()) if not name.endswith(".meta")]
            near = [name for name in names if PurePosixPath(name).parent == home] or (names if len({self.names[name] for name in names}) == 1 else [])
            if near:
                return self.names[min(near, key=lambda name: (PurePosixPath(name).suffix.lower() != suffix, name))]
        return None


def _stems(files, path, *names):
    """What the names of the files of a package may begin with."""
    return list(dict.fromkeys((PurePosixPath(files.original[path]).with_suffix("").name, *names)))


def _early(files, path):
    """A package of an early editor: a zip, with a text file beside it that says where the pictures lie. None for any other zip."""
    if not is_package(path):
        return None
    places = files.beside(path, _stems(files, path), SPRITES + ".txt", "@")
    return XmlPackage(path.read_bytes(), places.read_text(encoding="utf-8-sig", errors="replace") if places else None)


class Found:
    """One package of the source, with its files."""

    def __init__(self, files, path, package):
        self.path, self.package = path, package
        self.source = files.relative(path)
        stems, mark = _stems(files, path, package.name), "@" if isinstance(package, XmlPackage) else "_"
        self.files = {item["id"]: files.beside(path, stems, item["file"], mark) for item in package.items if item.get("file") and item["kind"] not in ("font", "misc")}
        apart = {item["id"]: files.beside(path, stems, "{}!a{}".format(*os.path.splitext(item["file"])), mark) for item in package.items if item["kind"] == "atlas" and item.get("file")}
        self.alphas = {item: file for item, file in apart.items() if file}
        self.components, self.problems = {}, []

    def component(self, item):
        if item["id"] not in self.components:
            try:
                self.components[item["id"]] = self.package.component(item)
            except (FormatProblem, IndexError, KeyError) as error:
                self.problems.append(f"Component {item['name']}: {error}")
                self.components[item["id"]] = None
        return self.components[item["id"]]


class Source:
    """The packages of a source folder. ``packages`` is keyed by package id."""

    def __init__(self, root):
        self.files = Files(root)
        self.packages, self.duplicates, self.unreadable = {}, [], []
        for path in self.files.all:
            if not 32 <= path.stat().st_size <= MAX_PACKAGE:
                continue
            with path.open("rb") as stream:
                start = stream.read(4)
            zipped = start == b"PK\3\4"
            # Only a package that some game compressed needs a closer look; the usual containers and pictures are skipped by their first bytes.
            if start != b"FGUI" and not zipped and (path.stat().st_size > MAX_PACKAGE // 4 or start in (b"OggS", b"RIFF", b"\x89PNG", b"\xabKTX", b"Unit") or start[:3] in (b"\xff\xd8\xff", b"ID3")
                                     or path.suffix.lower() in (".js", ".cjs", ".map", ".json", ".txt", ".html", ".css", ".ttf", ".otf", ".meta")):
                continue
            try:
                package = _early(self.files, path) if zipped else opened(path.read_bytes())
            except (FormatProblem, IndexError, OSError, UnicodeDecodeError, zlib.error) as error:
                self.unreadable.append(dict(file=self.files.relative(path), problem=str(error)))
                continue
            if package is None:
                continue
            found = Found(self.files, path, package)
            other = self.packages.get(package.id)
            if other:
                better = sum(value is not None for value in found.files.values()) > sum(value is not None for value in other.files.values())
                kept, dropped = (found, other) if better else (other, found)
                self.duplicates.append(dict(id=package.id, name=package.name, used=kept.source, ignored=dropped.source, same=kept.package.data == dropped.package.data))
                found = kept
            self.packages[package.id] = found

    def find(self, url, package=None):
        """(package, item) for ``ui://<package id><item id>`` or ``ui://<package>/<item>``; item is None when it does not exist."""
        if not url or not url.startswith("ui://"):
            return None, None
        rest = url[5:]
        if "/" in rest:
            name, _, item = rest.partition("/")
            home = next((value for value in self.packages.values() if value.package.name == name), None)
            return home, home and next((value for value in home.package.items if value["name"] == item), None)
        home = self.packages.get(rest[:8])
        return home, home and home.package.by_id.get(rest[8:])


def references(found):
    """Every ``(package id or None for this one, item id, component)`` that the components of a package point to."""
    def urls(value):
        if isinstance(value, dict):
            for entry in value.values():
                yield from urls(entry)
        elif isinstance(value, list):
            for entry in value:
                yield from urls(entry)
        elif isinstance(value, str) and value.startswith("ui://") and "/" not in value[5:] and len(value) > 13:
            yield value[5:13], value[13:]

    for item in found.package.items:
        if item["kind"] != "component" or not (component := found.component(item)):
            continue
        for entry in component["objects"]:
            if source := entry.get("source"):
                yield source.get("package"), source["item"], item["name"]
        for package, target in urls(component):
            yield package, target, item["name"]


def _atlas(found, item):
    path = found.files.get(item["id"])
    row = dict(file=item["file"], size=item["size"], found=path is not None, **(dict(separateAlpha=True) if item["id"] in found.alphas else {}))
    if path:
        try:
            size = list(open_picture(path.read_bytes()).size)
            row.update({} if size == item["size"] else dict(actualSize=size))
        except (PictureProblem, OSError) as error:
            row["problem"] = str(error)
    return row


def listing(source):
    """What the source holds, as a plain document."""
    rows = []
    for found in sorted(source.packages.values(), key=lambda entry: (entry.package.name, entry.package.id)):
        package = found.package
        counts = {}
        for item in package.items:
            counts[item["kind"]] = counts.get(item["kind"], 0) + 1
        missing = {}
        for home, target, user in references(found):
            other = source.packages.get(home) if home else found
            if not other or target not in other.package.by_id:
                missing.setdefault((home or package.id, target), set()).add(user)
        components = []
        for item in package.items:
            if item["kind"] == "component":
                content = found.component(item)
                components.append(dict(id=item["id"], name=item["name"], path=item["path"], size=item["size"], exported=item["exported"], extension=item["extension"],
                                       objects=len(content["objects"]) if content else None))
        rows.append(dict(
            id=package.id, name=package.name, version=package.version, format="xml" if isinstance(package, XmlPackage) else "binary", file=found.source, originalPath=source.files.original[found.path], counts=dict(sorted(counts.items())),
            components=components, atlases=[_atlas(found, item) for item in package.items if item["kind"] == "atlas"],
            sounds=[dict(name=item["name"], file=item["file"], found=found.files.get(item["id"]) is not None) for item in package.items if item["kind"] == "sound"],
            dependencies=[dict(entry, found=entry["id"] in source.packages) for entry in package.dependencies],
            missingItems=[dict(package=home, item=target, usedBy=sorted(users)) for (home, target), users in sorted(missing.items())],
            problems=package.problems + found.problems))
    flat = [atlas for row in rows for atlas in row["atlases"]]
    totals = dict(packages=len(rows), components=sum(len(row["components"]) for row in rows), atlases=len(flat), atlasesFound=sum(row["found"] and "problem" not in row for row in flat),
                  missingPackages=len({entry["id"] for row in rows for entry in row["dependencies"] if not entry["found"]}),
                  missingItems=sum(len(row["missingItems"]) for row in rows), problems=sum(len(row["problems"]) for row in rows) + len(source.unreadable))
    status = "not_checked" if not rows else "partial" if totals["problems"] or totals["missingItems"] or totals["missingPackages"] or totals["atlasesFound"] < totals["atlases"] else "ok"
    return dict(schemaVersion=1, contract="grea-fairygui-packages/1", status=status, counts=totals, packages=rows, duplicates=source.duplicates, unreadable=source.unreadable,
                indexes=source.files.indexes)
