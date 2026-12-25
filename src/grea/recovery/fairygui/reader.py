"""Read one FairyGUI package into plain values: its items, pictures in atlases, components with all their objects, states
(controllers), what each state changes (gears), relations, scrolling and transitions.

Names follow the FairyGUI editor. Coordinates are in pixels, y points down, as in the source.
"""

import zlib

from .binary import MAGIC, VERSIONS, Block, FormatProblem, Reader

ITEMS = ("image", "movieclip", "sound", "component", "atlas", "font", "swf", "misc", "unknown", "spine", "dragonbones")
OBJECTS = ("image", "movieclip", "swf", "graph", "loader", "group", "text", "richtext", "inputtext", "component", "list", "label", "button", "combobox",
           "progressbar", "slider", "scrollbar", "tree", "loader3d")
RELATIONS = ("left-left", "left-center", "left-right", "center-center", "right-left", "right-center", "right-right", "top-top", "top-middle", "top-bottom",
             "middle-middle", "bottom-top", "bottom-middle", "bottom-bottom", "width", "height", "leftext-left", "leftext-right", "rightext-left",
             "rightext-right", "topext-top", "topext-bottom", "bottomext-top", "bottomext-bottom", "size")
GEARS = ("display", "xy", "size", "look", "color", "animation", "text", "icon", "display2", "fontsize")
ACTIONS = ("xy", "size", "scale", "pivot", "alpha", "rotation", "color", "animation", "visible", "sound", "transition", "shake", "colorfilter", "skew", "text", "icon", "unknown")
EASES = ("linear", "sine-in", "sine-out", "sine-in-out", "quad-in", "quad-out", "quad-in-out", "cubic-in", "cubic-out", "cubic-in-out", "quart-in", "quart-out",
         "quart-in-out", "quint-in", "quint-out", "quint-in-out", "expo-in", "expo-out", "expo-in-out", "circ-in", "circ-out", "circ-in-out", "elastic-in",
         "elastic-out", "elastic-in-out", "back-in", "back-out", "back-in-out", "bounce-in", "bounce-out", "bounce-in-out", "custom")
ALIGN, VALIGN = ("left", "center", "right"), ("top", "middle", "bottom")
FILLS = ("none", "horizontal", "vertical", "radial90", "radial180", "radial360")
LOADER_FILL = ("none", "scale", "scale-match-height", "scale-match-width", "scale-free", "scale-no-border")
AUTOSIZE = ("none", "both", "height", "shrink", "ellipsis")
OVERFLOW = ("visible", "hidden", "scroll")
FLIP = ("none", "horizontal", "vertical", "both")
LIST_LAYOUT = ("single-column", "single-row", "flow-horizontal", "flow-vertical", "pagination")
SELECTION = ("single", "multiple", "multiple-single-click", "none")
GRAPHS = ("none", "rect", "ellipse", "polygon", "regular-polygon")
TITLES = ("percent", "value-max", "value", "max")
BUTTONS = ("common", "check", "radio")
BLENDS = ("normal", "none", "add", "multiply", "screen", "erase", "mask", "below", "off", "premultiplied", "custom1", "custom2", "custom3")
SCROLLS, SCROLLBARS = ("horizontal", "vertical", "both"), ("default", "visible", "auto", "hidden")
SCROLL_FLAGS = ("displayOnLeft", "snapToItem", "displayInDemand", "pageMode", "touchEffectOn", "touchEffectOff", "bouncebackOn", "bouncebackOff", "inertiaDisabled",
                "maskDisabled", "floating", "dontClipMargin")
PICTURES = ("image", "movieclip")


def name_of(names, index, what):
    if index >= len(names):
        raise FormatProblem(f"Unknown {what} {index}")
    return names[index]


def unpacked(raw):
    """The package itself: the file as it is, or inside the Brotli or zlib layer some games add. None when it is no package."""
    if raw[:4] == MAGIC:
        return raw
    if len(raw) < 16 or raw[:1] in (b"{", b"[", b"<") or raw[:4] in (b"\x89PNG", b"RIFF", b"OggS", b"\0asm", b"Unit"):
        return None
    if raw[0] == 0x78 or raw[:2] == b"\x1f\x8b":
        try:
            value = zlib.decompressobj(47).decompress(raw, 64 * 1024**2)
        except zlib.error:
            return None
    else:
        import brotli

        try:
            value = brotli.decompress(raw)
        except brotli.error:
            return None
    return value if value[:4] == MAGIC else None


