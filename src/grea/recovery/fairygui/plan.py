"""Plan the conversion of whole packages: which Prefabs, pictures, fonts, sounds and animations to make, and where they go."""

import re

from ..layout import casing
from ..layout.standard import ROOTS, UNITY_TYPES
from .pictures import PictureProblem, open_picture
from .views import View

CONTENT = ROOTS["unity"]["content"]
CONTRACT = "grea-fairygui-plan/1"
SOUND_KINDS = (".mp3", ".ogg", ".wav", ".aiff")
# Every feature without a counterpart, and what to do about it. The code is stable, the text is for people.
GAPS = {
    "bar-animation": "进度条里跟随进度的帧动画没有接上，需要在界面脚本里按数值设置帧。",
    "bar-both-ways": "进度条同时有横向和纵向的条，只接上了横向的。",
    "bar-missing": "进度条或滑块里没有名为 bar 或 bar_v 的条，没有生成 Slider。",
    "blend-mode": "混合模式没有转换，显示为普通混合。",
    "change-without-target": "要修改的对象在嵌套的组件里找不到，这项修改没有生效。",
    "color-filter": "颜色滤镜没有转换。",
    "component-failed": "组件读不出来，没有生成 Prefab。",
    "component-loop": "组件直接或间接包含自己，里层那一份没有生成。",
    "custom-data": "编辑器里填的自定义数据没有写进 Prefab，只列在这里。",
    "dropdown": "下拉框只转换了外观和点击状态，弹出的列表需要另接。",
    "external-url": "图标地址不在界面包里，需要在运行时加载。",
    "follows-moving-sibling": "跟随的兄弟对象会自己移动或改变大小，运行时不会跟着变，只保留了初始位置。",
    "font-default": "没有提供这个字体，用了默认字体。可以用 --font 指定。",
    "font-missing": "图片字体缺少图片或不在来源里，用了默认字体。",
    "group-layout": "横排或竖排的组没有用布局组件，只保留了保存时的位置。",
    "group-not-together": "组的成员之间夹着组外的对象，没有单独的节点，对组的显示和动画设置没有生效。",
    "hit-area": "不规则的点击区域没有转换，按矩形响应。",
    "icon-not-a-picture": "状态或标题图标指向动画或组件，没有替换。",
    "input-restrict": "输入框的字符限制没有转换。",
    "label-input": "标签里输入框的设置没有转换。",
    "layout-not-expressible": "位置关系不能用锚点表示，只保留了原始大小下的位置。",
    "layout-not-proportional": "大小限制让对象不能按比例变化，超出限制后的位置可能不同。",
    "list-item-kind": "列表项不是组件，没有生成。",
    "list-mixed-sizes": "流式列表的项大小不同，用了统一的格子大小。",
    "list-pages": "分页列表按横向滚动处理，没有翻页吸附。",
    "list-selection": "列表的多选或与状态联动没有转换。",
    "mask-moves": "遮罩形状会移动或缩放，被遮住的内容会跟着一起动。",
    "mask-shape": "遮罩是组件，没有转换，内容不裁剪。",
    "mask-turned": "遮罩形状有缩放或旋转，被遮住的内容会跟着变形。",
    "missing-item": "引用的资源不在界面包里。",
    "missing-package": "引用的界面包不在来源里。",
    "missing-picture": "图片所在的图集缺失或打不开，图片组件已关闭。",
    "motion-action": "动效里的这种动作没有转换。",
    "motion-custom-ease": "自定义缓动按匀速处理。",
    "motion-endless-mixed": "无限重复的动作和其他动作时长不同，循环处可能有跳变。",
    "motion-path": "沿曲线移动按直线处理。",
    "motion-shake": "震动用固定的偏移序列代替随机偏移。",
    "motion-without-target": "动效的目标没有生成，这一步没有转换。",
    "object-kind": "这种对象没有转换。",
    "picture-font-effect": "图片字体的描边和阴影没有转换。",
    "render-order": "列表项的绘制顺序按从前到后处理。",
    "scroll-bar": "滚动条没有接上，滚动本身可用。",
    "scroll-pages": "翻页滚动按普通滚动处理。",
    "scroll-refresh": "下拉刷新和上拉加载的头尾没有转换。",
    "scroll-snap": "滚动停下时不会对齐到列表项。",
    "show-sound": "界面出现和消失时的声音没有接上。",
    "skew": "倾斜没有转换。",
    "sound-missing": "声音文件缺失或格式不能导入。",
    "state-animation": "状态切换帧动画的播放没有转换。",
    "state-home": "初始状态由分支或变量决定，用了第一个。",
    "state-outline-color": "状态改变描边颜色没有转换。",
    "state-percent": "按百分比保存的状态位置，按原始大小算好。",
    "state-tween": "状态切换时的过渡动画没有转换，直接切换。",
    "text-limit": "自动变宽的文字有宽度上限，是否换行只按当前文字算好。",
    "text-tag": "文字标记没有对应的写法，只保留了文字。",
    "tiled-grid": "九宫格里平铺的部分按拉伸处理。",
    "tooltip": "悬停提示没有转换。",
}


