"""Clean-room writer that expresses Spine 3.8 skeleton data as Spine 4.2 JSON.

Written from Esoteric Software's public JSON format page and from structural
comparison with JSON exported by a licensed Spine 4.2 editor.  It does not read,
copy or adapt the Spine Runtimes source code.

References:
- https://esotericsoftware.com/spine-json-format
- https://esotericsoftware.com/spine-binary-format

Conversion rules established by comparison with official exports:
- 3.8 curves are normalized Bezier handles shared by every value of a key.  4.x
  stores one handle pair per value in absolute (time, value) units, so each
  channel is mapped as ``t0 + c1 * (t1 - t0)`` and ``v0 + c2 * (v1 - v0)``.
- 3.8 rotation keys interpolate along the shortest arc; 4.x interpolates the
  stored values, so consecutive rotation keys are unwrapped to (-180, 180].
- Colour timelines become ``rgba`` / ``rgba2``; deform timelines move under
  ``attachments.<skin>.<slot>.<attachment>.deform`` with a 0..1 curve channel.
- Transform and path constraint mixes split into ``mixRotate``, ``mixX``,
  ``mixY``, ``mixScaleX``, ``mixScaleY`` and ``mixShearY``.
- Bone ``transform`` becomes ``inherit``; linked mesh ``deform`` becomes
  ``timelines``; ``draworder`` becomes ``drawOrder``.
- Weighted vertices drop bone influences whose weight is zero (deform offsets
  follow); path ``lengths`` are recomputed in setup-pose world space.
- Constraint lists and skin bone/constraint lists use the editor's natural name
  order; repeated timelines of one target are joined; IK targets get the editor's
  IK target colour; compress/uniform apply to one-bone and bend direction to
  two-bone IK only; transform constraint rotation/shear offsets are written in
  [-180, 180).
- Deform offsets are taken back from deformed positions in 32-bit precision;
  edge values below 0.01 are dropped from unweighted keys; equal neighbouring
  keys of any timeline become stepped.
- Numbers are rounded with the precision the editor writes for each field.
"""

import base64
import contextvars
import copy
import hashlib
import json
import math
import re
import struct
from decimal import ROUND_HALF_UP, Decimal

TARGET_VERSION = "4.2.43"
_F32 = struct.Struct("<f")

# Decimal places the 4.2 editor writes, per kind of value.
P = dict(pos=2, scale=4, key_scale=3, time=4, curve_x=3, unit_curve=2, mix=4, uv=5, weight=5, deform=5,
         percent=4)
# Edge deform values below these magnitudes are dropped (unweighted: the editor drops edge values
# below 0.01; weighted: only exact zeros, because the editor reorders influences before trimming).
DEFORM_EPSILON = 0.01
WEIGHTED_DEFORM_EPSILON = 1e-12


def f32(value):
    """Round to the nearest 32-bit float, the precision the editor computes curve values in."""
    return _F32.unpack(_F32.pack(value))[0]


# "fixed": the 4.2 editor's per-field decimal places; "float": the 4.3 editor's numbers, which keep the 32-bit
# value (shortest text) unless the per-field rounding gives a whole number: then that whole number is written,
# so a value that rounds to its default is still omitted.  Set for one conversion by ``convert(..., precision=...)``.
_PRECISION = contextvars.ContextVar("spine_json_precision", default="fixed")


def _integral(result):
    if result == 0:
        return 0
    if result == int(result) and abs(result) < 1e15:
        return int(result)
    return result


def rnd(value, digits):
    if value is None:
        return None
    if _PRECISION.get() == "float":
        fixed = _fixed(value, digits)
        if fixed == 0 or isinstance(fixed, int) and abs(value - fixed) < 1e-5:
            return fixed
        return _integral(float(short_decimal(value)))
    return _fixed(value, digits)


def _fixed(value, digits):
    scale = 10 ** digits
    result = math.floor(value * scale + 0.5) / scale
    result = round(result, digits)
    if result == 0:
        return 0
    if result == int(result) and abs(result) < 1e15:
        return int(result)
    return result


def hex_rgba(value):
    return f"{value & 0xFFFFFFFF:08x}"


def hex_rgb(value):
    return f"{value & 0xFFFFFF:06x}"


def channels_rgba(value):
    return [((value >> shift) & 0xFF) / 255 for shift in (24, 16, 8, 0)]


def put(target, key, value, default=None):
    if value is not None and value != default:
        target[key] = value


def skeleton_hash(data):
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).digest()
    return base64.b64encode(digest[:8]).decode("ascii").rstrip("=")


