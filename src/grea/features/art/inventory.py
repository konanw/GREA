"""The art of a Unity project as a list to replace: every picture, skeleton, sound and font once, with its form, its use
and the batch it belongs to.

Project files are only read and no Editor runs. Use is followed from Prefabs and scenes through materials, animations and
other assets by GUID. A picture that is loaded by name has no such link; its folder and its name in code or tables are
given as clues, never as a use.
"""

import os
import re
import struct
import time
import wave
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from PIL import Image, ImageFont

from grea import __version__
from grea.contracts.art import INVENTORY
from grea.contracts.qa_progression import RESULT_CONTRACT
from grea.features.analyze import ui_candidates
from grea.kernel import image_fingerprint, unity_prefab_refs as refs
from grea.kernel.asset_census import LABELS, Census, kind_of
from grea.kernel.errors import fail
from grea.kernel.io import load, read, sha

WORKERS = 4
SHARED, SET = 5, 5  # more features than this share a picture; this many alike pictures in one folder are a set
EXAMPLES = 20
# Assets that only pass a picture on to the Prefab or scene that uses them.
CARRIERS = (".mat", ".asset", ".anim", ".controller", ".overridecontroller", ".spriteatlas", ".spriteatlasv2", ".fontsettings",
            ".playable", ".creatorspine")
USERS = (".prefab", ".unity")
ANY_GUID = re.compile(rb"guid: ([0-9a-f]{32})")
PARTICLES = re.compile(rb"^--- !u!198 &", re.M)
FONT_ASSET = re.compile(rb"m_CharacterRects:|m_AtlasTextures:|m_FaceInfo:")
BORDER = re.compile(r"^  spriteBorder: \{x: ([\d.]+), y: ([\d.]+), z: ([\d.]+), w: ([\d.]+)\}", re.M)
STRETCH = re.compile(r"^  nPOTScale: ([123])$", re.M)
SPRITE_IDS = re.compile(r"^ +internalID: -?[1-9]\d*", re.M)
WORD = re.compile(r"[\w-]{3,}")
SKELETONS = (".skel", ".skel.bytes")
ATLASES = (".atlas", ".atlas.txt")
SOUND_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
BITRATES = {True: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
            False: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}


def identity(text):
    return "art-" + sha(text.encode())[:16]


def picture(path):
    """Form and fingerprint facts of one picture file."""
    with Image.open(path) as image:
        image.load()
        rgba = image.convert("RGBA")
    mark = image_fingerprint.take(rgba)
    pixels = mark.pixels if mark else image_fingerprint.visible_hash(rgba)
    return dict(width=rgba.width, height=rgba.height, alpha=rgba.getchannel("A").getextrema()[0] < 255,
                visibleBox=list(mark.box) if mark else None, check=mark.check if mark else "none", pixels=pixels)


def stretched(width, height, mode):
    """The size Unity stretches a picture to under "Non-Power of 2": to the nearest, the larger or the smaller power."""
    def side(value):
        low = 1 << (value.bit_length() - 1)
        if low == value or mode == 3:
            return low
        return low * 2 if mode == 2 or value - low >= low * 2 - value else low
    return side(width), side(height)


def seconds(path):
    """Length of a WAV, Ogg or MP3 file from its own headers, or None."""
    raw = path.read_bytes()
    try:
        if raw[:4] == b"RIFF":
            with wave.open(str(path)) as sound:
                return round(sound.getnframes() / sound.getframerate(), 2)
        if raw[:4] == b"OggS":
            last = raw.rfind(b"OggS")
            samples = struct.unpack_from("<q", raw, last + 6)[0]
            head = raw.find(b"\x01vorbis")
            rate = struct.unpack_from("<I", raw, head + 12)[0] if head >= 0 else 48000 if b"OpusHead" in raw[:200] else 0
            return round(samples / rate, 2) if rate and samples > 0 else None
        return _mp3_seconds(raw)
    except (OSError, EOFError, ValueError, IndexError, struct.error, wave.Error, ZeroDivisionError):
        return None


