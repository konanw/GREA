"""Write small synthetic Spine 3.8 binary skeletons for tests.

The layout follows Esoteric Software's public binary format page (3.8 revision);
the input dictionary uses the same shape ``spine_binary38.read_skeleton`` returns.
"""
import struct

from grea.recovery.assets.spine_format.binary38 import (ATTACHMENT_TYPES, BLEND_MODES, BONE_TIMELINES, PATH_TIMELINES,
                                                 POSITION_MODES, ROTATE_MODES, SLOT_TIMELINES, SPACING_MODES,
                                                 TRANSFORM_MODES)


class Writer:
    def __init__(self):
        self.out = bytearray()
        self.strings = []

    def byte(self, v):
        self.out.append(v & 0xFF)

    def boolean(self, v):
        self.byte(1 if v else 0)

    def short(self, v):
        self.out += struct.pack(">H", v)

    def int(self, v):
        self.out += struct.pack(">I", v & 0xFFFFFFFF)

    def float(self, v):
        self.out += struct.pack(">f", v)

    def varint(self, v, positive=True):
        if not positive:
            v = (v << 1) ^ (v >> 31)
        v &= 0xFFFFFFFF
        while True:
            b = v & 0x7F
            v >>= 7
            if v:
                self.byte(b | 0x80)
            else:
                self.byte(b)
                return

    def string(self, s):
        if s is None:
            self.varint(0)
            return
        raw = s.encode("utf-8")
        self.varint(len(raw) + 1)
        self.out += raw

    def ref(self, s):
        if s is None:
            self.varint(0)
            return
        if s not in self.strings:
            self.strings.append(s)
        self.varint(self.strings.index(s) + 1)


def index(items, name):
    return [x["name"] for x in items].index(name)


def curve(w, c):
    if c == "linear":
        w.byte(0)
    elif c == "stepped":
        w.byte(1)
    else:
        w.byte(2)
        for v in c:
            w.float(v)


def vertices(w, a):
    w.boolean(a["weighted"])
    if not a["weighted"]:
        for v in a["vertices"]:
            w.float(v)
        return
    v, i = a["vertices"], 0
    while i < len(v):
        n = int(v[i])
        w.varint(n)
        i += 1
        for _ in range(n):
            w.varint(int(v[i]))
            w.float(v[i + 1])
            w.float(v[i + 2])
            w.float(v[i + 3])
            i += 4


