"""Search a web build for original art that should have been replaced.

Three looks, because a build keeps no picture file: original files Unity packed unchanged, textures whose visible pixels
are an original's, and textures that look like one after compression, shrinking or packing into an atlas. What cannot be
read is reported as not checked and never passes.
"""

import contextlib
import html
import io
import sys
from collections import Counter, defaultdict
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from jsonschema import Draft202012Validator
from PIL import Image

from grea.contracts.art import BLOCK, DECISIONS, DECISIONS_DOCUMENT, RELEASE, RELEASE_DOCUMENT, REVIEW
from grea.development.release import artifact
from grea.development.release.size import read_assets, scene_path
from grea.features.art.library import Library, read_document
from grea.kernel import image_fingerprint as marks
from grea.kernel.asset_census import kind_of
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, sha, write_json

BUNDLES = (b"UnityFS\0", b"UnityWeb\0", b"UnityRaw\0")
WEB_DATA = b"UnityWebData1.0\0"
PICTURE_MAGIC = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM")
PICTURE_NAMES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tga", ".ico")
IL2CPP_METADATA = b"\xaf\x1b\xb1\xfa"
HARMLESS = ("audio", "video", "font", "code", "native-code", "text", "shader")  # kinds that hold no pictures
BUILTIN = ("unity default resources", "unity_builtin_extra")
OTHER_TEXTURES = ("Cubemap", "Texture2DArray", "Texture3D", "CubemapArray")
THUMB, LISTED = 160, 10
NOTES = ["三层都没认出的图不算原图：只改颜色、翻转、局部裁切、手工拼进新图或重绘放大的原图可能漏掉。",
         "只检查图片，包括 Spine 图集和位图字体。声音、骨骼数据和字体文件只在 otherOriginals 里报数量，不影响结论。",
         "存成其他格式的图（例如加密或自定义压缩）读不出。构建产物里格式不明的文件列在 notChecked。"]


def _is_text(raw):
    if b"\0" in raw:
        return False
    for cut in range(4):  # the sample may end inside a character
        try:
            raw[:len(raw) - cut].decode("utf-8")
            return True
        except UnicodeDecodeError:
            continue
    return False


def _is_picture(name, head):
    return head.startswith(PICTURE_MAGIC) or head[:4] == b"RIFF" and head[8:12] == b"WEBP" or name.lower().endswith(PICTURE_NAMES)


def _reason(error):
    return f"{type(error).__name__}: {str(error).splitlines()[0] if str(error) else ''}"[:200].rstrip(": ")


def _too_new(facts):
    """Why a file of a newer Unity is not checked, in the words of the report."""
    formats = [f"{label}格式 {facts[key]}" for key, label in (("bundleFormat", "UnityFS "), ("serializedFormat", "序列化文件")) if facts.get(key)]
    return f"GREA 还读不了 Unity {facts.get('unityRevision') or '（版本不明）'} 打出的这种文件" + (f"（{'，'.join(formats)}）" if formats else "")


def _facts(source):
    """What the header of a file or of its bytes says about the container."""
    from grea.recovery.unity.unity_source_formats import container_facts

    if isinstance(source, Path):
        with source.open("rb") as stream:
            return container_facts(stream.read(256))
    return container_facts(source[:256])


def _newer(facts):
    from grea.recovery.unity.unity_source_formats import READER_BUNDLE_FORMAT

    return (facts.get("bundleFormat") or 0) > READER_BUNDLE_FORMAT


def _open(source, into=None):
    """A Unity file as a UnityPy environment; ``into`` adds it to the environment of a file that refers to it."""
    from grea.recovery.unity.unity_source_formats import UnsupportedUnitySource, load as open_unity

    from . import unity_67_files

    facts = _facts(source)
    if _newer(facts):
        if not unity_67_files.supported(facts):
            raise UnsupportedUnitySource(facts, "this combination of formats was never verified")
        return unity_67_files.open_file(source.read_bytes() if isinstance(source, Path) else source, into)
    if into is None:
        return open_unity(source)
    with contextlib.redirect_stdout(sys.stderr):
        into.load_file(str(source))
    return into


