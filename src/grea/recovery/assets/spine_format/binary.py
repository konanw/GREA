"""Clean-room reader for Spine 3.6, 3.8, 4.1 and 4.2 binary skeletons (``.skel``), as JSON of the same version.

Written only from Esoteric Software's public format pages; the Spine Runtimes source code was not read, copied or adapted.
Nothing is converted: names, structure and curves are those of the version that exported the file. A reader that is wrong by one byte
does not arrive at the end of the file, so whatever is left over is an error.

References:
- https://esotericsoftware.com/spine-binary-format (older revisions in the Internet Archive)
- https://esotericsoftware.com/spine-json-format
"""

import re
import struct

from .binary38 import ATTACHMENT_TYPES, BLEND_MODES, POSITION_MODES, ROTATE_MODES, TRANSFORM_MODES, Reader, SpineFormatError

VERSIONS = ("3.6", "3.8", "4.1", "4.2")
SPACING_MODES = ("length", "fixed", "percent", "proportional")
SEQUENCE_MODES = ("hold", "once", "loop", "pingpong", "onceReverse", "loopReverse", "pingpongReverse")
_VERSION = re.compile(rb"([2-9]\.\d+)\.[0-9][0-9A-Za-z.\-]*")
_F32 = struct.Struct("<f")

BONE = dict(rotation=0, x=0, y=0, scaleX=1, scaleY=1, shearX=0, shearY=0, length=0)
OLD_BONE_TIMELINES = (("rotate", ("angle",)), ("translate", "xy"), ("scale", "xy"), ("shear", "xy"))
BONE_TIMELINES = (("rotate", ("value",)), ("translate", "xy"), ("translatex", ("value",)), ("translatey", ("value",)), ("scale", "xy"), ("scalex", ("value",)),
                  ("scaley", ("value",)), ("shear", "xy"), ("shearx", ("value",)), ("sheary", ("value",)))
INHERIT = 10  # number of the bone timeline that 4.2 added
# Kind, channels that share one byte each, and how many curves a key has.
OLD_COLORS = {1: ("color", dict(color=4), 4), 2: ("twoColor", dict(light=4, dark=4), 7)}
COLORS = {1: ("rgba", dict(color=4), 4), 2: ("rgb", dict(color=3), 3), 3: ("rgba2", dict(light=4, dark=3), 7), 4: ("rgb2", dict(light=3, dark=3), 6)}
PHYSICS_TIMELINES = {0: "inertia", 1: "strength", 2: "damping", 4: "mass", 5: "wind", 6: "gravity", 7: "mix", 8: "reset"}
WHITE = "ffffffff"


def version_of(raw):
    """``3.8``, or None when the bytes do not begin like a binary skeleton."""
    found = _VERSION.search(bytes(raw[:80]))
    return found[1].decode() if found else None


def shortest(value):
    """The shortest decimal that is the same 32-bit number, a whole one without a fraction."""
    if value == int(value) and abs(value) < 1e9:
        return int(value)
    packed = _F32.pack(value)
    return next((number for digits in (6, 7, 8) if _F32.pack(number := float(f"{value:.{digits}g}")) == packed), value)


def _told(values, **defaults):
    """Without the entries that say nothing: those that are missing or have the value everybody assumes."""
    return {name: value for name, value in values.items() if value is not None and not (name in defaults and value == defaults[name])}


class _Reader(Reader):
    def number(self):
        return shortest(self.float())

    def numbers(self, count):
        self.need(count * 4)
        return [self.number() for _ in range(count)]

    def hex(self, count=4):
        self.need(count)
        self.pos += count
        return self.data[self.pos - count:self.pos].hex()

    def pick(self, items, what):
        return items[self.index(items, what)]

    def many(self, read):
        return [read() for _ in range(self.count())]

    def entry(self, table, number, what):
        try:
            return table[number]
        except (KeyError, IndexError):
            raise SpineFormatError(f"Invalid {what} {number} at byte {self.pos}") from None


def read(raw):
    """The JSON document of a binary skeleton."""
    version = version_of(raw)
    if version not in VERSIONS:
        raise SpineFormatError(f"Binary skeletons of Spine {version or 'unknown'} are not supported; known are {', '.join(VERSIONS)}")
    return _Skeleton(raw, version).document