def key_default_skin_by_name(skeleton):
    """Key default-skin attachments by their actual name, as the 4.2 editor stores them.

    The default skin has no placeholders in the editor, so an attachment whose 3.8
    key differs from its name is stored under the name.  References to the old key
    (setup attachment, attachment and deform timelines) are renamed with it so the
    animation keeps showing the same attachment.
    """
    if not skeleton["skins"] or skeleton["skins"][0]["name"] != "default":
        return skeleton
    renames = {}
    for slot, entries in skeleton["skins"][0]["attachments"].items():
        for key, a in entries.items():
            if a["name"] != key and a["name"] not in entries:
                renames[(slot, key)] = a["name"]
    if not renames:
        return skeleton
    skeleton = copy.deepcopy(skeleton)
    default = skeleton["skins"][0]["attachments"]
    for (slot, key), name in renames.items():
        default[slot] = {(name if k == key else k): v for k, v in default[slot].items()}
    for slot in skeleton["slots"]:
        slot["attachment"] = renames.get((slot["name"], slot["attachment"]), slot["attachment"])
    for anim in skeleton["animations"]:
        for timeline in anim["slots"]:
            if timeline["type"] == "attachment":
                for frame in timeline["frames"]:
                    frame["name"] = renames.get((timeline["slot"], frame["name"]), frame["name"])
        for timeline in anim["deform"]:
            if timeline["skin"] == "default":
                timeline["attachment"] = renames.get((timeline["slot"], timeline["attachment"]),
                                                     timeline["attachment"])
    return skeleton


def convert(skeleton, target_version=TARGET_VERSION, precision="fixed"):
    """Convert the dictionary returned by ``spine_binary38.read_skeleton`` to 4.2 JSON.

    ``precision="float"`` writes every number as the shortest text of its 32-bit value (the 4.3 writer's input).
    """
    if precision not in ("fixed", "float"):
        raise ValueError("precision must be fixed or float")
    token = _PRECISION.set(precision)
    try:
        return _convert(skeleton, target_version)
    finally:
        _PRECISION.reset(token)


def _convert(skeleton, target_version):
    skeleton = key_default_skin_by_name(skeleton)
    s = skeleton["skeleton"]
    out = {}
    head = {"spine": target_version}
    if s.get("nonessential"):
        put(head, "fps", rnd(s.get("fps"), 2), 30)
        put(head, "images", s.get("images"))
        put(head, "audio", s.get("audio"))
    out["skeleton"] = head
    ik_targets = {c["target"] for c in skeleton["ik"]}
    out["bones"] = [bone_json(b, b["name"] in ik_targets) for b in skeleton["bones"]]
    if skeleton["slots"]:
        out["slots"] = [slot_json(s) for s in skeleton["slots"]]
    if skeleton["ik"]:
        out["ik"] = [ik_json(c) for c in by_name(skeleton["ik"])]
    if skeleton["transform"]:
        out["transform"] = [transform_json(c) for c in by_name(skeleton["transform"])]
    if skeleton["path"]:
        out["path"] = [path_json(c) for c in by_name(skeleton["path"])]
    world = world_transforms(skeleton["bones"])
    slot_bones = {slot["name"]: slot["bone"] for slot in skeleton["slots"]}
    layouts = {}
    if skeleton["skins"]:
        out["skins"] = [skin_json(skin, world, slot_bones, layouts) for skin in skeleton["skins"]]
    if skeleton["events"]:
        out["events"] = {e["name"]: event_json(e) for e in skeleton["events"]}
    if skeleton["animations"]:
        out["animations"] = {a["name"]: animation_json(a, skeleton, layouts) for a in skeleton["animations"]}
    head["hash"] = skeleton_hash(out)
    return out


def natural_key(name):
    """Name order of the editor: digit runs compare by value, letters without case."""
    return tuple((0, int(part), part) if part.isdigit() else (1, part.upper(), part)
                 for part in re.split(r"(\d+)", name))


def by_name(items):
    return sorted(items, key=lambda item: natural_key(item["name"]))


def wrap_degrees(angle):
    """Equivalent angle in [-180, 180), as the editor stores constraint offsets."""
    return angle - 360 * math.floor(angle / 360 + 0.5)


BONE_COLOR = 0x9B9B9BFF
IK_TARGET_COLOR = 0xFF3F00FF


def bone_json(b, ik_target=False):
    o = dict(name=b["name"])
    put(o, "parent", b["parent"])
    put(o, "length", rnd(b["length"], P["pos"]), 0)
    put(o, "rotation", rnd(b["rotation"], P["pos"]), 0)
    put(o, "x", rnd(b["x"], P["pos"]), 0)
    put(o, "y", rnd(b["y"], P["pos"]), 0)
    put(o, "scaleX", rnd(b["scaleX"], P["scale"]), 1)
    put(o, "scaleY", rnd(b["scaleY"], P["scale"]), 1)
    put(o, "shearX", rnd(b["shearX"], P["pos"]), 0)
    put(o, "shearY", rnd(b["shearY"], P["pos"]), 0)
    put(o, "inherit", b["transform"], "normal")
    put(o, "skin", b["skin"] or None)
    if b.get("color") is not None:
        color = b["color"]
        if ik_target:
            color = IK_TARGET_COLOR  # the editor colours IK target bones
        put(o, "color", hex_rgba(color), hex_rgba(BONE_COLOR))
    return o