class Search:
    def __init__(self, library, packed, usage, decisions, inputs=None):
        self.library, self.packed, self.usage = library, packed, usage
        # Original pictures still in the project, by lower-case path: a bundle names the asset it was made from.
        self.unchanged = inputs or {}
        self.direct = defaultdict(list)  # original -> places proven by the project file
        self.waived = decisions.get("files", [])
        self.used_files = set()
        self.counts, self.not_checked, self.seen = Counter(), [], {}
        self.other_types = Counter()
        self.hits = defaultdict(list)  # (original, picture) -> places, with how it was found
        self.found = {}
        self.thumbnails = {}
        self.serialized, self.waiting, self.postponed = {}, [], set()

    def unread(self, file, reason, name=None):
        for row in self.waived:
            if fnmatchcase(file, row["path"]):
                self.used_files.add(row["path"])
                return
        self.not_checked.append(dict(file=file, reason=reason, **({"name": name} if name else {})))

    # -- pictures --------------------------------------------------------------------------------------------------

    def picture(self, image, place, what):
        """Compare one picture of the build. The same pixels in several places are compared once."""
        self.counts[what] += 1
        mark = marks.take(image)
        if mark is None or mark.check == "none":
            self.counts["plain"] += 1
            return
        if mark.pixels not in self.seen:
            self.seen[mark.pixels] = self.compare(mark)
            if self.seen[mark.pixels]:
                small = image.convert("RGBA")
                small.thumbnail((THUMB, THUMB))
                stream = io.BytesIO()
                small.save(stream, "WEBP", quality=80)
                self.thumbnails[mark.pixels] = stream.getvalue()
            elif mark.check == "exact":
                self.counts["onlyExact"] += 1
        if match := self.seen[mark.pixels]:
            keys, how, score = match
            # Variants of one picture score alike; the one called like the picture in the build is the likely source.
            original = next((key for key in keys if place.get("name") in self.library.names[key]), keys[0])
            self.found[original, mark.pixels] = how, score
            # Files of one name in one data file cannot be told apart by the build's list; the unchanged original can.
            own = [path for path in place.get("sources", ()) if self.unchanged.get(path.lower(), (None, None))[1] == original]
            if own and len(own) < len(place["sources"]):
                place = self.with_sources(place, own)
            self.hits[original, mark.pixels].append(dict(place, size=[mark.width, mark.height], picture=mark.pixels))

    def compare(self, mark):
        if original := self.library.pixels.get(mark.pixels):
            return [original], "pixels", 1.0
        best = self.library.index.best(mark) if mark.check == "likeness" else []
        return ([key for _, key in best], "likeness", best[0][0]) if best and best[0][0] >= REVIEW else None

    # -- files -----------------------------------------------------------------------------------------------------

    def file(self, name, path):
        self.counts["files"] += 1
        with path.open("rb") as stream:
            head = stream.read(4096)
        if not head:
            return
        if head.startswith(BUNDLES + (WEB_DATA,)):
            self.unity(name, path)
        elif _is_picture(name, head):
            self.image_file(name, path)
        else:
            self.other_file(name, head)

    def other_file(self, name, head):
        """A file that is neither a Unity container nor a picture: known to hold no pictures, or not checked."""
        if not head.startswith(IL2CPP_METADATA):
            kind = kind_of(name, head)
            if kind == "bundle" or kind == "archive":
                self.unread(name, "扩展名是资源包，内容却不是可读的 Unity 格式，可能经过加密或压缩" if kind == "bundle" else "压缩文件，里面的内容没有检查")
            elif kind not in HARMLESS and not _is_text(head):
                self.unread(name, "格式不明，无法确认里面有没有图片")

    def image_file(self, name, source):
        try:
            with Image.open(source) as image:
                image.load()
                self.picture(image, dict(file=name, type="image"), "images")
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
            self.unread(name, _reason(error))

    def unity(self, name, source, needed=None):
        """Textures and cut-out sprites of one Unity file. Sprites whose atlas lies in another file wait for it."""
        from grea.recovery.unity.unity_source_formats import UnsupportedUnitySource

        if isinstance(source, Path) and _facts(source)["container"] == "UnityWebData1.0" and self.newer_web_data(name, source):
            return None
        try:
            env = _open(source)
            own = {id(file) for file in self.members(env.file)}
            for other in sorted(needed or ()):
                _open(other, env)
        except UnsupportedUnitySource as error:
            return self.unread(name, _too_new(error.facts))
        except Exception as error:  # the reader raises what it meets in a damaged file
            return self.unread(name, _reason(error))
        objects = [obj for obj in env.objects if needed is None or id(obj.assets_file) in own]
        objects = [obj for obj in objects if obj.assets_file.name.rsplit("/", 1)[-1] not in BUILTIN]
        atlases = {}
        for obj in env.objects:
            if obj.type.name == "SpriteAtlas":
                try:
                    atlas = obj.read()
                    atlases.update({str(key): (atlas.m_Name, data) for key, data in atlas.m_RenderDataMap})
                except Exception as error:
                    if needed is None:
                        self.unread(name, "图集读不出：" + _reason(error))
        if needed is None:
            if isinstance(source, Path):
                self.serialized.update({file.name.lower(): source for file in self.members(env.file)})
            for obj in objects:
                if obj.type.name == "Texture2D":
                    self.texture(name, obj)
                elif obj.type.name == "TextAsset":
                    self.text_asset(name, obj)
                elif obj.type.name in OTHER_TEXTURES:
                    self.other_types[obj.type.name] += 1
                    self.place(name, obj, None)  # not compared, but the path it was made from still proves an original
        sprites = [obj for obj in objects if obj.type.name == "Sprite" and (needed is None or (name, obj.path_id) in self.postponed)]
        waiting = [obj.path_id for obj in sprites if not self.sprite(name, obj, atlases, last=needed is not None)]
        if waiting:
            self.postponed.update((name, ident) for ident in waiting)
            if isinstance(source, Path):
                wanted = {external.name.lower() for file in self.members(env.file) for external in file.externals}
                self.waiting.append((name, source, wanted))
            else:
                self.unread(name, f"{len(waiting)} 个精灵的图集不在这个文件里")

    def newer_web_data(self, name, path):
        """Look at the files inside a web data file one by one when its Unity container is newer than UnityPy's format.
        False for an older one, which UnityPy opens as a whole."""
        rows = []
        with path.open("rb") as stream:
            for entry, offset, size in artifact.data_entries(path) or ():
                stream.seek(offset)
                rows.append((entry, offset, size, stream.read(min(size, 4096))))
            if not any(_newer(_facts(head)) for *_, head in rows):
                return False
            for entry, offset, size, head in rows:
                if head.startswith(BUNDLES):
                    stream.seek(offset)
                    self.unity(f"{name}/{entry}", stream.read(size))
                elif head and entry.rsplit("/", 1)[-1] not in BUILTIN:
                    self.other_file(f"{name}/{entry}", head)
        return True

    @staticmethod
    def members(file):
        if hasattr(file, "objects"):
            yield file
        else:
            for member in (getattr(file, "files", None) or {}).values():
                yield from Search.members(member)

    def finish(self):
        """Second look at files whose sprites point at an atlas in another file, now that every file is known."""
        waiting, self.waiting = self.waiting, []
        for name, source, wanted in waiting:
            self.unity(name, source, {self.serialized[key] for key in wanted if key in self.serialized and self.serialized[key] != source})

    def place(self, name, obj, title, **extra):
        """Where an object lies: file, name, load path, and the project files and scenes the build recorded for it."""
        inner = obj.assets_file.name.rsplit("/", 1)[-1]
        place = dict(file=f"{name}/{inner}", type=obj.type.name, **({"name": title} if title else {}), **extra)
        with contextlib.suppress(Exception):
            if obj.container:
                place["loadPath"] = obj.container
        sources = self.packed.get((inner, title), [])
        path, original = self.unchanged.get(place.get("loadPath", "").lower(), (None, None))
        if original:
            self.direct[original].append(dict(place, sources=[path]))
        return self.with_sources(place, sources) if sources else place

    def with_sources(self, place, sources):
        scenes = sorted({scene for path in sources for scene in self.usage.get(path, ())})
        return dict({key: value for key, value in place.items() if key != "scenes"}, sources=sources, **({"scenes": scenes} if scenes else {}))

    def texture(self, name, obj):
        title = None
        try:
            texture = obj.read()
            title = texture.m_Name
            if not texture.m_Width or not texture.m_Height:
                return  # a dynamic font page, filled while the game runs
            image = texture.image
        except Exception as error:  # an unknown texture format or a missing stream, whatever the decoder raises
            return self.unread(name, "贴图读不出：" + _reason(error), title)
        self.picture(image, self.place(name, obj, title), "textures")

    def text_asset(self, name, obj):
        try:
            asset = obj.read()
            raw = asset.m_Script if isinstance(asset.m_Script, bytes) else asset.m_Script.encode("utf-8", "surrogateescape")
        except Exception as error:
            return self.unread(name, "TextAsset 读不出：" + _reason(error))
        if raw.startswith(BUNDLES):
            self.unity(f"{name}/{asset.m_Name}", raw)
        elif _is_picture("", raw[:16]):
            self.image_file(f"{name}/{asset.m_Name}", io.BytesIO(raw))

    def sprite(self, name, obj, atlases, last):
        """Check a sprite that is only part of a texture. False when its atlas is not in the opened files."""
        title = None
        try:
            sprite = obj.read()
            title = sprite.m_Name
            packed = atlases.get(str(sprite.m_RenderDataKey))
            if packed is None and sprite.m_SpriteAtlas is not None and sprite.m_SpriteAtlas.path_id:
                if last:
                    self.unread(name, "精灵的图集不在这次构建里", title)
                return last
            data = packed[1] if packed else sprite.m_RD
            if not data.texture.path_id:
                return True  # no picture at all
            try:
                texture = data.texture.read()
            except FileNotFoundError:
                if last:
                    self.unread(name, "精灵的贴图不在这次构建里", title)
                return last
            if packed is None and sprite.m_Rect.width >= texture.m_Width - 1 and sprite.m_Rect.height >= texture.m_Height - 1:
                return True  # the whole texture, which is checked itself
            cut = sprite.image.convert("RGBA")
            width, height, offset = round(sprite.m_Rect.width), round(sprite.m_Rect.height), data.textureRectOffset
            if cut.width <= width and cut.height <= height:
                # Unity trims a packed sprite; on its full canvas again it compares with the original file.
                canvas = Image.new("RGBA", (width, height))
                canvas.paste(cut, (round(offset.x), height - round(offset.y) - cut.height))
                cut = canvas
        except Exception as error:
            self.unread(name, "精灵读不出：" + _reason(error), title)
            return True
        self.picture(cut, self.place(name, obj, title, **({"atlas": packed[0]} if packed else {})), "sprites")
        return True


