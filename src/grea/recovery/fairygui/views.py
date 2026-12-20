"""One component as a native Prefab: its node tree, states, controls and animations, all as plain numbers.

The Unity importer only builds what is written here, so the rules of the source are applied, and tested, in Python.
Whatever has no counterpart is handed to ``report`` and listed in the result.
"""

import re

from ..layout import casing
from . import geometry, motion, texts

# The same corner and side names in uGUI's order.
_ORIGINS = {"horizontal": (0, 1), "vertical": (1, 0), "radial90": (1, 2, 0, 3), "radial180": (2, 0, 1, 3), "radial360": (2, 0, 3, 1)}
_PARTS = {"left": 0.0, "center": 0.5, "right": 1.0, "top": 0.0, "middle": 0.5, "bottom": 1.0}
BUTTON_PAGES = ("up", "down", "over", "selectedOver", "disabled", "selectedDisabled")
TEXT_KINDS = ("text", "richtext", "inputtext")
INSTANCES = ("component", "button", "label", "combobox", "progressbar", "slider", "scrollbar")
_AUTOMATIC = re.compile(r"n\d+(_\w+)?|")
_TYPE_NAMES = dict(image="Image", movieclip="Clip", graph="Shape", loader="Icon", loader3d="Model", group="Group", text="Text", richtext="Text", inputtext="Input", list="List", tree="Tree",
                   component="View", swf="Movie")


def pascal(text):
    return casing.pascal(re.sub(r"[^0-9A-Za-z]+", " ", casing.romanize(str(text))).strip() or "Node")


class Handle:
    """Where the parts of one source object ended up."""

    def __init__(self, source, node=-1, visual=-1, text=-1, slot=-1, view=None, size=(0, 0)):
        self.source, self.node, self.visual, self.text, self.slot, self.view, self.size = source, node, visual, text, slot, view, size
        self.group = -1
        self.selectable = None


class View:
    """The Prefab of one component item."""

    def __init__(self, builder, found, item, value, path):
        self.builder, self.found, self.item, self.value, self.path = builder, found, item, value, path
        self.name = path.rsplit("/", 1)[-1].removesuffix(".prefab")
        self.size = value["size"]
        self.extension = value.get("extension")
        self.nodes, self.changes, self.handles, self.names = [], [], {}, {}
        self.rules, self.values, self.motions, self.followers = [], [], [], []
        self.page_motions, self.page_links, self.toggles = [], [], []
        self.groups = [dict(name=controller["name"] or f"state{index}", pages=[page["name"] or page["id"] for page in controller["pages"]],
                            page=min(max(controller.get("home", 0), 0), max(len(controller["pages"]) - 1, 0))) for index, controller in enumerate(value["controllers"])]
        pivot = value.get("pivot")
        self.pivot = pivot or (dict(x=.5, y=.5, anchor=False) if self.extension == "button" and value.get("behaviour", {}).get("downEffect") == "scale" else dict(x=0, y=0, anchor=False))
        self.child_names = {}
        self.animated = {}
        for transition in value["transitions"]:
            for entry in transition["items"]:
                self.animated.setdefault(entry["object"], set()).add(entry["action"])
        _Assembly(self).run()

    # Nodes ----------------------------------------------------------------------------------------------------------

    def node(self, name, parent, edges, pivot=(0, 0), space=None, **parts):
        """Add a node. ``edges`` holds (low, high, low rate, high rate) for both axes, by default in the component's coordinates."""
        taken = self.child_names.setdefault(parent, set())
        unique, number = name, 2
        while unique.casefold() in taken:
            unique, number = f"{name}{number}", number + 1
        taken.add(unique.casefold())
        around = space or (self.nodes[parent]["edges"] if parent >= 0 else [[0, self.size[0], 0, 0], [0, self.size[1], 0, 0]])
        place, exact = geometry.rect(edges, around, pivot)
        self.nodes.append(dict(dict(name=unique, parent=parent, active=True, rotation=0.0, scale=[1.0, 1.0], prefab="", edges=edges, rect=place), **parts))
        if not exact:
            self.report("layout-not-expressible", unique)
        return len(self.nodes) - 1

    def full(self):
        """The edges of the component itself."""
        return [[0, self.size[0], 0, 1], [0, self.size[1], 0, 1]]

    def report(self, code, object="", detail=""):
        self.builder.report(code, self.found.package.name, self.item["name"], object, detail)

    # Finding things inside nested Prefabs -----------------------------------------------------------------------------

    def locate(self, node):
        """The way from the root to a node, as positions among the children of each parent."""
        way = []
        while node > 0:
            parent = self.nodes[node]["parent"]
            way.append(sum(entry["parent"] == parent for entry in self.nodes[:node]))
            node = parent
        return way[::-1]

    def text_target(self, handle):
        """(target, text settings) of what the source calls the text of an object."""
        if handle.text >= 0:
            return dict(node=handle.text, way=[]), handle.source
        return self._inside(handle, "title", "text_target")

    def icon_target(self, handle):
        if handle.slot >= 0:
            return dict(node=handle.slot, way=[]), handle.source
        return self._inside(handle, "icon", "icon_target")

    def color_target(self, handle):
        if handle.visual >= 0:
            return dict(node=handle.visual, way=[]), handle.source
        return self.text_target(handle)

    def _inside(self, handle, name, method):
        if handle.view and handle.view.extension in ("button", "label", "combobox") and (inner := handle.view.names.get(name)):
            found, source = getattr(handle.view, method)(inner)
            if found:
                return self.lift(handle, found), source
        return None, None

    @staticmethod
    def lift(handle, target):
        """A target inside a nested Prefab, seen from here."""
        return dict(node=handle.node, way=handle.view.locate(target["node"]) + target["way"])

    def by_path(self, path):
        """The object a dotted path of names leads to, as ``(view that holds it, handle, how to see its targets from here)``."""
        view, lift = self, lambda target: target
        parts = path.split(".")
        for index, name in enumerate(parts):
            handle = view.names.get(name)
            if not handle:
                return None, None, None
            if index == len(parts) - 1:
                return view, handle, lift
            if not handle.view:
                return None, None, None
            lift = (lambda outer, home, step: lambda target: outer(home.lift(step, target)))(lift, view, handle)
            view = handle.view
        return None, None, None

    # Changing what an instance shows ----------------------------------------------------------------------------------

    def change(self, target, kind, **values):
        self.changes.append(dict(target, kind=kind, **values))

    def set_text(self, handle, value, kind="text", lift=None, view=None):
        view = view or self
        target, source = view.text_target(handle)
        if not target:
            return
        text, rich, lost = texts.converted(value, source["type"], source["format"])
        for name in lost:
            self.report("text-tag", handle.source["name"], name)
        self.change(lift(target) if lift else target, kind, text=text, rich=rich)

    def picture(self, handle, url, what):
        """The sprite an icon shows. A component or an animation in an icon cannot be swapped by changing a sprite."""
        if not url:
            return ""
        home, item = self.builder.source.find(url, self.found)
        if not item:
            self.report("missing-item" if url.startswith("ui://") else "external-url", handle.source["name"], url)
            return ""
        if item["kind"] != "image":
            self.report("icon-not-a-picture", handle.source["name"], f"{what}: {item['kind']} {item['name']}")
            return ""
        return self.builder.sprite(home, item) or ""

    def set_icon(self, handle, url, kind="sprite", lift=None, view=None):
        view = view or self
        target, _ = view.icon_target(handle)
        if target and url is not None:
            self.change(lift(target) if lift else target, kind, sprite=self.picture(handle, url, "icon"))

    def set_page(self, handle, controller, page):
        """Switch a state of a nested Prefab."""
        group = next((index for index, entry in enumerate(handle.view.value["controllers"]) if entry["name"] == controller), -1) if handle.view else -1
        if group < 0:
            return
        index = next((number for number, entry in enumerate(handle.view.value["controllers"][group]["pages"]) if entry["id"] == page), -1)
        if index >= 0:
            self.change(dict(node=handle.node, way=[]), "page", number=group, value=index)

    def customize(self, handle, entry, item=False):
        """Everything an object or a list entry sets on the instance it shows, in the source's order."""
        for page in entry.get("controllerPages", ()):
            self.set_page(handle, page["controller"], page["page"])
        root = dict(node=handle.node, way=[])
        if not item:
            self._nested_changes(handle, entry)
        control = entry.get("control") if not item else handle.view.extension
        if item or control == handle.view.extension:
            if entry.get("title") is not None:
                self.set_text(handle, entry["title"])
            if entry.get("icon") is not None:
                self.set_icon(handle, entry["icon"])
            if handle.view.extension == "button":
                if entry.get("selectedTitle") is not None:
                    self.set_text(handle, entry["selectedTitle"], "selectedText")
                if entry.get("selectedIcon") is not None:
                    self.set_icon(handle, entry["selectedIcon"], "selectedSprite")
                if entry.get("selected"):
                    self.change(root, "selected", value=1)
                if entry.get("sound"):
                    self.change(root, "sound", sound=self.builder.sound(self, entry["sound"]), amount=entry.get("soundVolume", 1.0))
            target, _ = self.text_target(handle)
            if target and entry.get("titleColor"):
                self.change(target, "color", color=entry["titleColor"])
            if target and entry.get("titleSize"):
                self.change(target, "fontSize", amount=entry["titleSize"])
            if control in ("progressbar", "slider") and not item:
                self.change(root, "bar", numbers=[entry.get("min", 0), entry["max"], entry["value"]])
            if control == "combobox" and entry.get("items"):
                self.report("dropdown", handle.source["name"], f"{len(entry['items'])} entries")
            if "input" in entry and not item:
                self.report("label-input", handle.source["name"])
        if item:
            self._nested_changes(handle, entry)

    def _nested_changes(self, handle, entry):
        for change in entry.get("changes", ()):
            view, inner, lift = handle.view.by_path(change["object"]) if handle.view else (None, None, None)
            if not view:
                self.report("change-without-target", handle.source["name"], change["object"])
                continue
            outer = lambda target, lift=lift: self.lift(handle, lift(target))
            if change["property"] == "text":
                self.set_text(inner, change["value"], lift=outer, view=view)
            elif change["property"] == "icon":
                self.set_icon(inner, change["value"] or "", lift=outer, view=view)

    def document(self):
        """The plan of this Prefab without the working values."""
        nodes = [{name: value for name, value in node.items() if name != "edges"} for node in self.nodes]
        return dict(path=self.path, name=self.name, source=f"{self.found.package.id}{self.item['id']}", nodes=nodes, groups=self.groups, rules=self.rules, values=self.values, motions=self.motions,
                    pageMotions=self.page_motions, pageLinks=self.page_links, toggles=self.toggles, followers=self.followers, changes=self.changes)


