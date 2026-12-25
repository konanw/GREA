"""Write small made-up Spine 3.6, 4.1 and 4.2 binary skeletons for tests, from the JSON document of the same version.

The layout follows Esoteric Software's public binary format pages. ``document(version)`` holds every kind of attachment, constraint and
timeline of a version; ``build(document)`` gives the bytes. 3.8 has its own writer in ``spine38_builder``.
"""

import struct

from tests.features.asset.spine38_builder import Writer

ATTACHMENTS = ("region", "boundingbox", "mesh", "linkedmesh", "path", "point", "clipping")
INHERIT = ("normal", "onlyTranslation", "noRotationOrReflection", "noScale", "noScaleOrReflection")
BLENDS, POSITIONS, SPACINGS, ROTATES = ("normal", "additive", "multiply", "screen"), ("fixed", "percent"), ("length", "fixed", "percent", "proportional"), ("tangent", "chain", "chainScale")
SEQUENCES = ("hold", "once", "loop", "pingpong", "onceReverse", "loopReverse", "pingpongReverse")
BONE_KINDS = ("rotate", "translate", "translatex", "translatey", "scale", "scalex", "scaley", "shear", "shearx", "sheary")
GLOBALS = ("inertiaGlobal", "strengthGlobal", "dampingGlobal", "massGlobal", "windGlobal", "gravityGlobal", "mixGlobal")
WHITE = "ffffffff"


