"""Read the FairyGUI packages of early editors: a zip with ``package.xml`` and one XML file per component, and beside it a text file
that says where each picture lies in the atlases.

``XmlPackage`` gives the same values as ``reader.Package``, so everything after reading is shared. Attributes this reader does not
know are listed in ``problems``; nothing is left out in silence.
"""

import io
import re
import xml.etree.ElementTree as ElementTree
import zipfile
import zlib

from .binary import FormatProblem
from .reader import EASES, RELATIONS, SCROLL_FLAGS, turn_sprites

SPRITES = "sprites"  # <package>@sprites.txt
MAX_CONTENT = 256 * 1024**2
FRAME_RATE = 24
KINDS = {"image", "movieclip", "sound", "component", "atlas", "font", "swf", "misc"}
# What only the editor uses.
EDITOR = {"advanced", "adaptationTest", "autoClearItems", "autoClearText", "bgColor", "bgColorEnabled", "clearOnPublish", "copies", "designImage", "designImageAlpha", "designImageForTest",
          "designImageLayer", "designImageOffsetX", "designImageOffsetY", "favorite", "fileName", "frameCount", "idnum", "initName", "locked", "aspect", "quality", "remark", "selected"}
SHORT = {"hz": "horizontal", "vt": "vertical"}
LAYOUTS = {"column": "single-column", "row": "single-row", "flow_hz": "flow-horizontal", "flow_vt": "flow-vertical", "pagination": "pagination"}
SELECTIONS = {"single": "single", "multiple": "multiple", "multipleSingleClick": "multiple-single-click", "none": "none"}
FITS = {"none": "none", "scale": "scale", "scaleMatchHeight": "scale-match-height", "scaleMatchWidth": "scale-match-width", "scaleFree": "scale-free", "scaleNoBorder": "scale-no-border"}
GRAPHS = {"rect": "rect", "eclipse": "ellipse", "ellipse": "ellipse", "polygon": "polygon", "regular_polygon": "regular-polygon"}
GEARS = {"gearDisplay": "display", "gearXY": "xy", "gearSize": "size", "gearLook": "look", "gearColor": "color", "gearAni": "animation", "gearText": "text", "gearIcon": "icon",
         "gearDisplay2": "display2", "gearFontSize": "fontsize"}
TITLES = {"percent": "percent", "valueAndmax": "value-max", "value": "value", "max": "max"}
CONTROLS = {"Button": "button", "Label": "label", "ComboBox": "combobox", "ProgressBar": "progressbar", "Slider": "slider", "ScrollBar": "scrollbar"}
OBJECTS = {"image", "movieclip", "swf", "graph", "loader", "group", "text", "richtext", "component", "list"}


def _number(text):
    value = float(text)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(text)
    return value


def _whole(text):
    value = _number(text)
    return int(value) if value == int(value) else round(value)


def color(text):
    """``#rrggbbaa`` from the ``#rrggbb`` or ``#aarrggbb`` of the source."""
    digits = text.strip().removeprefix("#").lower()
    if not re.fullmatch(r"[0-9a-f]{6}([0-9a-f]{2})?", digits):
        raise ValueError(text)
    return "#" + (digits + "ff" if len(digits) == 6 else digits[2:] + digits[:2])


class Tag:
    """An XML element that remembers which of its attributes were asked for."""

    def __init__(self, element, package, place):
        self.element, self.package, self.place, self.seen = element, package, place, set()

    @property
    def name(self):
        return self.element.tag

    def children(self, *names):
        return [Tag(child, self.package, self.place) for child in self.element if not names or child.tag in names]

    def text(self, name, default=None):
        self.seen.add(name)
        return self.element.get(name, default)

    def _parse(self, name, default, parse):
        value = self.text(name)
        if value is None or value == "":
            return default
        try:
            return parse(value)
        except (ValueError, IndexError, KeyError):
            self.package.odd(f"{self.place}: {name} of {self.name} has the value {value[:60]!r}, which is not understood")
            return default

    def flag(self, name, default=False):
        return self._parse(name, default, {"true": True, "false": False}.__getitem__)

    def whole(self, name, default=0):
        return self._parse(name, default, _whole)

    def number(self, name, default=0.0):
        return self._parse(name, default, _number)

    def color(self, name, default=None):
        return self._parse(name, default, color)

    def one_of(self, name, names, default):
        return self._parse(name, default, names.__getitem__)

    def wholes(self, name, count):
        return self._parse(name, None, lambda value: self._several(value, count, _whole))

    def numbers(self, name, count):
        return self._parse(name, None, lambda value: self._several(value, count, _number))

    @staticmethod
    def _several(value, count, parse):
        values = [parse(part) for part in value.split(",")]
        if count and len(values) != count:
            raise ValueError(value)
        return values

    def done(self):
        for name in sorted(self.element.attrib.keys() - self.seen - EDITOR):
            self.package.unknown(f"attribute {name} of {self.name}", self.place)


