"""Write small FairyGUI packages for tests. Everything here is made up; nothing comes from a game.

``package(items, sprites, ...)`` takes the values that ``grea.recovery.fairygui.reader`` returns and writes the bytes a
publisher would, so a test can state an interface as plain values and compare what is read with what was written.
"""

import struct

from grea.recovery.fairygui import reader as names

NEWEST = 7


class Bytes:
    def __init__(self, strings, version):
        self.strings, self.version, self.data = strings, version, bytearray()

    def put(self, layout, *values):
        self.data += struct.pack(">" + layout, *values)
        return self

    def byte(self, value):
        return self.put("B", value)

    def flag(self, value):
        return self.put("B", 1 if value else 0)

    def text(self, value):
        if value is None:
            return self.put("H", 65534)
        if value == "":
            return self.put("H", 65533)
        if value not in self.strings:
            self.strings.append(value)
        return self.put("H", self.strings.index(value))

    def texts(self, values):
        self.put("h", len(values))
        for value in values:
            self.text(value)
        return self

    def color(self, value):
        self.data += bytes.fromhex(value[1:])
        return self

    def optional(self, value, write):
        self.flag(value is not None)
        if value is not None:
            write(value)
        return self

    def choice(self, options, value):
        return self.byte(options.index(value))

    def ints(self, values):
        return self.put(f"{len(values)}i", *values)

    def floats(self, values):
        return self.put(f"{len(values)}f", *values)


