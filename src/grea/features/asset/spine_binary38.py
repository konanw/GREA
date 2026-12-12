"""Clean-room reader for Spine 3.8 binary skeleton data (``.skel``).

This reader was written only from Esoteric Software's public format pages and
by comparing its results with data exported by a licensed Spine editor.  It does
not read, copy or adapt the Spine Runtimes source code.

References:
- https://esotericsoftware.com/spine-binary-format (3.8 revision, archived at
  https://web.archive.org/web/20200628193159/http://esotericsoftware.com/spine-binary-format)
- https://esotericsoftware.com/spine-json-format

The result is a plain dictionary that keeps 3.8 semantics: names instead of
indices, 32-bit floats widened to Python floats and 3.8 curves as
``("linear"|"stepped"|(c1, c2, c3, c4))`` normalized to the 0..1 key span.
"""

import struct

ATTACHMENT_TYPES = ("region", "boundingbox", "mesh", "linkedmesh", "path", "point", "clipping")
BLEND_MODES = ("normal", "additive", "multiply", "screen")
TRANSFORM_MODES = ("normal", "onlyTranslation", "noRotationOrReflection", "noScale", "noScaleOrReflection")
POSITION_MODES = ("fixed", "percent")
SPACING_MODES = ("length", "fixed", "percent")
ROTATE_MODES = ("tangent", "chain", "chainScale")
BONE_TIMELINES = ("rotate", "translate", "scale", "shear")
SLOT_TIMELINES = ("attachment", "color", "twoColor")
PATH_TIMELINES = ("position", "spacing", "mix")
MAX_COUNT = 1 << 24


class SpineFormatError(ValueError):
    pass


class Reader:
    def __init__(self, data):
        self.data = bytes(data)
        self.pos = 0
        self.strings = []

    def need(self, count):
        if count < 0 or self.pos + count > len(self.data):
            raise SpineFormatError(f"Unexpected end of data at byte {self.pos}")

    def byte(self):
        self.need(1)
        value = self.data[self.pos]
        self.pos += 1
        return value

    def sbyte(self):
        value = self.byte()
        return value - 256 if value > 127 else value

    def boolean(self):
        value = self.byte()
        if value > 1:
            raise SpineFormatError(f"Invalid boolean {value} at byte {self.pos - 1}")
        return value == 1

    def short(self):
        self.need(2)
        (value,) = struct.unpack_from(">H", self.data, self.pos)
        self.pos += 2
        return value

    def int(self):
        self.need(4)
        (value,) = struct.unpack_from(">i", self.data, self.pos)
        self.pos += 4
        return value

    def float(self):
        self.need(4)
        (value,) = struct.unpack_from(">f", self.data, self.pos)
        self.pos += 4
        if value != value or value in (float("inf"), float("-inf")):
            raise SpineFormatError(f"Non-finite float at byte {self.pos - 4}")
        return value

    def varint(self, positive=True):
        value = 0
        for shift in (0, 7, 14, 21, 28):
            b = self.byte()
            value |= (b & 0x7F) << shift
            if not b & 0x80:
                break
        value &= 0xFFFFFFFF
        if not positive:
            value = (value >> 1) ^ -(value & 1)
        elif value & 0x80000000:
            value -= 1 << 32
        return value

    def count(self):
        value = self.varint()
        if not 0 <= value <= MAX_COUNT:
            raise SpineFormatError(f"Invalid count {value} at byte {self.pos}")
        return value

    def string(self):
        length = self.varint()
        if length == 0:
            return None
        length -= 1
        self.need(length)
        raw = self.data[self.pos:self.pos + length]
        self.pos += length
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise SpineFormatError(f"Invalid UTF-8 string at byte {self.pos - length}") from error

    def ref(self):
        index = self.varint()
        if index == 0:
            return None
        if not 0 < index <= len(self.strings):
            raise SpineFormatError(f"Invalid shared string index {index}")
        return self.strings[index - 1]

    def color(self):
        return self.int() & 0xFFFFFFFF

    def index(self, items, what):
        value = self.varint()
        if not 0 <= value < len(items):
            raise SpineFormatError(f"Invalid {what} index {value}")
        return value

    def enum(self, names, what):
        value = self.varint()
        if not 0 <= value < len(names):
            raise SpineFormatError(f"Invalid {what} {value}")
        return names[value]

    def constant(self, names, what):
        value = self.byte()
        if value >= len(names):
            raise SpineFormatError(f"Invalid {what} {value}")
        return names[value]