def _drop(value):
    return {name: entry for name, entry in value.items() if entry is not None}


def _listed(text):
    return [part for part in (text or "").split(",") if part != ""]


class XmlPackage:
    """One package. ``sprites`` is the text file beside it, or None when there is none."""

    version, branches = None, []

    def __init__(self, raw, sprites=None):
        self.data, self.problems, self._unknown = raw, [], set()
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(raw))
            if sum(entry.file_size for entry in self._zip.infolist()) > MAX_CONTENT:
                raise FormatProblem("The files of the package are too large")
            root = self._xml("package.xml")
        except (zipfile.BadZipFile, KeyError) as error:
            raise FormatProblem(f"Not a FairyGUI package: {error}") from error
        self.id, self.name = root.get("id") or "", root.get("name") or ""
        resources = root.find("resources")
        if root.tag != "packageDescription" or not self.id or resources is None:
            raise FormatProblem("package.xml describes no FairyGUI package")
        self.sprites = self._sprites(sprites) if sprites is not None else {}
        self._roots, self.items = {}, []
        for element in resources:
            if element.tag not in KINDS:
                self.unknown(f"item type {element.tag}", "package.xml")
            elif not element.get("id"):
                self.odd(f"package.xml: a {element.tag} without an id")
            else:
                self.items.append(self._item(Tag(element, self, "package.xml")))
        self.by_id = {item["id"]: item for item in self.items}
        if sprites is None and any(item["kind"] in ("image", "movieclip") for item in self.items):
            self.odd(f"The file {self.name}@{SPRITES} that says where the pictures lie was not found")
        for item in self.items:  # these need the sizes of the pictures
            if item["kind"] == "font":
                item["font"] = self._part(item, ".fnt", self._font, dict(ttf=False, tint=False, resizable=False, channels=False, size=0, advance=0, lineHeight=0, glyphs=[]))
        turn_sprites(self.sprites, self.by_id)
        self.dependencies = [dict(id=other, name=None) for other in sorted(self._others())]

    def odd(self, text):
        if text not in self.problems:
            self.problems.append(text)

    def unknown(self, what, place):
        if what not in self._unknown:
            self._unknown.add(what)
            self.odd(f"Unknown {what}, first in {place}")

    def _bytes(self, name):
        try:
            return self._zip.read(name)
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, OSError) as error:  # damaged, locked with a password, or packed in an unknown way
            raise FormatProblem(f"{name} cannot be unpacked: {error}") from error

    def _xml(self, name):
        data = self._bytes(name)
        if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:
            raise FormatProblem(f"{name} declares a document type")
        try:
            return ElementTree.fromstring(data)
        except ElementTree.ParseError as error:
            raise FormatProblem(f"{name}: {error}") from error

    def _part(self, item, suffix, read, default):
        """The file of an item inside the package."""
        try:
            return read(item, item["id"] + suffix)
        except KeyError:
            self.odd(f"{item['name']}: {item['id']}{suffix} is not in the package")
        except FormatProblem as error:
            self.odd(str(error))
        return default

    def _others(self):
        """The ids of the packages the components refer to."""
        found = set()
        for root in self._roots.values():
            for element in root.iter():
                found.add(element.get("pkg"))
                for value in element.attrib.values():
                    if "ui://" in value:
                        found |= {match for match in re.findall(r"ui://([0-9a-z]{8})[0-9a-z]", value)}
        return found - {None, "", self.id}

    # Items ----------------------------------------------------------------------------------------------------------

    def _sprites(self, text):
        found = {}
        for number, line in enumerate(text.splitlines()):
            if not line.strip() or line.startswith("//"):
                continue
            parts = line.split()
            try:
                atlas, x, y, width, height, rotated = map(int, parts[1:7])
                rest = list(map(int, parts[7:11]))
                if len(rest) not in (0, 4):
                    raise ValueError
            except ValueError:
                self.odd(f"Line {number + 1} of the {SPRITES} file is not understood: {line[:60]!r}")
                continue
            size = rest[2:] if rest else None if rotated else [width, height]
            # -1: a picture that is too large for an atlas and has a file of its own.
            found[parts[0]] = dict(atlas=f"atlas{atlas}" if atlas >= 0 else f"atlas_{parts[0]}", rect=[x, y, width, height], rotated=bool(rotated), offset=rest[:2] or [0, 0], size=size)
        return found

    def _item(self, tag):
        kind = tag.name
        item = dict(kind=kind, id=tag.text("id"), name=tag.text("name") or tag.text("id"), path=tag.text("path"), file=tag.text("file"), exported=tag.flag("exported"),
                    size=tag.wholes("size", 2) or [0, 0])
        if kind == "image":
            scale, grid, tile = tag.text("scale"), tag.wholes("scale9grid", 4), tag.whole("gridTile")
            if scale == "9grid" and grid:
                item.update(scale9=grid, tileGrid=tile)
            elif scale == "tile":
                item["tiled"] = True
            item["smooth"] = tag.flag("smoothing", True)
        elif kind == "movieclip":
            item["smooth"] = tag.flag("smoothing", True)
            item["clip"] = self._part(item, ".xml", self._clip, dict(frames=[]))
        elif kind == "component":
            root = self._part(item, ".xml", lambda item, name: self._xml(name), None)
            item["extension"] = None
            if root is not None:
                self._roots[item["id"]] = root
                extension = root.get("extention") or root.get("extension")
                item["extension"] = CONTROLS.get(extension)
                if extension and not item["extension"]:
                    self.unknown(f"extension {extension}", item["name"])
        tag.done()
        return item

    def _clip(self, item, name):
        root = Tag(self._xml(name), self, item["name"])
        clip = dict(interval=root.whole("interval"), swing=root.flag("swing"), repeatDelay=root.whole("repeatDelay"), frames=[])
        frames = [frame for holder in root.children("frames") for frame in holder.children("frame")]
        for number, frame in enumerate(frames):
            own = f"{item['id']}_{number}"
            clip["frames"].append(dict(rect=frame.wholes("rect", 4) or [0, 0, 0, 0], delay=frame.whole("addDelay"), sprite=frame.text("sprite") or (own if own in self.sprites else None)))
            frame.done()
        root.done()
        return clip

    def _font(self, item, name):
        font = dict(ttf=False, tint=False, resizable=False, channels=False, size=0, advance=0, lineHeight=0, glyphs=[])
        for line in self._bytes(name).decode("utf-8-sig", "replace").splitlines():
            kind, _, rest = line.strip().partition(" ")
            values = {key: value.strip('"') for key, value in re.findall(r'(\w+)=("[^"]*"|\S+)', rest)}
            number = lambda key: _whole(values.get(key) or 0)
            try:
                if kind == "info":
                    font.update(size=number("size"), tint=values.get("colored") == "true", resizable=values.get("resizable") == "true", ttf="face" in values)
                elif kind == "common":
                    font.update(lineHeight=number("lineHeight"), advance=number("xadvance"), size=font["size"] or number("lineHeight"))
                elif kind == "char":
                    image = values.get("img")
                    picture = self.by_id.get(image) if image else None
                    if image and not picture:
                        self.odd(f"Font {item['name']}: the picture {image} of character {values.get('id')} is not in the package")
                        continue
                    channel = {1: 3, 2: 2, 4: 1}.get(number("chnl"), 0)  # blue, green, red
                    font["glyphs"].append(dict(char=chr(number("id")), image=image, source=[number("x"), number("y")], offset=[number("xoffset"), number("yoffset")],
                                               size=list(picture["size"]) if picture else [number("width"), number("height")], advance=number("xadvance"), channel=channel))
            except (ValueError, OverflowError):
                self.odd(f"Font {item['name']}: the line {line[:60]!r} is not understood")
        return font

    def component(self, item):
        """The objects and behaviour of a component item."""
        if item["id"] not in self._roots:
            raise FormatProblem(f"{item['id']}.xml cannot be read")
        return _Component(self, item, self._roots[item["id"]]).value