def read_decisions(path):
    if not path:
        return {}
    return read_document(Path(path), DECISIONS, DECISIONS_DOCUMENT, "ART_DECISIONS")


def packed_assets(document):
    """({(serialized file, asset name): paths}, {path: files}, {path: scenes}) of Unity's own list of packed assets."""
    names, files = defaultdict(list), defaultdict(set)
    for packed in document["files"] if document else ():
        for asset in packed["assets"]:
            if asset["path"]:
                files[asset["path"]].add(packed["file"])
                if asset["type"] in ("Texture2D", "Sprite") and asset["path"] not in names[packed["file"], PurePosixPath(asset["path"]).stem]:
                    names[packed["file"], PurePosixPath(asset["path"]).stem].append(asset["path"])
    usage = {row["asset"]: sorted({scene_path(text) for text in row["scenes"]}) for row in document["scenes"]} if document else {}
    return dict(names), files, usage


def build_inputs(build, manifest):
    path = build / "inputs.json"
    if not path.is_file():
        return None
    rows = load(read(path, max_bytes=512 * 1024**2), max_nodes=50_000_000)["files"]
    if sha(encoded(rows)) != manifest["source"]["inputsSha256"]:
        fail("RELEASE_INPUTS_CHANGED", path, "输入清单在构建后被改动，和构建清单对不上。请重新构建。")
    return rows


