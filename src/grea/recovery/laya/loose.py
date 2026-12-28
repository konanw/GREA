"""What a LayaAir game keeps beside its interface packages and 3D trees: atlases, single pictures, sounds, Spine and tables."""

import json
import re
import shutil
from collections import Counter
from pathlib import Path, PurePosixPath

from PIL import Image

from ..assets.spine_format import json38, json43
from ..assets.spine_format.binary38 import SpineFormatError, read_skeleton
from ..fairygui.pictures import PictureProblem, open_picture
from ..fairygui.project import identity, picture_meta
from ..layout.standard import ROOTS, UNITY_TYPES
from .files import CHUNKED
from .project import _each

CONTENT = ROOTS["unity"]["content"]
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".ktx", ".astc")
SOUNDS = (".mp3", ".ogg", ".wav", ".m4a", ".aac")
SKELETONS = (".skel", ".skel.bytes", ".json")
MUSIC = re.compile(r"(^|[/_-])(bgm?|music)([/_.\d-]|$)", re.I)
MUSIC_BYTES = 600_000
# Files of the platform and of the build, not of the game.
PLATFORM = {"game.json", "app.json", "project.config.json", "project.private.config.json", "manifest.json", "version.json", "fileconfig.json", "plugin.json", "sitemap.json", "app-config.json"}
CODE = (".js", ".wasm", ".br", ".map", ".ts", ".html", ".css", ".md", ".wxss", ".wxml")
NOTES = {
    "atlas-picture": "图集的图片缺失或打不开，里面的小图没有转换。", "loose-picture": "图片打不开，没有转换。", "spine-version": "Spine 数据不是可转换的 3.8 版本，原文件已保留。",
    "spine-atlas": "Spine 缺少图集或图集图片。", "laya-interface": "LayaAir 自带的界面文件没有转换。", "laya-skeleton": "LayaAir 自己的骨骼动画（.sk）没有转换。", "unknown-file": "不认识的文件，没有转换。",
}

def _picture_job(job):
    source, target, key = job
    try:
        picture = open_picture(Path(source).read_bytes())
    except (PictureProblem, ValueError, OSError) as error:
        return str(error) or type(error).__name__
    _save(picture, Path(target), key)
    return None


def _save(picture, target, key):
    target.parent.mkdir(parents=True, exist_ok=True)
    picture.save(target)
    Path(str(target) + ".meta").write_text(picture_meta(identity("loose/" + key), picture.size), encoding="utf-8", newline="\n")


def _atlas_job(job):
    """Cut one atlas. Returns (problem or None, the names that were cut)."""
    pages, frames, folder, key = job
    try:
        sheets = [open_picture(Path(page).read_bytes()) for page in pages]
        made = []
        for name, row in frames.items():
            frame, whole, offset = row["frame"], row.get("sourceSize") or row["frame"], row.get("spriteSourceSize") or {}
            x, y, wide, high = (int(frame[part]) for part in ("x", "y", "w", "h"))
            sheet = sheets[int(frame.get("idx", 0))]
            if min(wide, high) < 1 or x + wide > sheet.size[0] or y + high > sheet.size[1]:
                continue
            piece = Image.new("RGBA", (max(int(whole["w"]), wide), max(int(whole["h"]), high)))
            piece.paste(sheet.crop((x, y, x + wide, y + high)), (int(offset.get("x", 0)), int(offset.get("y", 0))))
            target = PurePosixPath(re.sub(r"[^\w./ -]", "_", name)).with_suffix(".png")
            if ".." in target.parts or target.is_absolute():
                continue
            _save(piece, Path(folder, target), f"{key}/{name}")
            made.append((name, target.as_posix()))
        return None, made
    except (PictureProblem, ValueError, OSError, KeyError, IndexError, TypeError) as error:
        return str(error) or type(error).__name__, []


def spine_pages(text):
    """The picture files that a Spine atlas names: the first line of each block."""
    lines = text.replace("\r\n", "\n").split("\n")
    return [line.strip() for index, line in enumerate(lines) if line.strip() and ":" not in line and (index == 0 or not lines[index - 1].strip())]