def slot_json(s):
    o = dict(name=s["name"], bone=s["bone"])
    put(o, "color", hex_rgba(s["color"]), "ffffffff")
    if s["dark"] is not None:
        o["dark"] = hex_rgb(s["dark"])
    put(o, "attachment", s["attachment"])
    put(o, "blend", s["blend"], "normal")
    return o


def ik_json(c):
    o = dict(name=c["name"])
    put(o, "order", c["order"], 0)
    put(o, "skin", c["skin"] or None)
    o["bones"] = list(c["bones"])
    o["target"] = c["target"]
    put(o, "mix", rnd(c["mix"], P["mix"]), 1)
    put(o, "softness", rnd(c["softness"], P["pos"]), 0)
    single = len(c["bones"]) == 1
    # Bend direction matters for two bones only; compress and uniform for one bone only.
    if c["bendDirection"] < 0 and not single:
        o["bendPositive"] = False
    put(o, "compress", (c["compress"] and single) or None)
    put(o, "stretch", c["stretch"] or None)
    put(o, "uniform", (c["uniform"] and single) or None)
    return o


def transform_json(c):
    o = dict(name=c["name"])
    put(o, "order", c["order"], 0)
    put(o, "skin", c["skin"] or None)
    o["bones"] = list(c["bones"])
    o["target"] = c["target"]
    put(o, "rotation", rnd(wrap_degrees(c["rotation"]), P["pos"]), 0)
    for key in ("x", "y"):
        put(o, key, rnd(c[key], P["pos"]), 0)
    for key in ("scaleX", "scaleY"):
        put(o, key, rnd(c[key], P["scale"]), 0)
    put(o, "shearY", rnd(wrap_degrees(c["shearY"]), P["pos"]), 0)
    mixes = [rnd(v, P["mix"]) for v in (c["rotateMix"], c["translateMix"], c["translateMix"], c["scaleMix"],
                                         c["scaleMix"], c["shearMix"])]
    put(o, "mixRotate", mixes[0], 1)
    put(o, "mixX", mixes[1], 1)
    if mixes[2] != mixes[1]:
        o["mixY"] = mixes[2]
    put(o, "mixScaleX", mixes[3], 1)
    if mixes[4] != mixes[3]:
        o["mixScaleY"] = mixes[4]
    put(o, "mixShearY", mixes[5], 1)
    put(o, "local", c["local"] or None)
    put(o, "relative", c["relative"] or None)
    return o


def path_json(c):
    o = dict(name=c["name"])
    put(o, "order", c["order"], 0)
    put(o, "skin", c["skin"] or None)
    o["bones"] = list(c["bones"])
    o["target"] = c["target"]
    put(o, "positionMode", c["positionMode"], "percent")
    put(o, "spacingMode", c["spacingMode"], "length")
    put(o, "rotateMode", c["rotateMode"], "tangent")
    put(o, "rotation", rnd(c["rotation"], P["pos"]), 0)
    put(o, "position", rnd(c["position"], position_digits(c)), 0)
    put(o, "spacing", rnd(c["spacing"], spacing_digits(c)), 0)
    put(o, "mixRotate", rnd(c["rotateMix"], P["mix"]), 1)
    put(o, "mixX", rnd(c["translateMix"], P["mix"]), 1)
    return o


def position_digits(c):
    return P["percent"] if c["positionMode"] == "percent" else P["pos"]


def spacing_digits(c):
    return P["percent"] if c["spacingMode"] == "percent" else P["pos"]


# ------------------------------------------------------------ setup geometry

def _multiply(m, la, lb, lc, ld):
    pa, pb, pc, pd = m
    return pa * la + pb * lc, pa * lb + pb * ld, pc * la + pd * lc, pc * lb + pd * ld


def _rotation(angle):
    c, s = math.cos(angle), math.sin(angle)
    return c, -s, s, c