class Writer:
    def __init__(self, version=NEWEST):
        self.strings, self.version = [], version

    def new(self):
        return Bytes(self.strings, self.version)

    def block(self, segments, narrow=True):
        """A block with a segment table. ``None`` is a missing segment, empty bytes one that shares its start with the next."""
        while segments and segments[-1] is None:
            segments = segments[:-1]
        size = 2 + len(segments) * (2 if narrow else 4)
        offsets, body = [], b""
        for segment in segments:
            offsets.append(0 if segment is None else size + len(body))
            body += bytes(segment.data if isinstance(segment, Bytes) else segment or b"")
        return struct.pack(f">BB{len(offsets)}{'h' if narrow else 'i'}", len(offsets), narrow, *offsets) + body

    # Components -----------------------------------------------------------------------------------------------------

    def component(self, value):
        own = self.new().ints(value["size"])
        self.limits(own, value.get("limits"))
        self.pivot(own, value.get("pivot"))
        own.optional(value.get("margin"), lambda margin: self.margin(own, margin))
        own.choice(names.OVERFLOW, value.get("overflow", "visible"))
        own.optional(value.get("clipSoftness"), own.ints)
        controllers = self.rows([self.controller(item) for item in value.get("controllers", [])], "H")
        objects = self.rows([self.object(item) for item in value.get("objects", [])], "H")
        extra = self.new().text(value.get("customData")).flag(value.get("opaque"))
        mask, hit = value.get("mask"), value.get("hitArea", {})
        extra.put("h", mask["object"] if mask else -1)
        if mask:
            extra.flag(mask.get("reversed"))
        extra.text(hit.get("item")).ints(hit.get("offset", [0, 0]) if "object" not in hit else [1, hit["object"]])
        if self.version >= 5:
            extra.text(value.get("showSound")).text(value.get("hideSound"))
        transitions = self.rows([self.transition(item) for item in value.get("transitions", [])], "H")
        behaviour = self.behaviour(value["extension"], value.get("behaviour", {})) if value.get("extension") else None
        return self.block([own, controllers, objects, self.relations(value.get("relations", [])), extra, transitions, behaviour,
                           self.scroll(value["scroll"]) if value.get("scroll") else None])

    def rows(self, parts, size, count="h"):
        result = self.new().put(count, len(parts))
        for part in parts:
            part = bytes(part.data if isinstance(part, Bytes) else part)
            result.put(size, len(part))
            result.data += part
        return result

    @staticmethod
    def limits(out, value):
        out.optional(value, lambda limits: out.ints([limits[name] for name in ("minWidth", "maxWidth", "minHeight", "maxHeight")]))

    @staticmethod
    def pivot(out, value):
        out.optional(value, lambda pivot: out.floats([pivot["x"], pivot["y"]]).flag(pivot.get("anchor")))

    @staticmethod
    def margin(out, value):
        return out.ints([value[name] for name in ("top", "bottom", "left", "right")])

    def controller(self, value):
        pages = self.new().put("h", len(value["pages"]))
        for page in value["pages"]:
            pages.text(page["id"]).text(page.get("name", ""))
        if self.version >= 2:
            home = value.get("home", 0)
            pages.byte(1 if home else 0)
            if home:
                pages.put("h", home)
        actions = []
        for action in value.get("actions", []):
            out = self.new().byte(0 if action["kind"] == "play-transition" else 1).texts(action["from"]).texts(action["to"])
            if action["kind"] == "play-transition":
                out.text(action["transition"]).put("i", action["times"]).put("f", action["delay"]).flag(action["stopOnExit"])
            else:
                out.text(action["object"]).text(action["controller"]).text(action["page"])
            actions.append(out)
        return self.block([self.new().text(value["name"]).flag(value.get("radioDepth")), pages, self.rows(actions, "H")])

    def relations(self, values):
        out = self.new().byte(len(values))
        for value in values:
            out.put("h", value["target"]).byte(len(value["kinds"]))
            for kind in value["kinds"]:
                out.choice(names.RELATIONS, kind["kind"]).flag(kind.get("percent"))
        return out

    def object(self, value):
        kind, source = value["type"], value.get("source", {})
        base = self.new().choice(names.OBJECTS, kind).text(source.get("item")).text(source.get("package")).text(value["id"]).text(value["name"]).ints(value["position"])
        base.optional(value.get("size"), base.ints)
        self.limits(base, value.get("limits"))
        base.optional(value.get("scale"), base.floats)
        base.optional(value.get("skew"), base.floats)
        self.pivot(base, value.get("pivot"))
        base.floats([value.get("alpha", 1), value.get("rotation", 0)])
        base.flag(value.get("visible", True)).flag(value.get("touchable", True)).flag(value.get("grayed", False))
        base.choice(names.BLENDS, value.get("blend", "normal"))
        colors = value.get("colorFilter")
        base.byte(1 if colors else 0)
        if colors:
            base.floats([colors[name] for name in ("brightness", "contrast", "saturation", "hue")])
        base.text(value.get("data"))
        segments = [base, self.new().text(value.get("tooltip")).put("h", value.get("group", -1)),
                    self.rows([self.gear(gear) for gear in value.get("gears", [])], "H"), self.relations(value.get("relations", []))]
        segments += [self.input(value.get("input", {})) if kind == "inputtext" else self.overrides(value) if source else None,
                     self.own_values(kind, value), self.late_values(kind, value), self.scroll(value["scroll"]) if value.get("scroll") else None]
        if kind in ("list", "tree"):
            segments.append(self.list_items(value, kind == "tree"))
        if value.get("tree"):
            segments.append(self.new().put("i", value["tree"]["indent"]).byte(value["tree"]["clickToExpand"]))
        return self.block(segments)

    def overrides(self, value):
        out = self.new().put("h", value.get("pageController", -1)).put("h", len(value.get("controllerPages", [])))
        for page in value.get("controllerPages", []):
            out.text(page["controller"]).text(page["page"])
        return self.changes(out, value) if self.version >= 2 else out

    @staticmethod
    def changes(out, value):
        out.put("h", len(value.get("changes", [])))
        for change in value.get("changes", []):
            out.text(change["object"]).put("h", {"text": 0, "icon": 1}[change["property"]]).text(change["value"])
        return out

    def gear(self, value):
        kind = value["kind"]
        out = self.new().choice(names.GEARS, kind).put("h", value["controller"])
        if kind in ("display", "display2"):
            out.texts(value["pages"])
            count = len(value["pages"])
        else:
            count = len(value["values"])
            out.put("h", count)
            for page, entry in value["values"].items():
                self.gear_value(out.text(page), kind, entry)
            out.optional(value.get("default"), lambda entry: self.gear_value(out, kind, entry))
        tween = value.get("tween")
        out.optional(tween, lambda entry: out.choice(names.EASES, entry["ease"]).floats([entry["duration"], entry["delay"]]))
        if self.version >= 2:
            if kind == "xy":
                out.flag(value.get("percent"))
                if value.get("percent"):
                    self.page_values(out, value["percent"], out.floats)
            elif kind == "display2":
                out.byte(1 if value.get("condition") == "or" else 0)
        if self.version >= 4 and (tween or {}).get("ease") == "custom":
            self.path(out, tween["curve"])
        if self.version >= 6 and kind == "animation":
            self.page_values(out, value.get("skeleton") or {page: dict(animation=None, skin=None) for page in value["values"]},
                             lambda entry: out.text(entry["animation"]).text(entry["skin"]))
        return out

    @staticmethod
    def page_values(out, values, write):
        for page, entry in values.items():
            if page:
                out.text(page)
                write(entry)
        out.optional(values.get(""), write)

    @staticmethod
    def gear_value(out, kind, value):
        if kind == "xy":
            out.ints(value)
        elif kind == "size":
            out.ints(value["size"]).floats(value["scale"])
        elif kind == "look":
            out.floats([value["alpha"], value["rotation"]]).flag(value["grayed"]).flag(value["touchable"])
        elif kind == "color":
            out.color(value["color"]).color(value["outline"])
        elif kind == "animation":
            out.flag(value["playing"]).put("i", value["frame"])
        elif kind == "fontsize":
            out.put("i", value)
        else:
            out.text(value)

    @staticmethod
    def path(out, points):
        out.put("i", len(points))
        for point in points:
            out.byte(point["curve"])
            for pair in point["points"]:
                out.floats(pair)

    def input(self, value):
        return self.new().text(value.get("prompt")).text(value.get("restrict")).ints([value.get("maxLength", 0), value.get("keyboard", 0)]).flag(value.get("password"))

    @staticmethod
    def fill(out, value):
        fill = value.get("fill")
        out.choice(names.FILLS, fill["method"] if fill else "none")
        if fill:
            out.byte(fill["origin"]).flag(fill["clockwise"]).put("f", fill["amount"])

    def own_values(self, kind, value):
        out = self.new()
        if kind in ("image", "movieclip"):
            out.optional(value.get("color"), out.color)
            out.choice(names.FLIP, value.get("flip", "none"))
            if kind == "image":
                self.fill(out, value)
            else:
                out.put("i", value.get("frame", 0)).flag(value.get("playing", True))
        elif kind == "graph":
            graph = value["graph"]
            out.choice(names.GRAPHS, graph["kind"])
            if graph["kind"] != "none":
                out.put("i", graph["line"]).color(graph["lineColor"]).color(graph["fillColor"]).optional(graph.get("corners"), out.floats)
            if graph["kind"] == "polygon":
                out.put("h", len(graph["points"]) * 2)
                for point in graph["points"]:
                    out.floats(point)
            elif graph["kind"] == "regular-polygon":
                out.put("h", graph["sides"]).put("f", graph["startAngle"]).put("h", len(graph["distances"])).floats(graph["distances"])
        elif kind == "loader":
            out.text(value.get("url")).choice(names.ALIGN, value.get("align", "left")).choice(names.VALIGN, value.get("valign", "top"))
            out.choice(names.LOADER_FILL, value.get("fit", "none")).flag(value.get("shrinkOnly")).flag(value.get("autoSize")).flag(value.get("errorSign"))
            out.flag(value.get("playing", True)).put("i", value.get("frame", 0)).optional(value.get("color"), out.color)
            self.fill(out, value)
            if self.version >= 7:
                out.flag(value.get("resize"))
        elif kind == "group":
            out.byte(("none", "horizontal", "vertical").index(value.get("layout", "none"))).ints([value.get("lineGap", 0), value.get("columnGap", 0)])
            if self.version >= 2:
                out.flag(value.get("excludeInvisibles")).flag(value.get("autoSizeDisabled")).put("h", value.get("mainGrid", -1))
        elif kind in ("text", "richtext", "inputtext"):
            self.text_format(out, value.get("format", {}))
        elif kind in ("list", "tree"):
            self.list(out, value["list"])
        else:
            return None
        return out

    def text_format(self, out, value):
        out.text(value.get("font")).put("h", value.get("size", 20)).color(value.get("color", "#000000ff"))
        out.choice(names.ALIGN, value.get("align", "left")).choice(names.VALIGN, value.get("valign", "top"))
        out.put("hh", value.get("lineSpacing", 0), value.get("letterSpacing", 0)).flag(value.get("ubb")).choice(names.AUTOSIZE, value.get("autoSize", "both"))
        for name in ("underline", "italic", "bold", "singleLine"):
            out.flag(value.get(name))
        out.optional(value.get("outline"), lambda entry: out.color(entry["color"]).put("f", entry["width"]))
        out.optional(value.get("shadow"), lambda entry: out.color(entry["color"]).floats(entry["offset"]))
        out.flag(value.get("variables"))
        if self.version >= 3:
            extra = value.get("sdf", {})
            out.flag(value.get("strikethrough")).floats([extra.get(name, 0) for name in ("faceDilate", "outlineSoftness", "underlaySoftness")])

    def list(self, out, value):
        out.choice(names.LIST_LAYOUT, value["layout"]).choice(names.SELECTION, value.get("selection", "single"))
        out.choice(names.ALIGN, value.get("align", "left")).choice(names.VALIGN, value.get("valign", "top"))
        out.put("4h", *(value.get(name, 0) for name in ("lineGap", "columnGap", "lines", "columns"))).flag(value.get("autoResizeItem"))
        out.byte(("ascent", "descent", "arch").index(value.get("renderOrder", "ascent"))).put("h", value.get("apex", 0))
        out.optional(value.get("margin"), lambda margin: self.margin(out, margin))
        out.choice(names.OVERFLOW, value.get("overflow", "visible")).optional(value.get("clipSoftness"), out.ints)
        if self.version >= 2:
            out.flag(value.get("scrollToItem")).flag(value.get("foldInvisible"))

    def late_values(self, kind, value):
        out = self.new()
        if kind in ("text", "richtext", "inputtext"):
            return out.text(value.get("text"))
        if kind in ("list", "tree"):
            return out.put("h", value.get("selectionController", -1))
        control = value.get("control")
        if not control:
            return None
        out.choice(names.OBJECTS, control)

        def title_format():
            out.optional(value.get("titleColor"), out.color).put("i", value.get("titleSize", 0))

        def sound():
            if self.version >= 5:
                out.text(value.get("sound")).put("f", value.get("soundVolume", 1))

        if control == "button":
            for name in ("title", "selectedTitle", "icon", "selectedIcon"):
                out.text(value.get(name))
            title_format()
            related = value.get("related", dict(controller=-1, page=None))
            out.put("h", related["controller"]).text(related["page"]).text(value.get("sound")).optional(value.get("soundVolume"), lambda volume: out.put("f", volume))
            out.flag(value.get("selected"))
        elif control == "label":
            out.text(value.get("title")).text(value.get("icon"))
            title_format()
            out.flag(False)
            sound()
        elif control == "combobox":
            rows = [self.new().text(item.get("title")).text(item.get("value")).text(item.get("icon")) for item in value.get("items", [])]
            out.data += self.rows(rows, "H").data
            out.text(value.get("title")).text(value.get("icon")).optional(value.get("titleColor"), out.color).put("i", value.get("visibleItems", 10))
            out.byte(("auto", "up", "down").index(value.get("popup", "auto"))).put("h", value.get("selectionController", -1))
            sound()
        elif control in ("progressbar", "slider"):
            out.ints([value["value"], value["max"]])
            if self.version >= 2:
                out.put("i", value.get("min", 0))
            if control == "progressbar":
                sound()
        return out

    def list_items(self, value, tree):
        rows = []
        for item in value.get("items", []):
            row = self.new().text(item.get("url"))
            if tree:
                row.flag(item.get("folder")).byte(item.get("level", 0))
            for name in ("title", "selectedTitle", "icon", "selectedIcon", "name"):
                row.text(item.get(name))
            row.put("h", len(item.get("controllerPages", [])))
            for page in item.get("controllerPages", []):
                row.text(page["controller"]).text(page["page"])
            rows.append(self.changes(row, item) if self.version >= 2 else row)
        out = self.new().text(value.get("defaultItem"))
        out.data += self.rows(rows, "H").data
        return out

    def behaviour(self, kind, value):
        out = self.new()
        if kind == "button":
            out.choice(names.BUTTONS, value.get("mode", "common")).text(value.get("sound")).put("f", value.get("soundVolume", 1))
            out.byte(("none", "dark", "scale").index(value.get("downEffect", "none"))).put("f", value.get("downEffectValue", 0.8))
        elif kind in ("progressbar", "slider"):
            out.choice(names.TITLES, value.get("title", "percent")).flag(value.get("reverse"))
            if kind == "slider" and self.version >= 2:
                out.flag(value.get("wholeNumbers")).flag(value.get("changeOnClick", True))
        elif kind == "combobox":
            out.text(value.get("dropdown"))
        elif kind == "scrollbar":
            out.flag(value.get("fixedGrip"))
        return out

    def scroll(self, value):
        out = self.new().choice(names.SCROLLS, value["direction"]).choice(names.SCROLLBARS, value.get("bars", "default"))
        out.put("i", sum(1 << names.SCROLL_FLAGS.index(flag) for flag in value.get("flags", [])))
        out.optional(value.get("barMargin"), lambda margin: self.margin(out, margin))
        for name in ("verticalBar", "horizontalBar", "header", "footer"):
            out.text(value.get(name))
        return out

    def transition(self, value):
        out = self.new().text(value["name"]).put("i", value.get("options", 0)).flag(value.get("autoPlay")).put("if", value.get("times", 1), value.get("delay", 0))
        out.data += self.rows([self.transition_item(item) for item in value["items"]], "h").data
        return out

    def transition_item(self, value):
        tween, action = value.get("tween"), value["action"]
        head = self.new().choice(names.ACTIONS, action).put("fh", value["time"], value["object"]).text(value.get("label")).flag(tween)
        if not tween:
            return self.block([head, None, self.action_value(action, value["value"])])
        middle = self.new().put("f", tween["duration"]).choice(names.EASES, tween["ease"]).put("i", tween.get("repeat", 0)).flag(tween.get("yoyo")).text(tween.get("endLabel"))
        end = self.action_value(action, value["end"])
        if self.version >= 2:
            self.path(end, value.get("path", []))
        if self.version >= 4 and tween["ease"] == "custom":
            self.path(end, tween["curve"])
        return self.block([head, middle, self.action_value(action, value["start"]), end])

    def action_value(self, action, value):
        out = self.new()
        if action in ("xy", "size", "pivot", "skew"):
            out.flag("x" in value).flag("y" in value).floats([value.get("x", 0), value.get("y", 0)])
            if action == "xy" and self.version >= 2:
                out.flag(value.get("percent"))
        elif action in ("alpha", "rotation"):
            out.put("f", value["value"])
        elif action == "scale":
            out.floats([value["x"], value["y"]])
        elif action == "color":
            out.color(value["color"])
        elif action == "animation":
            out.flag(value["playing"]).put("i", value["frame"])
            if self.version >= 6:
                out.text(value.get("animation")).text(value.get("skin"))
        elif action == "visible":
            out.flag(value["visible"])
        elif action == "sound":
            out.text(value["sound"]).put("f", value["volume"])
        elif action == "transition":
            out.text(value["transition"]).put("i", value["times"])
        elif action == "shake":
            out.floats([value["amplitude"], value["duration"]])
        elif action == "colorfilter":
            out.floats([value[name] for name in ("brightness", "contrast", "saturation", "hue")])
        elif action in ("text", "icon"):
            out.text(value["text"])
        return out

    # Packages -------------------------------------------------------------------------------------------------------

    def item(self, value):
        kind = value["kind"]
        out = self.new().choice(names.ITEMS, kind).text(value["id"]).text(value.get("name", value["id"])).text(value.get("path", "/")).text(value.get("file"))
        out.flag(value.get("exported")).ints(value.get("size", [0, 0]))
        if kind == "image":
            out.byte(1 if "scale9" in value else 2 if value.get("tiled") else 0)
            if "scale9" in value:
                out.ints(value["scale9"]).put("i", value.get("tileGrid", 0))
            out.flag(value.get("smooth", True))
        elif kind == "movieclip":
            clip = value["clip"]
            frames = [self.new().ints(frame["rect"]).put("i", frame["delay"]).text(frame["sprite"]) for frame in clip["frames"]]
            content = self.block([self.new().put("i", clip["interval"]).flag(clip.get("swing")).put("i", clip.get("repeatDelay", 0)), self.rows(frames, "H")])
            out.flag(value.get("smooth", True)).put("i", len(content))
            out.data += content
        elif kind == "font":
            font = value["font"]
            head = self.new()
            for name in ("ttf", "tint", "resizable", "channels"):
                head.flag(font.get(name))
            head.ints([font["size"], font.get("advance", 0), font["lineHeight"]])
            glyphs = [self.new().put("H", ord(glyph["char"])).text(glyph.get("image")).ints([*glyph.get("source", [0, 0]), *glyph.get("offset", [0, 0]), *glyph["size"], glyph["advance"]])
                      .byte(glyph.get("channel", 0)) for glyph in font["glyphs"]]
            content = self.block([head, self.rows(glyphs, "H", "i")])
            out.put("i", len(content))
            out.data += content
        elif kind == "component":
            extension = value["component"].get("extension")
            content = self.component(value["component"])
            out.byte(names.OBJECTS.index(extension) if extension else 0).put("i", len(content))
            out.data += content
        elif kind in ("spine", "dragonbones"):
            out.floats(value["anchor"])
        if self.version >= 2:
            out.text(value.get("branch")).byte(0)
            scales = value.get("highResolution", [])
            out.byte(len(scales))
            for scale in scales:
                out.text(scale)
        return out

    def sprite(self, item, value):
        out = self.new().text(item).text(value["atlas"]).ints(value["rect"]).flag(value.get("rotated"))
        if self.version >= 2:
            trimmed = "size" in value
            out.flag(trimmed)
            if trimmed:
                out.ints(value.get("offset", [0, 0])).ints(value["size"])
        return out