class _Assembly:
    """Builds one view; split off so that a finished view holds results only."""

    def __init__(self, view):
        self.view, self.value, self.builder = view, view.value, view.builder
        self.objects = self.value["objects"]
        self.instances = [self._instance(entry) for entry in self.objects]
        self.sizes = [self._size(entry, instance) for entry, instance in zip(self.objects, self.instances)]
        self.pivots = [self._pivot(entry, instance) for entry, instance in zip(self.objects, self.instances)]
        self.members = {}
        for index, entry in enumerate(self.objects):
            if entry.get("group", -1) >= 0:
                self.members.setdefault(entry["group"], []).append(index)
        self.specs = [dict(position=entry["position"], size=size, pivot=(pivot["x"], pivot["y"]), anchor=pivot["anchor"], relations=entry.get("relations", ()), limits=entry.get("limits"),
                           members=self.members.get(index, ())) for index, (entry, size, pivot) in enumerate(zip(self.objects, self.sizes, self.pivots))]
        self.edges, uneven = geometry.rates(self.view.size, self.specs, self.value["relations"])
        for index in uneven:
            self.view.report("layout-not-proportional", self.objects[index]["name"])
        self.containers = {}

    # What the objects are ---------------------------------------------------------------------------------------------

    def _instance(self, entry):
        """(package, item, nested view) of what an object shows."""
        source = entry.get("source")
        if not source:
            return None, None, None
        home = self.builder.source.packages.get(source["package"]) if source.get("package") else self.view.found
        item = home.package.by_id.get(source["item"]) if home else None
        if not item:
            self.view.report("missing-package" if not home else "missing-item", entry["name"], f"{source.get('package') or self.view.found.package.id}/{source['item']}")
            return home, None, None
        return home, item, self.builder.view(home, item) if item["kind"] == "component" else None

    def _size(self, entry, instance):
        if "size" in entry:
            return list(entry["size"])
        if entry["type"] == "loader" and entry.get("autoSize"):
            _, item = self.builder.source.find(entry.get("url"))
            return list(item["size"]) if item else [50, 30]
        return list(instance[1]["size"]) if instance[1] else [0, 0]

    def _pivot(self, entry, instance):
        nested = instance[2].pivot if instance[2] else dict(x=0, y=0, anchor=False)
        return entry.get("pivot") or nested

    def label(self, index):
        """A readable node name: the one given in the editor, or one derived from what the object shows."""
        entry = self.objects[index]
        name = entry["name"] or ""
        if not _AUTOMATIC.fullmatch(name):
            return pascal(name)
        item = self.instances[index][1]
        if not item and entry["type"] == "loader":
            _, item = self.builder.source.find(entry.get("url"))
        if item and not _AUTOMATIC.fullmatch(item["name"] or ""):
            return pascal(item["name"])
        return _TYPE_NAMES.get(entry["type"], "Node")

    # Assembly ---------------------------------------------------------------------------------------------------------

    def run(self):
        view, value = self.view, self.value
        hit = value.get("opaque", False) or view.extension in ("button", "slider", "combobox")
        root = view.node(view.name, -1, [[0, view.size[0], 0, 0], [0, view.size[1], 0, 0]], (view.pivot["x"], view.pivot["y"]), hit=hit)
        view.nodes[root]["edges"] = view.full()
        view.nodes[root]["rect"].update(anchorMin=[.5, .5], anchorMax=[.5, .5], position=[0.0, 0.0])
        body = root
        if "xy" in view.animated.get(-1, ()):
            # The whole component moves relative to where it stands: an inner node moves, the instance keeps its place.
            body = view.node("Body", root, view.full())
        self.body = body
        margin = value.get("margin") or dict(top=0, bottom=0, left=0, right=0)
        self.shift = [margin["left"], margin["top"]]
        holder = body
        if value["overflow"] == "hidden":
            view.nodes[body]["clip"] = [dict(padding=[margin["left"], margin["bottom"], margin["right"], margin["top"]], softness=value.get("clipSoftness", [0, 0]))]
        elif value["overflow"] == "scroll":
            holder = self._scrolled(body, margin)
        mask = value.get("mask")
        if mask:
            holder = self._masked(holder, mask)
        self._contiguous()
        for index, entry in enumerate(self.objects):
            if entry["type"] != "group" and index not in view.handles:
                self._object(index, self._container(index, holder))
        for index, entry in enumerate(self.objects):
            if entry["type"] == "group" and index not in self.containers:
                view.handles[index] = Handle(entry)
                if entry.get("gears") or entry.get("alpha", 1) != 1 or not entry.get("visible", True) or view.animated.get(index):
                    view.report("group-not-together", entry["name"])
        for index, handle in view.handles.items():
            name = self.objects[index]["name"]
            if name and name not in view.names:
                view.names[name] = handle
        self._states()
        for index, entry in enumerate(self.objects):
            handle = view.handles.get(index)
            if handle and handle.view and entry["type"] in INSTANCES:
                view.customize(handle, entry)
                if entry.get("related") and handle.view.extension == "button":
                    self._related(handle, entry["related"])
        self._extension()
        self._transitions()
        self._followers()
        for name, what in (("hitArea", "hit-area"), ("showSound", "show-sound"), ("hideSound", "show-sound"), ("customData", "custom-data")):
            if value.get(name):
                view.report(what, "", str(value[name]) if name != "hitArea" else "")

    def _scrolled(self, body, margin):
        """A scrolling component: the component is the window, its objects lie on a content node as large as they reach."""
        view, scroll = self.view, self.value.get("scroll", {})
        width, height = view.size
        window = [[margin["left"], width - margin["right"], 0, 1], [margin["top"], height - margin["bottom"], 0, 1]]
        port = view.node("Viewport", body, window, clip=[dict(padding=[0, 0, 0, 0], softness=self.value.get("clipSoftness", [0, 0]))])
        visible = [edges for entry, edges in zip(self.objects, self.edges) if entry["type"] != "group"]
        reach = []
        for axis in (0, 1):
            moves = scroll.get("direction") in (("horizontal", "both"), ("vertical", "both"))[axis]
            low, high, _, rate = window[axis]
            far = max(((edges[axis][1], edges[axis][3]) for edges in visible), default=(0, 0))
            reach.append([low, low + far[0], 0, far[1]] if moves and far[0] > 0 else [low, high, 0, rate])
        content = view.node("Content", port, reach)
        self._scroll_rect(body, port, content, scroll)
        return content

    def _scroll_rect(self, root, port, content, scroll):
        view = self.view
        flags, direction = scroll.get("flags", ()), scroll.get("direction", "vertical")
        view.nodes[root]["hit"] = True
        view.nodes[root]["scroll"] = [dict(viewport=port, content=content, horizontal=direction in ("horizontal", "both"), vertical=direction in ("vertical", "both"),
                                           elastic="bouncebackOff" not in flags, inertia="inertiaDisabled" not in flags, drag="touchEffectOff" not in flags)]
        for name, code in (("pageMode", "scroll-pages"), ("snapToItem", "scroll-snap")):
            if name in flags:
                view.report(code, view.nodes[root]["name"])
        if any(scroll.get(name) for name in ("verticalBar", "horizontalBar")) and scroll.get("bars") != "hidden":
            view.report("scroll-bar", view.nodes[root]["name"])
        if scroll.get("header") or scroll.get("footer"):
            view.report("scroll-refresh", view.nodes[root]["name"])

    def _masked(self, holder, mask):
        view, index = self.view, mask["object"]
        shape = self.objects[index]
        if shape["type"] not in ("image", "graph", "loader", "movieclip"):
            view.report("mask-shape", shape["name"], shape["type"])
            return holder
        if mask.get("reversed"):
            # Everything outside the shape shows: the frame lets all pass, the shape inside it closes a hole.
            view.hole = index
            far = 4096  # Objects may reach beyond the component; the frame must not clip them.
            frame = view.node("Outside", holder, [[low - far, high + far, low_rate, high_rate] for low, high, low_rate, high_rate in self._moved(view.full())], mask="frame")
            self._object(index, frame)  # Drawn first, or it would not hide the objects before it.
            return frame
        self._object(index, holder)
        handle = view.handles[index]
        node = handle.visual if handle.visual >= 0 else handle.node
        view.nodes[node]["mask"] = "shape"
        if view.animated.get(index, set()) & {"xy", "size", "scale", "rotation"} or any(gear["kind"] in ("xy", "size") for gear in shape.get("gears", ())):
            view.report("mask-moves", shape["name"])
        if shape.get("scale", [1.0, 1.0]) != [1.0, 1.0] or shape.get("rotation"):
            view.report("mask-turned", shape["name"])
        inside = self._moved(view.full())
        if not geometry.rect(inside, view.nodes[node]["edges"], (0, 0))[1]:
            # The shape keeps its size while the component stretches: what it shows goes along with the shape.
            inside = [[low, high, edges[2], edges[2]] for (low, high, _, _), edges in zip(inside, view.nodes[node]["edges"])]
        return view.node("Masked", node, inside)

    def _moved(self, edges):
        return [[low + shift, high + shift, low_rate, high_rate] for (low, high, low_rate, high_rate), shift in zip(edges, self.shift)] if self.value["overflow"] != "scroll" else edges

    def _contiguous(self):
        """Groups become nodes of their own when nothing else is drawn between their members."""
        drawn = [index for index, entry in enumerate(self.objects) if entry["type"] != "group"]
        order = {index: number for number, index in enumerate(drawn)}

        def inside(group, seen=()):
            for member in self.members.get(group, ()):
                if member in order:
                    yield member
                elif member not in seen:
                    yield from inside(member, (*seen, group))

        mask = self.value.get("mask")
        hidden = {mask["object"]} if mask and not mask.get("reversed") else set()
        self.whole = set()
        for group in self.members:
            found = sorted(order[index] for index in inside(group) if index not in hidden)
            if found and found[-1] - found[0] - sum(found[0] < order[index] < found[-1] for index in hidden) == len(found) - 1:
                self.whole.add(group)

    def _container(self, index, holder):
        group = self.objects[index].get("group", -1)
        if group < 0 or group not in self.whole or self.objects[group]["type"] != "group":
            return holder
        if group not in self.containers:
            self._group(group, self._container(group, holder))
        return self.containers[group]

    def _group(self, index, parent):
        view, entry = self.view, self.objects[index]
        flow = self._flow(index, entry) if entry.get("layout", "none") != "none" else None
        if flow:
            pivot = self._growth_pivot(index, entry)
            node = view.node(self.label(index), parent, self._moved(self.edges[index]), pivot, flow=[flow])
        else:
            # Covers the whole component, so that its members keep their own anchors.
            node = view.node(self.label(index), parent, self._moved(view.full()))
        self.containers[index] = node
        self._common(index, node, leaf=False)
        view.handles[index] = Handle(entry, node, size=self.sizes[index])

    def _flow(self, index, entry):
        """A horizontal or vertical group as a layout group, when the saved places are what that layout gives."""
        axis = 0 if entry["layout"] == "horizontal" else 1
        members = [member for member in self.members.get(index, ()) if self.objects[member]["type"] != "group" or member in self.whole]
        shown = [member for member in members if not entry.get("excludeInvisibles") or self.objects[member].get("visible", True) and not any(
            gear["kind"].startswith("display") for gear in self.objects[member].get("gears", ()))]
        gap, place = entry["columnGap" if axis == 0 else "lineGap"], None
        for member in shown:
            low, high = self.edges[member][axis][:2]
            if place is not None and abs(low - place) > 1.5:
                self.view.report("group-layout", entry["name"])
                return None
            place = (high if high > low else low - gap) + gap
        across = 1 - axis
        low, high = self.edges[index][across][:2]
        for part in (0.0, .5, 1.0):
            if all(abs((self.edges[member][across][1] - self.edges[member][across][0]) * part + self.edges[member][across][0] - (low + (high - low) * part)) < 1 for member in members):
                return dict(vertical=axis == 1, gap=float(gap), across=part)
        self.view.report("group-layout", entry["name"])
        return None

    def _growth_pivot(self, index, entry):
        """Where something stays when it grows by itself: at its pivot, or at the side its relations hold on to."""
        pivot = self.pivots[index] if index < len(self.pivots) else dict(x=0, y=0)
        result = [pivot["x"], pivot["y"]]
        if result == [0, 0] and "scale" not in entry and "rotation" not in entry and not self.view.animated.get(index, set()) & {"scale", "rotation"}:
            kinds = [kind["kind"].split("-")[0] for relation in entry.get("relations", ()) for kind in relation["kinds"]]
            for axis, (middle, far) in enumerate((("center", "right"), ("middle", "bottom"))):
                result[axis] = .5 if middle in kinds else 1.0 if far in kinds else 0.0
        return tuple(result)

    # Objects ----------------------------------------------------------------------------------------------------------

    def _object(self, index, parent):
        entry, view = self.objects[index], self.view
        kind = entry["type"]
        pivot = self.pivots[index]
        place = (pivot["x"], pivot["y"])
        if kind in TEXT_KINDS:
            place = self._growth_pivot(index, entry)
        node = view.node(self.label(index), parent, self._moved(self.edges[index]), place)
        handle = Handle(entry, node, size=self.sizes[index])
        handle.pivot = place
        view.handles[index] = handle
        leaf = True
        if kind == "image":
            self._image(handle, self.instances[index])
        elif kind == "movieclip":
            self._clip(handle, node, self.instances[index])
        elif kind == "graph":
            self._graph(handle)
        elif kind == "loader":
            leaf = self._loader(handle)
        elif kind in TEXT_KINDS:
            self._text(handle)
        elif kind in ("list", "tree"):
            self._list(handle)
            leaf = False
        elif kind in INSTANCES:
            leaf = False
            if self.instances[index][2]:
                handle.view = self.instances[index][2]
                view.nodes[node].update(prefab=handle.view.path, ownSize=self._own_size(entry, handle.view))
            elif self.instances[index][1] is None and not entry.get("source"):
                view.report("object-kind", entry["name"], kind)
        else:
            view.report("object-kind", entry["name"], kind)
        self._common(index, node, leaf)
        if getattr(view, "hole", -1) == index:
            view.nodes[handle.visual if handle.visual >= 0 else node]["mask"] = "hole"

    @staticmethod
    def _own_size(entry, nested):
        """On which axes an instance has the size its Prefab measured. A new text or icon measures again, whatever size was given."""
        if "size" not in entry:
            return [True, True]
        new = any(entry.get(name) for name in ("title", "icon", "changes"))
        return [new and any(row["whole"] and row["axis"] == axis for row in nested.followers) for axis in (0, 1)]

    def _common(self, index, node, leaf):
        """What every object has: visibility, transparency, scale, rotation and whether it takes touches."""
        entry, view, value = self.objects[index], self.view, self.view.nodes[node]
        value["active"] = entry.get("visible", True)
        value["rotation"] = round(-entry.get("rotation", 0.0), 4) + 0.0
        value["scale"] = list(entry.get("scale", [1.0, 1.0]))
        alpha = entry.get("alpha", 1.0)
        kinds = {gear["kind"] for gear in entry.get("gears", ())}
        moves = view.animated.get(index, set())
        fades = "look" in kinds or "alpha" in moves
        blocked = not leaf and entry.get("touchable", True) is False
        if alpha != 1 or fades or blocked:
            handle = view.handles.get(index)
            target = handle.visual if handle and handle.visual >= 0 else handle.text if handle and handle.text >= 0 else -1
            if leaf and not fades and target >= 0 and "color" not in kinds | moves:
                part = next(view.nodes[target][name][0] for name in ("image", "shape", "text") if name in view.nodes[target])
                for name in ("color", "lineColor", "fillColor"):
                    if name in part:
                        part[name] = faded(part[name], alpha)
                if part.get("outline"):
                    part["outline"] = dict(part["outline"], color=faded(part["outline"]["color"], alpha))
            else:
                value["canvasGroup"] = [dict(alpha=alpha, touchable=entry.get("touchable", True))]
        for name, code in (("skew", "skew"), ("blend", "blend-mode"), ("colorFilter", "color-filter"), ("tooltip", "tooltip"), ("data", "custom-data")):
            if name in entry and any(entry[name]) if name == "skew" else name in entry:
                view.report(code, entry["name"], str(entry[name]) if name in ("blend", "tooltip", "data") else "")
        if entry.get("grayed"):
            instance = self.instances[index][2] if index < len(self.instances) else None
            if instance and instance.extension == "button" and any(page["name"] == "disabled" for controller in instance.value["controllers"] if controller["name"] == "button" for page in controller["pages"]):
                view.change(dict(node=node, way=[]), "disabled")
            else:
                value["gray"] = [dict(on=True)]

    def _image(self, handle, instance):
        home, item, _ = instance
        entry, node = handle.source, self.view.nodes[handle.node]
        handle.visual = handle.node
        node["image"] = [self._picture(home, item, entry, handle.source["name"])]

    def _picture(self, home, item, entry, name):
        """Settings of an Image component for a picture item."""
        sprite = self.builder.sprite(home, item, entry.get("flip")) if item and item["kind"] == "image" else None
        if item and not sprite:
            self.view.report("missing-picture", name, f"{home.package.name}/{item['name']}")
        kind = "simple"
        if item and "scale9" in item:
            kind = "sliced"
            if item.get("tileGrid"):
                self.view.report("tiled-grid", name)
        elif item and item.get("tiled"):
            kind = "tiled"
        value = dict(sprite=sprite or "", color=entry.get("color") or "#ffffffff", type=kind, aspect=False, visible=bool(sprite), touch=False, fill=[0, 0, 1, 1.0])
        if fill := entry.get("fill"):
            methods = list(_ORIGINS)
            value.update(type="filled", fill=[methods.index(fill["method"]), _ORIGINS[fill["method"]][fill["origin"]], int(fill["clockwise"]), fill["amount"]])
        return value

    def _clip(self, handle, node, instance, entry=None):
        home, item, _ = instance
        entry = entry or handle.source
        handle.visual = node
        clip = self.builder.clip(home, item, entry.get("flip")) if item and item["kind"] == "movieclip" else None
        if not clip or not any(clip["sprites"]):
            if item:
                self.view.report("missing-picture", entry["name"], f"{home.package.name}/{item['name']}")
            clip = None
        playing, frame = entry.get("playing", True), entry.get("frame", 0)
        sprite = clip["sprites"][min(max(frame, 0), len(clip["sprites"]) - 1)] if clip else ""
        self.view.nodes[node]["image"] = [dict(sprite=sprite or "", color=entry.get("color") or "#ffffffff", type="simple", aspect=False, visible=bool(sprite), touch=False, fill=[0, 0, 1, 1.0])]
        if clip and playing:
            self.view.nodes[node]["controller"] = clip["controller"]

    def _graph(self, handle):
        entry, node, graph = handle.source, self.view.nodes[handle.node], handle.source["graph"]
        touch = entry.get("touchable", True)
        if graph["kind"] == "none" or graph["fillColor"].endswith("00") and not graph["line"]:
            node["hit"] = touch and graph["kind"] != "none"
            return
        handle.visual = handle.node
        if graph["kind"] == "rect" and not graph["line"] and not any(graph.get("corners", ())):
            node["image"] = [dict(sprite="", color=graph["fillColor"], type="simple", aspect=False, visible=True, touch=touch, fill=[0, 0, 1, 1.0])]
            return
        corners = graph.get("corners", [0, 0, 0, 0])
        node["shape"] = [dict(kind=graph["kind"], line=float(graph["line"]), color="#ffffffff", lineColor=graph["lineColor"], fillColor=graph["fillColor"], corners=corners,
                              points=[number for point in graph.get("points", ()) for number in point], sides=graph.get("sides", 0), startAngle=graph.get("startAngle", 0.0),
                              distances=graph.get("distances", []), touch=touch)]

    def _loader(self, handle):
        """An icon: the picture fills the object, or hangs inside it at its own size or in proportion."""
        entry, view = handle.source, self.view
        node, fit, size = handle.node, entry["fit"], handle.size
        home, item = self.builder.source.find(entry.get("url"))
        if entry.get("url") and not item:
            view.report("missing-item" if entry["url"].startswith("ui://") else "external-url", entry["name"], entry["url"])
        own = list(item["size"]) if item else [0, 0]
        touch = entry.get("touchable", True)
        if item and item["kind"] == "component":
            nested = self.builder.view(home, item)
            if not nested:
                return True
            scale, place = self._fitted(entry, own, size)
            inner = view.node(pascal(item["name"]), node, self._hung(own, size, entry, scale), self._hang_pivot(entry), space=own_space(size), prefab=nested.path)
            if entry.get("resize"):
                view.nodes[inner]["rect"]["size"] = [round(value * factor, 4) for value, factor in zip(own, scale)]
            else:
                view.nodes[inner]["scale"] = [round(value, 5) for value in scale]
            handle.view = nested
            view.nodes[node]["hit"] = touch
            return False
        if item and item["kind"] not in ("image", "movieclip"):
            view.report("object-kind", entry["name"], item["kind"])
            item = None
        target = node
        if entry.get("autoSize"):
            fit = "none"  # The object takes the size of its picture.
        elif fit != "scale-free":
            scale, _ = self._fitted(entry, own, size)
            free = not entry.get("shrinkOnly")
            edges = self._hung(own, size, entry, scale)
            for axis, fits in enumerate((("scale", "scale-no-border", "scale-match-width"), ("scale", "scale-no-border", "scale-match-height"))):
                if free and fit in fits:
                    edges[axis] = [0, size[axis], 0, 1]
            target = view.node("Picture", node, edges, self._hang_pivot(entry), space=own_space(size))
            view.nodes[node]["hit"] = touch
        if item and item["kind"] == "movieclip":
            self._clip(handle, target, (home, item, None), entry)
        else:
            handle.visual = target
            view.nodes[target]["image"] = [self._picture(home, item, entry, entry["name"])]
            if item is None:
                view.nodes[target]["image"][0]["visible"] = False
        view.nodes[target]["image"][0].update(touch=touch and target == node, aspect=fit == "scale" and not entry.get("shrinkOnly"))
        view.nodes[target]["slot"] = [dict(fit=fit, ratio=own[0] / own[1] if all(own) else 1.0, shrink=bool(entry.get("shrinkOnly")))]
        handle.slot = target
        return True

    @staticmethod
    def _hang_pivot(entry):
        return _PARTS[entry["align"]], _PARTS[entry["valign"]]

    @staticmethod
    def _fitted(entry, own, size):
        if entry["fit"] == "none" or not all(own):
            return (1.0, 1.0), None
        across, down = size[0] / own[0], size[1] / own[1]
        fit = entry["fit"]
        if fit == "scale-match-height":
            across = down
        elif fit == "scale-match-width":
            down = across
        elif fit == "scale":
            across = down = min(across, down)
        elif fit == "scale-no-border":
            across = down = max(across, down)
        if entry.get("shrinkOnly"):
            across, down = min(across, 1), min(down, 1)
        return (across, down), None

    def _hung(self, own, size, entry, scale):
        """Edges of a picture of its own size inside an object, held at the side it is aligned to."""
        edges = []
        for axis, part in enumerate(self._hang_pivot(entry)):
            width = own[axis] * scale[axis]
            low = (size[axis] - width) * part
            edges.append([low, low + width, part, part])
        return edges

    def _text(self, handle):
        entry, view, node = handle.source, self.view, self.view.nodes[handle.node]
        settings = entry["format"]
        text, rich, lost = texts.converted(entry.get("text"), entry["type"], settings)
        for name in lost:
            view.report("text-tag", entry["name"], name)
        font = self.builder.font(view, settings.get("font"), entry["name"])
        size = font["size"] if font.get("fixed") else settings["size"]
        auto, box = settings["autoSize"], handle.size
        line = font.get("line", round(settings["size"] * 1.25))
        between = line - settings["size"] * 1.25 if "line" not in font else 0.0  # Lines have whole heights.
        tight = auto not in ("both", "height") and line + 4 > box[1]
        value = dict(text=text, rich=rich, font=font["key"], size=float(size), color="#ffffffff" if font.get("fixed_color") else settings["color"], align=settings["align"],
                     valign="top" if tight or auto in ("both", "height") else settings["valign"], wrap=auto != "both" and not settings["singleLine"], auto=auto, cut=auto == "none" and line + 5 <= box[1],
                     bold=settings["bold"] and not font.get("pictures", False), italic=settings["italic"], underline=settings["underline"], strike=settings.get("strikethrough", False),
                     letterGap=float(settings["letterSpacing"]), lineGap=settings["lineSpacing"] - 1.0 + between)
        for name in ("outline", "shadow"):
            if name in settings and (settings[name].get("width", 1) and not settings[name]["color"].endswith("00")):
                if font.get("pictures"):
                    view.report("picture-font-effect", entry["name"], name)
                else:
                    value[name] = settings[name]
        limits = entry.get("limits") or {}
        if auto == "both" and limits.get("maxWidth"):
            value.update(wrap=True, widest=float(limits["maxWidth"]))
            view.report("text-limit", entry["name"])
        if entry["type"] == "inputtext":
            self._input(handle, value, entry.get("input") or {})
            return
        node["text"] = [value]
        handle.text = handle.node

    def _input(self, handle, value, settings):
        view, size = self.view, handle.size
        space = own_space(size)
        area = view.node("TextArea", handle.node, [[0, size[0], 0, 1], [0, size[1], 0, 1]], space=space, clip=[dict(padding=[0, 0, 0, 0], softness=[0, 0])])
        value.update(auto="none", cut=False)
        hint = view.node("Placeholder", area, [[0, size[0], 0, 1], [0, size[1], 0, 1]], space=space)
        prompt, rich, _ = texts.converted(settings.get("prompt"), "text", dict(ubb=True))
        view.nodes[hint]["text"] = [dict(value, text=prompt, rich=rich)]
        handle.text = view.node("Text", area, [[0, size[0], 0, 1], [0, size[1], 0, 1]], space=space)
        view.nodes[handle.text]["text"] = [value]
        view.nodes[handle.node].update(hit=True, input=[dict(area=area, text=handle.text, placeholder=hint, limit=settings.get("maxLength", 0), password=settings.get("password", False),
                                                             multiline=value["wrap"])])
        if settings.get("restrict"):
            view.report("input-restrict", handle.source["name"], settings["restrict"])

    def _list(self, handle):
        entry, view = handle.source, self.view
        rows, node, (width, height) = entry["list"], handle.node, handle.size
        margin = rows.get("margin") or dict(top=0, bottom=0, left=0, right=0)
        window = [[margin["left"], width - margin["right"], 0, 1], [margin["top"], height - margin["bottom"], 0, 1]]
        inner = [window[0][1] - window[0][0], window[1][1] - window[1][0]]
        scroll = entry.get("scroll", {}) if rows["overflow"] == "scroll" else None
        soft = rows.get("clipSoftness", [0, 0])
        port = node
        if scroll is not None:
            port = view.node("Viewport", node, window, space=own_space(handle.size), clip=[dict(padding=[0, 0, 0, 0], softness=soft)])
        elif rows["overflow"] == "hidden":
            view.nodes[node]["clip"] = [dict(padding=[margin["left"], margin["bottom"], margin["right"], margin["top"]], softness=soft)]
        # The content grows along the list; across it, it is as wide as the window.
        layout = rows["layout"]
        along = 0 if layout in ("single-row", "flow-vertical") else 1
        if layout == "pagination":
            along = 0
            view.report("list-pages", entry["name"])
        home, item = self.builder.source.find(entry.get("defaultItem"))
        sample = self._row_view(entry, home, item) if item else None
        items = []
        for row in entry.get("items", ()):
            found = self.builder.source.find(row["url"]) if row.get("url") else (home, item)
            shown = self._row_view(entry, *found) if found[1] else None
            if shown:
                items.append((row, shown))
            elif row.get("url"):
                view.report("missing-item", entry["name"], row["url"])
        cell = list((sample or items[0][1]).size if sample or items else [100, 100])
        columns, lines = rows["columns"], rows["lines"]
        if rows["autoResizeItem"]:
            if layout == "flow-horizontal" and columns or layout == "pagination" and columns:
                cell[0] = (inner[0] - (columns - 1) * rows["columnGap"]) / columns
            if layout in ("flow-vertical", "pagination") and lines:
                cell[1] = (inner[1] - (lines - 1) * rows["lineGap"]) / lines
        if layout.startswith("flow") and len({tuple(shown.size) for _, shown in items}) > 1:
            view.report("list-mixed-sizes", entry["name"])
        aligned = (_PARTS[rows["align"]], _PARTS[rows["valign"]])
        total = self._reach(layout, rows, cell, items, inner, columns, lines)
        each = max(1, int((inner[0] + rows["columnGap"]) // max(1, cell[0] + rows["columnGap"]))) * max(1, int((inner[1] + rows["lineGap"]) // max(1, cell[1] + rows["lineGap"])))
        if layout == "pagination" and len(items) > each:
            aligned = (aligned[0], 0.0)  # Several pages always start at the top.
        hang = aligned[along] if scroll is None or total < inner[along] else 0.0
        low = window[along][0] + (inner[along] - total) * hang
        edges = [list(window[0]), list(window[1])]
        edges[along] = [low, low + total, hang, hang]
        pivot = [0.0, 0.0]
        pivot[along] = hang
        space = own_space(handle.size) if port == node else [[window[axis][0], window[axis][1], 0, 1] for axis in (0, 1)]
        content = view.node("Content", port, edges, tuple(pivot), space=space)
        view.nodes[content]["rows"] = [dict(layout=layout, gap=[float(rows["columnGap"]), float(rows["lineGap"])], cell=[round(value, 3) for value in cell], columns=columns, lines=lines,
                                            stretch=rows["autoResizeItem"], align=list(aligned), along=along)]
        if scroll is not None:
            self._scroll_rect(node, port, content, scroll)
        toggles = []
        for number, (row, shown) in enumerate(items):
            size = shown.size
            child = view.node(pascal(row["name"]) if row.get("name") else f"{shown.name}{number + 1}", content, [[0, size[0], 0, 0], [0, size[1], 0, 0]], (shown.pivot["x"], shown.pivot["y"]),
                              space=[[0, size[0], 0, 0], [0, size[1], 0, 0]], prefab=shown.path, ownSize=[True, True])
            line = Handle(dict(name=entry["name"], type="component"), child, view=shown, size=size)
            view.customize(line, row, item=True)
            if shown.extension == "button":
                toggles.append(child)
        controller = entry.get("selectionController", -1)
        if sample or items:
            view.nodes[node]["items"] = [dict(content=content, prefab=(sample or items[0][1]).path)]
        if toggles and rows["selection"] == "single":
            view.nodes[content]["single"] = True
            if controller >= 0:
                for number, child in enumerate(toggles):
                    view.toggles.append(dict(node=child, group=controller, page=number))
        elif controller >= 0:
            view.report("list-selection", entry["name"])
        if rows["selection"].startswith("multiple"):
            view.report("list-selection", entry["name"], rows["selection"])
        if rows["renderOrder"] != "ascent":
            view.report("render-order", entry["name"], rows["renderOrder"])
        if entry["type"] == "tree":
            view.report("object-kind", entry["name"], "tree")

    def _row_view(self, entry, home, item):
        if item["kind"] != "component":
            self.view.report("list-item-kind", entry["name"], item["kind"])
            return None
        return self.builder.view(home, item)

    @staticmethod
    def _reach(layout, rows, cell, items, inner, columns, lines):
        """How long the entries are together, along the direction the list grows in."""
        count = len(items)
        if not count:
            return 0.0
        if layout == "single-column":
            return sum(shown.size[1] for _, shown in items) + rows["lineGap"] * (count - 1)
        if layout == "single-row":
            return sum(shown.size[0] for _, shown in items) + rows["columnGap"] * (count - 1)
        if layout == "flow-vertical":
            each = lines or max(1, int((inner[1] + rows["lineGap"]) // max(1, cell[1] + rows["lineGap"])))
            rounds = -(-count // each)
            return rounds * cell[0] + (rounds - 1) * rows["columnGap"]
        each = columns or max(1, int((inner[0] + rows["columnGap"]) // max(1, cell[0] + rows["columnGap"])))
        rounds = -(-count // each)
        if layout == "pagination":
            return inner[0]
        return rounds * cell[1] + (rounds - 1) * rows["lineGap"]

    # States -----------------------------------------------------------------------------------------------------------

    def _pages(self, controller, values):
        """A value per page: the one saved for the page, or the default."""
        return [values(page["id"]) for page in self.value["controllers"][controller]["pages"]]

    def _states(self):
        view = self.view
        for index, entry in enumerate(self.objects):
            handle, gears = view.handles.get(index), {gear["kind"]: gear for gear in entry.get("gears", ())}
            if not handle or handle.node < 0:
                continue
            show, second = gears.get("display"), gears.get("display2")
            if show or second:
                rule = dict(node=handle.node, first=-1, firstPages=[], second=-1, secondPages=[], any=bool(second) and second.get("condition") == "or", shown=entry.get("visible", True))
                for name, gear in (("first", show), ("second", second)):
                    if gear and gear["controller"] >= 0:
                        rule[name] = gear["controller"]
                        rule[name + "Pages"] = [not gear["pages"] or page["id"] in gear["pages"] for page in self.value["controllers"][gear["controller"]]["pages"]]
                view.rules.append(rule)
            for kind, gear in gears.items():
                if not kind.startswith("display") and gear["controller"] >= 0:
                    self._gear(index, entry, handle, kind, gear, gears)
                if "tween" in gear:
                    view.report("state-tween", entry["name"], kind)
        for number, controller in enumerate(self.value["controllers"]):
            if controller.get("homeBranch") or controller.get("homeVariable"):
                view.report("state-home", controller["name"])
            ids = [page["id"] for page in controller["pages"]]
            for action in controller.get("actions", ()):
                pages = {name: [ids.index(page) for page in action[name] if page in ids] for name in ("from", "to")}
                if action["kind"] == "play-transition":
                    view.page_motions.append(dict(group=number, before=pages["from"], after=pages["to"], motion=action["transition"] or "", times=action["times"], delay=action["delay"],
                                                  stop=action["stopOnExit"]))
                else:
                    self._page_link(number, pages, action, controller)

    def _page_link(self, number, pages, action, controller):
        view, other, node = self.view, self.value, 0
        if action.get("object"):
            handle = next((view.handles[index] for index, entry in enumerate(self.objects) if entry["id"] == action["object"] and index in view.handles), None)
            if not handle or not handle.view:
                view.report("change-without-target", controller["name"], action["object"])
                return
            other, node = handle.view.value, handle.node
        group = next((index for index, entry in enumerate(other["controllers"]) if entry["name"] == action["controller"]), -1)
        if group < 0:
            view.report("change-without-target", controller["name"], str(action["controller"]))
            return
        target = [page["id"] for page in other["controllers"][group]["pages"]]
        names = [page["name"] for page in other["controllers"][group]["pages"]]
        result = []
        for index, page in enumerate(controller["pages"]):
            if action["page"] == "~1":
                result.append(index if index < len(target) else -1)
            elif action["page"] == "~2":
                result.append(names.index(page["name"]) if page["name"] in names else -1)
            else:
                result.append(target.index(action["page"]) if action["page"] in target else -1)
        view.page_links.append(dict(group=number, before=pages["from"], after=pages["to"], node=node, other=group, pages=result))

    def _gear(self, index, entry, handle, kind, gear, gears):
        view, node = self.view, view_node(self.view, handle)
        saved, base = gear.get("values", {}), node["rect"]
        row = dict(node=handle.node, way=[], group=gear["controller"], kind=kind, numbers=[], texts=[], sprites=[], colors=[])
        design = [entry["position"], self.sizes[index]]
        if kind == "xy":
            sizes = gears.get("size", {}).get("values", {}) if gears.get("size", {}).get("controller") == gear["controller"] else {}
            pivot = self.pivots[index]
            if gear.get("percent"):
                saved = {page: [value[0] * view.size[0], value[1] * view.size[1]] for page, value in gear["percent"].items() if page}
                fallback = [value * size for value, size in zip(gear["percent"].get("", (0, 0)), view.size)]
                view.report("state-percent", entry["name"])
            else:
                fallback = gear.get("default", design[0])
            for page, value in zip(self.value["controllers"][gear["controller"]]["pages"], self._pages(gear["controller"], lambda page: saved.get(page, fallback))):
                # What the source calls x is the left edge unless the pivot is the anchor; here it is always the pivot.
                grown = sizes.get(page["id"], {}).get("size", design[1])
                extra = [0, 0] if pivot["anchor"] else [(new - old) * (pivot["x"], pivot["y"])[axis] for axis, (new, old) in enumerate(zip(grown, design[1]))]
                row["numbers"] += [round(base["position"][0] + value[0] - design[0][0] + extra[0], 4), round(base["position"][1] - value[1] + design[0][1] - extra[1], 4)]
        elif kind == "size":
            scale = entry.get("scale", [1.0, 1.0])
            fallback = gear.get("default", dict(size=design[1], scale=scale))
            for value in self._pages(gear["controller"], lambda page: saved.get(page, fallback)):
                row["numbers"] += [round(base["size"][axis] + value["size"][axis] - design[1][axis], 4) for axis in (0, 1)] + value["scale"]
        elif kind == "look":
            fallback = gear.get("default", dict(alpha=entry.get("alpha", 1.0), rotation=entry.get("rotation", 0.0), grayed=entry.get("grayed", False), touchable=entry.get("touchable", True)))
            values = self._pages(gear["controller"], lambda page: saved.get(page, fallback))
            for value in values:
                row["numbers"] += [value["alpha"], round(-value["rotation"], 4) + 0.0, float(value["touchable"]), float(value["grayed"])]
            if any(value["grayed"] for value in values) and "gray" not in node:
                node["gray"] = [dict(on=False)]
        elif kind == "color":
            target, _ = view.color_target(handle)
            if not target:
                view.report("change-without-target", entry["name"], kind)
                return
            row.update(target)
            settings = entry.get("format", {})
            now = entry.get("color") or settings.get("color") or entry.get("titleColor") or (entry["graph"].get("fillColor") if "graph" in entry else None) or "#ffffffff"
            outline = settings.get("outline", {}).get("color", "#000000ff")
            fallback = gear.get("default", dict(color=now, outline=outline))
            values = self._pages(gear["controller"], lambda page: saved.get(page, fallback))
            row["colors"] = [value["color"] for value in values]
            if "outline" in settings and len({value["outline"] for value in values}) > 1:
                view.report("state-outline-color", entry["name"])
        elif kind == "text":
            target, source = view.text_target(handle)
            if not target:
                view.report("change-without-target", entry["name"], kind)
                return
            row.update(target)
            fallback = gear.get("default", entry.get("text") or entry.get("title") or "")
            row["texts"] = [texts.converted(value, source["type"], source["format"])[0] for value in self._pages(gear["controller"], lambda page: saved.get(page, fallback))]
        elif kind == "icon":
            target, _ = view.icon_target(handle)
            if not target:
                view.report("change-without-target", entry["name"], kind)
                return
            row.update(target)
            fallback = gear.get("default", entry.get("url") or entry.get("icon") or "")
            row["sprites"] = [view.picture(handle, value, "state") for value in self._pages(gear["controller"], lambda page: saved.get(page, fallback))]
        elif kind == "fontsize":
            target, source = view.text_target(handle)
            if not target:
                return
            row.update(target)
            fallback = gear.get("default", source["format"]["size"])
            row["numbers"] = [float(value) for value in self._pages(gear["controller"], lambda page: saved.get(page, fallback))]
        else:
            view.report("state-animation", entry["name"])
            return
        view.values.append(row)

    def _related(self, handle, related):
        controller = self.value["controllers"][related["controller"]]
        page = next((index for index, entry in enumerate(controller["pages"]) if entry["id"] == related["page"]), -1)
        if page >= 0:
            self.view.toggles.append(dict(node=handle.node, group=related["controller"], page=page))

    # Controls ---------------------------------------------------------------------------------------------------------

    def _extension(self):
        view, value, root = self.view, self.value.get("behaviour", {}), self.view.nodes[0]
        kind = view.extension
        if kind in ("button", "combobox"):
            group = next((index for index, controller in enumerate(self.value["controllers"]) if controller["name"] == "button"), -1)
            names = [page["name"] for page in self.value["controllers"][group]["pages"]] if group >= 0 else []
            effect = value.get("downEffect", "none")
            dark = []
            if effect == "dark":
                dark = [handle.visual for index, handle in sorted(view.handles.items()) if handle.visual >= 0 and self.objects[index]["type"] in ("image", "movieclip", "loader", "graph")]
                # The source sets these to plain white whenever the button is not pressed, whatever color they were given.
                for index, handle in view.handles.items():
                    for part in (part for name in ("image", "shape") for part in view.nodes[handle.visual].get(name, ())) if handle.visual in dark else ():
                        part["fillColor" if "fillColor" in part else "color"] = faded("#ffffffff", self.objects[index].get("alpha", 1.0) if "canvasGroup" not in view.nodes[handle.node] else 1.0)
            title, icon = (view.names.get(name) for name in ("title", "icon"))
            title = view.text_target(title)[0] if title else None
            icon = view.icon_target(icon)[0] if icon else None
            nothing = dict(node=-1, way=[])
            root["button"] = [dict(mode=value.get("mode", "common"), group=group, pages=[names.index(name) if name in names else -1 for name in BUTTON_PAGES], scale=value.get("downEffectValue", 1.0) if effect == "scale" else 1.0,
                                   dark=dark, darkness=value.get("downEffectValue", 1.0) if effect == "dark" else 1.0, title=title or nothing, icon=icon or nothing,
                                   sound=self.builder.sound(view, value["sound"]) if value.get("sound") else "", volume=value.get("soundVolume", 1.0))]
            if kind == "combobox":
                view.report("dropdown", view.name, str(value.get("dropdown") or ""))
        elif kind in ("progressbar", "slider"):
            self._bar(root, value, kind)
        elif kind == "scrollbar":
            view.report("scroll-bar", view.name)

    def _bar(self, root, value, kind):
        """A Slider drives the bar between the edges of an area that has the size of the full bar."""
        view = self.view
        across, up = view.names.get("bar"), view.names.get("bar_v")
        bar, axis = (across, 0) if across else (up, 1)
        if not bar or bar.node < 0:
            view.report("bar-missing", view.name)
            return
        if across and up:
            view.report("bar-both-ways", view.name)
        node = view.nodes[bar.node]
        edges = [list(row) for row in node["edges"]]
        if "fill" not in bar.source:
            edges[axis][3] = edges[axis][2] + 1  # The full bar always keeps its distance to the far side.
        self._wrap(bar.node, pascal(node["name"]) + "Area", edges)
        node["rect"], _ = geometry.rect([[low, high, 0, 1] for low, high, _, _ in edges], [[low, high, 0, 1] for low, high, _, _ in edges], handle_pivot(bar))
        grip = view.names.get("grip") if kind == "slider" else None
        handle = -1
        if grip and grip.node >= 0:
            own = view.nodes[grip.node]["edges"]
            self._wrap(grip.node, "HandleArea", edges)
            handle = grip.node
            inside = [[low, high, 0, 1] for low, high, _, _ in edges]
            held = [[own[0][0], own[0][1], 0, 0], [own[1][0], own[1][1], 0, 0]]
            held[axis] = [own[axis][0], own[axis][1], 1, 1]
            held[1 - axis] = [own[1 - axis][0], own[1 - axis][1], 0, 1]
            view.nodes[handle]["rect"], _ = geometry.rect(held, inside, handle_pivot(grip))
        title = view.names.get("title")
        root["bar"] = [dict(fill=bar.node, handle=handle, vertical=axis == 1, reverse=value.get("reverse", False), whole=value.get("wholeNumbers", False),
                            interactive=kind == "slider", title=view.text_target(title)[0] if title and view.text_target(title)[0] else dict(node=-1, way=[]), style=value.get("title", "percent"),
                            numbers=[0.0, 100.0, 50.0])]
        if "ani" in view.names:
            view.report("bar-animation", view.name)

    def _wrap(self, node, name, edges):
        """Put a new node around an existing one, at the same place in the drawing order."""
        view, value = self.view, self.view.nodes[node]
        parent = value["parent"]
        view.node(name, parent, edges)
        made = view.nodes.pop()
        position = node
        view.nodes.insert(position, made)
        self._renumber(position)
        view.nodes[position + 1]["parent"] = position
        return position

    def _renumber(self, position):
        """A node was inserted: move every reference to a later node by one."""
        view = self.view
        moved = lambda value: value + 1 if value >= position else value
        for index, node in enumerate(view.nodes):
            if index != position:
                node["parent"] = moved(node["parent"])
            for part in node.get("scroll", []):
                part.update(viewport=moved(part["viewport"]), content=moved(part["content"]))
            for part in node.get("items", []):
                part["content"] = moved(part["content"])
            for part in node.get("input", []):
                part.update({name: moved(part[name]) for name in ("area", "text", "placeholder")})
        for rows in (view.rules, view.values, view.changes, view.toggles, view.page_links):
            for row in rows:
                row["node"] = moved(row["node"])
        for handle in view.handles.values():
            for name in ("node", "visual", "text", "slot"):
                setattr(handle, name, moved(getattr(handle, name)))

    # Animations -------------------------------------------------------------------------------------------------------

    def _transitions(self):
        view = self.view
        for transition in self.value["transitions"]:
            if not transition["items"]:
                continue
            total, loop, cut = motion.length(transition)
            name = transition["name"] or "Motion"
            if cut:
                view.report("motion-endless-mixed", name)
            curves, events = {}, []
            for item in sorted(transition["items"], key=lambda entry: entry["time"]):
                self._step(transition, item, total, curves, events)
            rows = []
            for (node, way, kind, number), curve in curves.items():
                keys = curve.finished()
                if keys:
                    rows.append(dict(node=node, way=list(way), property=kind, part=number, keys=[value for key in keys for value in key]))
            if rows or events:
                view.motions.append(dict(name=name, clip=self.builder.motion(view, name), length=max(total, 0.001), loop=loop or transition["times"] < 0, auto=transition["autoPlay"],
                                         times=-1 if loop else transition["times"], delay=transition["delay"], curves=rows, events=events))

    def _step(self, transition, item, total, curves, events):
        view, index, action = self.view, item["object"], item["action"]
        owner = index < 0
        handle = None if owner else view.handles.get(index)
        if not owner and (not handle or handle.node < 0):
            view.report("motion-without-target", transition["name"], action)
            return
        node = self.body if owner else handle.node
        if owner and action != "xy":
            node = 0
        entry = {} if owner else handle.source
        design = dict(place=[0, 0] if owner else entry["position"], size=view.size if owner else self.sizes[index])
        tween = item.get("tween")
        if tween:
            if tween["ease"] == "custom":
                view.report("motion-custom-ease", transition["name"])
            if item.get("path"):
                view.report("motion-path", transition["name"])
        base = view.nodes[node]["rect"]

        def curve(kind, part, resting, where=node, way=()):
            return curves.setdefault((where, tuple(way), kind, part), motion.Curve(resting))

        def animate(kind, part, resting, convert, name, where=node, way=()):
            """One number of a step, from the source's value to the target's."""
            if tween:
                if name in item["start"] and name in item["end"]:
                    curve(kind, part, resting, where, way).add(motion.repeated(item, convert(item["start"][name]), convert(item["end"][name]), total))
            elif name in item["value"]:
                curve(kind, part, resting, where, way).add([[item["time"], convert(item["value"][name]), 0.0, motion.HOLD]])

        if action == "xy":
            percent = any(values.get("percent") for values in (item.get("start", {}), item.get("end", {}), item.get("value", {})))
            factor = view.size if percent else (1, 1)
            for axis, name in enumerate("xy"):
                sign = -1 if axis else 1
                animate("position", axis, base["position"][axis], lambda value, axis=axis, sign=sign: base["position"][axis] + sign * (value * factor[axis] - design["place"][axis]), name)
        elif action == "size":
            for axis, name in enumerate("xy"):
                animate("size", axis, base["size"][axis], lambda value, axis=axis: base["size"][axis] + value - design["size"][axis], name)
        elif action == "scale":
            for axis, name in enumerate("xy"):
                animate("scale", axis, view.nodes[node]["scale"][axis], float, name)
        elif action == "rotation":
            animate("rotation", 0, view.nodes[node]["rotation"], lambda value: -value, "value")
        elif action == "alpha":
            if "canvasGroup" not in view.nodes[node]:
                view.nodes[node]["canvasGroup"] = [dict(alpha=1.0, touchable=True)]
            animate("alpha", 0, view.nodes[node]["canvasGroup"][0]["alpha"], float, "value")
        elif action == "color":
            target = None if owner else view.color_target(handle)[0]
            if not target:
                view.report("motion-without-target", transition["name"], action)
                return
            kind = "textColor" if handle.visual < 0 else "color"
            for part in range(4):
                channel = lambda value, part=part: int(value[1 + part * 2:3 + part * 2], 16) / 255
                animate(kind, part, 1.0, channel, "color", target["node"], target["way"])
        elif action == "visible":
            shown = item["value"]["visible"]
            curve("active", 0, float(view.nodes[node]["active"])).add([[item["time"], float(shown), 0.0, motion.HOLD]])
        elif action == "shake":
            view.report("motion-shake", transition["name"])
            for axis, keys in enumerate(motion.shaken(item)):
                curve("position", axis, base["position"][axis]).add([[time, base["position"][axis] + value, into, out] for time, value, into, out in keys])
        elif action == "sound":
            sound = self.builder.sound(view, item["value"]["sound"])
            if sound:
                events.append(dict(time=item["time"], function="PlaySound", asset=sound, text="", number=item["value"]["volume"]))
        elif action == "transition":
            nested = handle.view if handle else view
            if nested:
                events.append(dict(time=item["time"], function="PlayOther", asset="", text=item["value"]["transition"] or "", number=float(item["value"]["times"]), node=-1 if owner else handle.node))
        else:
            view.report("motion-action", transition["name"], action)

    # Growing ----------------------------------------------------------------------------------------------------------

    def _followers(self):
        """Texts that take the size of what they say, and instances that follow such a text, take others along."""
        view = self.view
        tied = {relation["target"] for relation in self.value["relations"]} | {relation["target"] for entry in self.objects for relation in entry.get("relations", ())}
        for index, entry in enumerate(self.objects):
            handle = view.handles.get(index)
            if index not in tied or not handle or handle.node < 0:
                continue
            axes = ()
            if entry["type"] == "loader" and entry.get("autoSize"):
                axes = (0, 1)
            elif handle.text == handle.node:
                axes = {"both": (0, 1), "height": (1,)}.get(entry["format"]["autoSize"], ())
            elif handle.view and handle.view.followers and any(row["target"] == 0 for row in handle.view.followers):
                axes = (0, 1)
            elif any(gear["kind"] in ("size", "xy") for gear in entry.get("gears", ())) or view.animated.get(index, set()) & {"size", "xy"}:
                view.report("follows-moving-sibling", entry["name"])
            for axis in axes:
                changes = geometry.followers(view.size, self.specs, self.value["relations"], index, axis)
                grown = changes[-1][1] - changes[-1][0] if -1 in changes else 0.0
                for other, (low, high) in changes.items():
                    if other >= 0 and grown:
                        # Anchors already pass on what the component itself grows by.
                        low, high = (round(value - grown * rate, 6) for value, rate in zip((low, high), self.edges[other][axis][2:]))
                        if abs(low) < 1e-5 and abs(high) < 1e-5:
                            continue
                    target = 0 if other == -1 else view.handles[other].node if other in view.handles else -1
                    if target >= 0:
                        view.followers.append(dict(source=handle.node, target=target, axis=axis, low=low, high=high, whole=other == -1))


def view_node(view, handle):
    return view.nodes[handle.node]


def own_space(size):
    return [[0, size[0], 0, 1], [0, size[1], 0, 1]]


def handle_pivot(handle):
    return getattr(handle, "pivot", (0, 0))


def faded(color, alpha):
    return color[:7] + f"{round(int(color[7:9], 16) * alpha):02x}"