def _clean(text):
    return re.sub(r"[^0-9A-Za-z]+", " ", casing.romanize(str(text))).strip() or "unnamed"


def pascal(text):
    """A name for folders and Prefabs: letters and digits only."""
    return casing.pascal(_clean(text))


def snake(text):
    return casing.snake(_clean(text))


class Builder:
    """Collects everything the chosen packages need. Views ask it for pictures, sounds and other views."""

    def __init__(self, source, fonts=None):
        self.source, self.fonts_given = source, fonts or {}
        self.views, self.prefabs, self.gaps = {}, [], []
        self.pictures, self.clips, self.sounds, self.picture_fonts, self.styles = {}, {}, {}, {}, {}
        self.font_names = {}
        self.taken, self.atlases, self.building = set(), {}, []
        self.atlas_sizes = {}
        self.folders = {}

    def report(self, code, package, component, object="", detail=""):
        if code not in GAPS:
            raise KeyError(code)
        row = dict(code=code, package=package, component=component, object=object or "", detail=detail)
        if row not in self.gaps:
            self.gaps.append(row)

    # Paths ------------------------------------------------------------------------------------------------------------

    def path(self, kind, found, parts, suffix):
        """A free asset path for a package: ``<content>/<kind>/UI/<Package>/<parts>``."""
        if found.package.id not in self.folders:
            name, number = pascal(found.package.name), 2
            while name.casefold() in {value.casefold() for value in self.folders.values()}:
                name, number = f"{pascal(found.package.name)}{number}", number + 1
            self.folders[found.package.id] = name
        head = "/".join((CONTENT, UNITY_TYPES[kind], "UI", self.folders[found.package.id], *parts))
        result, number = head + suffix, 2
        while result.casefold() in self.taken:
            result, number = f"{head}_{number}{suffix}", number + 1
        self.taken.add(result.casefold())
        return result

    # Views ------------------------------------------------------------------------------------------------------------

    def view(self, found, item):
        key = (found.package.id, item["id"])
        if key in self.views:
            return self.views[key]
        if key in self.building:
            self.report("component-loop", found.package.name, item["name"])
            return None
        value = found.component(item)
        if not value:
            self.report("component-failed", found.package.name, item["name"])
            self.views[key] = None
            return None
        path = self.path("prefab", found, [pascal(item["name"] or item["id"])], ".prefab")
        self.building.append(key)
        view = View(self, found, item, value, path)
        self.building.pop()
        self.views[key] = view
        self.prefabs.append(view)
        return view

    # Pictures ---------------------------------------------------------------------------------------------------------

    def atlas(self, found, atlas):
        """The atlas file when it can be opened."""
        key = (found.package.id, atlas)
        if key not in self.atlases:
            path = found.files.get(atlas)
            try:
                picture = open_picture(path.read_bytes()) if path else None
                self.atlases[key] = path if picture else None
                self.atlas_sizes[key] = picture.size if picture else (0, 0)
            except (PictureProblem, OSError):
                self.atlases[key] = None
        return self.atlases[key]

    def piece(self, found, sprite):
        entry = found.package.sprites.get(sprite)
        if not entry or not all(entry["size"]) or not self.atlas(found, entry["atlas"]):
            return None
        # Counted in the size the package was published with. A picture beyond it means that the atlas is another file.
        recorded = found.package.by_id.get(entry["atlas"], {}).get("size")
        limit = recorded if recorded and all(recorded) else self.atlas_sizes[found.package.id, entry["atlas"]]
        x, y, width, height = entry["rect"]
        return entry if min(x, y) >= 0 and x + width <= limit[0] and y + height <= limit[1] else None

    def sprite(self, found, item, flip=None):
        """The asset path of a picture, or None when its atlas is missing. A mirrored use gets a mirrored picture."""
        key = (found.package.id, item["id"], flip or "")
        if key not in self.pictures:
            path = None
            if self.piece(found, item["id"]):
                name = snake(item["name"] or item["id"]) + (f"_flip_{flip[0]}" if flip else "")
                path = self.path("sprite", found, [name], ".png")
            grid = item.get("scale9")
            border = [0, 0, 0, 0]
            if grid and path:
                width, height = item["size"]
                left, top, right, bottom = grid[0], grid[1], width - grid[0] - grid[2], height - grid[1] - grid[3]
                if flip in ("horizontal", "both"):
                    left, right = right, left
                if flip in ("vertical", "both"):
                    top, bottom = bottom, top
                border = [max(0, value) for value in (left, bottom, right, top)]
            self.pictures[key] = dict(path=path, package=found.package.id, item=item["id"], flip=flip or "", border=border, tiled=bool(item.get("tiled")), smooth=item.get("smooth", True)) if path else None
        return self.pictures[key] and self.pictures[key]["path"]

    def clip(self, found, item, flip=None):
        """A frame animation: full-size pictures and the clip that shows them."""
        from .motion import frames

        key = (found.package.id, item["id"], flip or "")
        if key not in self.clips:
            name, sprites = snake(item["name"] or item["id"]) + (f"_flip_{flip[0]}" if flip else ""), []
            for number, frame in enumerate(item["clip"]["frames"]):
                if frame["sprite"] and self.piece(found, frame["sprite"]):
                    path = self.path("sprite", found, [name, f"{name}_{number:02d}"], ".png")
                    self.pictures[(*key, number)] = dict(path=path, package=found.package.id, item=frame["sprite"], flip=flip or "", border=[0, 0, 0, 0], tiled=False, smooth=item.get("smooth", True),
                                                         canvas=item["size"], offset=frame["rect"][:2])
                    sprites.append(path)
                else:
                    sprites.append("")
            times, total = frames(item["clip"])
            base = self.path("animation", found, [name], ".anim")
            self.clips[key] = dict(path=base, controller=base.removesuffix(".anim") + ".controller", sprites=sprites, frames=[dict(time=time, sprite=sprites[index]) for time, index in times],
                                   length=total)
        return self.clips[key]

    # Sounds, fonts and animations ---------------------------------------------------------------------------------------

    def sound(self, view, url):
        found, item = self.source.find(url)
        if not item or item["kind"] != "sound":
            view.report("missing-item", "", url)
            return ""
        key = (found.package.id, item["id"])
        if key not in self.sounds:
            file = found.files.get(item["id"])
            if not file or file.suffix.lower() not in SOUND_KINDS:
                view.report("sound-missing", item["name"], item["file"] or "")
            self.sounds[key] = dict(path=self.path("sfx", found, [snake(item["name"] or item["id"])], file.suffix.lower()), file=file) if file and file.suffix.lower() in SOUND_KINDS else None
        return self.sounds[key]["path"] if self.sounds[key] else ""

    def motion(self, view, name):
        return self.path("animation", view.found, [pascal(view.item["name"] or view.item["id"]), snake(name)], ".anim")

    def font(self, view, name, object):
        """Which font asset a text uses, and what is fixed by it."""
        if name and name.startswith("ui://"):
            found, item = self.source.find(name)
            font = self._picture_font(found, item) if item and item["kind"] == "font" else None
            if font:
                return font
            view.report("font-missing", object, name)
            return dict(key="default")
        if name and name in self.fonts_given:
            return dict(key=f"font:{name}")
        self.font_names[name or ""] = self.font_names.get(name or "", 0) + 1
        if name:
            view.report("font-default", object, name)
        return dict(key="default")

    def _picture_font(self, found, item):
        key = f"pictures:{found.package.id}{item['id']}"
        if key in self.picture_fonts:
            return self.picture_fonts[key] and self.picture_fonts[key]["use"]
        font, size = item["font"], item["font"]["size"]
        glyphs, whole = [], self.piece(found, item["id"]) if item["font"]["ttf"] else None
        for glyph in font["glyphs"]:
            (left, top), (width, height), advance = glyph["offset"], glyph["size"], glyph["advance"]
            if font["ttf"]:
                if not whole:
                    continue
                piece, area, line = item["id"], [*glyph["source"], width, height], font["lineHeight"]
            else:
                picture = found.package.by_id.get(glyph["image"])
                if not picture or not self.piece(found, picture["id"]):
                    continue
                (width, height), piece, area = picture["size"], picture["id"], None
                size = size or height
                advance = advance or font["advance"] or left + width
                line = max(height if top < 0 else top + height, size)
            glyphs.append(dict(char=ord(glyph["char"]), piece=piece, area=area, size=[width, height], left=left, up=line - top, advance=advance, line=line))
        if not glyphs:
            self.picture_fonts[key] = None
            return None
        ascent = max(glyph["line"] for glyph in glyphs)
        path = self.path("font", found, [pascal(item["name"] or item["id"])], ".asset")
        use = dict(key=key, pictures=True, fixed_color=not font["tint"], line=ascent, **({} if font["resizable"] else dict(fixed=True, size=size)))
        if not font["resizable"]:
            use["size"] = size
        self.picture_fonts[key] = dict(key=key, path=path, texture=path.removesuffix(".asset") + ".png", package=found.package.id, size=size, ascent=ascent, glyphs=glyphs, use=use)
        return use

    def style(self, text):
        """Outline and shadow need a material of their own per font, color and width in proportion to the size."""
        outline, shadow = text.pop("outline", None), text.pop("shadow", None)
        if not outline and not shadow:
            return ""
        size = text["size"] or 1
        key = (text["font"], outline and (outline["color"], round(outline["width"] / size, 3)), shadow and (shadow["color"], *(round(value / size, 3) for value in shadow["offset"])))
        if key not in self.styles:
            name = text["font"].partition(":")[2] or "default"
            parts = [snake(name)] + ([f"outline_{outline['color'][1:]}_{round(key[1][1] * 1000)}"] if outline else []) + ([f"shadow_{shadow['color'][1:]}_{round(key[2][1] * 1000)}_{round(key[2][2] * 1000)}"] if shadow else [])
            self.styles[key] = dict(path="/".join((CONTENT, UNITY_TYPES["material"], "UI", "Text", "_".join(parts).replace("-", "m") + ".mat")), font=text["font"],
                                    outline=key[1][1] if outline else 0.0, outlineColor=outline["color"] if outline else "#00000000",
                                    shadow=list(key[2][1:]) if shadow else [0.0, 0.0], shadowColor=shadow["color"] if shadow else "#00000000")
        return self.styles[key]["path"]

    # Result -----------------------------------------------------------------------------------------------------------

    def add(self, found):
        """Every component and every picture of a package; code may ask for any of them by name."""
        glyphs = {glyph["image"] for item in found.package.items if item["kind"] == "font" for glyph in item["font"]["glyphs"]}
        frames = {frame["sprite"] for item in found.package.items if item["kind"] == "movieclip" for frame in item["clip"]["frames"]}
        for item in found.package.items:
            if item["kind"] == "component":
                self.view(found, item)
        for item in found.package.items:
            if item["kind"] == "image" and (item["id"], "") not in {key[1:] for key in self.pictures if key[0] == found.package.id} and item["id"] not in glyphs | frames:
                if not self.sprite(found, item) and all(item["size"]):
                    self.report("missing-picture", found.package.name, "", item["name"])
            elif item["kind"] == "movieclip":
                self.clip(found, item)
            elif item["kind"] in ("swf", "misc", "spine", "dragonbones", "unknown"):
                self.report("object-kind", found.package.name, "", item["name"], item["kind"])

    def document(self):
        prefabs = [view.document() for view in self.prefabs]
        for prefab in prefabs:
            for node in prefab["nodes"]:
                for text in node.get("text", []):
                    text["material"] = self.style(text)
        for font in self.picture_fonts.values():
            if font:
                # The source leaves out what a picture font lacks; an empty glyph keeps TextMesh Pro from taking another font.
                said = {char for prefab in prefabs for node in prefab["nodes"] for text in node.get("text", []) if text["font"] == font["key"] for char in text["text"]}
                said |= {char for prefab in prefabs for change in prefab["changes"] for char in change.get("text", "")}
                font["blank"] = "".join(sorted(char for char in said if char.isprintable() and char != " " and ord(char) not in {glyph["char"] for glyph in font["glyphs"]}))
        characters = {}
        for prefab in prefabs:
            for node in prefab["nodes"]:
                for text in node.get("text", []):
                    characters.setdefault(text["font"], set()).update(text["text"])
            for change in prefab["changes"]:
                if "text" in change:
                    characters.setdefault("default", set()).update(change["text"])
            for row in prefab["values"]:
                for value in row["texts"]:
                    characters.setdefault("default", set()).update(value)
        folder = "/".join((CONTENT, UNITY_TYPES["font"], "UI"))
        fonts = [dict(key="default", path=f"{folder}/Default.asset", source="", characters="")]
        fonts += [dict(key=f"font:{name}", path=f"{folder}/{pascal(name)}.asset", source="", characters="") for name in sorted(self.fonts_given) if name]
        for font in fonts:
            font["characters"] = "".join(sorted(char for char in characters.get(font["key"], ()) if char.isprintable()))
        return dict(
            schemaVersion=1, contract=CONTRACT, prefabs=prefabs, sprites=[value for value in self.pictures.values() if value],
            atlases=[dict(path="/".join((CONTENT, UNITY_TYPES["atlas"], "UI", name + ".spriteatlasv2")), folder="/".join((CONTENT, UNITY_TYPES["sprite"], "UI", name)))
                     for name in self.folders.values() if any(value and f"/UI/{name}/" in value["path"] for value in self.pictures.values())],
            clips=[{name: clip[name] for name in ("path", "controller", "frames", "length")} for clip in self.clips.values() if any(clip["sprites"])],
            gray=f"{CONTENT}/{UNITY_TYPES['material']}/UI/Grayscale.mat" if any("gray" in node for prefab in prefabs for node in prefab["nodes"]) else "",
            fonts=fonts, pictureFonts=[value for value in self.picture_fonts.values() if value], materials=list(self.styles.values()), sounds=[value for value in self.sounds.values() if value])


def summary(gaps):
    """The gaps by kind, the most frequent first, with a few examples each."""
    kinds = {}
    for gap in gaps:
        kinds.setdefault(gap["code"], []).append(gap)
    return [dict(code=code, count=len(rows), note=GAPS[code], examples=[{name: row[name] for name in ("package", "component", "object", "detail") if row[name]} for row in rows[:5]])
            for code, rows in sorted(kinds.items(), key=lambda entry: (-len(entry[1]), entry[0]))]


def planned(source, packages=None, fonts=None):
    """The plan for the chosen packages (all by default) and the list of what is not covered."""
    builder = Builder(source, fonts)
    for found in sorted(source.packages.values(), key=lambda entry: (entry.package.name, entry.package.id)):
        if packages is None or found.package.id in packages:
            builder.add(found)
    return builder, builder.document()