def inherited(mode, parent):
    """Part of the parent's world 2x2 matrix a child inherits under the documented inherit modes.

    Derived from the mode descriptions: the parent matrix is split into a rotation
    (angle of its X axis) and the remaining scale/shear; ``noScale*`` keeps only the
    rotation, ``noRotationOrReflection`` only the remainder, and the ``*Reflection``
    variants drop a mirrored parent axis.  Exact for parents without non-uniform
    scale or shear, which is what path lengths of the sample data needed.
    """
    pa, pb, pc, pd = parent
    if mode == "normal":
        return parent
    if mode == "onlyTranslation":
        return 1, 0, 0, 1
    angle = math.atan2(pc, pa)
    reflected = pa * pd - pb * pc < 0
    if mode in ("noScale", "noScaleOrReflection"):
        rotation = _rotation(angle)
        if reflected and mode == "noScale":
            return rotation[0], -rotation[1], rotation[2], -rotation[3]
        return rotation
    ra, rb, rc, rd = _rotation(-angle)
    remainder = (ra * pa + rb * pc, ra * pb + rb * pd, rc * pa + rd * pc, rc * pb + rd * pd)
    if reflected:
        remainder = (remainder[0], -remainder[1], remainder[2], -remainder[3])
    return remainder


def world_transforms(bones):
    """Setup-pose world affine (a, b, c, d, x, y) per bone, constraints not applied."""
    world = {}
    for b in bones:
        rx = math.radians(b["rotation"] + b["shearX"])
        ry = math.radians(b["rotation"] + 90 + b["shearY"])
        la, lb = math.cos(rx) * b["scaleX"], math.cos(ry) * b["scaleY"]
        lc, ld = math.sin(rx) * b["scaleX"], math.sin(ry) * b["scaleY"]
        parent = world[b["parent"]] if b["parent"] is not None else (1, 0, 0, 1, 0, 0)
        pa, pb, pc, pd, px, py = parent
        x = pa * b["x"] + pb * b["y"] + px
        y = pc * b["x"] + pd * b["y"] + py
        linear = _multiply(inherited(b["transform"], (pa, pb, pc, pd)), la, lb, lc, ld)
        world[b["name"]] = (*linear, x, y)
    return world


def world_vertices(a, bone, world, bone_names):
    v = a["vertices"]
    if not a["weighted"]:
        m = world.get(bone)
        if m is None:
            return None
        return [(m[0] * v[i] + m[1] * v[i + 1] + m[4], m[2] * v[i] + m[3] * v[i + 1] + m[5])
                for i in range(0, len(v), 2)]
    points, i = [], 0
    while i < len(v):
        count = int(v[i])
        i += 1
        x = y = 0.0
        for _ in range(count):
            index, bx, by, weight = v[i:i + 4]
            i += 4
            m = world.get(bone_names[int(index)])
            if m is None:
                return None
            x += (m[0] * bx + m[1] * by + m[4]) * weight
            y += (m[2] * bx + m[3] * by + m[5]) * weight
        points.append((x, y))
    return points