def _mp3_seconds(raw):
    at = 10 + (raw[6] << 21 | raw[7] << 14 | raw[8] << 7 | raw[9]) if raw[:3] == b"ID3" else 0
    while at + 4 <= len(raw) and not (raw[at] == 0xFF and raw[at + 1] >> 5 == 7 and raw[at + 1] >> 1 & 3 == 1 and raw[at + 2] >> 4 not in (0, 15)
                                      and raw[at + 2] >> 2 & 3 != 3):
        at += 1
    if at + 4 > len(raw):
        return None
    version = raw[at + 1] >> 3 & 3  # 3: MPEG 1, 2: MPEG 2, 0: MPEG 2.5
    rate, samples = SOUND_RATES[version][raw[at + 2] >> 2 & 3], 1152 if version == 3 else 576
    # A Xing or Info frame counts the frames; without one the bit rate is constant.
    for mark in (b"Xing", b"Info"):
        head = raw.find(mark, at, at + 64)
        if head >= 0 and raw[head + 7] & 1:
            return round(struct.unpack_from(">I", raw, head + 8)[0] * samples / rate, 2)
    return round((len(raw) - at) * 8 / (BITRATES[version == 3][raw[at + 2] >> 4] * 1000), 2)


def atlas_pages(text):
    """(page picture names, number of regions) of a Spine atlas."""
    lines = [line.rstrip() for line in text.splitlines()]
    pages = [line for line, after in zip(lines, lines[1:]) if line and ":" not in line and after.startswith("size:")]
    return pages, sum(bool(line) and not line.startswith((" ", "\t")) and ":" not in line for line in lines) - len(pages)


def skeleton(path, atlas):
    """Names a replacement has to keep. Only Spine 3.8 data is read in full; other versions are named."""
    from grea.recovery.assets.spine_format import binary38, json38

    raw = path.read_bytes()
    result = {}
    if atlas:
        pages, regions = atlas_pages(atlas.read_text(encoding="utf-8", errors="replace"))
        result.update(pages=pages, regions=regions)
    try:
        if raw[:1] == b"{":
            document = load(raw)
            version, data = str(document.get("skeleton", {}).get("spine") or "") or None, None
            if (version or "").startswith("3.8"):
                data = json38.read_skeleton(document)
        else:
            found = re.search(rb"\d\.\d{1,2}\.\d{1,3}", raw[:128])
            version, data = found[0].decode() if found else None, None
            if (version or "").startswith("3.8"):
                data = binary38.read_skeleton(raw)
    except (ValueError, IndexError, KeyError, TypeError, struct.error) as error:
        return dict(result, version=None, unread=f"{type(error).__name__}: {error}"[:200])
    result["version"] = version
    if data:
        result.update(bones=len(data["bones"]), slots=len(data["slots"]), skins=[row["name"] for row in data["skins"]],
                      animations=[row["name"] for row in data["animations"]], events=[row["name"] for row in data["events"]])
    return result


def _guids(path):
    raw = path.read_bytes()
    return {value.decode() for value in ANY_GUID.findall(raw)}, raw


def _pool(work, rows):
    with ThreadPoolExecutor(WORKERS) as pool:  # Pillow and hashing release the interpreter lock
        return list(pool.map(work, rows))