def check(build, library, purpose, decisions=None):
    manifest, root = artifact.read_manifest(build, ("web",))
    build = Path(build).absolute()
    library, choices = Library(library), read_decisions(decisions)
    document, inputs = read_assets(build, manifest), build_inputs(build, manifest)
    names, files, usage = packed_assets(document)
    unchanged = {row["path"]: library.files[row["sha256"]] for row in inputs or () if row["sha256"] in library.files}
    pictures_left = {path.lower(): (path, original) for path, original in unchanged.items()
                     if library.originals[original]["kind"] == "image" and library.check_of(original) != "none"}
    search = Search(library, names, usage, choices, pictures_left)
    if document is None or inputs is None:
        search.unread("release-assets.json" if document is None else "inputs.json", "构建时没有留下这份记录，没有查原文件。用当前版本的 release-build 重新构建。")

    # First look: original files that Unity packed as they are.
    others = Counter()
    for path, original in unchanged.items():
        if path in files:
            if library.originals[original]["kind"] != "image":
                others[library.originals[original]["kind"]] += 1
            elif path.lower() in pictures_left:
                scenes = usage.get(path)
                search.direct[original] += [dict(file=name, name=PurePosixPath(path).stem, sources=[path], **({"scenes": scenes} if scenes else {}))
                                            for name in sorted(files[path])]
    # Second and third look: the pictures inside the built files.
    for row in manifest["files"]:
        search.file(row["path"], root / row["path"])
    remote = manifest.get("remote") or {}
    for name in remote.get("missing", ()):
        search.unread(name, "配置里的远程目录在构建后不存在")
    for row in remote.get("files", ()):
        path = build / "workspace" / row["path"]
        if not path.is_file() or sha(path.read_bytes()) != row["sha256"]:
            search.unread(row["path"], "远程文件已被删除或改动，和构建清单对不上")
        else:
            search.file(row["path"], path)
    search.finish()
    return conclude(build, manifest, library, choices, search, others, purpose)


