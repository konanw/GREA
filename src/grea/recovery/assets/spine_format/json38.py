"""Clean-room reader for Spine 3.8 JSON skeleton data.

Written only from Esoteric Software's public JSON format page and from JSON
exported by a licensed Spine 3.8 editor.  It does not read, copy or adapt the
Spine Runtimes source code.

References:
- https://esotericsoftware.com/spine-json-format (3.8 revision)

The result is the dictionary ``binary38.read_skeleton`` returns, so the 4.2 and
4.3 writers take either source.  JSON omits values equal to their default; the
reader fills them in.  Unknown attachment types, timelines and references are
refused instead of dropped.
"""

import struct

from .binary38 import (ATTACHMENT_TYPES, BLEND_MODES, PATH_TIMELINES, POSITION_MODES, ROTATE_MODES, SPACING_MODES,
                       TRANSFORM_MODES, SpineFormatError)

_F32 = struct.Struct("<f")
BONE_FIELDS = dict(rotation=0, x=0, y=0, scaleX=1, scaleY=1, shearX=0, shearY=0, length=0)
TRANSFORM_FIELDS = dict(rotation=0, x=0, y=0, scaleX=0, scaleY=0, shearY=0, rotateMix=1, translateMix=1,
                        scaleMix=1, shearMix=1)
MIX_FIELDS = dict(rotateMix=1, translateMix=1, scaleMix=1, shearMix=1)
SKELETON_KEYS = {"skeleton", "bones", "slots", "ik", "transform", "path", "skins", "events", "animations"}
ANIMATION_KEYS = {"slots", "bones", "ik", "transform", "path", "paths", "deform", "drawOrder", "draworder", "events"}