def read_curve(r):
    kind = r.byte()
    if kind == 0:
        return "linear"
    if kind == 1:
        return "stepped"
    if kind == 2:
        return (r.float(), r.float(), r.float(), r.float())
    raise SpineFormatError(f"Invalid curve type {kind}")


def read_vertices(r, count):
    """Return (weighted, values). Weighted values use the JSON flat layout."""
    if not r.boolean():
        return False, [r.float() for _ in range(count * 2)]
    values = []
    for _ in range(count):
        bones = r.count()
        values.append(bones)
        for _ in range(bones):
            values += [r.varint(), r.float(), r.float(), r.float()]
    return True, values


def read_attachment(r, skeleton, slot_index, placeholder, nonessential):
    name = r.ref()
    if name is None:
        name = placeholder
    kind = r.constant(ATTACHMENT_TYPES, "attachment type")
    a = dict(type=kind, name=name)
    if kind == "region":
        a["path"] = r.ref()
        a.update(rotation=r.float(), x=r.float(), y=r.float(), scaleX=r.float(), scaleY=r.float(),
                 width=r.float(), height=r.float(), color=r.color())
    elif kind == "boundingbox":
        count = r.count()
        a["vertexCount"] = count
        a["weighted"], a["vertices"] = read_vertices(r, count)
        a["color"] = r.color() if nonessential else None
    elif kind == "mesh":
        a["path"] = r.ref()
        a["color"] = r.color()
        count = r.count()
        a["uvs"] = [r.float() for _ in range(count * 2)]
        a["triangles"] = [r.short() for _ in range(r.count())]
        a["weighted"], a["vertices"] = read_vertices(r, count)
        a["hull"] = r.varint()
        if nonessential:
            a["edges"] = [r.short() for _ in range(r.count())]
            a["width"], a["height"] = r.float(), r.float()
    elif kind == "linkedmesh":
        a["path"] = r.ref()
        a["color"] = r.color()
        a["skin"] = r.ref()
        a["parent"] = r.ref()
        a["deform"] = r.boolean()
        if nonessential:
            a["width"], a["height"] = r.float(), r.float()
    elif kind == "path":
        a["closed"] = r.boolean()
        a["constantSpeed"] = r.boolean()
        count = r.count()
        a["vertexCount"] = count
        a["weighted"], a["vertices"] = read_vertices(r, count)
        a["lengths"] = [r.float() for _ in range(count // 3)]
        a["color"] = r.color() if nonessential else None
    elif kind == "point":
        a.update(rotation=r.float(), x=r.float(), y=r.float())
        a["color"] = r.color() if nonessential else None
    else:
        a["end"] = skeleton["slots"][r.index(skeleton["slots"], "clipping end slot")]["name"]
        count = r.count()
        a["vertexCount"] = count
        a["weighted"], a["vertices"] = read_vertices(r, count)
        a["color"] = r.color() if nonessential else None
    return a


def read_skin_attachments(r, skeleton, nonessential):
    attachments = {}
    for _ in range(r.count()):
        slot_index = r.index(skeleton["slots"], "skin slot")
        slot = skeleton["slots"][slot_index]["name"]
        entries = attachments.setdefault(slot, {})
        for _ in range(r.count()):
            placeholder = r.ref()
            if placeholder is None:
                raise SpineFormatError("Skin attachment without a name")
            entries[placeholder] = read_attachment(r, skeleton, slot_index, placeholder, nonessential)
    return attachments


def names(items, indices):
    return [items[i]["name"] for i in indices]


def read_skeleton(data):
    r = Reader(data)
    s = dict(hash=r.string(), spine=r.string())
    if not (s["spine"] or "").startswith("3.8"):
        raise SpineFormatError(f"Expected Spine 3.8 binary data, found version {s['spine']!r}")
    s.update(x=r.float(), y=r.float(), width=r.float(), height=r.float())
    nonessential = r.boolean()
    s["nonessential"] = nonessential
    if nonessential:
        s["fps"] = r.float()
        s["images"] = r.string()
        s["audio"] = r.string()
    r.strings = [r.string() for _ in range(r.count())]
    skeleton = dict(skeleton=s, bones=[], slots=[], ik=[], transform=[], path=[], skins=[], events=[], animations=[])

    bones = skeleton["bones"]
    for i in range(r.count()):
        bone = dict(name=r.string(), parent=None)
        if i:
            parent = r.varint()
            if not 0 <= parent < i:
                raise SpineFormatError(f"Invalid parent index {parent} for bone {i}")
            bone["parent"] = bones[parent]["name"]
        bone.update(rotation=r.float(), x=r.float(), y=r.float(), scaleX=r.float(), scaleY=r.float(),
                    shearX=r.float(), shearY=r.float(), length=r.float(),
                    transform=r.enum(TRANSFORM_MODES, "transform mode"), skin=r.boolean())
        bone["color"] = r.color() if nonessential else None
        bones.append(bone)

    for _ in range(r.count()):
        slot = dict(name=r.string())
        slot["bone"] = bones[r.index(bones, "slot bone")]["name"]
        slot["color"] = r.color()
        dark = r.int()
        slot["dark"] = None if dark == -1 else dark & 0xFFFFFF  # RGB in the low 24 bits
        slot["attachment"] = r.ref()
        slot["blend"] = r.enum(BLEND_MODES, "blend mode")
        skeleton["slots"].append(slot)

    for _ in range(r.count()):
        c = dict(name=r.string(), order=r.varint(), skin=r.boolean())
        c["bones"] = names(bones, [r.index(bones, "ik bone") for _ in range(r.count())])
        c["target"] = bones[r.index(bones, "ik target")]["name"]
        c.update(mix=r.float(), softness=r.float(), bendDirection=r.sbyte(), compress=r.boolean(),
                 stretch=r.boolean(), uniform=r.boolean())
        skeleton["ik"].append(c)

    for _ in range(r.count()):
        c = dict(name=r.string(), order=r.varint(), skin=r.boolean())
        c["bones"] = names(bones, [r.index(bones, "transform bone") for _ in range(r.count())])
        c["target"] = bones[r.index(bones, "transform target")]["name"]
        c.update(local=r.boolean(), relative=r.boolean(), rotation=r.float(), x=r.float(), y=r.float(),
                 scaleX=r.float(), scaleY=r.float(), shearY=r.float(), rotateMix=r.float(),
                 translateMix=r.float(), scaleMix=r.float(), shearMix=r.float())
        skeleton["transform"].append(c)

    for _ in range(r.count()):
        c = dict(name=r.string(), order=r.varint(), skin=r.boolean())
        c["bones"] = names(bones, [r.index(bones, "path bone") for _ in range(r.count())])
        c["target"] = skeleton["slots"][r.index(skeleton["slots"], "path target")]["name"]
        c.update(positionMode=r.enum(POSITION_MODES, "position mode"),
                 spacingMode=r.enum(SPACING_MODES, "spacing mode"),
                 rotateMode=r.enum(ROTATE_MODES, "rotate mode"),
                 rotation=r.float(), position=r.float(), spacing=r.float(),
                 rotateMix=r.float(), translateMix=r.float())
        skeleton["path"].append(c)

    default = read_skin_attachments(r, skeleton, nonessential)
    if default:
        skeleton["skins"].append(dict(name="default", bones=[], ik=[], transform=[], path=[], attachments=default))
    for _ in range(r.count()):
        skin = dict(name=r.ref())
        skin["bones"] = names(bones, [r.index(bones, "skin bone") for _ in range(r.count())])
        skin["ik"] = names(skeleton["ik"], [r.index(skeleton["ik"], "skin ik") for _ in range(r.count())])
        skin["transform"] = names(skeleton["transform"],
                                  [r.index(skeleton["transform"], "skin transform") for _ in range(r.count())])
        skin["path"] = names(skeleton["path"], [r.index(skeleton["path"], "skin path") for _ in range(r.count())])
        skin["attachments"] = read_skin_attachments(r, skeleton, nonessential)
        skeleton["skins"].append(skin)

    for _ in range(r.count()):
        e = dict(name=r.ref(), int=r.varint(False), float=r.float(), string=r.string(), audio=r.string())
        if e["audio"] is not None:
            e["volume"], e["balance"] = r.float(), r.float()
        skeleton["events"].append(e)

    for _ in range(r.count()):
        skeleton["animations"].append(read_animation(r, skeleton))
    if r.pos != len(r.data):
        raise SpineFormatError(f"{len(r.data) - r.pos} trailing bytes after animations")
    return skeleton


def read_frames(r, count, values):
    frames = []
    for i in range(count):
        frame = dict(time=r.float())
        frame.update(values())
        frame["curve"] = read_curve(r) if i < count - 1 else "linear"
        frames.append(frame)
    return frames


def read_animation(r, skeleton):
    anim = dict(name=r.string(), slots=[], bones=[], ik=[], transform=[], path=[], deform=[], drawOrder=[], events=[])
    slots, bones = skeleton["slots"], skeleton["bones"]
    for _ in range(r.count()):
        slot = slots[r.index(slots, "timeline slot")]["name"]
        for _ in range(r.count()):
            kind = r.constant(SLOT_TIMELINES, "slot timeline")
            count = r.count()
            if kind == "attachment":
                frames = [dict(time=r.float(), name=r.ref()) for _ in range(count)]
            elif kind == "color":
                frames = read_frames(r, count, lambda: dict(color=r.color()))
            else:
                frames = read_frames(r, count, lambda: dict(light=r.color(), dark=r.color() & 0xFFFFFF))
            anim["slots"].append(dict(slot=slot, type=kind, frames=frames))
    for _ in range(r.count()):
        bone = bones[r.index(bones, "timeline bone")]["name"]
        for _ in range(r.count()):
            kind = r.constant(BONE_TIMELINES, "bone timeline")
            count = r.count()
            if kind == "rotate":
                frames = read_frames(r, count, lambda: dict(angle=r.float()))
            else:
                frames = read_frames(r, count, lambda: dict(x=r.float(), y=r.float()))
            anim["bones"].append(dict(bone=bone, type=kind, frames=frames))
    for _ in range(r.count()):
        name = skeleton["ik"][r.index(skeleton["ik"], "ik timeline")]["name"]
        frames = read_frames(r, r.count(), lambda: dict(mix=r.float(), softness=r.float(), bendDirection=r.sbyte(),
                                                         compress=r.boolean(), stretch=r.boolean()))
        anim["ik"].append(dict(constraint=name, frames=frames))
    for _ in range(r.count()):
        name = skeleton["transform"][r.index(skeleton["transform"], "transform timeline")]["name"]
        frames = read_frames(r, r.count(), lambda: dict(rotateMix=r.float(), translateMix=r.float(),
                                                         scaleMix=r.float(), shearMix=r.float()))
        anim["transform"].append(dict(constraint=name, frames=frames))
    for _ in range(r.count()):
        name = skeleton["path"][r.index(skeleton["path"], "path timeline")]["name"]
        for _ in range(r.count()):
            kind = r.constant(PATH_TIMELINES, "path timeline")
            count = r.count()
            if kind == "mix":
                frames = read_frames(r, count, lambda: dict(rotateMix=r.float(), translateMix=r.float()))
            else:
                frames = read_frames(r, count, lambda: {kind: r.float()})
            anim["path"].append(dict(constraint=name, type=kind, frames=frames))
    for _ in range(r.count()):
        skin = skeleton["skins"][r.index(skeleton["skins"], "deform skin")]["name"]
        for _ in range(r.count()):
            slot = slots[r.index(slots, "deform slot")]["name"]
            for _ in range(r.count()):
                attachment = r.ref()

                def vertices():
                    end = r.count()
                    if end == 0:
                        return dict(offset=0, vertices=[])
                    start = r.count()
                    return dict(offset=start, vertices=[r.float() for _ in range(end)])

                frames = read_frames(r, r.count(), vertices)
                anim["deform"].append(dict(skin=skin, slot=slot, attachment=attachment, frames=frames))
    for _ in range(r.count()):
        frame = dict(time=r.float(), offsets=[])
        for _ in range(r.count()):
            frame["offsets"].append(dict(slot=slots[r.index(slots, "draw order slot")]["name"], offset=r.varint()))
        anim["drawOrder"].append(frame)
    events = skeleton["events"]
    for _ in range(r.count()):
        time = r.float()
        event = events[r.index(events, "event")]
        frame = dict(time=time, name=event["name"], int=r.varint(False), float=r.float())
        frame["string"] = r.string() if r.boolean() else event["string"]
        if event["audio"] is not None:
            frame["volume"], frame["balance"] = r.float(), r.float()
        anim["events"].append(frame)
    return anim