def path_lengths(points):
    """Cumulative lengths of every curve, closing curve included.

    Each cubic Bezier curve is measured as the chord sum of four equal parameter
    steps, the sampling the Spine 4.2 editor's exported lengths agree with, in
    32-bit precision.
    """
    points = [(f32(x), f32(y)) for x, y in points]
    n = len(points)
    lengths, total = [], 0.0
    for curve in range(n // 3):
        start = 1 + curve * 3
        p0, p1, p2, p3 = (points[(start + k) % n] for k in range(4))
        px, py = p0
        for step in range(1, 5):
            t = step / 4
            u = 1 - t
            a, b, c, d = f32(u * u * u), f32(f32(3 * u * u) * t), f32(f32(3 * u * t) * t), f32(t * t * t)
            x = f32(f32(a * p0[0]) + f32(b * p1[0]) + f32(c * p2[0]) + f32(d * p3[0]))
            y = f32(f32(a * p0[1]) + f32(b * p1[1]) + f32(c * p2[1]) + f32(d * p3[1]))
            total = f32(total + f32(math.sqrt(f32(f32((x - px) ** 2) + f32((y - py) ** 2)))))
            px, py = x, y
        lengths.append(total)
    return lengths


def deform_layout(a):
    """Setup values a deform key offsets, and for weighted meshes which influences are kept."""
    if not a["weighted"]:
        return dict(setup=list(a["vertices"]), keep=None)
    setup, v, i = [], a["vertices"], 0
    while i < len(v):
        count = int(v[i])
        i += 1
        for _ in range(count):
            setup += [v[i + 1], v[i + 2]]
            i += 4
    return dict(setup=setup, keep=weighted_keep(a))


def weighted_keep(a):
    """Per weighted influence entry, whether it is kept (non-zero weight)."""
    keep, v, i = [], a["vertices"], 0
    while i < len(v):
        count = int(v[i])
        i += 1
        for _ in range(count):
            keep.append(v[i + 3] != 0)
            i += 4
    return keep


def vertices_json(a, o):
    values = a["vertices"]
    if not a["weighted"]:
        o["vertices"] = [rnd(v, P["pos"]) for v in values]
        return
    result, i = [], 0
    while i < len(values):
        count = int(values[i])
        i += 1
        kept = []
        for _ in range(count):
            bone, x, y, weight = values[i:i + 4]
            i += 4
            if weight != 0:
                kept += [int(bone), rnd(x, P["pos"]), rnd(y, P["pos"]), rnd(weight, P["weight"])]
        result.append(len(kept) // 4)
        result += kept
    o["vertices"] = result


ATTACHMENT_COLORS = dict(boundingbox="60f000ff", path="ff7f00ff", point="f1f100ff", clipping=None)


def attachment_json(key, a, bone, world, bone_names):
    kind = a["type"]
    o = {}
    if kind != "region":
        o["type"] = kind
    if a["name"] != key:
        o["name"] = a["name"]
    if kind == "region":
        put(o, "path", a["path"])
        put(o, "x", rnd(a["x"], P["pos"]), 0)
        put(o, "y", rnd(a["y"], P["pos"]), 0)
        put(o, "scaleX", rnd(a["scaleX"], P["scale"]), 1)
        put(o, "scaleY", rnd(a["scaleY"], P["scale"]), 1)
        put(o, "rotation", rnd(a["rotation"], P["pos"]), 0)
        o["width"] = rnd(a["width"], P["pos"])
        o["height"] = rnd(a["height"], P["pos"])
        put(o, "color", hex_rgba(a["color"]), "ffffffff")
    elif kind == "mesh":
        put(o, "path", a["path"])
        put(o, "color", hex_rgba(a["color"]), "ffffffff")
        o["uvs"] = [rnd(v, P["uv"]) for v in a["uvs"]]
        o["triangles"] = list(a["triangles"])
        vertices_json(a, o)
        o["hull"] = a["hull"]
        if "edges" in a:
            put(o, "edges", list(a["edges"]) or None)
            o["width"] = rnd(a["width"], P["pos"])
            o["height"] = rnd(a["height"], P["pos"])
    elif kind == "linkedmesh":
        put(o, "path", a["path"])
        put(o, "color", hex_rgba(a["color"]), "ffffffff")
        put(o, "skin", a["skin"])
        o["parent"] = a["parent"]
        if not a["deform"]:
            o["timelines"] = False
        if "width" in a:
            o["width"] = rnd(a["width"], P["pos"])
            o["height"] = rnd(a["height"], P["pos"])
    elif kind == "boundingbox":
        o["vertexCount"] = a["vertexCount"]
        vertices_json(a, o)
    elif kind == "path":
        put(o, "closed", a["closed"] or None)
        if not a["constantSpeed"]:
            o["constantSpeed"] = False
        points = world_vertices(a, bone, world, bone_names)
        lengths = path_lengths(points) if points is not None else a["lengths"]
        o["lengths"] = [rnd(v, P["pos"]) for v in lengths]
        o["vertexCount"] = a["vertexCount"]
        vertices_json(a, o)
    elif kind == "point":
        put(o, "x", rnd(a["x"], P["pos"]), 0)
        put(o, "y", rnd(a["y"], P["pos"]), 0)
        put(o, "rotation", rnd(a["rotation"], P["pos"]), 0)
    elif kind == "clipping":
        o["end"] = a["end"]
        o["vertexCount"] = a["vertexCount"]
        vertices_json(a, o)
    if kind in ATTACHMENT_COLORS and a.get("color") is not None:
        put(o, "color", hex_rgba(a["color"]), ATTACHMENT_COLORS[kind])
    return o


def skin_json(skin, world, slot_bones, layouts):
    o = dict(name=skin["name"])
    for key in ("bones", "ik", "transform", "path"):
        if skin[key]:
            o[key] = sorted(skin[key], key=natural_key)
    attachments = {}
    bone_names = list(world)
    for slot, entries in skin["attachments"].items():
        result = {}
        for key, a in entries.items():
            result[key] = attachment_json(key, a, slot_bones.get(slot), world, bone_names)
            if a["type"] == "mesh":
                layouts[(skin["name"], slot, key)] = deform_layout(a)
        attachments[slot] = result
    if attachments:
        o["attachments"] = attachments
    return o


def event_json(e):
    o = {}
    put(o, "int", e["int"], 0)
    put(o, "float", rnd(e["float"], P["mix"]), 0)
    put(o, "string", e["string"] or None)
    if e["audio"] is not None:
        o["audio"] = e["audio"]
        put(o, "volume", rnd(e["volume"], P["mix"]), 1)
        put(o, "balance", rnd(e["balance"], P["mix"]), 0)
    return o


# ---------------------------------------------------------------- animations

def short_decimal(value):
    """Shortest decimal text that reads back as the same 32-bit float."""
    single = f32(value)
    for digits in range(1, 10):
        text = "%.*g" % (digits, single)
        if f32(float(text)) == single:
            return text
    return repr(single)


def rnd32(value, digits):
    """Round a 32-bit value half up from its shortest decimal form, as the editor writes handle times."""
    if _PRECISION.get() == "float":
        return rnd(value, digits)
    quantum = Decimal(1).scaleb(-digits)
    return rnd(float(Decimal(short_decimal(value)).quantize(quantum, rounding=ROUND_HALF_UP)), digits)


def bezier(frame, following, channels, fps, wide=False):
    """4.2 curve values for one 3.8 key: channels are (value_now, value_next, digits).

    Handle times are placed on the dopesheet frame axis and converted back to
    seconds, handle values are interpolated, in 32-bit precision; rotation handle
    values (``wide``) agree with double-precision interpolation.
    """
    c1, c2, c3, c4 = frame["curve"]
    f0, f1 = f32(frame["time"] * fps), f32(following["time"] * fps)
    span = f32(f1 - f0)
    cx1 = rnd32(f32(f32(f0 + f32(c1 * span)) / fps), P["curve_x"])
    cx2 = rnd32(f32(f32(f0 + f32(c3 * span)) / fps), P["curve_x"])
    values = []
    # Handle values are array entries, never omitted: 4.3 keeps their 32-bit value however small.
    value = handle if _PRECISION.get() == "float" else rnd
    for v0, v1, digits in channels:
        if wide:
            values += [cx1, value(v0 + c2 * (v1 - v0), digits), cx2, value(v0 + c4 * (v1 - v0), digits)]
            continue
        v0, v1 = f32(v0), f32(v1)
        delta = f32(v1 - v0)
        values += [cx1, value(f32(v0 + f32(c2 * delta)), digits), cx2, value(f32(v0 + f32(c4 * delta)), digits)]
    return values


def handle(value, digits):
    """A curve handle value in float precision: the shortest text of its 32-bit value."""
    return _integral(float(short_decimal(value)))


def curve_json(frame, following, channels, fps, wide=False):
    curve = frame["curve"]
    if curve == "stepped":
        return "stepped"
    if all(v0 == v1 for v0, v1, _ in channels):
        return "stepped"
    if curve == "linear":
        return None
    return bezier(frame, following, channels, fps, wide)


def keyed(frames, raw, digits, curve_digits, defaults, names, fps, wide=False):
    out = []
    for i, frame in enumerate(frames):
        o = {}
        put(o, "time", rnd(frame["time"], P["time"]), 0)
        for name, value, digit, default in zip(names, raw[i], digits, defaults):
            if name is not None:
                put(o, name, rnd(value, digit), default)
        if i + 1 < len(frames):
            put(o, "curve", curve_json(frame, frames[i + 1], list(zip(raw[i], raw[i + 1], curve_digits)), fps,
                                       wide))
        out.append(o)
    return out


def unwrap_rotation(angles):
    """3.8 rotation keys interpolate along the shortest arc; 4.x interpolates stored values.

    The first key is brought into (-180, 180] and every following key is placed
    within 180 degrees of the previous one (a half turn counts as positive) by
    adding whole turns; differences are taken in 32-bit precision like the editor.
    """
    result, previous = [], None
    for angle in angles:
        angle = f32(angle)
        delta = angle if previous is None else f32(angle - previous)
        delta = round(delta, 4)  # a difference within 1e-4 of a half turn counts as the half turn
        if previous is not None and _PRECISION.get() == "float":
            angle = f32(angle - 360 * math.floor(delta / 360 + 0.5))  # 4.3: a half turn between keys is negative
        else:
            angle = f32(angle - 360 * math.ceil(delta / 360 - 0.5))
        result.append(angle)
        previous = angle
    return result


TIMELINE_KEYS = dict(slots=("slot", "type"), bones=("bone", "type"), ik=("constraint",),
                     transform=("constraint",), path=("constraint", "type"), deform=("skin", "slot", "attachment"))


def same_key(a, b):
    return {k: v for k, v in a.items() if k != "curve"} == {k: v for k, v in b.items() if k != "curve"}


def merge_timelines(anim):
    """Join repeated timelines of one target and type: their keys follow each other in one 4.2 timeline."""
    merged = dict(anim)
    for section, fields in TIMELINE_KEYS.items():
        groups = {}
        for timeline in anim[section]:
            key = tuple(timeline[f] for f in fields)
            if key in groups:
                frames = list(groups[key]["frames"])
                for frame in timeline["frames"]:
                    # A key repeating the previous key exactly (same time and values) is kept once.
                    if same_key(frames[-1], frame):
                        frames[-1] = frame
                    else:
                        frames.append(frame)
                groups[key]["frames"] = frames
            else:
                groups[key] = dict(timeline)
        merged[section] = list(groups.values())
    return merged


def color_frames(frames, fps):
    out = []
    for i, f in enumerate(frames):
        o = {}
        put(o, "time", rnd(f["time"], P["time"]), 0)
        o["color"] = hex_rgba(f["color"])
        if i + 1 < len(frames):
            channels = list(zip(channels_rgba(f["color"]), channels_rgba(frames[i + 1]["color"]),
                                [P["unit_curve"]] * 4))
            put(o, "curve", curve_json(f, frames[i + 1], channels, fps))
        out.append(o)
    return out


def two_color_frames(frames, fps):
    out = []
    for i, f in enumerate(frames):
        o = {}
        put(o, "time", rnd(f["time"], P["time"]), 0)
        o["light"] = hex_rgba(f["light"])
        o["dark"] = hex_rgb(f["dark"])
        if i + 1 < len(frames):
            nxt = frames[i + 1]
            now = channels_rgba(f["light"]) + channels_rgba(f["dark"] << 8)[:3]
            later = channels_rgba(nxt["light"]) + channels_rgba(nxt["dark"] << 8)[:3]
            put(o, "curve", curve_json(f, nxt, list(zip(now, later, [P["unit_curve"]] * 7)), fps))
        out.append(o)
    return out


def drop_removed_influences(values, start, keep):
    """Re-index a deform key after zero-weight influences were removed from the mesh."""
    kept = {old: new for new, old in enumerate(j for j, ok in enumerate(keep) if ok)}
    dense = {}
    for position, value in enumerate(values, start):
        pair = position // 2
        if pair < len(keep) and keep[pair]:
            dense[kept[pair] * 2 + position % 2] = value
    if not dense:
        return [], 0
    first = min(dense)
    return [dense.get(x, 0.0) for x in range(first, max(dense) + 1)], first


def deform_values(frame, layout):
    """Full-length deform offsets of one key as the editor stores them.

    The editor keeps deformed positions; offsets written back are the deformed
    position minus the setup position in 32-bit precision.
    """
    if layout is None:
        return list(frame["vertices"]), frame["offset"]
    setup = layout["setup"]
    values = []
    for index, value in enumerate(frame["vertices"], frame["offset"]):
        if index < len(setup):
            base = f32(setup[index])
            value = f32(f32(base + f32(value)) - base)
        values.append(value)
    return values, frame["offset"]


def deform_frames(source, layout, fps):
    keep = layout["keep"] if layout else None
    frames, keys = [], []
    for f in source:
        values, start = deform_values(f, layout)
        if keep is not None and values and not all(keep):
            values, start = drop_removed_influences(values, start, keep)
        keys.append((values, start))
    for i, (f, (values, start)) in enumerate(zip(source, keys)):
        k = {}
        put(k, "time", rnd(f["time"], P["time"]), 0)
        values = list(values)
        epsilon = DEFORM_EPSILON if keep is None else WEIGHTED_DEFORM_EPSILON
        while values and abs(values[0]) < epsilon:
            values.pop(0)
            start += 1
        while values and abs(values[-1]) < epsilon:
            values.pop()
        if values:
            put(k, "offset", start, 0)
            k["vertices"] = [rnd32(v, P["deform"]) for v in values]
        if i + 1 < len(source):
            same = dense(*keys[i]) == dense(*keys[i + 1])
            put(k, "curve", curve_json(f, source[i + 1], [(0, 0 if same else 1, P["unit_curve"])], fps))
        frames.append(k)
    return frames


def dense(values, start):
    """Deform key without its zero values, for comparing keys."""
    return {start + j: v for j, v in enumerate(values) if v != 0}


def animation_json(anim, skeleton, layouts):
    fps = skeleton["skeleton"].get("fps") or 30
    anim = merge_timelines(anim)
    o = {}
    slots = {}
    for timeline in anim["slots"]:
        target = slots.setdefault(timeline["slot"], {})
        if timeline["type"] == "attachment":
            frames = []
            for f in timeline["frames"]:
                k = {}
                put(k, "time", rnd(f["time"], P["time"]), 0)
                put(k, "name", f["name"])
                frames.append(k)
            target["attachment"] = frames
        elif timeline["type"] == "color":
            target["rgba"] = color_frames(timeline["frames"], fps)
        else:
            target["rgba2"] = two_color_frames(timeline["frames"], fps)
    if slots:
        o["slots"] = slots
    bones = {}
    for timeline in anim["bones"]:
        target = bones.setdefault(timeline["bone"], {})
        kind, frames = timeline["type"], timeline["frames"]
        if kind == "rotate":
            raw = [(a,) for a in unwrap_rotation([f["angle"] for f in frames])]
            target["rotate"] = keyed(frames, raw, [P["pos"]], [P["pos"]], [0], ["value"], fps, wide=True)
        else:
            raw = [(f["x"], f["y"]) for f in frames]
            digits = [P["key_scale"] if kind == "scale" else P["pos"]] * 2
            default = [1, 1] if kind == "scale" else [0, 0]
            target[kind] = keyed(frames, raw, digits, digits, default, ["x", "y"], fps)
    if bones:
        o["bones"] = bones
    if anim["ik"]:
        ik = {}
        single = {c["name"]: len(c["bones"]) == 1 for c in skeleton["ik"]}
        for timeline in anim["ik"]:
            raw = [(f["mix"], f["softness"]) for f in timeline["frames"]]
            frames = keyed(timeline["frames"], raw, [P["mix"], P["pos"]], [P["unit_curve"], P["pos"]], [1, 0],
                           ["mix", "softness"], fps)
            for frame, source in zip(frames, timeline["frames"]):
                if source["bendDirection"] < 0 and not single[timeline["constraint"]]:
                    frame["bendPositive"] = False
                if source["compress"] and single[timeline["constraint"]]:  # compress applies to one bone only
                    frame["compress"] = True
                if source["stretch"]:
                    frame["stretch"] = True
            ik[timeline["constraint"]] = frames
        o["ik"] = ik
    if anim["transform"]:
        transform = {}
        for timeline in anim["transform"]:
            raw = [(f["rotateMix"], f["translateMix"], f["translateMix"], f["scaleMix"], f["scaleMix"],
                    f["shearMix"]) for f in timeline["frames"]]
            frames = keyed(timeline["frames"], raw, [P["mix"]] * 6, [P["unit_curve"]] * 6, [1] * 6,
                           ["mixRotate", "mixX", "mixY", "mixScaleX", "mixScaleY", "mixShearY"], fps)
            for frame in frames:
                if frame.get("mixY", 1) == frame.get("mixX", 1):
                    frame.pop("mixY", None)
                if frame.get("mixScaleY", 1) == frame.get("mixScaleX", 1):
                    frame.pop("mixScaleY", None)
            transform[timeline["constraint"]] = frames
        o["transform"] = transform
    if anim["path"]:
        paths = {}
        constraints = {c["name"]: c for c in skeleton["path"]}
        for timeline in anim["path"]:
            target = paths.setdefault(timeline["constraint"], {})
            c = constraints[timeline["constraint"]]
            kind = timeline["type"]
            if kind == "mix":
                raw = [(f["rotateMix"], f["translateMix"], f["translateMix"]) for f in timeline["frames"]]
                frames = keyed(timeline["frames"], raw, [P["mix"]] * 3, [P["unit_curve"]] * 3, [1] * 3,
                               ["mixRotate", "mixX", "mixY"], fps)
                for frame in frames:
                    if frame.get("mixY", 1) == frame.get("mixX", 1):
                        frame.pop("mixY", None)
            else:
                digits = position_digits(c) if kind == "position" else spacing_digits(c)
                curve_digits = [P["percent"]]
                raw = [(f[kind],) for f in timeline["frames"]]
                frames = keyed(timeline["frames"], raw, [digits], curve_digits, [0], ["value"], fps)
            target[kind] = frames
        o["path"] = paths
    if anim["deform"]:
        attachments = {}
        for timeline in anim["deform"]:
            slot = attachments.setdefault(timeline["skin"], {}).setdefault(timeline["slot"], {})
            layout = layouts.get((timeline["skin"], timeline["slot"], timeline["attachment"]))
            slot.setdefault(timeline["attachment"], {})["deform"] = deform_frames(timeline["frames"], layout, fps)
        o["attachments"] = attachments
    if anim["drawOrder"]:
        frames = []
        for f in anim["drawOrder"]:
            k = {}
            put(k, "time", rnd(f["time"], P["time"]), 0)
            if f["offsets"]:
                k["offsets"] = [dict(slot=x["slot"], offset=x["offset"]) for x in f["offsets"]]
            frames.append(k)
        o["drawOrder"] = frames
    if anim["events"]:
        events = {e["name"]: e for e in skeleton["events"]}
        frames = []
        for f in anim["events"]:
            setup = events[f["name"]]
            k = {}
            put(k, "time", rnd(f["time"], P["time"]), 0)
            k["name"] = f["name"]
            put(k, "int", f["int"], setup["int"])
            put(k, "float", rnd(f["float"], P["mix"]), rnd(setup["float"], P["mix"]))
            put(k, "string", f["string"], setup["string"])
            if setup["audio"] is not None:
                put(k, "volume", rnd(f["volume"], P["mix"]), rnd(setup["volume"], P["mix"]))
                put(k, "balance", rnd(f["balance"], P["mix"]), rnd(setup["balance"], P["mix"]))
            frames.append(k)
        o["events"] = frames
    return o