def turn_sprites(sprites, by_id):
    """Settle the size and the direction of the turned pictures.

    Publishers for different engines store turned pictures differently. For Unity the record holds the area in the atlas and
    the picture lies counterclockwise; for Cocos it holds the size of the picture itself, which lies clockwise."""
    votes, turned = 0, [(by_id.get(item, {}), sprite) for item, sprite in sprites.items() if sprite["rotated"]]
    for item, sprite in turned:
        _, _, width, height = sprite["rect"]
        whole = sprite["size"] or (item.get("size") if item.get("kind") == "image" else None)
        if whole and width != height:
            upright, lying = (across + sprite["offset"][0] <= whole[0] and down + sprite["offset"][1] <= whole[1] for across, down in ((width, height), (height, width)))
            votes += upright - lying
    for _, sprite in turned:
        x, y, width, height = sprite["rect"]
        if votes > 0:
            sprite.update(size=sprite["size"] or [width, height], rect=[x, y, height, width], turn="clockwise")
        else:
            sprite.update(size=sprite["size"] or [height, width], turn="counterclockwise")


class Package:
    """One parsed package. ``problems`` lists every place where the bytes were not what this reader expects."""

    def __init__(self, raw):
        self.data, self.strings, self.problems = raw, [], []
        if raw[:4] != MAGIC:
            raise FormatProblem("Not a FairyGUI package")
        head = Reader(self, 4, len(raw))
        self.version = head.int()
        if self.version not in VERSIONS:
            raise FormatProblem(f"FairyGUI package version {self.version} is not supported")
        if head.flag():
            # A whole-package deflate written by early editors: everything after the header.
            plain = raw[:8] + b"\0" + zlib.decompress(raw[9:], -15)
            self.data = plain
            head = Reader(self, 9, len(plain))
        self.id, self.name = head.utf8(), head.utf8()
        head.skip(20)
        table = Block(self, head.position, len(self.data), "package")
        self.strings = table.read(4, lambda reader: [reader.utf8() for _ in range(reader.int())], [])
        table.read(5, self._long_strings)
        self.dependencies, self.branches = table.read(0, self._dependencies, ([], []))
        self.items = table.read(1, lambda reader: [self._item(row) for row in reader.rows(reader.short(), "item", wide=True)], [])
        self.by_id = {item["id"]: item for item in self.items}
        self.sprites = table.read(2, lambda reader: dict(self._sprite(row) for row in reader.rows(reader.short(), "sprite")), {})
        table.read(3, self._hit_areas)
        turn_sprites(self.sprites, self.by_id)

    def odd(self, text):
        self.problems.append(text)

    def _long_strings(self, reader):
        for _ in range(reader.int()):
            index = reader.ushort()
            self.strings[index] = reader.utf8(reader.int())

    def _dependencies(self, reader):
        packages = [dict(id=reader.text(), name=reader.text()) for _ in range(reader.short())]
        return packages, reader.texts(reader.short()) if self.version >= 2 else []

    def _sprite(self, reader):
        item, atlas = reader.text(), reader.text()
        x, y, width, height = (reader.int() for _ in range(4))
        rotated = reader.flag()
        size, offset = None if rotated else [width, height], [0, 0]
        if self.version >= 2 and reader.flag():
            offset, size = [reader.int(), reader.int()], [reader.int(), reader.int()]
        return item, dict(atlas=atlas, rect=[x, y, width, height], rotated=rotated, offset=offset, size=size)

    def _hit_areas(self, reader):
        for row in reader.rows(reader.short(), "hit area", wide=True):
            item = self.by_id.get(row.text())
            row.int()
            width, scale = row.int(), row.byte()
            size = row.int()
            row.skip(size)
            if item:
                item["hitArea"] = dict(width=width, scale=scale, bytes=size)

    def _item(self, reader):
        kind = name_of(ITEMS, reader.byte(), "item type")
        item = dict(kind=kind, id=reader.text(), name=reader.text(), path=reader.text(), file=reader.text(), exported=reader.flag(), size=[reader.int(), reader.int()])
        if kind == "image":
            option = reader.byte()
            if option == 1:
                item.update(scale9=[reader.int() for _ in range(4)], tileGrid=reader.int())
            elif option == 2:
                item["tiled"] = True
            item["smooth"] = reader.flag()
        elif kind == "movieclip":
            item["smooth"] = reader.flag()
            item["clip"] = self._clip(reader.block(reader.int(), f"movie clip {item['name']}"))
        elif kind == "font":
            item["font"] = self._font(reader.block(reader.int(), f"font {item['name']}"))
        elif kind == "component":
            extension = reader.byte()
            item["extension"] = name_of(OBJECTS, extension, "extension") if extension else None
            start, end = reader.part(reader.int(), f"component {item['name']}")
            item["range"] = (start, end)
        elif kind in ("spine", "dragonbones"):
            item["anchor"] = [reader.float(), reader.float()]
        if self.version >= 2:
            if branch := reader.text():
                item["branch"] = branch
            if branches := reader.byte():
                item["branchItems"] = reader.texts(branches) if self.branches_known(reader) else [reader.text()]
            if scales := reader.byte():
                item["highResolution"] = reader.texts(scales)
        return item

    def branches_known(self, reader):
        return bool(self.branches)

    @staticmethod
    def _clip(block):
        clip = block.read(0, lambda reader: dict(interval=reader.int(), swing=reader.flag(), repeatDelay=reader.int()), {})

        def frames(reader):
            return [dict(rect=[row.int() for _ in range(4)], delay=row.int(), sprite=row.text()) for row in reader.rows(reader.short(), "frame")]

        return dict(clip, frames=block.read(1, frames, []))

    @staticmethod
    def _font(block):
        font = block.read(0, lambda reader: dict(ttf=reader.flag(), tint=reader.flag(), resizable=reader.flag(), channels=reader.flag(), size=reader.int(),
                                                 advance=reader.int(), lineHeight=reader.int()), {})

        def glyphs(reader):
            return [dict(char=chr(row.ushort()), image=row.text(), source=[row.int(), row.int()], offset=[row.int(), row.int()], size=[row.int(), row.int()],
                         advance=row.int(), channel=row.byte()) for row in reader.rows(reader.int(), "glyph")]

        return dict(font, glyphs=block.read(1, glyphs, []))

    def component(self, item):
        """The objects and behaviour of a component item."""
        return Component(self, item).value