class Project:
    """One reading of a project: its art files, who uses them, and the clues for the rest."""

    def __init__(self, root, configs=()):
        self.root = Path(root).resolve()
        if not (self.root / "Assets").is_dir():
            fail("ART_PROJECT", self.root, "这不是 Unity 工程目录，需要有 Assets。")
        self.configs = [Path(value).resolve() for value in configs]
        for folder in self.configs:
            if not folder.is_dir():
                fail("ART_CONFIGS", folder, "找不到这个配置目录。")
        self.index = refs.guid_index(self.root, ("Assets", "Packages"))
        self.by_path = {path: guid for guid, path in self.index.items()}
        self.paths = sorted(path.relative_to(self.root).as_posix() for path in (self.root / "Assets").rglob("*")
                            if path.is_file() and path.suffix != ".meta" and not any(part.startswith(".") for part in path.relative_to(self.root).parts))
        self.census, self.unread, self.follow = Census(), [], []
        self.kinds = {}
        for path in self.paths:
            with open(self.root / path, "rb") as stream:
                head = stream.read(64)
            self.kinds[path] = self.census.add_file(path, (self.root / path).stat().st_size, head)
        self.links()
        self.features()

    def links(self):
        """Which Prefabs and scenes each asset is used by, following carriers upwards."""
        rows = [path for path in self.paths if path.lower().endswith(USERS + CARRIERS)]
        above, binary = defaultdict(set), []
        self.particles, self.font_carriers = {}, set()
        for path, (guids, raw) in zip(rows, _pool(lambda path: _guids(self.root / path), rows)):
            if path.lower().endswith(USERS) and not raw.startswith(b"%YAML"):
                binary.append(path)
            for guid in guids:
                above[guid].add(path)
            if path.endswith(".prefab") and (count := len(PARTICLES.findall(raw))):
                self.particles[path] = count
            if path.lower().endswith(".fontsettings") or path.endswith(".asset") and FONT_ASSET.search(raw):
                self.font_carriers.add(path)
        self.above = above
        if binary:
            self.follow.append(dict(code="ART_BINARY_ASSETS", count=len(binary), details=binary[:10],
                                    message="这些 Prefab 或场景不是文本格式，读不出引用。在 Unity 的 Editor 设置里把 Asset Serialization 改为 Force Text 后重新保存。"))

    def users(self, guid):
        """(Prefabs, scenes, other assets) that use an asset, directly or through carriers."""
        found, pending = set(), [guid]
        while pending:
            for path in self.above.get(pending.pop(), ()):
                if path not in found:
                    found.add(path)
                    if not path.lower().endswith(USERS) and path in self.by_path:
                        pending.append(self.by_path[path])
        return ([p for p in found if p.endswith(".prefab")], [p for p in found if p.endswith(".unity")],
                [p for p in found if not p.lower().endswith(USERS)])

    def features(self):
        """Feature of every interface Prefab, by the same folder rules as the interface candidates of the analysis."""
        rules = {key: set(value) for key, value in load(read(ui_candidates.RULES)).items() if key != "comment"}
        scripts = refs.script_names(self.index)
        prefabs = [path for path in self.paths if path.endswith(".prefab")]
        facts = dict(zip(prefabs, _pool(lambda path: refs.read_prefab(self.root / path, scripts), prefabs)))
        interfaces = [path for path, row in facts.items() if row["rect"] and any(name in refs.GRAPHICS for name in row["components"])]
        top = ui_candidates.ui_root(interfaces)
        # Only folders below the interface root name features; a Prefab elsewhere, such as a preview that shows everything, does not.
        self.feature, self.common = {}, set()
        for path in interfaces:
            if PurePosixPath(path).parts[:len(top)] == top:
                name, _, common, loose = ui_candidates.feature_of(path, top, rules)
                if common:
                    self.common.add(path)
                elif not loose:
                    self.feature[path] = name
        # A window that was opened is named after its Prefab; two Prefabs of one name in two features say nothing.
        names = defaultdict(set)
        for path, name in self.feature.items():
            names[PurePosixPath(path).stem.replace(" ", "_")].add(name)
        self.interface_names = {PurePosixPath(path).stem.replace(" ", "_") for path in interfaces}
        self.windows = {stem: next(iter(found)) for stem, found in names.items() if len(found) == 1}
        self.feature_names = {name.lower(): name for name in self.feature.values()}
        self.shown, self.sliced = defaultdict(set), set()
        for uses in _pool(lambda path: refs.picture_uses((self.root / path).read_text(encoding="utf-8", errors="replace")), prefabs):
            for guid, size, sliced in uses:
                if size and min(size) > 0:
                    self.shown[guid].add((round(size[0], 1), round(size[1], 1)))
                if sliced:
                    self.sliced.add(guid)

    def words(self):
        """Every word of the project's code and data tables, to look up file names in."""
        found, read_bytes = set(), 0
        for top in (self.root / "Assets", *self.configs):
            for folder, dirs, files in os.walk(top):
                dirs[:] = [name for name in dirs if name != "Editor"]
                for name in files:
                    path = Path(folder) / name
                    if not name.lower().endswith(ui_candidates.CODE_SUFFIXES) or read_bytes > ui_candidates.CODE_LIMIT:
                        continue
                    read_bytes += path.stat().st_size
                    found.update(WORD.findall(path.read_text(encoding="utf-8", errors="replace")))
        if read_bytes > ui_candidates.CODE_LIMIT:
            self.follow.append(dict(code="ART_WORDS_TRUNCATED", message="代码和配置太大，只在前面一部分里查找了文件名。"))
        return found

    def file_row(self, path):
        raw_path = self.root / path
        return dict(path=path, guid=self.by_path.get(path), bytes=raw_path.stat().st_size, sha256=sha(raw_path.read_bytes()))

    def use(self, paths):
        prefabs, scenes, assets = set(), set(), set()
        for path in paths:
            for target, values in zip((prefabs, scenes, assets), self.users(self.by_path.get(path))):
                target.update(values)
        features = sorted({self.feature[path] for path in prefabs if path in self.feature})
        return dict(prefabs=len(prefabs), scenes=len(scenes), assets=len(assets), features=features, common=bool(prefabs & self.common),
                    examples=sorted(prefabs | scenes)[:EXAMPLES])

    # -- items -----------------------------------------------------------------------------------------------------

    def pictures(self):
        """(one item per visible content, paths of blank placeholders)."""
        paths = [path for path in self.paths if self.kinds[path] == "image"]

        def facts(path):
            try:
                return self.file_row(path), picture(self.root / path)
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
                return None, f"{type(error).__name__}: {error}"[:200].replace(str(self.root) + "/", "")

        groups, blanks = {}, []
        for path, (row, found) in zip(paths, _pool(facts, paths)):
            if row is None:
                self.unread.append(dict(path=path, reason=found))
            elif max(found["width"], found["height"]) <= 1:
                blanks.append(path)
            else:
                groups.setdefault(found["pixels"], []).append((row, found))
        items = []
        for pixels, rows in sorted(groups.items(), key=lambda item: item[1][0][0]["path"]):
            form, files = dict(rows[0][1]), [row for row, _ in rows]
            metas = [(self.root / (row["path"] + ".meta")) for row in files]
            texts = [meta.read_text(encoding="utf-8", errors="replace") for meta in metas if meta.is_file()]
            borders = {tuple(map(float, match.groups())) for text in texts if (match := BORDER.search(text))}
            border = next((value for value in sorted(borders, reverse=True) if any(value)), None)
            guids = [row["guid"] for row in files if row["guid"]]
            sliced = any(guid in self.sliced for guid in guids)
            sizes = sorted({size for guid in guids for size in self.shown.get(guid, ())})
            form.update(border=list(border) if border else [0, 0, 0, 0], sliced=sliced, displaySizes=[list(size) for size in sizes[:EXAMPLES]],
                        sprites=max((len(SPRITE_IDS.findall(text)) for text in texts), default=0))
            sizes = {stretched(form["width"], form["height"], int(match[1])) for text in texts if (match := STRETCH.search(text))}
            if sizes - {(form["width"], form["height"])}:
                form["builtSizes"] = [list(size) for size in sorted(sizes - {(form["width"], form["height"])})]
            review = []
            if sliced and not border:
                review.append("界面把它当九宫格用，但没有设边距。确认原作是否如此。")
            if len(borders) > 1:
                review.append("内容相同的几个文件设了不同的九宫格边距。")
            items.append(dict(id=identity(pixels), kind="image", files=files, use=self.use([row["path"] for row in files]), picture=form,
                              **({"review": review} if review else {})))
        return items, blanks

    def skeletons(self):
        """(items, {page picture path: skeleton id})."""
        items, pages = [], {}
        atlases = {}
        for path in self.paths:
            for suffix in ATLASES:
                if path.lower().endswith(suffix):
                    atlases[path[:-len(suffix)]] = path
        for path in self.paths:
            lower, suffix = path.lower(), next((s for s in SKELETONS if path.lower().endswith(s)), None)
            if suffix is None and lower.endswith(".json") and path[:-5] in atlases:
                suffix = ".json"
            if suffix is None:
                continue
            stem = path[:-len(suffix)]
            atlas = atlases.get(stem)
            facts = skeleton(self.root / path, self.root / atlas if atlas else None)
            row = self.file_row(path)
            files = [row, *([self.file_row(atlas)] if atlas else [])]
            item = dict(id=identity(row["sha256"] + path), kind="spine", files=files, use=self.use([file["path"] for file in files]), spine=facts)
            items.append(item)
            for name in facts.get("pages", ()):
                page = (PurePosixPath(path).parent / name).as_posix()
                if page in self.kinds:
                    pages[page] = item["id"]
                else:
                    item.setdefault("review", []).append(f"找不到图集分页 {name}。")
        return items, pages

    def others(self, kind, facts):
        groups = defaultdict(list)
        for path in self.paths:
            if self.kinds[path] == kind:
                row = self.file_row(path)
                groups[row["sha256"]].append(row)
        return [dict(id=identity(digest), kind=kind, files=files, use=self.use([row["path"] for row in files]),
                     **{kind: facts(self.root / files[0]["path"])}) for digest, files in sorted(groups.items(), key=lambda item: item[1][0]["path"])]

    def effects(self):
        return [dict(id=identity("effect:" + path), kind="effect", files=[self.file_row(path)], use=self.use([path]), effect=dict(particleSystems=count))
                for path, count in sorted(self.particles.items())]