def number(value, what="number"):
    """A JSON number as the 32-bit value the binary form stores."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpineFormatError(f"Invalid {what}: {value!r}")
    try:
        result = _F32.unpack(_F32.pack(value))[0]
    except (OverflowError, struct.error) as error:
        raise SpineFormatError(f"Invalid {what}: {value!r}") from error
    if result != result or result in (float("inf"), float("-inf")):
        raise SpineFormatError(f"Non-finite {what}")
    return result


def integer(value, what="integer"):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise SpineFormatError(f"Invalid {what}: {value!r}")
    return int(value)


def floats(record, fields):
    return {key: number(record.get(key, default), key) for key, default in fields.items()}


def color(value, digits=8):
    if not isinstance(value, str) or len(value) != digits:
        raise SpineFormatError(f"Invalid colour: {value!r}")
    try:
        return int(value, 16)
    except ValueError as error:
        raise SpineFormatError(f"Invalid colour: {value!r}") from error


def known(name, names, what):
    if name not in names:
        raise SpineFormatError(f"Unknown {what}: {name!r}")
    return name


def curve(frame):
    value = frame.get("curve", "linear")
    if value in ("linear", "stepped"):
        return value
    if isinstance(value, list):  # four handles in one list, as older 3.x exports write them
        if len(value) != 4:
            raise SpineFormatError(f"Invalid curve: {value!r}")
        return tuple(number(v, "curve") for v in value)
    return (number(value, "curve"), number(frame.get("c2", 0), "curve"),
            number(frame.get("c3", 1), "curve"), number(frame.get("c4", 1), "curve"))


def frames_of(source, values):
    frames = []
    for i, key in enumerate(source):
        frame = dict(time=number(key.get("time", 0), "time"))
        frame.update(values(key))
        frame["curve"] = curve(key) if i < len(source) - 1 else "linear"
        frames.append(frame)
    return frames


def vertices(record, count):
    """Return (weighted, values): a list longer than two values per vertex holds bone influences."""
    source = record.get("vertices", [])
    if len(source) == count * 2:
        return False, [number(v, "vertex") for v in source]
    values, i = [], 0
    for _ in range(count):
        if i >= len(source):
            raise SpineFormatError("Weighted vertices end early")
        bones = integer(source[i], "influence count")
        i += 1
        if bones < 0 or i + bones * 4 > len(source):
            raise SpineFormatError("Weighted vertices end early")
        values.append(bones)
        for _ in range(bones):
            values.append(integer(source[i], "influence bone"))
            values += [number(v, "vertex") for v in source[i + 1:i + 4]]
            i += 4
    if i != len(source):
        raise SpineFormatError("Trailing weighted vertices")
    return True, values


def attachment(key, record, slots, nonessential):
    kind = known(record.get("type", "region"), ATTACHMENT_TYPES, "attachment type")
    a = dict(type=kind, name=record.get("name", key))
    if kind in ("region", "mesh", "linkedmesh"):
        a["path"] = record.get("path")
        a["color"] = color(record.get("color", "ffffffff"))
    else:
        a["color"] = color(record["color"]) if "color" in record else None
    if kind == "region":
        a.update(floats(record, dict(rotation=0, x=0, y=0, scaleX=1, scaleY=1, width=32, height=32)))
    elif kind == "mesh":
        a["uvs"] = [number(v, "uv") for v in record["uvs"]]
        a["triangles"] = [integer(v, "triangle") for v in record["triangles"]]
        a["weighted"], a["vertices"] = vertices(record, len(a["uvs"]) // 2)
        a["hull"] = integer(record.get("hull", 0), "hull")
        if nonessential:
            a["edges"] = [integer(v, "edge") for v in record.get("edges", [])]
            a.update(floats(record, dict(width=0, height=0)))
    elif kind == "linkedmesh":
        a.update(skin=record.get("skin"), parent=record["parent"], deform=bool(record.get("deform", True)))
        if nonessential:
            a.update(floats(record, dict(width=0, height=0)))
    elif kind == "point":
        a.update(floats(record, dict(rotation=0, x=0, y=0)))
    else:
        if kind == "clipping":
            a["end"] = known(record.get("end"), slots, "clipping end slot")
        elif kind == "path":
            a.update(closed=bool(record.get("closed", False)), constantSpeed=bool(record.get("constantSpeed", True)),
                     lengths=[number(v, "length") for v in record.get("lengths", [])])
        a["vertexCount"] = integer(record["vertexCount"], "vertex count")
        a["weighted"], a["vertices"] = vertices(record, a["vertexCount"])
    return a


def skins_of(data, skeleton, slots, nonessential):
    source = data.get("skins") or []
    if isinstance(source, dict):  # before 3.8 skins were an object of attachments by skin name
        source = [dict(name=name, attachments=attachments) for name, attachments in source.items()]
    result = []
    for skin in source:
        entry = dict(name=skin["name"])
        for key in ("bones", "ik", "transform", "path"):
            names = {item["name"] for item in skeleton[key]}
            entry[key] = [known(name, names, "skin " + key) for name in skin.get(key, [])]
        entry["attachments"] = {
            known(slot, slots, "skin slot"): {key: attachment(key, record, slots, nonessential)
                                              for key, record in entries.items()}
            for slot, entries in (skin.get("attachments") or {}).items()}
        result.append(entry)
    # The binary form stores the default skin first and only when it has attachments.
    result.sort(key=lambda skin: skin["name"] != "default")
    if result and result[0]["name"] == "default" and not result[0]["attachments"]:
        result.pop(0)
    return result


def constraints(data, key, bones, targets, values):
    result = []
    for record in data.get(key) or []:
        c = dict(name=record["name"], order=integer(record.get("order", 0), "order"),
                 skin=bool(record.get("skin", False)))
        c["bones"] = [known(name, bones, key + " bone") for name in record["bones"]]
        c["target"] = known(record["target"], targets, key + " target")
        c.update(values(record))
        result.append(c)
    return result


def ik_values(record):
    return dict(mix=number(record.get("mix", 1), "mix"), softness=number(record.get("softness", 0), "softness"),
                bendDirection=1 if record.get("bendPositive", True) else -1,
                compress=bool(record.get("compress", False)), stretch=bool(record.get("stretch", False)))


def animation(name, record, skeleton):
    unknown = set(record) - ANIMATION_KEYS
    if unknown:
        raise SpineFormatError(f"Unknown animation data: {sorted(unknown)}")
    anim = dict(name=name, slots=[], bones=[], ik=[], transform=[], path=[], deform=[], drawOrder=[], events=[])
    names = {key: {item["name"] for item in skeleton[key]}
             for key in ("bones", "slots", "ik", "transform", "path", "skins", "events")}
    for slot, timelines in (record.get("slots") or {}).items():
        known(slot, names["slots"], "timeline slot")
        for kind, source in timelines.items():
            if kind == "attachment":
                frames = [dict(time=number(f.get("time", 0), "time"), name=f.get("name")) for f in source]
            elif kind == "color":
                frames = frames_of(source, lambda f: dict(color=color(f["color"])))
            elif kind == "twoColor":
                frames = frames_of(source, lambda f: dict(light=color(f["light"]), dark=color(f["dark"], 6)))
            else:
                raise SpineFormatError(f"Unknown slot timeline: {kind!r}")
            anim["slots"].append(dict(slot=slot, type=kind, frames=frames))
    for bone, timelines in (record.get("bones") or {}).items():
        known(bone, names["bones"], "timeline bone")
        for kind, source in timelines.items():
            if kind == "rotate":
                frames = frames_of(source, lambda f: dict(angle=number(f.get("angle", 0), "angle")))
            elif kind in ("translate", "scale", "shear"):
                fields = dict(x=1, y=1) if kind == "scale" else dict(x=0, y=0)
                frames = frames_of(source, lambda f, fields=fields: floats(f, fields))
            else:
                raise SpineFormatError(f"Unknown bone timeline: {kind!r}")
            anim["bones"].append(dict(bone=bone, type=kind, frames=frames))
    for key, values in (("ik", ik_values), ("transform", lambda f: floats(f, MIX_FIELDS))):
        for constraint, source in (record.get(key) or {}).items():
            known(constraint, names[key], key + " timeline")
            anim[key].append(dict(constraint=constraint, frames=frames_of(source, values)))
    for constraint, timelines in (record.get("path") or record.get("paths") or {}).items():
        known(constraint, names["path"], "path timeline")
        for kind, source in timelines.items():
            known(kind, PATH_TIMELINES, "path timeline kind")
            fields = dict(rotateMix=1, translateMix=1) if kind == "mix" else {kind: 0}
            anim["path"].append(dict(constraint=constraint, type=kind,
                                     frames=frames_of(source, lambda f, fields=fields: floats(f, fields))))
    for skin, slots in (record.get("deform") or {}).items():
        known(skin, names["skins"], "deform skin")
        for slot, attachments in slots.items():
            known(slot, names["slots"], "deform slot")
            for key, source in attachments.items():
                frames = frames_of(source, lambda f: dict(offset=integer(f.get("offset", 0), "offset"),
                                                          vertices=[number(v, "deform") for v in f.get("vertices", [])]))
                anim["deform"].append(dict(skin=skin, slot=slot, attachment=key, frames=frames))
    for key in record.get("drawOrder") or record.get("draworder") or []:
        anim["drawOrder"].append(dict(time=number(key.get("time", 0), "time"), offsets=[
            dict(slot=known(o["slot"], names["slots"], "draw order slot"), offset=integer(o["offset"], "offset"))
            for o in key.get("offsets") or []]))
    events = {event["name"]: event for event in skeleton["events"]}
    for key in record.get("events") or []:
        event = events[known(key["name"], names["events"], "event")]
        frame = dict(time=number(key.get("time", 0), "time"), name=event["name"],
                     int=integer(key.get("int", event["int"]), "int"),
                     float=number(key.get("float", event["float"]), "float"),
                     string=key.get("string", event["string"]))
        if event["audio"] is not None:
            frame.update(volume=number(key.get("volume", 1), "volume"), balance=number(key.get("balance", 0), "balance"))
        anim["events"].append(frame)
    return anim


def read_skeleton(data):
    """Return the ``binary38.read_skeleton`` dictionary for one parsed 3.8 JSON document."""
    if not isinstance(data, dict) or not isinstance(data.get("skeleton"), dict):
        raise SpineFormatError("Expected a Spine JSON skeleton object")
    unknown = set(data) - SKELETON_KEYS
    if unknown:
        raise SpineFormatError(f"Unknown skeleton data: {sorted(unknown)}")
    try:
        return _read(data)
    except (KeyError, TypeError, AttributeError) as error:
        raise SpineFormatError(f"Invalid Spine JSON structure: {type(error).__name__}: {error}") from error


def _read(data):
    source = data["skeleton"]
    if not str(source.get("spine") or "").startswith("3.8"):
        raise SpineFormatError(f"Expected Spine 3.8 JSON data, found version {source.get('spine')!r}")
    # An export without nonessential data has none of these fields.
    nonessential = any(key in source for key in ("images", "audio", "fps"))
    head = dict(hash=source.get("hash"), spine=source["spine"], **floats(source, dict(x=0, y=0, width=0, height=0)),
                nonessential=nonessential)
    if nonessential:
        head.update(fps=number(source.get("fps", 30), "fps"), images=source.get("images"), audio=source.get("audio"))
    skeleton = dict(skeleton=head, bones=[], slots=[], ik=[], transform=[], path=[], skins=[], events=[], animations=[])
    bones = set()
    for i, record in enumerate(data.get("bones") or []):
        parent = record.get("parent")
        if i:
            known(parent, bones, "parent bone")
        skeleton["bones"].append(dict(
            name=record["name"], parent=parent, **floats(record, BONE_FIELDS),
            transform=known(record.get("transform", "normal"), TRANSFORM_MODES, "transform mode"),
            skin=bool(record.get("skin", False)), color=color(record["color"]) if "color" in record else None))
        bones.add(record["name"])
    for record in data.get("slots") or []:
        skeleton["slots"].append(dict(
            name=record["name"], bone=known(record["bone"], bones, "slot bone"),
            color=color(record.get("color", "ffffffff")), dark=color(record["dark"], 6) if "dark" in record else None,
            attachment=record.get("attachment"), blend=known(record.get("blend", "normal"), BLEND_MODES, "blend mode")))
    slots = {slot["name"] for slot in skeleton["slots"]}
    skeleton["ik"] = constraints(data, "ik", bones, bones,
                                 lambda c: dict(ik_values(c), uniform=bool(c.get("uniform", False))))
    skeleton["transform"] = constraints(data, "transform", bones, bones, lambda c: dict(
        local=bool(c.get("local", False)), relative=bool(c.get("relative", False)), **floats(c, TRANSFORM_FIELDS)))
    skeleton["path"] = constraints(data, "path", bones, slots, lambda c: dict(
        positionMode=known(c.get("positionMode", "percent"), POSITION_MODES, "position mode"),
        spacingMode=known(c.get("spacingMode", "length"), SPACING_MODES, "spacing mode"),
        rotateMode=known(c.get("rotateMode", "tangent"), ROTATE_MODES, "rotate mode"),
        **floats(c, dict(rotation=0, position=0, spacing=0, rotateMix=1, translateMix=1))))
    skeleton["skins"] = skins_of(data, skeleton, slots, nonessential)
    for name, record in (data.get("events") or {}).items():
        event = dict(name=name, int=integer(record.get("int", 0), "int"), float=number(record.get("float", 0), "float"),
                     string=record.get("string", ""), audio=record.get("audio"))
        if event["audio"] is not None:
            event.update(volume=number(record.get("volume", 1), "volume"),
                         balance=number(record.get("balance", 0), "balance"))
        skeleton["events"].append(event)
    skeleton["animations"] = [animation(name, record, skeleton)
                              for name, record in (data.get("animations") or {}).items()]
    return skeleton