def conclude(build, manifest, library, choices, search, others, purpose):
    allowed = {(row["original"], row.get("picture")): row for row in choices.get("pictures", [])}
    used, residue, review = set(), {}, {}

    def waived(original, picture=None):
        for key in ((original, None), (original, picture)):
            if key in allowed:
                used.add(key)
                return True
        return False

    def add(table, kind, original, how, places, score=None):
        row = table.setdefault(original, dict(original=original, kind=kind, foundBy=[], places=[],
                                              originalPaths=[file["path"] for file in library.originals[original]["files"]][:20]))
        row["foundBy"] = sorted({*row["foundBy"], how}, key=("file", "pixels", "likeness").index)
        row["places"] += places
        if score is not None:
            row["score"] = max(score, row.get("score", 0))

    for original, places in search.direct.items():
        if not waived(original):
            add(residue, "residue", original, "file", places)
    for (original, picture), places in search.hits.items():
        how, score = search.found[original, picture]
        if not waived(original, picture):
            sure = how == "pixels" or score >= BLOCK
            add(residue if sure else review, "residue" if sure else "review", original, how, places, score)
    residue, review = (sorted(table.values(), key=lambda row: (-len(row["foundBy"]), -row.get("score", 1), row["originalPaths"][0])) for table in (residue, review))
    for row in residue:
        row["action"] = "用新图替换原图的全部文件后重新构建；确实要保留时，在决定文件里写明原因和确认人。"
    for row in review:
        row["action"] = "对照两张图。是原图就替换；不是就在决定文件里写上 original 和 picture、原因和确认人。"

    def listed(rows):
        return [f"{row['originalPaths'][0]} → {row['places'][0]['file']}" for row in rows[:LISTED]]

    problems, warnings = [], []
    if residue:
        problems.append(dict(code="ORIGINAL_ART_IN_BUILD", count=len(residue), message=f"构建里还有 {len(residue)} 张原图。", details=listed(residue)))
    if review:
        (problems if purpose == "release" else warnings).append(dict(code="ART_REVIEW_PENDING", count=len(review), details=listed(review),
            message=f"{len(review)} 张图和原图相近，需要人确认。" + ("确认前不能发布。" if purpose == "release" else "日常构建只提醒，发布前要处理完。")))
    if search.not_checked:
        problems.append(dict(code="ART_NOT_CHECKED", count=len(search.not_checked), message=f"有 {len(search.not_checked)} 处没有检查，不能当作没有原图。",
                             details=[f"{row['file']}：{row['reason']}" for row in search.not_checked[:LISTED]]))
    unused = [row["original"] for key, row in allowed.items() if key not in used] + [row["path"] for row in choices.get("files", []) if row["path"] not in search.used_files]
    if unused:
        warnings.append(dict(code="ART_DECISIONS_UNUSED", count=len(unused), message="决定文件里有这次没用到的条目，可以删掉。", details=unused[:LISTED]))
    notes = list(NOTES)
    if search.other_types:
        notes.append("这些贴图类型不比对外观，只在资源包记着原文件路径时能认出：" + "、".join(f"{name} {count} 个" for name, count in sorted(search.other_types.items())) + "。")
    if search.counts["onlyExact"]:
        notes.append(f"{search.counts['onlyExact']} 张图太小或接近纯色，只比对了像素是否完全相同；它们压缩后认不出。")
    verdict = "residue" if residue else "not_checked" if search.not_checked else "review" if review else "clean"
    counts = library.counts()
    result = dict(contract=RELEASE, purpose=purpose, verdict=verdict, contentSha256=manifest["artifact"]["contentSha256"],
                  library=dict(sha256=library.sha256, originals=len(library.originals), **counts), thresholds=dict(block=BLOCK, review=REVIEW),
                  checked=dict({name: search.counts[name] for name in ("files", "textures", "sprites", "images", "onlyExact", "plain")}, distinct=len(search.seen)),
                  residue=residue, review=review, notChecked=search.not_checked, accepted=[allowed[key] for key in sorted(used, key=str)],
                  otherOriginals=dict(others), problems=problems, warnings=warnings, notes=notes)
    parent = build / "art"
    parent.mkdir(exist_ok=True)
    directory = parent / f"attempt-{len(list(parent.glob('attempt-*'))) + 1}"
    directory.mkdir()
    pictures(result, library, search, directory)
    Draft202012Validator(RELEASE_DOCUMENT).validate(result)
    write_json(directory / "art.json", result)
    (directory / "index.html").write_text(page(result), encoding="utf-8", newline="\n")
    return dict(result, residue=residue[:LISTED], review=review[:LISTED], notChecked=search.not_checked[:LISTED],
                totals=dict(residue=len(residue), review=len(review), notChecked=len(search.not_checked)),
                report=str(directory / "art.json"), page=str(directory / "index.html"))


