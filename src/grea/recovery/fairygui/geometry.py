"""Turn relations into anchors.

A relation moves or stretches an object when its parent or a sibling changes size. The rules are applied to a copy of the
component at several parent sizes; how far each edge moved per pixel is the edge's rate, and an edge that moves in
proportion is exactly what a RectTransform anchor describes. Whatever is not proportional is reported, not approximated.
"""

STEP = 1.0  # Small enough that nothing is squeezed to zero, where the rules stop being proportional.
CLOSE = 1e-4

HORIZONTAL = {"left-left", "left-center", "left-right", "center-center", "right-left", "right-center", "right-right", "width",
              "leftext-left", "leftext-right", "rightext-left", "rightext-right"}
# How far along its own size the part of the target lies that the owner keeps its distance to, and the part of the owner itself.
_TARGET_PART = {"left-left": 0, "left-center": .5, "left-right": 1, "center-center": .5, "right-left": 0, "right-center": .5, "right-right": 1,
                "top-top": 0, "top-middle": .5, "top-bottom": 1, "middle-middle": .5, "bottom-top": 0, "bottom-middle": .5, "bottom-bottom": 1,
                "leftext-left": 0, "leftext-right": 1, "rightext-left": 0, "rightext-right": 1, "topext-top": 0, "topext-bottom": 1, "bottomext-top": 0, "bottomext-bottom": 1}
_OWN_PART = {"left": 0, "center": .5, "right": 1, "top": 0, "middle": .5, "bottom": 1}


class Body:
    """An object with its place, size and pivot. ``place`` is what the source calls x and y: the pivot itself when it is the anchor."""

    def __init__(self, position, size, pivot=(0, 0), anchor=False, relations=(), limits=None):
        self.place, self.size = [float(value) for value in position], [float(value) for value in size]
        self.pivot, self.anchor, self.relations, self.limits = tuple(pivot), anchor, relations, limits or {}
        self.members = ()
        self.busy = False

    def low(self, axis):
        return self.place[axis] - (self.pivot[axis] * self.size[axis] if self.anchor else 0)

    def edges(self, axis):
        low = self.low(axis)
        return low, low + self.size[axis]

    def set_low(self, axis, value):
        self.place[axis] = value + (self.pivot[axis] * self.size[axis] if self.anchor else 0)


class Scene:
    """The objects of one component and the rules that tie them together. Index -1 is the component itself."""

    def __init__(self, size, objects, own_relations=()):
        self.root = Body((0, 0), size, relations=own_relations)
        self.objects = objects
        self.seen = {}

    def get(self, index):
        return self.root if index == -1 else self.objects[index]

    def _indices(self):
        return range(-1, len(self.objects))

    def resize(self, index, axis, size, ignore_pivot=True):
        """Change the size of one object and let everything that depends on it follow."""
        body = self.get(index)
        limits = body.limits
        low, high = (limits.get("minWidth", 0), limits.get("maxWidth", 0)) if axis == 0 else (limits.get("minHeight", 0), limits.get("maxHeight", 0))
        size = max(size, low, 0)
        size = min(size, high) if high > 0 else size
        change = size - body.size[axis]
        if not change:
            return
        before = body.size[axis]
        body.size[axis] = size
        moved = 0
        if not body.anchor and not ignore_pivot:
            moved -= body.pivot[axis] * change
        if index != -1:
            pivot = body.pivot[axis] if body.anchor or not ignore_pivot else 0
            for relation in body.relations:
                for kind in relation["kinds"]:
                    name = kind["kind"]
                    if (name in HORIZONTAL) == (axis == 0) and name.split("-")[0] in ("center", "right", "middle", "bottom"):
                        moved -= (_OWN_PART[name.split("-")[0]] - pivot) * change
        self.shift(index, axis, moved)
        self._follow(index, axis, before=before)

    def shift(self, index, axis, distance):
        if not distance:
            return
        body = self.get(index)
        body.place[axis] += distance
        for member in body.members:
            self.shift(member, axis, distance)
        self._follow(index, axis, moved=distance)

    def _follow(self, index, axis, before=None, moved=0):
        for other in self._indices():
            body = self.get(other)
            if other == index or body.busy:
                continue
            for relation in body.relations:
                if relation["target"] != index:
                    continue
                body.busy = True
                for kind in relation["kinds"]:
                    for name in ("width", "height") if kind["kind"] == "size" else (kind["kind"],):
                        if (name in HORIZONTAL) == (axis == 0):
                            if before is None:
                                self._moved(other, name, axis, moved)
                            else:
                                self._resized(other, index, name, axis, before, kind.get("percent"))
                body.busy = False

    def _moved(self, index, name, axis, distance):
        body = self.get(index)
        if name in ("width", "height"):
            return
        if "ext-" not in name:
            self.shift(index, axis, distance)
            return
        low = body.low(axis)
        starts = name.startswith(("left", "top"))
        self.resize(index, axis, body.size[axis] + (-distance if starts else distance), ignore_pivot=False)
        if index != -1:
            self.shift(index, axis, (low + distance if starts else low) - body.low(axis))

    def _resized(self, index, target_index, name, axis, before, percent):
        body, target = self.get(index), self.get(target_index)
        parent = target_index == -1
        position = 0 if parent else target.place[axis]
        pivot = 0 if parent or not target.anchor else target.pivot[axis]
        now = target.size[axis]
        if percent and not before:
            return
        ratio, change = now / before if before else 1, now - before
        low, size = body.low(axis), body.size[axis]
        if name in ("width", "height"):
            extra = size - before
            self.resize(index, axis, now + (extra * ratio if percent else extra), ignore_pivot=parent)
            if parent and body.anchor:
                self.shift(index, axis, low - body.low(axis))
            return
        own, part = name.split("-")[0], _TARGET_PART[name]
        if own.endswith("ext"):
            starts = own in ("leftext", "topext")
            edge = low if starts else low + size
            step = position + (edge - position) * ratio - edge if percent else change * (part - pivot)
            self.resize(index, axis, size + (-step if starts else step), ignore_pivot=False)
            if index != -1:
                self.shift(index, axis, (low + step if starts else low) - body.low(axis))
            return
        if percent:
            edge = low + size * _OWN_PART[own]
            self.shift(index, axis, position + (edge - position) * ratio - edge)
        else:
            self.shift(index, axis, change * (part - pivot))