def font_name(path):
    try:
        return dict(name=" ".join(part for part in ImageFont.truetype(str(path), 12).getname() if part) or None)
    except (OSError, ValueError):
        return dict(name=None)


def shown_pictures(paths):
    """({window: {(name, width, height)}}, follow-ups) of suite runs that logged which pictures each window showed."""
    from grea.development.qa_captures import pictures_shown

    windows, follow = defaultdict(set), []
    for path in map(Path, paths):
        path = path / "results.json" if path.is_dir() else path
        document = load(read(path, max_bytes=256 * 1024**2), max_nodes=8_000_000) if path.is_file() else None
        if not isinstance(document, dict) or document.get("contract") != RESULT_CONTRACT:
            fail("ART_SHOWN", path, "这不是 qa progression-suite 写出的 results.json。")
        found, logged, scenes = pictures_shown(document["cases"], path.parent)
        for window, rows in found.items():
            windows[window] |= rows
        if logged < scenes:
            follow.append(dict(code="ART_SHOWN_MISSING", count=scenes - logged, message="这些测试场景没有记录显示了哪些图。用 qa progression-suite --capture-windows 运行，"
                               "并确认 Player 里的步骤组件是这一版 GREA 生成的。"))
    return windows, follow


def named_windows(windows, interfaces):
    """The same with paths replaced by the outermost object on them that is named after an interface Prefab; a picture
    under none of these says nothing about its use."""
    found = defaultdict(set)
    for window, rows in windows.items():
        if window.startswith("/"):
            window = next((name for name in window.split("/") if name in interfaces), None)
        if window:
            found[window] |= rows
    return found