def pictures(result, library, search, directory):
    folder = directory / "thumbs"
    for row in (*result["residue"], *result["review"]):
        if row["original"] in library.thumbnails:
            folder.mkdir(exist_ok=True)
            small = Image.frombytes("RGB", (marks.SIDE, marks.SIDE), library.thumbnails[row["original"]][:marks.SIDE**2 * 3])
            small.resize((THUMB, THUMB), Image.Resampling.BICUBIC).save(folder / f"{row['original']}.webp", quality=80)
            row["thumbnail"] = f"thumbs/{row['original']}.webp"
        for place in row["places"]:
            if raw := search.thumbnails.get(place.get("picture")):
                folder.mkdir(exist_ok=True)
                name = place["picture"][:16] + ".webp"
                (folder / name).write_bytes(raw)
                place["thumbnail"] = f"thumbs/{name}"


STYLE = """
body{margin:0;font:14px/1.5 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1d2330;background:#f5f7fa}
main{max-width:1100px;margin:0 auto;padding:20px}h1{font-size:22px;margin:0 0 6px}h2{font-size:17px;margin:24px 0 8px}.muted{color:#5b6475}
table{border-collapse:collapse;width:100%;background:#fff}td,th{border-bottom:1px solid #dde2ea;padding:8px;vertical-align:top;text-align:left;overflow-wrap:anywhere}
img{max-width:120px;max-height:120px;display:block;background:repeating-conic-gradient(#e6e9ef 0 25%,#fff 0 50%) 0 0/16px 16px}code{font-size:12px}
"""
HEADLINES = {"clean": "没有发现原图", "residue": "构建里还有原图", "review": "有图片需要人确认", "not_checked": "有内容没有检查"}
WAYS = {"file": "由没有换过的原文件打包", "pixels": "像素完全相同", "likeness": "外观相近"}