class Loose:
    """Converts what ``used`` (files of the interface and 3D conversion) leaves over."""

    def __init__(self, source, out, used):
        self.source, self.out, self.used = source, out, set(used)
        self.gaps, self.rows, self.taken = [], [], set()
        self.counts = Counter(atlases=0, atlasPictures=0, pictures=0, sounds=0, spine=0, tables=0)

    def gap(self, code, asset, detail=""):
        self.gaps.append(dict(code=code, asset=asset, detail=detail))

    def left(self, *suffixes):
        return [name for name in self.source.ending(*suffixes) if name not in self.used]

    def place(self, folder, name, suffix):
        """A free path below the content folder; ``name`` is the path in the game."""
        base, number = f"{CONTENT}/{folder}/{PurePosixPath(name).with_suffix('')}", 2
        path = base + suffix
        while path.lower() in self.taken:
            path, number = f"{base}_{number}{suffix}", number + 1
        self.taken.add(path.lower())
        return path

    def text(self, name):
        try:
            return self.source.read(name).decode("utf-8-sig")
        except UnicodeError:
            return None

    def run(self):
        self.atlases()
        self.spine()
        self.interfaces()
        self.pictures()
        self.sounds()
        self.tables()
        for name in self.source.files:
            if name not in self.used and not name.lower().endswith((*CODE, *CHUNKED, ".lmat", ".lh", ".ls")) and PurePosixPath(name).name.lower() not in PLATFORM:
                self.gap("laya-skeleton" if name.lower().endswith(".sk") else "unknown-file", name)
        return self

    def atlases(self):
        jobs, names = [], []
        for name in self.left(".atlas", ".json"):
            text = self.text(name)
            if not text or '"frames"' not in text[:200_000] or '"meta"' not in text:
                continue
            try:
                document = json.loads(text)
            except ValueError:
                continue
            frames, meta = document.get("frames"), document.get("meta")
            if not isinstance(frames, dict) or not isinstance(meta, dict) or not isinstance(meta.get("image"), str):
                continue
            self.used.add(name)
            pages = [self.source.resolve(name, page) for page in meta["image"].split(",")]
            if any(page not in self.source.files for page in pages):
                self.gap("atlas-picture", name, meta["image"])
                continue
            self.used.update(pages)
            folder = self.place(f"{UNITY_TYPES['standalone_sprite']}/Atlas", name, "")
            jobs.append(([str(self.source.files[page]) for page in pages], frames, str(self.out / folder), name))
            names.append((name, folder))
        for (name, folder), (problem, made) in zip(names, _each(_atlas_job, jobs)):
            if problem:
                self.gap("atlas-picture", name, problem)
                continue
            self.counts["atlases"] += 1
            self.counts["atlasPictures"] += len(made)
            self.rows += [dict(source=f"{name}#{piece}", path=f"{folder}/{target}") for piece, target in made]

    def spine(self):
        """Skeletons are upgraded to the version of the project; its runtime is licensed separately and not part of it."""
        atlases = {}
        for name in self.left(".atlas", ".atlas.txt"):
            text = self.text(name)
            if text and "size:" in text and "filter:" in text:
                atlases[name.removesuffix(".txt").removesuffix(".atlas")] = (name, text)
        for stem, (name, text) in atlases.items():
            self.used.add(name)
            pages = {page: self._page(name, page) for page in spine_pages(text)}
            skeleton = next((stem + suffix for suffix in SKELETONS if stem + suffix in self.source.files), None)
            self.used.update(page for page in pages.values() if page)
            if skeleton is None:
                self.gap("spine-atlas", name, "no skeleton")
                continue
            self.used.add(skeleton)
            folder = self.place(UNITY_TYPES["spine"], stem, "")
            data, problem = self._skeleton(skeleton)
            if problem:
                self.gap("spine-version", skeleton, problem)
                continue
            if not pages or None in pages.values():
                self.gap("spine-atlas", name, ", ".join(page for page, file in pages.items() if not file))
                continue
            target, base = self.out / folder, PurePosixPath(stem).name
            target.mkdir(parents=True, exist_ok=True)
            (target / f"{base}.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8", newline="\n")
            for page, file in pages.items():
                inner = PurePosixPath(page).with_suffix(".png").name
                text = text.replace(page, inner)
                if problem := _picture_job((str(self.source.files[file]), str(target / inner), file)):
                    self.gap("spine-atlas", file, problem)
            (target / f"{base}.atlas.txt").write_text(text, encoding="utf-8", newline="\n")
            self.counts["spine"] += 1
            self.rows.append(dict(source=skeleton, path=f"{folder}/{base}.json"))
        for name in self.left(".skel"):
            self.used.add(name)
            self.gap("spine-atlas", name, "no atlas")

    def _page(self, atlas, page):
        """The picture of one page; a game may keep it in another picture format."""
        for name in (page, *(str(PurePosixPath(page).with_suffix(suffix)) for suffix in PICTURES)):
            if (found := self.source.resolve(atlas, name)) in self.source.files:
                return found
        return None

    def _skeleton(self, name):
        try:
            raw = self.source.read(name)
            data = json38.read_skeleton(json.loads(raw)) if name.lower().endswith(".json") else read_skeleton(raw)
            return json43.convert(data, json43.TARGET_VERSION), None
        except (SpineFormatError, ValueError, KeyError, IndexError) as error:
            return None, f"{type(error).__name__}: {error}"

    def interfaces(self):
        for name in self.left(".scene", ".prefab", ".ui", ".json"):
            try:
                document = self.source.document(name)
            except ValueError:
                continue
            if isinstance(document, dict) and isinstance(document.get("props"), dict) and isinstance(document.get("type"), str) and ("child" in document or "compId" in document):
                self.used.add(name)
                self.gap("laya-interface", name)

    def pictures(self):
        jobs = []
        for name in self.left(*PICTURES):
            self.used.add(name)
            jobs.append((str(self.source.files[name]), str(self.out / (path := self.place(f"{UNITY_TYPES['texture']}/Runtime", name, ".png"))), name, path))
        for (_, _, name, path), problem in zip(jobs, _each(_picture_job, [job[:3] for job in jobs])):
            if problem:
                self.gap("loose-picture", name, problem)
            else:
                self.counts["pictures"] += 1
                self.rows.append(dict(source=name, path=path))

    def sounds(self):
        for name in self.left(*SOUNDS):
            self.used.add(name)
            file = self.source.files[name]
            kind = "music" if MUSIC.search(name) or file.stat().st_size > MUSIC_BYTES else "sfx"
            path = self.place(UNITY_TYPES[kind], PurePosixPath(name).name, PurePosixPath(name).suffix.lower())
            target = self.out / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
            self.counts["sounds"] += 1
            self.rows.append(dict(source=name, path=path))

    def tables(self):
        for name in self.left(".json"):
            if PurePosixPath(name).name.lower() in PLATFORM:
                continue
            try:
                document = self.source.document(name)
            except ValueError:
                continue
            self.used.add(name)
            path = self.place(f"{UNITY_TYPES['config']}/Tables", name, ".json")
            target = self.out / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="\n")
            self.counts["tables"] += 1
            self.rows.append(dict(source=name, path=path))