def match_shown(items, windows):
    """Note on every picture the windows that showed it, and return the number found. A name that fits several different
    pictures stays a clue on each of them."""
    by_name = defaultdict(list)
    for item in items:
        if item["kind"] == "image":
            for name in {PurePosixPath(file["path"]).stem for file in item["files"]}:
                by_name[name].append(item)

    def alike(item, width, height):
        form = item["picture"]
        # An import limit shrinks a picture, so the shape has to fit, not the size.
        return width <= form["width"] + 1 and height <= form["height"] + 1 and abs(width * form["height"] - height * form["width"]) <= 2 * max(form["width"], form["height"])

    for window, rows in windows.items():
        for name, width, height in rows:
            same = [item for item in by_name.get(name, ()) if alike(item, width, height)]
            for item in same:
                item.setdefault("_windows" if len(same) == 1 else "_maybe", set()).add(window)
    seen = 0
    for item in items:
        if found := item.pop("_windows", None):
            item["use"]["windows"] = sorted(found)
            seen += 1
        if (maybe := item.pop("_maybe", set()) - (found or set())):
            item["_clues"] = sorted(maybe)
    return seen


# -- batches -------------------------------------------------------------------------------------------------------


def assign(project, items, pages):
    """Give every item its one batch. Pictures that many features share come first: whoever redraws them later redraws
    the windows that were already accepted."""
    font_folders = {PurePosixPath(path).parent for path in project.font_carriers} | {
        PurePosixPath(path).parent for path in project.paths if path.lower().endswith(".fnt")}
    sets = defaultdict(list)
    for item in items:
        path = item["files"][0]["path"]
        if item["kind"] == "image":
            form = item["picture"]
            key = f"{PurePosixPath(path).parent} {form['width']}x{form['height']}"
            sets[key].append(item)
            item["_set"] = key
    words = None
    for item in items:
        if item["kind"] != "image":
            item["batch"] = item["kind"]
            continue
        key = item.pop("_set")
        alike = len(sets[key]) >= SET
        if alike:
            item["set"] = key
        # A window that showed the picture in a test counts as a use, like a Prefab that names it.
        for window in item["use"].get("windows", ()):
            if (name := project.windows.get(window)) and name not in item["use"]["features"]:
                item["use"]["features"] = sorted([*item["use"]["features"], name])
        paths, features, clues = [row["path"] for row in item["files"]], item["use"]["features"], item.pop("_clues", None)
        if any(path in pages for path in paths):
            item["batch"] = "spine"
        elif any(PurePosixPath(path).parent in font_folders for path in paths):
            item["batch"] = "font"
        elif len(features) > SHARED or item["use"]["common"]:
            item["batch"] = "shared"
        elif len(features) > 1:
            item["batch"] = "semi-shared"
        elif features:
            item["batch"] = "feature:" + features[0]
        else:
            if words is None:
                words = project.words()
            hints = {}
            folder = next((project.feature_names[part.lower()] for path in paths for part in PurePosixPath(path).parts[1:-1]
                           if part.lower() in project.feature_names), None)
            if folder:
                hints["feature"] = folder
            hints["named"] = any(PurePosixPath(path).stem in words for path in paths)
            if clues:
                hints["windows"] = clues
            if not item["use"]["prefabs"] + item["use"]["scenes"] and not item["use"].get("windows"):
                item["hints"] = hints
            item["batch"] = "set:" + key if alike else "hint:" + folder if folder else "unplaced"