class _Skeleton:
    def __init__(self, raw, version):
        r = self.r = _Reader(raw)
        self.version = version
        self.first = version == "3.6"  # no shared strings, no skin constraints
        self.old = version.startswith("3.")  # one curve per key
        self.flags = version == "4.2"  # what is left out is told by bits
        self.shared = r.string if self.first else r.ref
        head = self._head()
        self.document = dict(skeleton=head, bones=[], slots=[], ik=[], transform=[], path=[], physics=[], skins=[], events={}, animations={})
        self.bones, self.slots = [], []
        self._bones()
        self._slots()
        self.names = {}
        for kind, one in (("ik", self._ik), ("transform", self._transform), ("path", self._path), *((("physics", self._physics),) if self.flags else ())):
            self.document[kind] = r.many(one)
            self.names[kind] = [entry["name"] for entry in self.document[kind]]
        self._skins()
        self._events()
        for _ in range(r.count()):
            name = r.string()
            self.document["animations"][name] = self._animation()
        if r.pos != len(r.data):
            raise SpineFormatError(f"{len(r.data) - r.pos} trailing bytes after the animations")
        if self.first:  # an object of attachments by name
            self.document["skins"] = {skin["name"]: skin["attachments"] for skin in self.document["skins"]}
        self.document = {name: value for name, value in self.document.items() if value or name in ("bones", "slots", "skins", "animations")}

    # Setup ----------------------------------------------------------------------------------------------------------

    def _head(self):
        r = self.r
        if self.old:
            head = dict(hash=r.string(), spine=r.string())
        else:
            r.need(8)
            head = dict(hash=r.hex(8), spine=r.string())
        if not self.first:
            head.update(x=r.number(), y=r.number())
        head.update(width=r.number(), height=r.number())
        if self.flags:
            head["referenceScale"] = r.number()
        self.nonessential = r.boolean()
        if self.nonessential:
            head.update(fps=r.number(), images=r.string())
            if not self.first:
                head["audio"] = r.string()
        if not self.first:
            r.strings = r.many(r.string)
        return _told(head)

    def _bones(self):
        r = self.r
        for number in range(r.count()):
            bone = dict(name=r.string())
            if number:
                bone["parent"] = r.pick(self.bones, "parent bone")
            bone.update({name: r.number() for name in BONE})
            bone["inherit" if self.flags else "transform"] = r.enum(TRANSFORM_MODES, "transform mode")
            if not self.first:
                bone["skin"] = r.boolean()
            if self.nonessential:
                bone["color"] = r.hex()
                if self.flags:
                    bone.update(icon=r.string(), visible=r.boolean())
            self.bones.append(bone["name"])
            self.document["bones"].append(_told(bone, **BONE, transform="normal", inherit="normal", skin=False, color="9b9b9bff", visible=True))

    def _slots(self):
        r = self.r
        for _ in range(r.count()):
            slot = dict(name=r.string(), bone=r.pick(self.bones, "slot bone"), color=r.hex())
            dark = r.hex()
            slot.update(dark=None if dark == "ffffffff" else dark[2:], attachment=self.shared(), blend=r.enum(BLEND_MODES, "blend mode"))
            if self.flags and self.nonessential:
                slot["visible"] = r.boolean()
            self.slots.append(slot["name"])
            self.document["slots"].append(_told(slot, color=WHITE, blend="normal", visible=True))

    def _constraint(self):
        """The beginning all constraints share, without the target."""
        r = self.r
        value = dict(name=r.string(), order=r.varint())
        if not self.first and not self.flags:
            value["skin"] = r.boolean()
        return value

    def _boned(self):
        return self.r.many(lambda: self.r.pick(self.bones, "constrained bone"))

    def _ik(self):
        r, value = self.r, self._constraint()
        value.update(bones=self._boned(), target=r.pick(self.bones, "ik target"))
        if self.flags:
            bits = r.byte()
            value.update(skin=bool(bits & 1), bendPositive=bool(bits & 2), compress=bool(bits & 4), stretch=bool(bits & 8), uniform=bool(bits & 16))
            value["mix"] = (r.number() if bits & 64 else 1) if bits & 32 else 0
            value["softness"] = r.number() if bits & 128 else 0
        else:
            value["mix"] = r.number()
            if not self.first:
                value["softness"] = r.number()
            value["bendPositive"] = r.sbyte() > 0
            if not self.first:
                value.update(compress=r.boolean(), stretch=r.boolean(), uniform=r.boolean())
        return _told(value, skin=False, bendPositive=True, compress=False, stretch=False, uniform=False, mix=1, softness=0)

    @property
    def transform_mixes(self):
        return ("rotateMix", "translateMix", "scaleMix", "shearMix") if self.old else ("mixRotate", "mixX", "mixY", "mixScaleX", "mixScaleY", "mixShearY")

    @property
    def path_mixes(self):
        return ("rotateMix", "translateMix") if self.old else ("mixRotate", "mixX", "mixY")

    def _transform(self):
        r, value = self.r, self._constraint()
        value.update(bones=self._boned(), target=r.pick(self.bones, "transform target"))
        offsets = ("rotation", "x", "y", "scaleX", "scaleY", "shearY")
        if self.flags:
            bits = r.byte()
            value.update(skin=bool(bits & 1), local=bool(bits & 2), relative=bool(bits & 4))
            value.update({name: r.number() for number, name in enumerate(offsets[:5]) if bits & 8 << number})
            bits = r.byte()
            if bits & 1:
                value["shearY"] = r.number()
            value.update({name: r.number() if bits & 2 << number else 0 for number, name in enumerate(self.transform_mixes)})
        else:
            value.update(local=r.boolean(), relative=r.boolean(), **{name: r.number() for name in (*offsets, *self.transform_mixes)})
        return _told(value, skin=False, local=False, relative=False, **dict.fromkeys(offsets, 0))

    def _path(self):
        r = self.r
        value = dict(name=r.string(), order=r.varint())
        if not self.first:
            value["skin"] = r.boolean()
        value.update(bones=self._boned(), target=r.pick(self.slots, "path target"))
        if self.flags:
            bits = r.byte()
            value.update(positionMode=POSITION_MODES[bits & 1], spacingMode=SPACING_MODES[bits >> 1 & 3], rotateMode=r.entry(ROTATE_MODES, bits >> 3 & 3, "rotate mode"),
                         rotation=r.number() if bits & 128 else 0)
        else:
            value.update(positionMode=r.enum(POSITION_MODES, "position mode"), spacingMode=r.enum(SPACING_MODES, "spacing mode"), rotateMode=r.enum(ROTATE_MODES, "rotate mode"),
                         rotation=r.number())
        value.update(position=r.number(), spacing=r.number(), **{name: r.number() for name in self.path_mixes})
        return _told(value, skin=False, rotation=0)

    def _physics(self):
        r = self.r
        value = dict(name=r.string(), order=r.varint(), bone=r.pick(self.bones, "physics bone"))
        bits = r.byte()
        value["skin"] = bool(bits & 1)
        value.update({name: r.number() for number, name in enumerate(("x", "y", "rotate", "scaleX", "shearX")) if bits & 2 << number})
        value["limit"] = r.number() if bits & 64 else 5000
        value.update(fps=r.byte(), inertia=r.number(), strength=r.number(), damping=r.number())
        inverse = r.float() if bits & 128 else 1
        value["mass"] = shortest(_F32.unpack(_F32.pack(1 / inverse))[0]) if inverse else 1
        value.update(wind=r.number(), gravity=r.number())
        bits = r.byte()
        names = ("inertiaGlobal", "strengthGlobal", "dampingGlobal", "massGlobal", "windGlobal", "gravityGlobal", "mixGlobal")
        value.update({name: True for number, name in enumerate(names) if bits & 1 << number})
        value["mix"] = r.number() if bits & 128 else 1
        return _told(value, skin=False, limit=5000, mass=1, mix=1)

    # Skins ----------------------------------------------------------------------------------------------------------

    def _skins(self):
        r, skins = self.r, self.document["skins"]
        default = self._attachments()
        if default:
            skins.append(dict(name="default", attachments=default))
        for _ in range(r.count()):
            skin = dict(name=r.string() if self.first or self.flags else r.ref())
            if self.flags and self.nonessential:
                skin["color"] = r.hex()
            if not self.first:
                skin["bones"] = self._boned()
                for kind in ("ik", "transform", "path", *(("physics",) if self.flags else ())):
                    skin[kind] = r.many(lambda kind=kind: r.pick(self.names[kind], "constraint of a skin"))
            skin["attachments"] = self._attachments()
            skins.append({name: value for name, value in skin.items() if value or name == "attachments"})
        self.skins = [skin["name"] for skin in skins]
        for skin in skins:
            for entries in skin["attachments"].values():
                for attachment in entries.values():
                    if isinstance(attachment.get("skin"), int):
                        attachment["skin"] = r.entry(self.skins, attachment["skin"], "skin of a linked mesh")

    def _attachments(self):
        r, found = self.r, {}
        for _ in range(r.count()):
            entries = found.setdefault(r.pick(self.slots, "slot of a skin"), {})
            for _ in range(r.count()):
                key = self.shared()
                if key is None:
                    raise SpineFormatError("An attachment of a skin has no name")
                entries[key] = self._attachment(key)
        return found

    def _vertices(self, weighted=None, count=None):
        """``(number of vertices, values)``; with bones, each vertex begins with their number."""
        r = self.r
        count = r.count() if count is None else count
        weighted = r.boolean() if weighted is None else weighted
        if not weighted:
            return count, r.numbers(count * 2)
        values = []
        for _ in range(count):
            bones = r.count()
            values.append(bones)
            for _ in range(bones):
                values += [r.index(self.bones, "bone of a vertex"), *r.numbers(3)]
        return count, values

    def _sequence(self):
        r = self.r
        return _told(dict(count=r.varint(), start=r.varint(), digits=r.varint(), setup=r.varint()), setup=0)

    def _attachment(self, key):
        r = self.r
        bits = r.byte() if self.flags else 0
        name = (r.ref() if bits & 8 else key) if self.flags else self.shared() or key
        kind = r.entry(ATTACHMENT_TYPES, bits & 7 if self.flags else r.byte(), "attachment type")
        value = dict(type=kind, name=name)
        flags, ne = self.flags, self.nonessential

        def path():
            return (r.ref() if bits & 16 else None) if flags else self.shared()

        def tint():
            return (r.hex() if bits & 32 else None) if flags else r.hex()

        def sequence():
            if flags:
                return self._sequence() if bits & 64 else None
            return self._sequence() if not self.old and r.boolean() else None

        def place():
            return {name: r.number() for name in ("x", "y", "scaleX", "scaleY", "width", "height")}

        if kind == "region":
            value["path"] = path()
            if flags:
                value.update(color=tint(), sequence=sequence(), rotation=r.number() if bits & 128 else 0, **place())
            else:
                value.update(rotation=r.number(), **place(), color=tint(), sequence=sequence())
        elif kind == "mesh":
            value.update(path=path(), color=tint())
            if flags:
                value["sequence"] = sequence()
                hull = r.count()
                count, vertices = self._vertices(bool(bits & 128))
                value.update(uvs=r.numbers(count * 2), triangles=[r.varint() for _ in range(max(2 * count - hull - 2, 0) * 3)], vertices=vertices, hull=hull)
            else:
                count = r.count()
                value["uvs"] = r.numbers(count * 2)
                value["triangles"] = r.many(r.short)
                value["vertices"] = self._vertices(count=count)[1]
                value["hull"] = r.varint()
                value["sequence"] = sequence()
            if ne:
                value.update(edges=r.many(r.varint if flags else r.short), width=r.number(), height=r.number())
        elif kind == "linkedmesh":
            value.update(path=path(), color=tint())
            if flags:
                value.update(sequence=sequence(), timelines=bool(bits & 128), skin=r.varint(), parent=r.ref())
            else:
                value.update(skin=self.shared(), parent=self.shared())
                value["deform" if self.old else "timelines"] = r.boolean()
                value["sequence"] = sequence()
            if ne:
                value.update(width=r.number(), height=r.number())
        elif kind == "point":
            value.update(rotation=r.number(), x=r.number(), y=r.number(), color=r.hex() if ne else None)
        else:
            if kind == "path":
                value.update(dict(closed=bool(bits & 16), constantSpeed=bool(bits & 32)) if flags else dict(closed=r.boolean(), constantSpeed=r.boolean()))
            elif kind == "clipping":
                end = r.varint()  # -1: everything after it is clipped
                value["end"] = None if end == -1 else r.entry(dict(enumerate(self.slots)), end, "last slot of a clipping")
            count, vertices = self._vertices(bool(bits & (64 if kind == "path" else 16)) if flags else None)
            value.update(vertexCount=count, vertices=vertices)
            if kind == "path":
                value["lengths"] = r.numbers(count // 3)
            value["color"] = r.hex() if ne else None
        plain = dict(type="region", name=key, deform=True, timelines=True)
        if kind in ("region", "point"):
            plain.update(rotation=0, x=0, y=0, scaleX=1, scaleY=1)
        if kind in ("region", "mesh", "linkedmesh"):
            plain["color"] = WHITE
        return _told(value, **plain)

    def _events(self):
        r, self.events = self.r, []
        for _ in range(r.count()):
            name = r.string() if self.first or self.flags else r.ref()
            event = dict(int=r.varint(False), float=r.number(), string=r.string())
            if not self.first:
                event["audio"] = r.string()
                if event["audio"] is not None:
                    event.update(volume=r.number(), balance=r.number())
            self.events.append((name, event))
            self.document["events"][name] = _told(event, int=0, float=0, string="")

    # Animations -----------------------------------------------------------------------------------------------------

    def _curve(self, channels):
        r, kind = self.r, self.r.byte()
        if kind > 2:
            raise SpineFormatError(f"Invalid curve type {kind} at byte {r.pos - 1}")
        return {} if kind == 0 else dict(curve="stepped") if kind == 1 else dict(curve=r.numbers(4 * channels))

    def _frames(self, count, values, channels):
        """The keys of a timeline. 3.x writes each key with its curve; 4.x writes the next key before the curve that leads to it."""
        r, found = self.r, []
        if self.old:
            for number in range(count):
                frame = dict(time=r.number(), **values())
                found.append(dict(frame, **(self._curve(1) if number < count - 1 else {})))
            return found
        r.varint()  # number of curves
        frame = dict(time=r.number(), **values()) if count else None
        for number in range(count):
            found.append(frame)
            if number < count - 1:
                following = dict(time=r.number(), **values())
                frame.update(self._curve(channels))
                frame = following
        return found

    def _named(self, *names):
        return lambda: {name: self.r.number() for name in names}

    def _animation(self):
        r, made = self.r, dict(slots={}, bones={}, ik={}, transform={}, path={})
        if not self.old:
            r.varint()  # number of timelines
        for _ in range(r.count()):
            timelines = made["slots"].setdefault(r.pick(self.slots, "slot of a timeline"), {})
            for _ in range(r.count()):
                self._slot_timeline(timelines, r.byte(), r.count())
        table = OLD_BONE_TIMELINES if self.old else BONE_TIMELINES
        for _ in range(r.count()):
            timelines = made["bones"].setdefault(r.pick(self.bones, "bone of a timeline"), {})
            for _ in range(r.count()):
                kind, count = r.byte(), r.count()
                if self.flags and kind == INHERIT:
                    timelines["inherit"] = [dict(time=r.number(), inherit=r.constant(TRANSFORM_MODES, "inherit mode")) for _ in range(count)]
                    continue
                name, fields = r.entry(table, kind, "bone timeline")
                timelines[name] = self._frames(count, self._named(*fields), len(fields))
        for _ in range(r.count()):
            name = r.pick(self.names["ik"], "ik timeline")
            made["ik"][name] = self._ik_frames(r.count())
        for _ in range(r.count()):
            name = r.pick(self.names["transform"], "transform timeline")
            made["transform"][name] = self._frames(r.count(), self._named(*self.transform_mixes), len(self.transform_mixes))
        for _ in range(r.count()):
            timelines = made["path"].setdefault(r.pick(self.names["path"], "path timeline"), {})
            for _ in range(r.count()):
                kind, count = r.constant(("position", "spacing", "mix"), "path timeline"), r.count()
                fields = self.path_mixes if kind == "mix" else (kind,) if self.old else ("value",)
                timelines[kind] = self._frames(count, self._named(*fields), len(fields))
        if self.flags:
            made["physics"] = self._physics_timelines()
        made["deform" if self.old else "attachments"] = self._deforms()
        made["drawOrder"] = r.many(lambda: dict(time=r.number(), offsets=r.many(lambda: dict(slot=r.pick(self.slots, "slot of a draw order"), offset=r.varint()))))
        made["events"] = r.many(self._event)
        return {name: value for name, value in made.items() if value}

    def _slot_timeline(self, timelines, kind, count):
        r = self.r
        if kind == 0:
            timelines["attachment"] = [dict(time=r.number(), name=self.shared()) for _ in range(count)]
        elif kind == 5 and not self.old:
            timelines["alpha"] = self._frames(count, lambda: dict(value=round(r.byte() / 255, 4)), 1)
        else:
            name, fields, channels = r.entry(OLD_COLORS if self.old else COLORS, kind, "slot timeline")
            # 3.x keeps the dark colour in four bytes, of which the first says nothing.
            values = lambda: {field: r.hex(size)[2:] if field == "dark" and size == 4 else r.hex(size) for field, size in fields.items()}
            timelines[name] = self._frames(count, values, channels)

    def _ik_frames(self, count):
        r = self.r
        if self.first:
            return self._frames(count, lambda: dict(mix=r.number(), bendPositive=r.sbyte() > 0), 1)
        if self.old:
            return self._frames(count, lambda: dict(mix=r.number(), softness=r.number(), bendPositive=r.sbyte() > 0, compress=r.boolean(), stretch=r.boolean()), 1)
        r.varint()
        found = []

        def head():
            bits = r.byte() if self.flags else 0
            time = r.number()
            if self.flags:
                return bits, dict(time=time, mix=(r.number() if bits & 2 else 1) if bits & 1 else 0, softness=r.number() if bits & 4 else 0)
            return bits, dict(time=time, mix=r.number(), softness=r.number())

        bits, frame = head() if count else (0, None)
        for number in range(count):
            if self.flags:
                frame.update(bendPositive=bool(bits & 8), compress=bool(bits & 16), stretch=bool(bits & 32))
            else:
                frame.update(bendPositive=r.sbyte() > 0, compress=r.boolean(), stretch=r.boolean())
            found.append(frame)
            if number < count - 1:
                bits, following = head()
                if self.flags:
                    frame.update(dict(curve="stepped") if bits & 64 else dict(curve=r.numbers(8)) if bits & 128 else {})
                else:
                    frame.update(self._curve(2))
                frame = following
        return found

    def _physics_timelines(self):
        r, found = self.r, {}
        for _ in range(r.count()):
            number = r.varint() - 1  # 0 is all of them
            timelines = found.setdefault(r.entry(self.names["physics"], number, "physics constraint") if number >= 0 else "", {})
            for _ in range(r.count()):
                kind, count = r.entry(PHYSICS_TIMELINES, r.byte(), "physics timeline"), r.count()
                timelines[kind] = [dict(time=r.number()) for _ in range(count)] if kind == "reset" else self._frames(count, self._named("value"), 1)
        return found

    def _deform(self):
        r, count = self.r, self.r.count()
        if not count:
            return {}
        return dict(offset=r.count(), vertices=r.numbers(count))

    def _deforms(self):
        r, found = self.r, {}
        for _ in range(r.count()):
            slots = found.setdefault(r.pick(self.skins, "skin of a timeline"), {})
            for _ in range(r.count()):
                entries = slots.setdefault(r.pick(self.slots, "slot of a deform timeline"), {})
                for _ in range(r.count()):
                    name = self.shared()
                    kind, count = 0 if self.old else r.byte(), r.count()
                    if self.old:
                        entries[name] = self._frames(count, self._deform, 1)
                    elif kind == 1:
                        entries.setdefault(name, {})["sequence"] = [self._sequence_key() for _ in range(count)]
                    elif kind == 0:
                        entries.setdefault(name, {})["deform"] = self._deform_frames(count)
                    else:
                        raise SpineFormatError(f"Invalid attachment timeline {kind} at byte {r.pos}")
        return found

    def _deform_frames(self, count):
        """Here 4.x writes only the time of the next key before the curve, not its values."""
        r, found = self.r, []
        r.varint()
        time = r.number() if count else 0
        for number in range(count):
            frame = dict(time=time, **self._deform())
            found.append(frame)
            if number < count - 1:
                time = r.number()
                frame.update(self._curve(1))
        return found

    def _sequence_key(self):
        r = self.r
        time, bits = r.number(), r.int()
        return dict(time=time, mode=r.entry(SEQUENCE_MODES, bits & 15, "sequence mode"), index=bits >> 4, delay=r.number())

    def _event(self):
        r = self.r
        time = r.number()
        name, event = r.pick(self.events, "event")
        value = dict(time=time, name=name, int=r.varint(False), float=r.number(), string=r.string() if r.boolean() else event["string"])
        if event.get("audio") is not None:
            value.update(volume=r.number(), balance=r.number())
        # What the event says itself is written again when the key says something else.
        return _told(value, int=event["int"], float=event["float"], string=event["string"])


def seconds(animation):
    """The time of the last key of an animation."""
    if isinstance(animation, dict):
        own = animation.get("time", 0)
        return max([own if isinstance(own, (int, float)) else 0, *(seconds(value) for value in animation.values() if isinstance(value, (dict, list)))])
    if isinstance(animation, list) and animation and isinstance(animation[0], dict):
        return max(seconds(value) for value in animation)
    return 0