def package(items, sprites=None, *, id="p0000001", name="Sample", dependencies=(), version=NEWEST, hit_areas=None, shared_empty=False):
    """The bytes of a package. ``shared_empty`` writes an absent segment as one that starts where the next one starts."""
    writer = Writer(version)
    needed = writer.new().put("h", len(dependencies))
    for dependency in dependencies:
        needed.text(dependency["id"]).text(dependency["name"])
    if version >= 2:
        needed.texts([])
    rows = writer.rows([writer.item(item) for item in items], "i")
    pictures = writer.rows([writer.sprite(item, value) for item, value in (sprites or {}).items()], "H")
    areas = None
    if hit_areas:
        areas = writer.rows([writer.new().text(item).put("iiB", 0, width, scale).put("i", len(bits)).put(f"{len(bits)}s", bits)
                             for item, (width, scale, bits) in hit_areas.items()], "i")
    elif shared_empty:
        areas = b""
    strings = Bytes([], version)
    short = [text for text in writer.strings]
    strings.put("i", len(short))
    for text in short:
        # A text over 65535 bytes does not fit its length field; the publisher leaves it empty and adds it in segment 5.
        raw = text.encode()
        raw = raw if len(raw) < 65536 else b""
        strings.put("H", len(raw))
        strings.data += raw
    long = [(index, text.encode()) for index, text in enumerate(short) if len(text.encode()) >= 65536]
    extra = None
    if long:
        extra = Bytes([], version).put("i", len(long))
        for index, raw in long:
            extra.put("Hi", index, len(raw))
            extra.data += raw
    head = b"FGUI" + struct.pack(">i?", version, False)
    for text in (id, name):
        head += struct.pack(">H", len(text.encode())) + text.encode()
    return head + bytes(20) + writer.block([needed, rows, pictures, areas, strings, extra], narrow=False)


def component(id, size=(100, 100), objects=(), **value):
    """A component item; ``value`` holds what the reader returns for components."""
    return dict(kind="component", id=id, name=value.pop("name", id), path=value.pop("path", "/"), size=list(size), exported=value.pop("exported", True),
                component=dict(value, size=list(size), objects=list(objects)))


def thing(kind, id, position=(0, 0), size=None, **value):
    """An object on a component."""
    value = dict(value, type=kind, id=id, name=value.get("name", id), position=list(position))
    if size is not None:
        value["size"] = list(size)
    return value