def opened(raw):
    """A package from the bytes of a file, or None when the file is something else."""
    plain = unpacked(raw)
    return Package(plain) if plain else None


class Component:
    """One component: its own settings, then every object on it."""

    def __init__(self, package, item):
        self.package, self.version = package, package.version
        start, end = item["range"]
        block = Block(package, start, end, f"component {item['name']}")
        value = dict(id=item["id"], name=item["name"], extension=item["extension"], **block.read(0, self._own, {}))
        value["controllers"] = block.read(1, lambda reader: [self._controller(row, row.position, row.end) for row in self._segmented(reader)], [])
        value["objects"] = block.read(2, self._objects, [])
        value["relations"] = block.read(3, self._relations, [])
        value.update(block.read(4, self._extra, {}))
        value["transitions"] = block.read(5, lambda reader: [self._transition(row) for row in reader.rows(reader.short(), "transition")], [])
        if item["extension"]:
            value["behaviour"] = block.read(6, lambda reader: self._behaviour(reader, item["extension"]), {})
        if block.has(7):
            value["scroll"] = block.read(7, self._scroll)
        self.value = value

    @staticmethod
    def _segmented(reader):
        """Rows with a size whose content is a block; the block checks itself."""
        for _ in range(reader.short()):
            yield Reader(reader.package, *reader.part(reader.ushort(), "row"))

    def _own(self, reader):
        value = dict(size=[reader.int(), reader.int()])
        if reader.flag():
            value["limits"] = self._limits(reader)
        if reader.flag():
            value["pivot"] = self._pivot(reader)
        if reader.flag():
            value["margin"] = self._margin(reader)
        value["overflow"] = name_of(OVERFLOW, reader.byte(), "overflow")
        if reader.flag():
            value["clipSoftness"] = [reader.int(), reader.int()]
        return value

    @staticmethod
    def _limits(reader):
        return dict(minWidth=reader.int(), maxWidth=reader.int(), minHeight=reader.int(), maxHeight=reader.int())

    @staticmethod
    def _pivot(reader):
        return dict(x=reader.float(), y=reader.float(), anchor=reader.flag())

    @staticmethod
    def _margin(reader):
        return dict(top=reader.int(), bottom=reader.int(), left=reader.int(), right=reader.int())

    def _controller(self, row, start, end):
        block = Block(self.package, start, end, "controller")
        value = block.read(0, lambda reader: dict(name=reader.text(), radioDepth=reader.flag()), {})

        def pages(reader):
            found = [dict(id=reader.text(), name=reader.text()) for _ in range(reader.short())]
            home = dict(home=0)
            if self.version >= 2:
                kind = reader.byte()
                home = dict(home=reader.short()) if kind == 1 else dict(home=0, homeBranch=True) if kind == 2 else dict(home=0, homeVariable=reader.text()) if kind == 3 else home
            return dict(pages=found, **home)

        value.update(block.read(1, pages, dict(pages=[], home=0)))
        value["actions"] = block.read(2, lambda reader: [self._action(item) for item in reader.rows(reader.short(), "controller action")], [])
        return value

    @staticmethod
    def _action(reader):
        kind = reader.byte()
        value = {"from": reader.texts(reader.short()), "to": reader.texts(reader.short())}
        if kind == 0:
            return dict(value, kind="play-transition", transition=reader.text(), times=reader.int(), delay=reader.float(), stopOnExit=reader.flag())
        if kind == 1:
            return dict(value, kind="change-page", object=reader.text(), controller=reader.text(), page=reader.text())
        raise FormatProblem(f"Unknown controller action {kind}")

    def _objects(self, reader):
        count, found = reader.short(), []
        for index in range(count):
            start, end = reader.part(reader.ushort(), "object")
            found.append(self._object(Block(self.package, start, end, f"object {index}")))
        return found

    def _object(self, block):
        value = block.read(0, self._base, {})
        kind = value["type"]
        value.update(block.read(1, self._after, {}))
        if gears := block.read(2, lambda reader: [self._gear(row) for row in reader.rows(reader.short(), "gear")], []):
            value["gears"] = gears
        if relations := block.read(3, self._relations, []):
            value["relations"] = relations
        if block.has(4):
            if kind == "inputtext":
                value["input"] = block.read(4, self._input)
            else:
                value.update(block.read(4, self._overrides, {}))
        if block.has(5):
            value.update(block.read(5, lambda reader: self._own_values(reader, kind), {}))
        if block.has(6):
            value.update(block.read(6, lambda reader: self._late_values(reader, kind), {}))
        if block.has(7):
            value["scroll"] = block.read(7, self._scroll)
        if block.has(8):
            value.update(block.read(8, lambda reader: self._list_items(reader, kind == "tree"), {}))
        if block.has(9):
            value["tree"] = block.read(9, lambda reader: dict(indent=reader.int(), clickToExpand=reader.byte()))
        return value

    def _base(self, reader):
        value = dict(type=name_of(OBJECTS, reader.byte(), "object type"))
        source, package = reader.text(), reader.text()
        if source:
            value["source"] = dict(item=source, **(dict(package=package) if package else {}))
        value.update(id=reader.text(), name=reader.text(), position=[reader.int(), reader.int()])
        if reader.flag():
            value["size"] = [reader.int(), reader.int()]
        if reader.flag():
            value["limits"] = self._limits(reader)
        if reader.flag():
            value["scale"] = [reader.float(), reader.float()]
        if reader.flag():
            value["skew"] = [reader.float(), reader.float()]
        if reader.flag():
            value["pivot"] = self._pivot(reader)
        alpha, rotation = reader.float(), reader.float()
        if alpha != 1:
            value["alpha"] = alpha
        if rotation:
            value["rotation"] = rotation
        for name, normal in (("visible", True), ("touchable", True), ("grayed", False)):
            if (state := reader.flag()) is not normal:
                value[name] = state
        if blend := reader.byte():
            value["blend"] = name_of(BLENDS, blend, "blend mode")
        filtered = reader.byte()
        if filtered == 1:
            value["colorFilter"] = dict(brightness=reader.float(), contrast=reader.float(), saturation=reader.float(), hue=reader.float())
        elif filtered:
            raise FormatProblem(f"Unknown filter {filtered}")
        if data := reader.text():
            value["data"] = data
        return value

    @staticmethod
    def _after(reader):
        value, tip, group = {}, reader.text(), reader.short()
        if tip:
            value["tooltip"] = tip
        if group >= 0:
            value["group"] = group
        return value

    @staticmethod
    def _relations(reader):
        found = []
        for _ in range(reader.byte()):
            target = reader.short()
            kinds = [dict(kind=name_of(RELATIONS, reader.byte(), "relation"), **(dict(percent=True) if reader.flag() else {})) for _ in range(reader.byte())]
            found.append(dict(target=target, kinds=kinds))
        return found

    def _gear(self, reader):
        kind = name_of(GEARS, reader.byte(), "gear")
        value = dict(kind=kind, controller=reader.short())
        count = reader.short()
        if kind in ("display", "display2"):
            value["pages"] = reader.texts(count)
        else:
            value["values"], pages = {}, []
            for _ in range(count):
                page = reader.text()
                pages.append(page)
                if page is not None:
                    value["values"][page] = self._gear_value(reader, kind)
            if reader.flag():
                value["default"] = self._gear_value(reader, kind)
        if reader.flag():
            value["tween"] = dict(ease=name_of(EASES, reader.byte(), "ease"), duration=reader.float(), delay=reader.float())
        if self.version >= 2:
            if kind == "xy" and reader.flag():
                value["percent"] = self._pages(reader, count, lambda: [reader.float(), reader.float()])
            elif kind == "display2":
                value["condition"] = "or" if reader.byte() else "and"
        if self.version >= 4 and value.get("tween", {}).get("ease") == "custom":
            value["tween"]["curve"] = self._path(reader)
        if self.version >= 6 and kind == "animation":
            value["skeleton"] = self._pages(reader, count, lambda: dict(animation=reader.text(), skin=reader.text()))
        return value

    @staticmethod
    def _pages(reader, count, parse):
        values = {}
        for _ in range(count):
            page = reader.text()
            if page is not None:
                values[page] = parse()
        if reader.flag():
            values[""] = parse()  # The value of every other page.
        return values

    @staticmethod
    def _gear_value(reader, kind):
        if kind == "xy":
            return [reader.int(), reader.int()]
        if kind == "size":
            return dict(size=[reader.int(), reader.int()], scale=[reader.float(), reader.float()])
        if kind == "look":
            return dict(alpha=reader.float(), rotation=reader.float(), grayed=reader.flag(), touchable=reader.flag())
        if kind == "color":
            return dict(color=reader.color(), outline=reader.color())
        if kind == "animation":
            return dict(playing=reader.flag(), frame=reader.int())
        return reader.int() if kind == "fontsize" else reader.text()

    @staticmethod
    def _path(reader):
        points = []
        for _ in range(reader.int()):
            kind = reader.byte()
            count = {1: 2, 2: 3}.get(kind, 1)  # 0: through the points, 1 and 2: Bezier with one or two handles, 3: straight.
            points.append(dict(curve=kind, points=[[reader.float(), reader.float()] for _ in range(count)]))
        return points

    @staticmethod
    def _input(reader):
        return dict(prompt=reader.text(), restrict=reader.text(), maxLength=reader.int(), keyboard=reader.int(), password=reader.flag())

    def _overrides(self, reader):
        """What an instance changes on the component it shows: pages of its controllers and texts or icons inside."""
        value, page = {}, reader.short()
        if page != -1:
            value["pageController"] = page
        if pages := [dict(controller=reader.text(), page=reader.text()) for _ in range(reader.short())]:
            value["controllerPages"] = pages
        if self.version >= 2 and (changes := self._property_changes(reader)):
            value["changes"] = changes
        return value

    @staticmethod
    def _property_changes(reader):
        return [dict(object=reader.text(), property={0: "text", 1: "icon"}.get(number := reader.short(), number), value=reader.text()) for _ in range(reader.short())]

    def _fill(self, reader):
        method = name_of(FILLS, reader.byte(), "fill method")
        return {} if method == "none" else dict(fill=dict(method=method, origin=reader.byte(), clockwise=reader.flag(), amount=reader.float()))

    def _own_values(self, reader, kind):
        """Segment 5: what belongs to this type of object."""
        if kind in ("image", "movieclip"):
            value = dict(color=reader.color()) if reader.flag() else {}
            if flip := reader.byte():
                value["flip"] = name_of(FLIP, flip, "flip")
            if kind == "image":
                return dict(value, **self._fill(reader))
            return dict(value, frame=reader.int(), playing=reader.flag())
        if kind == "graph":
            return dict(graph=self._graph(reader))
        if kind == "loader":
            value = dict(url=reader.text(), align=name_of(ALIGN, reader.byte(), "align"), valign=name_of(VALIGN, reader.byte(), "align"),
                         fit=name_of(LOADER_FILL, reader.byte(), "loader fill"), shrinkOnly=reader.flag(), autoSize=reader.flag(), errorSign=reader.flag(), playing=reader.flag(),
                         frame=reader.int())
            if reader.flag():
                value["color"] = reader.color()
            value.update(self._fill(reader))
            if self.version >= 7:
                value["resize"] = reader.flag()
            return value
        if kind == "loader3d":
            value = dict(url=reader.text(), align=name_of(ALIGN, reader.byte(), "align"), valign=name_of(VALIGN, reader.byte(), "align"),
                         fit=name_of(LOADER_FILL, reader.byte(), "loader fill"), shrinkOnly=reader.flag(), autoSize=reader.flag(), animation=reader.text(), skin=reader.text(),
                         playing=reader.flag(), frame=reader.int(), loop=reader.flag())
            if reader.flag():
                value["color"] = reader.color()
            return value
        if kind == "group":
            value = dict(layout=("none", "horizontal", "vertical")[reader.byte()], lineGap=reader.int(), columnGap=reader.int())
            if self.version >= 2:
                value.update(excludeInvisibles=reader.flag(), autoSizeDisabled=reader.flag(), mainGrid=reader.short())
            return value
        if kind in ("text", "richtext", "inputtext"):
            return dict(format=self._text_format(reader))
        if kind in ("list", "tree"):
            return dict(list=self._list(reader))
        return {}

    def _graph(self, reader):
        kind = name_of(GRAPHS, reader.byte(), "graph")
        value = dict(kind=kind)
        if kind == "none":
            # The editor keeps the settings of a graph that was switched off; the runtime draws nothing.
            reader.skip(reader.end - reader.position)
            return value
        value.update(line=reader.int(), lineColor=reader.color(), fillColor=reader.color())
        if reader.flag():
            value["corners"] = [reader.float() for _ in range(4)]
        if kind == "polygon":
            value["points"] = [[reader.float(), reader.float()] for _ in range(reader.short() // 2)]
        elif kind == "regular-polygon":
            value.update(sides=reader.short(), startAngle=reader.float(), distances=[reader.float() for _ in range(reader.short())])
        return value

    def _text_format(self, reader):
        value = dict(font=reader.text(), size=reader.short(), color=reader.color(), align=name_of(ALIGN, reader.byte(), "align"), valign=name_of(VALIGN, reader.byte(), "align"),
                     lineSpacing=reader.short(), letterSpacing=reader.short(), ubb=reader.flag(), autoSize=name_of(AUTOSIZE, reader.byte(), "auto size"), underline=reader.flag(),
                     italic=reader.flag(), bold=reader.flag(), singleLine=reader.flag())
        if reader.flag():
            value["outline"] = dict(color=reader.color(), width=reader.float())
        if reader.flag():
            value["shadow"] = dict(color=reader.color(), offset=[reader.float(), reader.float()])
        if reader.flag():
            value["variables"] = True
        if self.version >= 3:
            value["strikethrough"] = reader.flag()
            extra = [reader.float() for _ in range(3)]
            if any(extra):
                value["sdf"] = dict(faceDilate=extra[0], outlineSoftness=extra[1], underlaySoftness=extra[2])
        return value

    def _list(self, reader):
        value = dict(layout=name_of(LIST_LAYOUT, reader.byte(), "list layout"), selection=name_of(SELECTION, reader.byte(), "selection"), align=name_of(ALIGN, reader.byte(), "align"),
                     valign=name_of(VALIGN, reader.byte(), "align"), lineGap=reader.short(), columnGap=reader.short(), lines=reader.short(), columns=reader.short(),
                     autoResizeItem=reader.flag(), renderOrder=("ascent", "descent", "arch")[reader.byte()], apex=reader.short())
        if reader.flag():
            value["margin"] = self._margin(reader)
        value["overflow"] = name_of(OVERFLOW, reader.byte(), "overflow")
        if reader.flag():
            value["clipSoftness"] = [reader.int(), reader.int()]
        if self.version >= 2:
            value.update(scrollToItem=reader.flag(), foldInvisible=reader.flag())
        return value

    def _late_values(self, reader, kind):
        """Segment 6: texts and values set after all objects exist. For an instance of a component its first byte names the control."""
        if kind in ("text", "richtext", "inputtext"):
            return dict(text=reader.text())
        if kind in ("list", "tree"):
            controller = reader.short()
            return dict(selectionController=controller) if controller != -1 else {}
        control = name_of(OBJECTS, reader.byte(), "control")
        value = dict(control=control)
        if control == "button":
            value.update(title=reader.text(), selectedTitle=reader.text(), icon=reader.text(), selectedIcon=reader.text(), **self._title_format(reader))
            controller, page = reader.short(), reader.text()
            if controller >= 0:
                value["related"] = dict(controller=controller, page=page)
            value["sound"] = reader.text()
            if reader.flag():
                value["soundVolume"] = reader.float()
            value["selected"] = reader.flag()
        elif control == "label":
            value.update(title=reader.text(), icon=reader.text(), **self._title_format(reader))
            if reader.flag():
                value["input"] = self._input(reader)
            self._click_sound(reader, value)
        elif control == "combobox":
            value["items"] = [dict(title=row.text(), value=row.text(), icon=row.text()) for row in reader.rows(reader.short(), "combo box item")]
            value.update(title=reader.text(), icon=reader.text())
            if reader.flag():
                value["titleColor"] = reader.color()
            value.update(visibleItems=reader.int(), popup=("auto", "up", "down")[reader.byte()])
            if (controller := reader.short()) >= 0:
                value["selectionController"] = controller
            self._click_sound(reader, value)
        elif control in ("progressbar", "slider"):
            value.update(value=reader.int(), max=reader.int())
            if self.version >= 2:
                value["min"] = reader.int()
            if control == "progressbar":
                self._click_sound(reader, value)
        elif control != "scrollbar":
            raise FormatProblem(f"Unexpected control values of {control}")
        return {name: item for name, item in value.items() if item is not None}

    @staticmethod
    def _title_format(reader):
        value = dict(titleColor=reader.color()) if reader.flag() else {}
        if size := reader.int():
            value["titleSize"] = size
        return value

    def _click_sound(self, reader, value):
        if self.version >= 5:
            sound, volume = reader.text(), reader.float()
            if sound:
                value.update(sound=sound, soundVolume=volume)

    def _list_items(self, reader, tree):
        value, found = dict(defaultItem=reader.text()), []
        for row in reader.rows(reader.short(), "list item"):
            item = dict(url=row.text())
            if tree:
                item.update(folder=row.flag(), level=row.byte())
            item.update(title=row.text(), selectedTitle=row.text(), icon=row.text(), selectedIcon=row.text(), name=row.text())
            if pages := [dict(controller=row.text(), page=row.text()) for _ in range(row.short())]:
                item["controllerPages"] = pages
            if self.version >= 2 and (changes := self._property_changes(row)):
                item["changes"] = changes
            found.append({name: entry for name, entry in item.items() if entry is not None})
        return dict(value, items=found)

    def _extra(self, reader):
        value = dict(customData=data) if (data := reader.text()) else {}
        value["opaque"] = reader.flag()
        mask = reader.short()
        if mask != -1:
            value["mask"] = dict(object=mask, **(dict(reversed=True) if reader.flag() else {}))
        hit, x, y = reader.text(), reader.int(), reader.int()
        if hit:
            value["hitArea"] = dict(item=hit, offset=[x, y])
        elif x and y != -1:
            value["hitArea"] = dict(object=y)
        if self.version >= 5:
            for name in ("showSound", "hideSound"):
                if sound := reader.text():
                    value[name] = sound
        return value

    def _behaviour(self, reader, kind):
        """Segment 6 of a component: what makes it a button, a progress bar and so on."""
        if kind == "button":
            return dict(mode=name_of(BUTTONS, reader.byte(), "button mode"), sound=reader.text(), soundVolume=reader.float(), downEffect=("none", "dark", "scale")[reader.byte()],
                        downEffectValue=reader.float())
        if kind in ("progressbar", "slider"):
            value = dict(title=name_of(TITLES, reader.byte(), "title"), reverse=reader.flag())
            if kind == "slider" and self.version >= 2:
                value.update(wholeNumbers=reader.flag(), changeOnClick=reader.flag())
            return value
        if kind == "combobox":
            return dict(dropdown=reader.text())
        if kind == "scrollbar":
            return dict(fixedGrip=reader.flag())
        return {}

    def _scroll(self, reader):
        value = dict(direction=name_of(SCROLLS, reader.byte(), "scroll direction"), bars=name_of(SCROLLBARS, reader.byte(), "scroll bar"))
        flags = reader.int()
        value["flags"] = [name for bit, name in enumerate(SCROLL_FLAGS) if flags & 1 << bit]
        if reader.flag():
            value["barMargin"] = self._margin(reader)
        for name in ("verticalBar", "horizontalBar", "header", "footer"):
            if url := reader.text():
                value[name] = url
        return value

    def _transition(self, reader):
        value = dict(name=reader.text(), options=reader.int(), autoPlay=reader.flag(), times=reader.int(), delay=reader.float(), items=[])
        for index in range(reader.short()):
            start, end = reader.part(reader.short(), "transition item")
            value["items"].append(self._transition_item(Block(self.package, start, end, f"transition {value['name']}, item {index}")))
        return value

    def _transition_item(self, block):
        def head(reader):
            value = dict(action=name_of(ACTIONS, reader.byte(), "transition action"), time=reader.float(), object=reader.short(), label=reader.text())
            return {key: entry for key, entry in value.items() if entry is not None}, reader.flag()

        value, tween = block.read(0, head)
        parse = lambda reader: self._action_value(reader, value["action"])
        if not tween:
            return dict(value, value=block.read(2, parse, {}))
        value["tween"] = block.read(1, lambda reader: {key: entry for key, entry in dict(
            duration=reader.float(), ease=name_of(EASES, reader.byte(), "ease"), repeat=reader.int(), yoyo=reader.flag(), endLabel=reader.text()).items() if entry is not None}, {})
        value["start"] = block.read(2, parse, {})

        def finish(reader):
            end, path, curve = parse(reader), [], []
            if self.version >= 2:
                path = self._path(reader)
            if self.version >= 4 and value["tween"]["ease"] == "custom":
                curve = self._path(reader)
            return end, path, curve

        value["end"], path, curve = block.read(3, finish, ({}, [], []))
        if path:
            value["path"] = path
        if curve:
            value["tween"]["curve"] = curve
        return value

    def _action_value(self, reader, action):
        if action in ("xy", "size", "pivot", "skew"):
            used = [reader.flag(), reader.flag()]
            value = dict(x=reader.float(), y=reader.float())
            value = {name: entry for name, entry, on in zip(value, value.values(), used) if on}
            if action == "xy" and self.version >= 2 and reader.flag():
                value["percent"] = True
            return value
        if action in ("alpha", "rotation"):
            return dict(value=reader.float())
        if action == "scale":
            return dict(x=reader.float(), y=reader.float())
        if action == "color":
            return dict(color=reader.color())
        if action == "animation":
            value = dict(playing=reader.flag(), frame=reader.int())
            return dict(value, animation=reader.text(), skin=reader.text()) if self.version >= 6 else value
        if action == "visible":
            return dict(visible=reader.flag())
        if action == "sound":
            return dict(sound=reader.text(), volume=reader.float())
        if action == "transition":
            return dict(transition=reader.text(), times=reader.int())
        if action == "shake":
            return dict(amplitude=reader.float(), duration=reader.float())
        if action == "colorfilter":
            return dict(brightness=reader.float(), contrast=reader.float(), saturation=reader.float(), hue=reader.float())
        if action in ("text", "icon"):
            return dict(text=reader.text())
        return {}