def page(result):
    e = lambda value: html.escape(str(value))
    body = [f"<!doctype html><html lang=zh-CN><meta charset=utf-8><title>原素材残留检查</title><style>{STYLE}</style><main><h1>{HEADLINES[result['verdict']]}</h1>",
            f"<p class=muted>用途：{'发布' if result['purpose'] == 'release' else '日常构建'}。检查了 {result['checked']['distinct']} 张不同的图，原素材库有 {result['library']['originals']} 项。</p>"]
    body += [f"<p>{e(row['message'])}</p>" for row in (*result["problems"], *result["warnings"])]
    for title, rows in (("原图", result["residue"]), ("待确认", result["review"])):
        if rows:
            body.append(f"<h2>{title}（{len(rows)}）</h2><table><tr><th>原图（缩略）</th><th>构建里的图</th><th>位置</th></tr>")
            for row in rows:
                shown = next((place["thumbnail"] for place in row["places"] if "thumbnail" in place), None)
                where = [e(" · ".join(filter(None, (place["file"], place.get("name"), place.get("atlas") and "图集 " + place["atlas"],
                                                    "、".join(place.get("sources", [])), "、".join(place.get("scenes", [])))))) for place in row["places"][:5]]
                body.append(f"<tr><td>{'<img src=' + chr(34) + e(row['thumbnail']) + chr(34) + '>' if 'thumbnail' in row else ''}{e(row['originalPaths'][0])}<br><code>{row['original']}</code>"
                            f"<td>{'<img src=' + chr(34) + e(shown) + chr(34) + '>' if shown else ''}{'、'.join(WAYS[name] for name in row['foundBy'])}"
                            f"{'，相似度 ' + format(row['score'], '.0%') if 'score' in row else ''}<br><code>{e(next((place['picture'] for place in row['places'] if 'picture' in place), ''))}</code>"
                            f"<td>{'<br>'.join(where)}")
            body.append("</table>")
    if result["notChecked"]:
        body.append("<h2>没有检查</h2><table>" + "".join(f"<tr><td>{e(row['file'])} {e(row.get('name', ''))}<td>{e(row['reason'])}" for row in result["notChecked"][:500]) + "</table>")
    body.append("<h2>说明</h2><ul>" + "".join(f"<li>{e(note)}</li>" for note in result["notes"]) + "</ul></main></html>")
    return "\n".join(body) + "\n"