def is_package(path):
    """Whether a zip file holds such a package; only its table of contents is read."""
    try:
        with zipfile.ZipFile(path) as archive:
            return "package.xml" in archive.namelist()
    except (zipfile.BadZipFile, OSError):
        return False


class _Component:
    def __init__(self, package, item, element):
        self.package, self.name = package, item["name"]
        root = Tag(element, package, item["name"])
        shown = [tag for holder in root.children("displayList") for tag in holder.children()]
        shown = [tag for tag in shown if tag.name in OBJECTS or package.unknown(f"object {tag.name}", self.name)]
        self.index = {tag.element.get("id"): number for number, tag in enumerate(shown)}
        controllers = root.children("controller")
        self.controllers = {tag.element.get("name"): number for number, tag in enumerate(controllers)}
        value = dict(id=item["id"], name=item["name"], extension=item["extension"], size=root.wholes("size", 2) or list(item["size"]), **self._limits(root), **self._pivot(root))
        if margin := self._margin(root, "margin"):
            value["margin"] = margin
        value["overflow"] = root.one_of("overflow", {name: name for name in ("visible", "hidden", "scroll")}, "visible")
        if soft := root.wholes("clipSoftness", 2):
            value["clipSoftness"] = soft
        value["controllers"] = [self._controller(tag) for tag in controllers]
        value["objects"] = [self._object(tag) for tag in shown]
        value["relations"] = self._relations(root)
        value.update(self._extra(root))
        value["transitions"] = [self._transition(tag) for tag in root.children("transition")]
        root.text("extention"), root.text("extension")
        for tag in root.children():
            if tag.name in CONTROLS:
                if CONTROLS[tag.name] == item["extension"]:
                    value["behaviour"] = self._behaviour(tag, item["extension"])
                    tag.done()
            elif tag.name not in ("displayList", "controller", "relation", "transition", "customProperty"):
                package.unknown(f"element {tag.name}", self.name)
        if item["extension"]:
            value.setdefault("behaviour", self._behaviour(Tag(ElementTree.Element("none"), package, self.name), item["extension"]))
        scroll = self._scroll(root)
        if value["overflow"] == "scroll":
            value["scroll"] = scroll
        root.done()
        self.value = value

    # Shared parts ---------------------------------------------------------------------------------------------------

    def _controller_index(self, name, what):
        if name in self.controllers:
            return self.controllers[name]
        self.package.odd(f"{self.name}: {what} names the controller {name!r}, which does not exist")
        return None

    def _object_index(self, name, what):
        if not name:
            return -1
        if name in self.index:
            return self.index[name]
        self.package.odd(f"{self.name}: {what} names the object {name}, which does not exist")
        return None

    @staticmethod
    def _limits(tag):
        values = tag.wholes("restrictSize", 4)
        return dict(limits=dict(zip(("minWidth", "maxWidth", "minHeight", "maxHeight"), values))) if values else {}

    @staticmethod
    def _pivot(tag):
        values, anchor = tag.numbers("pivot", 2), tag.flag("anchor")
        return dict(pivot=dict(x=values[0], y=values[1], anchor=anchor)) if values else {}

    @staticmethod
    def _margin(tag, name):
        values = tag.wholes(name, 4)
        return dict(zip(("top", "bottom", "left", "right"), values)) if values else None

    @staticmethod
    def _pages(text):
        """``controller,page,controller,page``"""
        parts = text.split(",") if text else []
        return [dict(controller=name, page=page) for name, page in zip(parts[::2], parts[1::2])]

    @staticmethod
    def _changes(tag):
        found = []
        for entry in tag.children("property"):
            found.append(dict(object=entry.text("target"), property={0: "text", 1: "icon"}.get(number := entry.whole("propertyId"), number), value=entry.text("value")))
            entry.done()
        return found

    def _relations(self, tag):
        found = []
        for entry in tag.children("relation"):
            target, kinds = self._object_index(entry.text("target"), "a relation"), []
            for pair in _listed(entry.text("sidePair")):
                percent, pair = pair.endswith("%"), pair.removesuffix("%")
                pair = {"width-width": "width", "height-height": "height"}.get(pair, pair)
                if pair in RELATIONS:
                    kinds.append(dict(kind=pair, **(dict(percent=True) if percent else {})))
                else:
                    self.package.unknown(f"relation {pair}", self.name)
            entry.done()
            if target is not None:
                found.append(dict(target=target, kinds=kinds))
        return found

    def _scroll(self, tag):
        bits = tag.whole("scrollBarFlags")
        value = dict(direction=tag.one_of("scroll", {name: name for name in ("horizontal", "vertical", "both")}, "vertical"),
                     bars=tag.one_of("scrollBar", {name: name for name in ("default", "visible", "auto", "hidden")}, "default"),
                     flags=[name for bit, name in enumerate(SCROLL_FLAGS) if bits & 1 << bit])
        if margin := self._margin(tag, "scrollBarMargin"):
            value["barMargin"] = margin
        for name, wanted in (("scrollBarRes", ("verticalBar", "horizontalBar")), ("ptrRes", ("header", "footer"))):
            value.update({key: url for key, url in zip(wanted, (tag.text(name) or "").split(",")) if url})
        return value

    def _ease(self, tag, default="quad-out"):
        def parse(text):
            family, _, side = text.partition(".")
            name = family.lower() + {"": "", "In": "-in", "Out": "-out", "InOut": "-in-out"}[side]
            if name not in EASES:
                raise ValueError(text)
            return name

        return tag._parse("ease", default, parse)

    # The component itself -------------------------------------------------------------------------------------------

    def _controller(self, tag):
        parts = (tag.text("pages") or "").split(",") if tag.text("pages") else []
        value = dict(name=tag.text("name"), radioDepth=tag.flag("autoRadioGroupDepth"), pages=[dict(id=page, name=name) for page, name in zip(parts[::2], parts[1::2])], home=0, actions=[])
        for action in tag.children("action"):
            row, kind = {"from": _listed(action.text("fromPage")), "to": _listed(action.text("toPage"))}, action.text("type")
            if kind == "play_transition":
                row.update(kind="play-transition", transition=action.text("transition"), times=action.whole("repeat", 1), delay=action.number("delay"), stopOnExit=action.flag("stopOnExit"))
            elif kind == "change_page":
                row.update(kind="change-page", object=action.text("objectId"), controller=action.text("controller"), page=action.text("targetPage"))
            else:
                self.package.unknown(f"controller action {kind}", self.name)
                continue
            action.done()
            value["actions"].append(row)
        tag.done()
        return value

    def _extra(self, root):
        value = dict(customData=data) if (data := root.text("customData")) else {}
        value["opaque"] = root.flag("opaque", True)
        mask, reverse, hit = root.text("mask"), root.flag("reversedMask"), root.text("hitTest")
        if mask and (index := self._object_index(mask, "the mask")) is not None:
            value["mask"] = dict(object=index, **(dict(reversed=True) if reverse else {}))
        if hit and "," in hit:
            item, x, y = hit.split(",")[:3]
            value["hitArea"] = dict(item=item, offset=[_whole(x), _whole(y)])
        elif hit and (index := self._object_index(hit, "the hit area")) is not None:
            value["hitArea"] = dict(object=index)
        return value

    @staticmethod
    def _behaviour(tag, kind):
        if kind == "button":
            return dict(mode=tag.one_of("mode", {"Common": "common", "Check": "check", "Radio": "radio"}, "common"), sound=tag.text("sound"), soundVolume=tag.number("volume", 100.0) / 100,
                        downEffect=tag.one_of("downEffect", {name: name for name in ("none", "dark", "scale")}, "none"), downEffectValue=tag.number("downEffectValue", 0.8))
        if kind in ("progressbar", "slider"):
            value = dict(title=tag.one_of("titleType", TITLES, "percent"), reverse=tag.flag("reverse"))
            return dict(value, wholeNumbers=tag.flag("wholeNumbers"), changeOnClick=tag.flag("changeOnClick", True)) if kind == "slider" else value
        if kind == "combobox":
            return dict(dropdown=tag.text("dropdown"))
        return dict(fixedGrip=tag.flag("fixedGripSize")) if kind == "scrollbar" else {}

    # Objects --------------------------------------------------------------------------------------------------------

    def _object(self, tag):
        kind = "inputtext" if tag.name in ("text", "richtext") and tag.flag("input") else "tree" if tag.name == "list" and tag.flag("treeView") else tag.name
        value, item, package = dict(type=kind), tag.text("src"), tag.text("pkg")
        if item:
            value["source"] = dict(item=item, **(dict(package=package) if package and package != self.package.id else {}))
        value.update(id=tag.text("id"), name=tag.text("name") or "", position=tag.wholes("xy", 2) or [0, 0])
        if size := tag.wholes("size", 2):
            value["size"] = size
        value.update(self._limits(tag))
        for name in ("scale", "skew"):
            if pair := tag.numbers(name, 2):
                value[name] = pair
        value.update(self._pivot(tag))
        if (alpha := tag.number("alpha", 1.0)) != 1:
            value["alpha"] = alpha
        if rotation := tag.number("rotation"):
            value["rotation"] = rotation
        for name, normal in (("visible", True), ("touchable", True), ("grayed", False)):
            if (state := tag.flag(name, normal)) is not normal:
                value[name] = state
        if (blend := tag.text("blend")) and blend != "normal":
            value["blend"] = blend
        if tag.text("filter") == "color" and (levels := tag.numbers("filterData", 4)):
            value["colorFilter"] = dict(zip(("brightness", "contrast", "saturation", "hue"), levels))
        for name, wanted in (("customData", "data"), ("tooltips", "tooltip")):
            if text := tag.text(name):
                value[wanted] = text
        if group := tag.text("group"):
            if (index := self._object_index(group, "an object")) is not None:
                value["group"] = index
        if gears := [gear for child in tag.children(*GEARS) if (gear := self._gear(child))]:
            value["gears"] = gears
        if relations := self._relations(tag):
            value["relations"] = relations
        value.update(self._own_values(tag, kind))
        if item and tag.name == "component":
            value.update(self._instance(tag))
        for child in tag.children():
            if child.name not in GEARS and child.name not in CONTROLS and child.name not in ("relation", "property", "item"):
                self.package.unknown(f"element {child.name} of {tag.name}", self.name)
        tag.done()
        return value

    def _gear(self, tag):
        kind, name = GEARS[tag.name], tag.text("controller")
        index = self._controller_index(name, "a gear")
        if index is None:
            return None
        value = dict(kind=kind, controller=index)
        pages, given, default = _listed(tag.text("pages")), tag.text("values"), tag.text("default")
        if kind in ("display", "display2"):
            value["pages"] = pages
        else:
            parse = lambda text: self._gear_value(kind, text)
            texts = given.split("|") if given is not None else [""] * len(pages) if kind in ("text", "icon") else []
            try:
                value["values"] = {page: parse(text) for page, text in zip(pages, texts) if text != "-"}
                if default is not None:
                    value["default"] = parse(default)
                if kind == "xy" and tag.flag("positionsInPercent"):
                    percent = {page: [_number(part) for part in text.split(",")[2:4]] for page, text in zip(pages, texts) if text != "-"}
                    value["percent"] = {**percent, **({"": [_number(part) for part in default.split(",")[2:4]]} if default is not None else {})}
            except (ValueError, IndexError):
                self.package.odd(f"{self.name}: the values {str(given)[:60]!r} of {tag.name} are not understood")
                return None
        if tag.flag("tween"):
            value["tween"] = dict(ease=self._ease(tag), duration=tag.number("duration", 0.3), delay=tag.number("delay"))
        else:
            tag.seen |= {"ease", "duration", "delay"}
        if kind == "display2":
            value["condition"] = "or" if tag.whole("condition") else "and"
        tag.done()
        return value

    @staticmethod
    def _gear_value(kind, text):
        if kind in ("text", "icon"):
            return text
        if kind == "fontsize":
            return _whole(text)
        parts = text.split(",")
        if kind == "xy":
            return [_whole(parts[0]), _whole(parts[1])]
        if kind == "size":
            return dict(size=[_whole(parts[0]), _whole(parts[1])], scale=[_number(part) for part in parts[2:4]] if len(parts) > 3 else [1.0, 1.0])
        if kind == "look":
            return dict(alpha=_number(parts[0]), rotation=_number(parts[1]), grayed=parts[2] == "1", touchable=len(parts) < 4 or parts[3] == "1")
        if kind == "color":
            return dict(color=color(parts[0]), outline=color(parts[1]) if len(parts) > 1 else "#00000000")
        return dict(playing=parts[1] == "p", frame=_whole(parts[0]))

    @staticmethod
    def _fill(tag):
        method = tag.one_of("fillMethod", {"none": "none", **SHORT, "radial90": "radial90", "radial180": "radial180", "radial360": "radial360"}, "none")
        value = dict(method=method, origin=tag.whole("fillOrigin"), clockwise=tag.flag("fillClockwise", True), amount=tag.number("fillAmount", 100.0) / 100)
        return {} if method == "none" else dict(fill=value)

    def _own_values(self, tag, kind):
        if kind in ("image", "movieclip"):
            value = dict(color=tint) if (tint := tag.color("color")) else {}
            if flip := tag.one_of("flip", {**SHORT, "both": "both"}, None):
                value["flip"] = flip
            return dict(value, **self._fill(tag)) if kind == "image" else dict(value, frame=tag.whole("frame"), playing=tag.flag("playing", True))
        if kind == "graph":
            return dict(graph=self._graph(tag))
        if kind == "loader":
            value = dict(url=tag.text("url"), **self._aligned(tag), fit=tag.one_of("fill", FITS, "none"), shrinkOnly=tag.flag("shrinkOnly"), autoSize=tag.flag("autoSize"),
                         errorSign=tag.flag("errorSign"), playing=tag.flag("playing", True), frame=tag.whole("frame"))
            if tint := tag.color("color"):
                value["color"] = tint
            return dict(value, **self._fill(tag))
        if kind == "group":
            return dict(layout=tag.one_of("layout", {"none": "none", **SHORT}, "none"), lineGap=tag.whole("lineGap"), columnGap=tag.whole("colGap"), excludeInvisibles=tag.flag("excludeInvisibles"),
                        autoSizeDisabled=tag.flag("autoSizeDisabled"), mainGrid=tag.whole("mainGridIndex", -1))
        if kind in ("text", "richtext", "inputtext"):
            return self._words(tag, kind)
        return self._list(tag, kind == "tree") if kind in ("list", "tree") else {}

    @staticmethod
    def _aligned(tag):
        return dict(align=tag.one_of("align", {name: name for name in ("left", "center", "right")}, "left"), valign=tag.one_of("vAlign", {name: name for name in ("top", "middle", "bottom")}, "top"))

    def _graph(self, tag):
        kind = tag.one_of("type", GRAPHS, "none")
        line, edge, inside, corners = tag.whole("lineSize", 1), tag.color("lineColor", "#000000ff"), tag.color("fillColor", "#ffffffff"), tag.numbers("corner", 0)
        points, sides, start, distances = tag.numbers("points", 0), tag.whole("sides", 3), tag.number("startAngle"), tag.numbers("distances", 0)
        if kind == "none":
            return dict(kind=kind)
        value = dict(kind=kind, line=line, lineColor=edge, fillColor=inside)
        if kind == "rect" and corners:
            value["corners"] = corners[:4] if len(corners) >= 4 else corners[:1] * 4
        elif kind == "polygon":
            value["points"] = [list(pair) for pair in zip((points or [])[::2], (points or [])[1::2])]
        elif kind == "regular-polygon":
            value.update(sides=sides, startAngle=start, distances=distances or [])
        return value

    def _words(self, tag, kind):
        style = dict(font=tag.text("font"), size=tag.whole("fontSize", 12), color=tag.color("color", "#000000ff"), **self._aligned(tag), lineSpacing=tag.whole("leading", 3),
                     letterSpacing=tag.whole("letterSpacing"), ubb=tag.flag("ubb"), autoSize=tag.one_of("autoSize", {name: name for name in ("none", "both", "height", "shrink", "ellipsis")}, "both"),
                     underline=tag.flag("underline"), italic=tag.flag("italic"), bold=tag.flag("bold"), singleLine=tag.flag("singleLine"))
        outline, width, shadow, offset = tag.color("strokeColor"), tag.number("strokeSize", 1.0), tag.color("shadowColor"), tag.numbers("shadowOffset", 2)
        if outline:
            style["outline"] = dict(color=outline, width=width)
        if shadow:
            style["shadow"] = dict(color=shadow, offset=offset or [1.0, 1.0])
        if tag.flag("vars"):
            style["variables"] = True
        if tag.flag("strikethrough"):
            style["strikethrough"] = True
        value = dict(format=style, text=tag.text("text"))
        typed = self._input(tag)
        if kind == "inputtext":
            value["input"] = typed
        return value

    @staticmethod
    def _input(tag):
        return dict(prompt=tag.text("prompt"), restrict=tag.text("restrict"), maxLength=tag.whole("maxLength"), keyboard=tag.whole("keyboardType"), password=tag.flag("password"))

    def _list(self, tag, tree):
        layout, count, second = tag.one_of("layout", LAYOUTS, "single-column"), tag.whole("lineItemCount"), tag.whole("lineItemCount2")
        value = dict(layout=layout, selection=tag.one_of("selectionMode", SELECTIONS, "single"), **self._aligned(tag), lineGap=tag.whole("lineGap"), columnGap=tag.whole("colGap"),
                     lines=count if layout == "flow-vertical" else second if layout == "pagination" else 0, columns=count if layout in ("flow-horizontal", "pagination") else 0,
                     autoResizeItem=tag.flag("autoItemSize", layout.startswith("single")), renderOrder=tag.one_of("renderOrder", {name: name for name in ("ascent", "descent", "arch")}, "ascent"),
                     apex=tag.whole("apex"))
        if margin := self._margin(tag, "margin"):
            value["margin"] = margin
        value["overflow"] = tag.one_of("overflow", {name: name for name in ("visible", "hidden", "scroll")}, "visible")
        if soft := tag.wholes("clipSoftness", 2):
            value["clipSoftness"] = soft
        value.update(scrollToItem=tag.flag("scrollItemToViewOnClick", True), foldInvisible=tag.flag("foldInvisibleItems"))
        result = dict(list=value)
        scroll = self._scroll(tag)
        if value["overflow"] == "scroll":
            result["scroll"] = scroll
        if name := tag.text("selectionController"):
            if (index := self._controller_index(name, "a list")) is not None:
                result["selectionController"] = index
        result.update(defaultItem=tag.text("defaultItem"), items=[self._list_item(entry, tree) for entry in tag.children("item")], **self._page_controller(tag))
        if tree:
            result["tree"] = dict(indent=tag.whole("indent", 15), clickToExpand=tag.whole("clickToExpand"))
        return result

    def _list_item(self, tag, tree):
        item = _drop({name: tag.text(name) for name in ("url", "title", "selectedTitle", "icon", "selectedIcon", "name")})
        level, folder = tag.whole("level"), tag.flag("isFolder")
        if tree:
            item.update(folder=folder, level=level)
        if pages := self._pages(tag.text("controllers")):
            item["controllerPages"] = pages
        if changes := self._changes(tag):
            item["changes"] = changes
        tag.done()
        return item

    def _page_controller(self, tag):
        name = tag.text("pageController")
        index = self._controller_index(name, "a scroll view") if name else None
        return dict(pageController=index) if index is not None else {}

    def _instance(self, tag):
        """What an instance changes on the component it shows."""
        value = self._page_controller(tag)
        if pages := self._pages(tag.text("controller")):
            value["controllerPages"] = pages
        if changes := self._changes(tag):
            value["changes"] = changes
        for child in tag.children(*CONTROLS):
            value.update(self._control(child, CONTROLS[child.name]))
            child.done()
        return value

    def _control(self, tag, control):
        value = dict(control=control)
        style = lambda: dict(titleColor=tag.color("titleColor"), titleSize=tag.whole("titleFontSize", None))
        if control == "button":
            value.update({name: tag.text(name) for name in ("title", "selectedTitle", "icon", "selectedIcon")}, **style())
            name, page = tag.text("controller"), tag.text("page")
            if name and (index := self._controller_index(name, "a button")) is not None:
                value["related"] = dict(controller=index, page=page)
            volume = tag.number("volume", None)
            value.update(sound=tag.text("sound"), soundVolume=volume / 100 if volume is not None else None, selected=tag.flag("checked"))
        elif control == "label":
            value.update(title=tag.text("title"), icon=tag.text("icon"), **style())
            typed = self._input(tag)
            if any(entry not in (None, 0, False) for entry in typed.values()):
                value["input"] = typed
        elif control == "combobox":
            value["items"] = [dict(title=item.text("title"), value=item.text("value"), icon=item.text("icon")) for item in tag.children("item")]
            value.update(title=tag.text("title"), icon=tag.text("icon"), titleColor=tag.color("titleColor"), visibleItems=tag.whole("visibleItemCount", 10),
                         popup=tag.one_of("direction", {name: name for name in ("auto", "up", "down")}, "auto"))
            if (name := tag.text("selectionController")) and (index := self._controller_index(name, "a combo box")) is not None:
                value["selectionController"] = index
        elif control in ("progressbar", "slider"):
            value.update(value=tag.whole("value"), max=tag.whole("max", 100), min=tag.whole("min"))
        return _drop(value)

    # Transitions ----------------------------------------------------------------------------------------------------

    def _transition(self, tag):
        rate = tag.whole("frameRate", FRAME_RATE) or FRAME_RATE
        value = dict(name=tag.text("name"), options=tag.whole("options"), autoPlay=tag.flag("autoPlay"), times=tag.whole("autoPlayRepeat", 1), delay=tag.number("autoPlayDelay"), items=[])
        for entry in tag.children("item"):
            if (item := self._transition_item(entry, rate)) is not None:
                value["items"].append(item)
            entry.done()
        tag.done()
        return value

    def _transition_item(self, tag, rate):
        action, target = (tag.text("type") or "").lower(), self._object_index(tag.text("target"), "a transition")
        parse = _ACTIONS.get(action)
        tween, path = tag.flag("tween"), tag.text("path")
        start, end, plain = tag.text("startValue"), tag.text("endValue"), tag.text("value")
        length, ease, repeat, yoyo, last = tag.number("duration"), self._ease(tag), tag.whole("repeat"), tag.flag("yoyo"), tag.text("label2")
        value = _drop(dict(action=action, time=tag.number("time") / rate, object=target, label=tag.text("label")))
        if parse is None:
            self.package.unknown(f"transition action {tag.text('type')}", self.name)
        if parse is None or target is None:
            return None
        if path:
            self.package.unknown("path of a transition", self.name)
        try:
            if tween and end is not None:
                return dict(value, tween=_drop(dict(duration=length / rate, ease=ease, repeat=repeat, yoyo=yoyo, endLabel=last)), start=parse(start or ""), end=parse(end))
            # A key that is marked as the start of a movement but has no end is only set.
            return dict(value, value=parse(plain if plain is not None else start or ""))
        except (ValueError, IndexError):
            self.package.odd(f"{self.name}: the value {str(plain or start)[:60]!r} of a transition ({action}) is not understood")
            return None


def _pair(text):
    parts = text.split(",")
    return {name: _number(part) for name, part in zip(("x", "y"), parts) if part not in ("-", "")}


def _named(*names, parse=_number):
    return lambda text: {name: parse(part) for name, part in zip(names, text.split(","), strict=True)}


_ACTIONS = {
    "xy": _pair, "size": _pair, "pivot": _pair, "skew": _pair, "scale": _named("x", "y"), "alpha": _named("value"), "rotation": _named("value"), "color": lambda text: dict(color=color(text)),
    "animation": lambda text: dict(playing=text.split(",")[1:2] != ["s"], frame=_whole(text.split(",")[0]) if text.split(",")[0] not in ("", "-") else 0),
    "visible": lambda text: dict(visible=text != "false"),
    "sound": lambda text: dict(sound=text.split(",")[0], volume=_number(text.split(",")[1]) / 100 if "," in text else 1.0),
    "transition": lambda text: dict(transition=text.split(",")[0], times=_whole(text.split(",")[1]) if "," in text else 1),
    "shake": _named("amplitude", "duration"), "colorfilter": _named("brightness", "contrast", "saturation", "hue"), "text": lambda text: dict(text=text), "icon": lambda text: dict(text=text)}