def document(version):
    first = old = version == "3.6"
    new = version == "4.2"
    inherit = "inherit" if new else "transform"
    head = dict(hash="abc" if old else "0102030405060708", spine=version + ".17", width=120, height=80.5, fps=30, images="./图/")
    if not first:
        head.update(x=-60, y=-1.25, audio="./audio/")
    if new:
        head["referenceScale"] = 100
    bones = [dict(name="root"), {"name": "臂", "parent": "root", "rotation": 30.5, "x": 10, "y": -4.25, "scaleX": 0.1, "length": 20, inherit: "noScale", "color": "ff0000ff"},
             dict(name="手", parent="臂", x=20, shearX=5, shearY=-3)]
    slots = [dict(name="body", bone="root", attachment="body", blend="additive"), dict(name="arm", bone="臂", color="80ff80ff", dark="102030", attachment="arm"), dict(name="edge", bone="root")]
    ik = dict(name="reach", order=0, bones=["臂", "手"], target="root", mix=0.75, bendPositive=False)
    mixes = dict(rotateMix=0.5, translateMix=1, scaleMix=0, shearMix=0.25) if old else dict(mixRotate=0.5, mixX=1, mixY=0.3, mixScaleX=0, mixScaleY=0.2, mixShearY=1)
    along = dict(rotateMix=0.5, translateMix=0.25) if old else dict(mixRotate=0.5, mixX=0.25, mixY=1)
    transform = dict(name="follow", order=1, bones=["手"], target="root", local=True, rotation=12.5, x=3, shearY=4, **mixes)
    path = dict(name="along", order=2, bones=["手"], target="edge", positionMode="percent", spacingMode="fixed", rotateMode="chainScale", rotation=90, position=0.25, spacing=12, **along)
    if not first:
        ik.update(softness=3.5, compress=True, stretch=True, uniform=True)
        transform["skin"] = path["skin"] = True
    more = {} if first else dict(sequence=dict(count=3, start=1, digits=2, setup=1))
    mesh = dict(type="mesh", path="sheet/arm", color="ffffff80", uvs=[0, 0, 1, 0, 1, 1, 0, 1], triangles=[0, 1, 2, 2, 3, 0], vertices=[2, 1, 1.5, 2, 0.75, 2, 0, 1, 0.25, 1, 1, 10, 0, 1, 1, 1, 10, 10, 1, 1, 1, 0, 10, 1],
                hull=4, edges=[0, 2, 2, 4, 4, 6, 6, 0], width=10, height=10)
    default = {
        "body": {"body": dict(path="sheet/body", rotation=45, x=1.5, scaleX=0.5, width=64, height=32, **more), "平": dict(color="ff00ff80", width=8, height=8)},
        "arm": {"arm": mesh, "spot": dict(type="point", rotation=45, x=4, y=2, color="f1f100ff")},
        "edge": {"edge": dict(type="path", closed=True, constantSpeed=True, vertexCount=3, vertices=[0, 0, 5, 5, 10, 0], lengths=[14.142136], color="ff7f00ff"),
                 "clip": dict(type="clipping", end="arm", vertexCount=3, vertices=[0, 0, 9, 0, 0, 9], color="ce3a3aff"), "all": dict(type="clipping", vertexCount=3, vertices=[0, 0, 9, 0, 0, 9], color="ce3a3aff"),
                 "hit": dict(type="boundingbox", vertexCount=3, vertices=[0, 0, 10, 0, 5, 8], color="60f000ff")}}
    linked = dict(type="linkedmesh", path="sheet/arm", skin="default", parent="arm", width=10, height=10, **{"deform" if old else "timelines": False})
    skins = [dict(name="default", attachments=default), dict(name="other", attachments={"arm": {"arm": linked}})]
    if not first:
        skins[1].update(bones=["手"], ik=["reach"], transform=["follow"], path=["along"])
    curve = lambda channels: [0.25, 0.1, 0.75, 1] * (1 if old else channels)
    keys = lambda channels, *values: [dict(values[0], time=0, curve=curve(channels)), dict(values[1], time=0.5, curve="stepped"), dict(values[2], time=1), dict(values[0], time=1.5)]
    angle = "angle" if old else "value"
    move = dict(bones={"臂": {"rotate": keys(1, {angle: 10}, {angle: -5.5}, {angle: 0}), "translate": keys(2, dict(x=1, y=2), dict(x=3, y=4.5), dict(x=0, y=0)), "scale": [dict(time=0, x=1, y=2)],
                              "shear": [dict(time=0, x=1, y=2)]}},
                ik=dict(reach=keys(2, *(dict(mix=mix, bendPositive=bend, **({} if first else dict(softness=soft, compress=bend, stretch=not bend))) for mix, soft, bend in ((1, 0, True), (0.5, 2.5, False), (0, 0, True))))),
                transform=dict(follow=keys(len(mixes), mixes, dict.fromkeys(mixes, 0.5), dict.fromkeys(mixes, 0))),
                path=dict(along=dict(position=keys(1, *({("position" if old else "value"): value} for value in (1, 0.5, 0))), spacing=[{"time": 0, "spacing" if old else "value": 3}], mix=keys(len(along), along, along, along))),
                drawOrder=[dict(time=0.5, offsets=[dict(slot="edge", offset=-2)]), dict(time=1, offsets=[])], events=[dict(time=0.25, name="step"), dict(time=0.5, name="step", int=-7, float=1.5, string="右")])
    pose = [dict(time=0, offset=2, vertices=[1, 2.5], curve=curve(1)), dict(time=0.5, curve="stepped"), dict(time=1, offset=0, vertices=[3])]
    swap = [dict(time=0, name="平"), dict(time=0.5, name=None)]
    if old:
        move["slots"] = dict(body=dict(attachment=swap, color=keys(4, dict(color=WHITE), dict(color="ff000080"), dict(color="00ff00ff"))), arm=dict(twoColor=[dict(time=0, light="336699ff", dark="112233")]))
        move["deform"] = dict(default=dict(arm=dict(arm=pose)))
        events = dict(step=dict(int=3, float=0.5, string="左"))
    else:
        move["slots"] = dict(body=dict(attachment=swap, rgba=keys(4, dict(color=WHITE), dict(color="ff000080"), dict(color="00ff00ff")), alpha=[dict(time=0, value=0.502)], rgb=[dict(time=0, color="102030")]),
                             arm=dict(rgba2=keys(7, *[dict(light=WHITE, dark="112233")] * 3), rgb2=[dict(time=0, light="336699", dark="112233")]))
        move["attachments"] = dict(default=dict(arm=dict(arm=dict(deform=pose)), body=dict(body=dict(sequence=[dict(time=0.25, mode="pingpong", index=2, delay=0.0625)]))))
        move["bones"]["手"] = dict(translatex=[dict(time=0, value=1)], sheary=[dict(time=0, value=2)])
        events = dict(step=dict(int=3, float=0.5, string="左"), sound=dict(audio="hit.ogg", volume=0.75, balance=-0.25))
        move["events"].append(dict(time=1, name="sound", volume=0.5, balance=1))
    made = dict(skeleton=head, bones=bones, slots=slots, ik=[ik], transform=[transform], path=[path], skins=skins, events=events, animations=dict(move=move, 空={}))
    if new:
        made["physics"] = [dict(name="sway", order=3, bone="手", skin=True, x=1, rotate=0.5, limit=300, fps=60, inertia=0.5, strength=100, damping=0.75, mass=4, wind=1, gravity=-2, windGlobal=True, mix=0.5)]
        skins[1]["physics"], bones[2]["visible"], slots[2]["visible"], skins[1]["color"] = ["sway"], False, False, "01020304"
        move["bones"]["手"]["inherit"] = [dict(time=0, inherit="noScale")]
        move["physics"] = {"sway": dict(strength=[dict(time=0, value=5)], reset=[dict(time=1)]), "": dict(mix=[dict(time=0, value=1)])}
    if first:
        made["skins"] = {skin["name"]: skin["attachments"] for skin in skins}
    return made