def batch_rows(items):
    labels = {"shared": f"共用件（公共目录或 {SHARED} 个以上功能）", "semi-shared": f"半共用件（2–{SHARED} 个功能）", "unplaced": "没有归属线索",
              "spine": "Spine", "effect": "特效", "font": "字体和美术字", "audio": "音频"}
    order = ("shared", "semi-shared", "feature", "set", "hint", "unplaced", "spine", "effect", "font", "audio")
    found = defaultdict(list)
    for item in items:
        found[item["batch"]].append(item)
    rows = []
    for name, members in found.items():
        kind, _, rest = name.partition(":")
        label = {"feature": f"功能 {rest}", "set": f"成套 {rest}", "hint": f"目录线索 {rest}"}.get(kind) or labels[kind]
        rows.append(dict(id=name, kind=kind, label=label, items=len(members), files=sum(len(item["files"]) for item in members)))
    return sorted(rows, key=lambda row: (order.index(row["kind"]), -row["items"], row["id"]))


def package_counts(path):
    """The package analysis' own counts by kind: {kind: {count, method}}."""
    document = load(read(path, max_bytes=256 * 1024**2), max_nodes=8_000_000)
    if not str(document.get("contract", "")).startswith("grea-analysis/"):
        fail("ART_ANALYSIS", path, "这不是 analyze scan-package 写出的 analysis.json。")
    rows = {row["id"]: row for row in document.get("scale", []) if isinstance(row, dict) and "id" in row}
    return {kind: dict(count=rows[kind].get("count"), method=str(rows[kind].get("method") or "—")) for kind in ("image", "spine", "audio", "font", "effect")
            if kind in rows}