def attachment(w, s, key, a, nonessential):
    w.ref(key)
    w.ref(None if a["name"] == key else a["name"])
    w.byte(ATTACHMENT_TYPES.index(a["type"]))
    kind = a["type"]
    if kind == "region":
        w.ref(a["path"])
        for k in ("rotation", "x", "y", "scaleX", "scaleY", "width", "height"):
            w.float(a[k])
        w.int(a["color"])
    elif kind in ("boundingbox", "clipping"):
        if kind == "clipping":
            w.varint(index(s["slots"], a["end"]))
        w.varint(a["vertexCount"])
        vertices(w, a)
        if nonessential:
            w.int(a["color"])
    elif kind == "mesh":
        w.ref(a["path"])
        w.int(a["color"])
        w.varint(len(a["uvs"]) // 2)
        for v in a["uvs"]:
            w.float(v)
        w.varint(len(a["triangles"]))
        for t in a["triangles"]:
            w.short(t)
        vertices(w, a)
        w.varint(a["hull"])
        if nonessential:
            w.varint(len(a["edges"]))
            for e in a["edges"]:
                w.short(e)
            w.float(a["width"])
            w.float(a["height"])
    elif kind == "linkedmesh":
        w.ref(a["path"])
        w.int(a["color"])
        w.ref(a["skin"])
        w.ref(a["parent"])
        w.boolean(a["deform"])
        if nonessential:
            w.float(a["width"])
            w.float(a["height"])
    elif kind == "path":
        w.boolean(a["closed"])
        w.boolean(a["constantSpeed"])
        w.varint(a["vertexCount"])
        vertices(w, a)
        for v in a["lengths"]:
            w.float(v)
        if nonessential:
            w.int(a["color"])
    elif kind == "point":
        for k in ("rotation", "x", "y"):
            w.float(a[k])
        if nonessential:
            w.int(a["color"])


def skin_attachments(w, s, attachments, nonessential):
    w.varint(len(attachments))
    for slot, entries in attachments.items():
        w.varint(index(s["slots"], slot))
        w.varint(len(entries))
        for key, a in entries.items():
            attachment(w, s, key, a, nonessential)


def frames(w, items, values):
    w.varint(len(items))
    for i, f in enumerate(items):
        w.float(f["time"])
        values(f)
        if i < len(items) - 1:
            curve(w, f["curve"])


def animation(w, s, a):
    w.string(a["name"])
    by_slot = {}
    for t in a["slots"]:
        by_slot.setdefault(t["slot"], []).append(t)
    w.varint(len(by_slot))
    for slot, timelines in by_slot.items():
        w.varint(index(s["slots"], slot))
        w.varint(len(timelines))
        for t in timelines:
            w.byte(SLOT_TIMELINES.index(t["type"]))
            if t["type"] == "attachment":
                w.varint(len(t["frames"]))
                for f in t["frames"]:
                    w.float(f["time"])
                    w.ref(f["name"])
            elif t["type"] == "color":
                frames(w, t["frames"], lambda f: w.int(f["color"]))
            else:
                frames(w, t["frames"], lambda f: (w.int(f["light"]), w.int(f["dark"])))
    by_bone = {}
    for t in a["bones"]:
        by_bone.setdefault(t["bone"], []).append(t)
    w.varint(len(by_bone))
    for bone, timelines in by_bone.items():
        w.varint(index(s["bones"], bone))
        w.varint(len(timelines))
        for t in timelines:
            w.byte(BONE_TIMELINES.index(t["type"]))
            if t["type"] == "rotate":
                frames(w, t["frames"], lambda f: w.float(f["angle"]))
            else:
                frames(w, t["frames"], lambda f: (w.float(f["x"]), w.float(f["y"])))
    w.varint(len(a["ik"]))
    for t in a["ik"]:
        w.varint(index(s["ik"], t["constraint"]))
        frames(w, t["frames"], lambda f: (w.float(f["mix"]), w.float(f["softness"]), w.byte(f["bendDirection"]),
                                          w.boolean(f["compress"]), w.boolean(f["stretch"])))
    w.varint(len(a["transform"]))
    for t in a["transform"]:
        w.varint(index(s["transform"], t["constraint"]))
        frames(w, t["frames"], lambda f: [w.float(f[k]) for k in ("rotateMix", "translateMix", "scaleMix",
                                                                   "shearMix")])
    by_path = {}
    for t in a["path"]:
        by_path.setdefault(t["constraint"], []).append(t)
    w.varint(len(by_path))
    for name, timelines in by_path.items():
        w.varint(index(s["path"], name))
        w.varint(len(timelines))
        for t in timelines:
            w.byte(PATH_TIMELINES.index(t["type"]))
            if t["type"] == "mix":
                frames(w, t["frames"], lambda f: (w.float(f["rotateMix"]), w.float(f["translateMix"])))
            else:
                frames(w, t["frames"], lambda f, k=t["type"]: w.float(f[k]))
    by_skin = {}
    for t in a["deform"]:
        by_skin.setdefault(t["skin"], {}).setdefault(t["slot"], []).append(t)
    w.varint(len(by_skin))
    for skin, slots in by_skin.items():
        w.varint(index(s["skins"], skin))
        w.varint(len(slots))
        for slot, timelines in slots.items():
            w.varint(index(s["slots"], slot))
            w.varint(len(timelines))
            for t in timelines:
                w.ref(t["attachment"])

                def deform(f):
                    w.varint(len(f["vertices"]))
                    if f["vertices"]:
                        w.varint(f["offset"])
                        for v in f["vertices"]:
                            w.float(v)

                frames(w, t["frames"], deform)
    w.varint(len(a["drawOrder"]))
    for f in a["drawOrder"]:
        w.float(f["time"])
        w.varint(len(f["offsets"]))
        for o in f["offsets"]:
            w.varint(index(s["slots"], o["slot"]))
            w.varint(o["offset"])
    w.varint(len(a["events"]))
    events = {e["name"]: e for e in s["events"]}
    for f in a["events"]:
        w.float(f["time"])
        w.varint(index(s["events"], f["name"]))
        w.varint(f["int"], False)
        w.float(f["float"])
        w.boolean(f["string"] != events[f["name"]]["string"])
        if f["string"] != events[f["name"]]["string"]:
            w.string(f["string"])
        if events[f["name"]]["audio"] is not None:
            w.float(f["volume"])
            w.float(f["balance"])


def build(s):
    """Encode a skeleton dictionary; shared strings are collected in a first pass."""
    body = Writer()
    ne = s["skeleton"]["nonessential"]
    for b in s["bones"]:
        body.string(b["name"])
        if b["parent"] is not None:
            body.varint(index(s["bones"], b["parent"]))
        for k in ("rotation", "x", "y", "scaleX", "scaleY", "shearX", "shearY", "length"):
            body.float(b[k])
        body.varint(TRANSFORM_MODES.index(b["transform"]))
        body.boolean(b["skin"])
        if ne:
            body.int(b["color"])
    bones_part = bytes(body.out)
    parts = [("bones", len(s["bones"]), bones_part)]

    def section(items, write):
        w = Writer()
        w.strings = body.strings
        for item in items:
            write(w, item)
        return bytes(w.out)

    def slot(w, x):
        w.string(x["name"])
        w.varint(index(s["bones"], x["bone"]))
        w.int(x["color"])
        w.int(-1 if x["dark"] is None else x["dark"])
        w.ref(x["attachment"])
        w.varint(BLEND_MODES.index(x["blend"]))

    def ik(w, c):
        w.string(c["name"]), w.varint(c["order"]), w.boolean(c["skin"])
        w.varint(len(c["bones"]))
        for b in c["bones"]:
            w.varint(index(s["bones"], b))
        w.varint(index(s["bones"], c["target"]))
        w.float(c["mix"]), w.float(c["softness"]), w.byte(c["bendDirection"])
        w.boolean(c["compress"]), w.boolean(c["stretch"]), w.boolean(c["uniform"])

    def transform(w, c):
        w.string(c["name"]), w.varint(c["order"]), w.boolean(c["skin"])
        w.varint(len(c["bones"]))
        for b in c["bones"]:
            w.varint(index(s["bones"], b))
        w.varint(index(s["bones"], c["target"]))
        w.boolean(c["local"]), w.boolean(c["relative"])
        for k in ("rotation", "x", "y", "scaleX", "scaleY", "shearY", "rotateMix", "translateMix", "scaleMix",
                  "shearMix"):
            w.float(c[k])

    def path(w, c):
        w.string(c["name"]), w.varint(c["order"]), w.boolean(c["skin"])
        w.varint(len(c["bones"]))
        for b in c["bones"]:
            w.varint(index(s["bones"], b))
        w.varint(index(s["slots"], c["target"]))
        w.varint(POSITION_MODES.index(c["positionMode"]))
        w.varint(SPACING_MODES.index(c["spacingMode"]))
        w.varint(ROTATE_MODES.index(c["rotateMode"]))
        for k in ("rotation", "position", "spacing", "rotateMix", "translateMix"):
            w.float(c[k])

    rest = Writer()
    rest.strings = body.strings
    for name, write in (("slots", slot), ("ik", ik), ("transform", transform), ("path", path)):
        rest.varint(len(s[name]))
        for item in s[name]:
            write(rest, item)
    skins = list(s["skins"])
    default = skins.pop(0) if skins and skins[0]["name"] == "default" else None
    if default is None:
        rest.varint(0)
    else:
        skin_attachments(rest, s, default["attachments"], ne)
    rest.varint(len(skins))
    for skin in skins:
        rest.ref(skin["name"])
        for key, items in (("bones", s["bones"]), ("ik", s["ik"]), ("transform", s["transform"]),
                           ("path", s["path"])):
            rest.varint(len(skin[key]))
            for name in skin[key]:
                rest.varint(index(items, name))
        skin_attachments(rest, s, skin["attachments"], ne)
    rest.varint(len(s["events"]))
    for e in s["events"]:
        rest.ref(e["name"])
        rest.varint(e["int"], False)
        rest.float(e["float"])
        rest.string(e["string"])
        rest.string(e["audio"])
        if e["audio"] is not None:
            rest.float(e["volume"])
            rest.float(e["balance"])
    rest.varint(len(s["animations"]))
    for a in s["animations"]:
        animation(rest, s, a)

    head = Writer()
    k = s["skeleton"]
    head.string(k["hash"]), head.string(k["spine"])
    for key in ("x", "y", "width", "height"):
        head.float(k[key])
    head.boolean(ne)
    if ne:
        head.float(k["fps"]), head.string(k["images"]), head.string(k["audio"])
    head.varint(len(body.strings))
    for text in body.strings:
        head.string(text)
    head.varint(len(s["bones"]))
    return bytes(head.out) + parts[0][2] + bytes(rest.out)