def _copy(size, specs, own):
    objects = [Body(**{name: value for name, value in spec.items() if name != "members"}) for spec in specs]
    for body, spec in zip(objects, specs):
        body.members = spec.get("members", ())
    return Scene(size, objects, own)


def rates(size, specs, own=()):
    """For every object and axis ``(low, high, low rate, high rate)`` and the list of objects whose edges do not move in proportion."""
    plain = _copy(size, specs, own)
    found = [[[*body.edges(axis), 0.0, 0.0] for axis in (0, 1)] for body in plain.objects]
    uneven = set()
    for axis in (0, 1):
        for step in (STEP, -STEP, STEP * 2):
            scene = _copy(size, specs, own)
            scene.resize(-1, axis, size[axis] + step)
            for index, body in enumerate(scene.objects):
                for edge, value in enumerate(body.edges(axis)):
                    rate = (value - found[index][axis][edge]) / step
                    if step == STEP:
                        found[index][axis][2 + edge] = 0.0 if abs(rate) < 1e-6 else round(rate, 6)
                    elif abs(rate - found[index][axis][2 + edge]) > CLOSE and plain.objects[index].size[axis] > 2 * STEP:
                        uneven.add(index)
    for index, body in enumerate(plain.objects):
        for axis, names in enumerate((("minWidth", "maxWidth"), ("minHeight", "maxHeight"))):
            if any(body.limits.get(name) for name in names) and found[index][axis][2] != found[index][axis][3]:
                uneven.add(index)
    return found, sorted(uneven)


def followers(size, specs, own, index, axis):
    """What else changes when one object grows by itself: ``{object or -1: (low, high)}`` in pixels per pixel of growth."""
    plain = _copy(size, specs, own)
    scene = _copy(size, specs, own)
    scene.resize(index, axis, plain.get(index).size[axis] + STEP, ignore_pivot=False)
    changes = {}
    for other in scene._indices():
        if other == index:
            continue
        before, after = plain.get(other).edges(axis), scene.get(other).edges(axis)
        change = tuple(round((new - old) / STEP, 6) for new, old in zip(after, before))
        if any(abs(value) > 1e-6 for value in change):
            changes[other] = change
    return changes


def anchored(edges, parent):
    """``(anchor min, anchor max, offset min, offset max)`` on one axis, or None when the parent cannot express it.

    Both arguments are ``(low, high, low rate, high rate)`` in the same coordinates."""
    width, rate = parent[1] - parent[0], parent[3] - parent[2]
    result = []
    for edge, own in ((edges[0], edges[2]), (edges[1], edges[3])):
        needed = own - parent[2]
        if abs(needed) < 1e-5:
            anchor = 0.0
        elif abs(rate) < 1e-5:
            return None
        else:
            anchor = needed / rate
        result.append((round(anchor, 6), edge - parent[0] - anchor * width))
    (first, low), (second, high) = result
    return first, second, low, high


def rect(edges, parent, pivot):
    """RectTransform values for edges given in source coordinates (y down). ``edges`` and ``parent`` hold both axes.

    Returns the values and whether every edge could be expressed."""
    across, down = anchored(edges[0], parent[0]), anchored(edges[1], parent[1])
    exact = across is not None and down is not None
    if across is None:
        across = (0.0, 0.0, edges[0][0] - parent[0][0], edges[0][1] - parent[0][0])
    if down is None:
        down = (0.0, 0.0, edges[1][0] - parent[1][0], edges[1][1] - parent[1][0])
    # Upside down: the top edge (low) is the anchor maximum, offsets change sign.
    low = (across[0], 1 - down[1])
    high = (across[1], 1 - down[0])
    first, last = (across[2], -down[3]), (across[3], -down[2])
    turn = (pivot[0], 1 - pivot[1])
    size = [last[axis] - first[axis] for axis in (0, 1)]
    place = [first[axis] + size[axis] * turn[axis] for axis in (0, 1)]
    clean = lambda values: [round(value, 4) + 0.0 for value in values]
    return dict(anchorMin=clean(low), anchorMax=clean(high), pivot=clean(turn), position=clean(place), size=clean(size)), exact