class Builder(Writer):
    def __init__(self, made, strings=()):
        super().__init__()
        version = made["skeleton"]["spine"][:3]
        self.made, self.strings = made, list(strings)
        self.first = self.old = version == "3.6"
        self.new = version == "4.2"
        self.name = self.string if self.first else self.ref
        self.skins = [dict(name=name, attachments=attachments) for name, attachments in made["skins"].items()] if self.first else made["skins"]

    def floats(self, *values):
        for value in values:
            self.float(value)

    def hex(self, text):
        self.out += bytes.fromhex(text)

    def at(self, kind, name):
        self.varint([entry["name"] for entry in (self.skins if kind == "skins" else self.made[kind])].index(name))

    def many(self, items, write):
        self.varint(len(items))
        for item in items:
            write(item)

    # Setup

    def bone(self, value):
        self.string(value["name"])
        if value is not self.made["bones"][0]:
            self.at("bones", value["parent"])
        self.floats(*(value.get(name, 1 if "scale" in name else 0) for name in ("rotation", "x", "y", "scaleX", "scaleY", "shearX", "shearY", "length")))
        self.varint(INHERIT.index(value.get("inherit") or value.get("transform", "normal")))
        if not self.first:
            self.boolean(value.get("skin", False))
        self.hex(value.get("color", "9b9b9bff"))
        if self.new:
            self.string(value.get("icon"))
            self.boolean(value.get("visible", True))

    def slot(self, value):
        self.string(value["name"])
        self.at("bones", value["bone"])
        self.hex(value.get("color", WHITE))
        self.hex("00" + value["dark"] if "dark" in value else "ffffffff")
        self.name(value.get("attachment"))
        self.varint(BLENDS.index(value.get("blend", "normal")))
        if self.new:
            self.boolean(value.get("visible", True))

    def boned(self, value, target):
        self.many(value["bones"], lambda name: self.at("bones", name))
        self.at(target, value["target"])

    def ik(self, value):
        self.string(value["name"])
        self.varint(value["order"])
        flag = lambda name, normal=False: value.get(name, normal)
        if self.new:
            self.boned(value, "bones")
            self.byte(flag("skin") | flag("bendPositive", True) << 1 | flag("compress") << 2 | flag("stretch") << 3 | flag("uniform") << 4 | 32 | 64 | 128)
            return self.floats(value["mix"], value["softness"])
        if not self.first:
            self.boolean(flag("skin"))
        self.boned(value, "bones")
        self.float(value["mix"])
        if not self.first:
            self.float(value["softness"])
        self.byte(1 if flag("bendPositive", True) else -1)
        if not self.first:
            for name in ("compress", "stretch", "uniform"):
                self.boolean(flag(name))

    def transform(self, value):
        self.string(value["name"])
        self.varint(value["order"])
        offsets, mixes = ("rotation", "x", "y", "scaleX", "scaleY", "shearY"), [name for name in value if "mix" in name.lower()]
        if self.new:
            self.boned(value, "bones")
            self.byte(value.get("skin", False) | value.get("local", False) << 1 | value.get("relative", False) << 2 | sum((name in value) << 3 + number for number, name in enumerate(offsets[:5])))
            self.floats(*(value[name] for name in offsets[:5] if name in value))
            self.byte(("shearY" in value) | sum(bool(value[name]) << 1 + number for number, name in enumerate(mixes)))
            return self.floats(*([value["shearY"]] if "shearY" in value else []), *(value[name] for name in mixes if value[name]))
        if not self.first:
            self.boolean(value.get("skin", False))
        self.boned(value, "bones")
        self.boolean(value.get("local", False))
        self.boolean(value.get("relative", False))
        self.floats(*(value.get(name, 0) for name in (*offsets, *mixes)))

    def path(self, value):
        self.string(value["name"])
        self.varint(value["order"])
        if not self.first:
            self.boolean(value.get("skin", False))
        self.boned(value, "slots")
        modes = POSITIONS.index(value["positionMode"]), SPACINGS.index(value["spacingMode"]), ROTATES.index(value["rotateMode"])
        if self.new:
            self.byte(modes[0] | modes[1] << 1 | modes[2] << 3 | 128)
        else:
            for mode in modes:
                self.varint(mode)
        self.floats(value["rotation"], value["position"], value["spacing"], *(value[name] for name in value if "mix" in name.lower()))

    def physics(self, value):
        self.string(value["name"])
        self.varint(value["order"])
        self.at("bones", value["bone"])
        parts = ("x", "y", "rotate", "scaleX", "shearX")
        self.byte(value.get("skin", False) | sum((name in value) << 1 + number for number, name in enumerate(parts)) | 64 | 128)
        self.floats(*(value[name] for name in parts if name in value), value["limit"])
        self.byte(value["fps"])
        self.floats(value["inertia"], value["strength"], value["damping"], 1 / value["mass"], value["wind"], value["gravity"])
        self.byte(sum(value.get(name, False) << number for number, name in enumerate(GLOBALS)) | 128)
        self.float(value["mix"])

    # Skins

    def attachments(self, slots):
        self.varint(len(slots))
        for slot, entries in slots.items():
            self.at("slots", slot)
            self.varint(len(entries))
            for key, value in entries.items():
                self.name(key)
                (self.flagged if self.new else self.attachment)(value)

    def points(self, value, count, told=False):
        vertices, weighted = value["vertices"], len(value["vertices"]) != count * 2
        if not told:
            self.boolean(weighted)
        if not weighted:
            return self.floats(*vertices)
        at = 0
        for _ in range(count):
            bones = vertices[at]
            self.varint(bones)
            for part in range(at + 1, at + 1 + bones * 4, 4):
                self.varint(vertices[part])
                self.floats(*vertices[part + 1:part + 4])
            at += 1 + bones * 4

    def series(self, value):
        for name in ("count", "start", "digits", "setup"):
            self.varint(value[name])

    def place(self, value):
        self.floats(value.get("x", 0), value.get("y", 0), value.get("scaleX", 1), value.get("scaleY", 1), value["width"], value["height"])

    def attachment(self, value):
        kind = value.get("type", "region")
        self.name(value.get("name"))
        self.byte(ATTACHMENTS.index(kind))
        series = lambda: None if self.old else (self.boolean("sequence" in value), "sequence" in value and self.series(value["sequence"]))
        if kind in ("region", "mesh", "linkedmesh"):
            self.name(value.get("path"))
        if kind == "region":
            self.float(value.get("rotation", 0))
            self.place(value)
            self.hex(value.get("color", WHITE))
            series()
        elif kind == "mesh":
            count = len(value["uvs"]) // 2
            self.hex(value.get("color", WHITE))
            self.varint(count)
            self.floats(*value["uvs"])
            self.many(value["triangles"], self.short)
            self.points(value, count)
            self.varint(value["hull"])
            series()
            self.many(value["edges"], self.short)
            self.floats(value["width"], value["height"])
        elif kind == "linkedmesh":
            self.hex(value.get("color", WHITE))
            self.name(value["skin"])
            self.name(value["parent"])
            self.boolean(value.get("deform", value.get("timelines", True)))
            series()
            self.floats(value["width"], value["height"])
        else:
            self.shape(kind, value)

    def shape(self, kind, value, told=False):
        if kind == "point":
            self.floats(value["rotation"], value["x"], value["y"])
        else:
            if kind == "path" and not told:
                self.boolean(value["closed"])
                self.boolean(value["constantSpeed"])
            if kind == "clipping":
                self.at("slots", value["end"]) if "end" in value else self.varint(-1)
            self.varint(value["vertexCount"])
            self.points(value, value["vertexCount"], told)
            self.floats(*value.get("lengths", ()))
        self.hex(value["color"])

    def flagged(self, value):
        """An attachment of 4.2: a byte says which parts follow."""
        kind = value.get("type", "region")
        drawn = kind in ("region", "mesh", "linkedmesh")
        bits = ATTACHMENTS.index(kind) | ("name" in value) << 3
        if drawn:
            bits |= ("path" in value) << 4 | ("color" in value) << 5 | ("sequence" in value) << 6
            bits |= (True if kind == "region" else len(value["vertices"]) != len(value["uvs"]) if kind == "mesh" else value.get("timelines", True)) << 7
        elif kind == "path":
            bits |= value["closed"] << 4 | value["constantSpeed"] << 5
        self.byte(bits)
        if "name" in value:
            self.ref(value["name"])
        if not drawn:
            return self.shape(kind, value, True)
        if "path" in value:
            self.ref(value["path"])
        if "color" in value:
            self.hex(value["color"])
        if "sequence" in value:
            self.series(value["sequence"])
        if kind == "region":
            self.float(value.get("rotation", 0))
            self.place(value)
        elif kind == "mesh":
            count = len(value["uvs"]) // 2
            self.varint(value["hull"])
            self.varint(count)
            self.points(value, count, True)
            self.floats(*value["uvs"])
            for corner in value["triangles"]:
                self.varint(corner)
            self.many(value["edges"], self.varint)
            self.floats(value["width"], value["height"])
        else:
            self.at("skins", value["skin"])
            self.ref(value["parent"])
            self.floats(value["width"], value["height"])

    def skin(self, value):
        self.string(value["name"]) if self.first or self.new else self.ref(value["name"])
        if self.new:
            self.hex(value["color"])
        if not self.first:
            for kind in ("bones", "ik", "transform", "path", *(["physics"] if self.new else [])):
                self.many(value.get(kind, []), lambda name, kind=kind: self.at(kind, name))
        self.attachments(value["attachments"])

    def event(self, name, value):
        self.string(name) if self.first or self.new else self.ref(name)
        self.varint(value.get("int", 0), False)
        self.float(value.get("float", 0))
        self.string(value.get("string", ""))
        if not self.first:
            self.string(value.get("audio"))
            if "audio" in value:
                self.floats(value["volume"], value["balance"])

    # Animations

    def curve(self, frame):
        curve = frame.get("curve")
        self.byte(0 if curve is None else 1 if curve == "stepped" else 2)
        if isinstance(curve, list):
            self.floats(*curve)

    def keys(self, frames, write):
        self.varint(len(frames))
        if not self.old:
            self.varint(sum(isinstance(frame.get("curve"), list) for frame in frames))
        for number, frame in enumerate(frames):
            self.float(frame["time"])
            write(frame)
            if self.old and number < len(frames) - 1:
                self.curve(frame)
            elif not self.old and number:
                self.curve(frames[number - 1])

    def plain(self, frames):
        self.keys(frames, lambda frame: self.floats(*(value for name, value in frame.items() if name not in ("time", "curve"))))

    def owned(self, kind, table, write):
        self.varint(len(table))
        for name, value in table.items():
            self.at(kind, name)
            write(value)

    def timelines(self, kinds, write):
        def run(table):
            self.varint(len(table))
            for name, frames in table.items():
                self.byte(kinds[name])
                write(name, frames)
        return run

    def slot_keys(self, name, frames):
        if name == "attachment":
            return self.many(frames, lambda frame: (self.float(frame["time"]), self.name(frame["name"])))
        colours = lambda frame: [self.byte(round(value * 255)) if field == "value" else self.hex("00" * (self.old and field == "dark") + value) for field, value in frame.items() if field not in ("time", "curve")]
        return self.keys(frames, colours)

    def bone_keys(self, name, frames):
        if name == "inherit":
            return self.many(frames, lambda frame: (self.float(frame["time"]), self.byte(INHERIT.index(frame["inherit"]))))
        return self.plain(frames)

    def ik_keys(self, frames):
        if self.old:
            return self.keys(frames, lambda frame: (self.float(frame["mix"]), self.bend(frame)))
        self.varint(len(frames))
        self.varint(1)
        return self.ik_flagged(frames) if self.new else self.ik_later(frames)

    def bend(self, frame):
        self.byte(1 if frame["bendPositive"] else -1)
        if not self.first:
            self.boolean(frame["compress"])
            self.boolean(frame["stretch"])

    def ik_later(self, frames):
        """4.1 writes the time and the values of the next key before the curve, but its bend after it."""
        self.floats(frames[0]["time"], frames[0]["mix"], frames[0]["softness"])
        for number, frame in enumerate(frames):
            self.bend(frame)
            if number < len(frames) - 1:
                following = frames[number + 1]
                self.floats(following["time"], following["mix"], following["softness"])
                self.curve(frame)

    def ik_flagged(self, frames):
        """The bits of a key tell about its own bend and about the curve that leads to it."""
        for number, frame in enumerate(frames):
            curve = frames[number - 1].get("curve") if number else None
            self.byte(1 | 2 | 4 | frame["bendPositive"] << 3 | frame["compress"] << 4 | frame["stretch"] << 5 | (curve == "stepped") << 6 | isinstance(curve, list) << 7)
            self.floats(frame["time"], frame["mix"], frame["softness"], *(curve if isinstance(curve, list) else ()))

    def deform(self, frame):
        self.varint(len(frame.get("vertices", ())))
        if frame.get("vertices"):
            self.varint(frame["offset"])
            self.floats(*frame["vertices"])

    def deforms(self, skins):
        def attachment(name, value):
            self.name(name)
            if self.old:
                return self.keys(value, self.deform)
            (kind, frames), = value.items()
            self.byte(("deform", "sequence").index(kind))
            self.varint(len(frames))
            if kind == "sequence":
                return [(self.float(frame["time"]), self.int(SEQUENCES.index(frame["mode"]) | frame["index"] << 4), self.float(frame["delay"])) for frame in frames]
            self.varint(1)
            self.float(frames[0]["time"])
            for number, frame in enumerate(frames):
                self.deform(frame)
                if number < len(frames) - 1:
                    self.float(frames[number + 1]["time"])
                    self.curve(frame)

        self.owned("skins", skins, lambda slots: self.owned("slots", slots, lambda entries: (self.varint(len(entries)), [attachment(*entry) for entry in entries.items()])))

    def animation(self, name, value):
        self.string(name)
        if not self.old:
            self.varint(99)
        slot_kinds = dict(attachment=0, color=1, twoColor=2) if self.old else dict(attachment=0, rgba=1, rgb=2, rgba2=3, rgb2=4, alpha=5)
        bone_kinds = dict(rotate=0, translate=1, scale=2, shear=3) if self.old else dict({kind: number for number, kind in enumerate(BONE_KINDS)}, inherit=10)
        self.owned("slots", value.get("slots", {}), self.timelines(slot_kinds, self.slot_keys))
        self.owned("bones", value.get("bones", {}), self.timelines(bone_kinds, self.bone_keys))
        self.owned("ik", value.get("ik", {}), self.ik_keys)
        self.owned("transform", value.get("transform", {}), self.plain)
        self.owned("path", value.get("path", {}), self.timelines(dict(position=0, spacing=1, mix=2), lambda name, frames: self.plain(frames)))
        if self.new:
            table = value.get("physics", {})
            kinds = dict(inertia=0, strength=1, damping=2, mass=4, wind=5, gravity=6, mix=7, reset=8)
            self.varint(len(table))
            for name_, timelines in table.items():
                self.varint([entry["name"] for entry in self.made["physics"]].index(name_) + 1 if name_ else 0)
                self.timelines(kinds, lambda kind, frames: self.many(frames, lambda frame: self.float(frame["time"])) if kind == "reset" else self.plain(frames))(timelines)
        self.deforms(value.get("deform") or value.get("attachments") or {})
        self.many(value.get("drawOrder", []), lambda frame: (self.float(frame["time"]), self.many(frame["offsets"], lambda entry: (self.at("slots", entry["slot"]), self.varint(entry["offset"])))))

        def event(frame):
            names, own = list(self.made["events"]), self.made["events"][frame["name"]]
            self.float(frame["time"])
            self.varint(names.index(frame["name"]))
            self.varint(frame.get("int", own.get("int", 0)), False)
            self.float(frame.get("float", own.get("float", 0)))
            self.boolean("string" in frame)
            if "string" in frame:
                self.string(frame["string"])
            if "audio" in own:
                self.floats(frame["volume"], frame["balance"])

        self.many(value.get("events", []), event)

    def body(self):
        made = self.made
        self.many(made["bones"], self.bone)
        self.many(made["slots"], self.slot)
        for kind in ("ik", "transform", "path", *(["physics"] if self.new else [])):
            self.many(made[kind], getattr(self, kind))
        self.attachments(self.skins[0]["attachments"])
        self.many(self.skins[1:], self.skin)
        self.varint(len(made["events"]))
        for entry in made["events"].items():
            self.event(*entry)
        self.varint(len(made["animations"]))
        for entry in made["animations"].items():
            self.animation(*entry)
        return bytes(self.out)


def build(made):
    first, head = Builder(made), made["skeleton"]
    first.body()  # collects the shared strings
    body = Builder(made, first.strings)
    data, out = body.body(), Builder(made)
    if out.old:
        out.string(head["hash"])
    else:
        out.hex(head["hash"])
    out.string(head["spine"])
    if not out.first:
        out.floats(head["x"], head["y"])
    out.floats(head["width"], head["height"], *([head["referenceScale"]] if out.new else []))
    out.boolean(True)
    out.float(head["fps"])
    out.string(head["images"])
    if not out.first:
        out.string(head["audio"])
        out.many(body.strings, out.string)
    return bytes(out.out) + data