def inventory(project_path, analysis=None, configs=(), shown=()):
    started = time.monotonic()
    package = package_counts(analysis) if analysis else {}
    project = Project(project_path, configs)
    linked = time.monotonic()
    pictures, blanks = project.pictures()
    spines, pages = project.skeletons()
    items = [*pictures, *spines, *project.others("audio", lambda path: dict(seconds=seconds(path))), *project.others("font", font_name),
             *project.effects()]
    windows, notes = shown_pictures(shown)
    project.follow += notes
    windows = named_windows(windows, project.interface_names)
    seen = match_shown(items, windows)
    assign(project, items, pages)
    if shown:
        project.follow.append(dict(code="ART_SHOWN", count=seen, message=f"测试里有 {len(windows)} 个窗口记录了显示的图，按名称和尺寸对上了这些素材。没有打开过的窗口不在内。"))
    per_kind = Counter(item["kind"] for item in items)
    counts = []
    for kind in ("image", "spine", "audio", "font", "effect"):
        row = project.census.get(kind)
        files = row["files"] if kind != "effect" else len(project.particles)
        counts.append(dict(kind=kind, label=LABELS[kind], files=files, bytes=row["bytes"], items=per_kind[kind],
                           **({"package": package[kind]} if kind in package else {})))
        original = (package.get(kind) or {}).get("count")
        if original and per_kind[kind] < original * 0.9:
            project.follow.append(dict(code="ART_PACKAGE_HAS_MORE", message=f"{LABELS[kind]}：原包有 {original}，工程里只有 {per_kind[kind]}。"
                                       "缺的部分没有进清单，先确认是没有转换还是不需要。"))
    if blanks:
        project.follow.append(dict(code="ART_PLACEHOLDERS", count=len(blanks), message="这些图片只有 1×1，是原包没有给出内容时的占位图，没有进替换批次。"))
    if project.unread:
        project.follow.append(dict(code="ART_PICTURES_UNREAD", count=len(project.unread), message="这些图片读不出，没有进清单。"))
    marker = project.root / "ProjectSettings/ProjectVersion.txt"
    version = re.search(r"m_EditorVersion: (\S+)", marker.read_text(encoding="utf-8")) if marker.is_file() else None
    status = "not_checked" if not items else "partial" if project.unread or any(row["code"] == "ART_BINARY_ASSETS" for row in project.follow) else "ok"
    return dict(contract=INVENTORY, greaVersion=__version__, status=status,
                generatedUtc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                project=dict(path=str(project.root), unityVersion=version[1] if version else None), counts=counts, batches=batch_rows(items),
                items=items, missing=dict(placeholders=blanks), unread=project.unread, followUps=project.follow,
                limitations=["按名称动态加载的图没有引用，只给出目录和文件名线索，不能当作用途。",
                             "图里写了什么、画的是什么，以及原素材的授权状态，需要人来标注。",
                             "Spine 只完整读取 3.8 版数据；音频时长只读 WAV、Ogg 和 MP3。"],
                timings=dict(linksSeconds=round(linked - started, 2), totalSeconds=round(time.monotonic() - started, 2)))
