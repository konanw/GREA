"""Clean-room writer that expresses Spine 3.8 skeleton data as Spine 4.3 JSON.

Spine 4.3 is GREA's Spine standard.  The 4.2 writer (``spine_json42``) produces the shared 4.x structure with
every number kept as its 32-bit value; this module applies the 4.3 changes on top.  The rules were established
only from Esoteric Software's public data format documentation and by structural comparison with JSON exported
by a licensed Spine 4.3 editor from the same 3.8 sources; the Spine Runtimes source code was not read, copied
or adapted.

Rules established by comparison with official 4.3 exports:
- IK, transform and path constraints share one ``constraints`` list, each entry led by its ``type``, ordered
  by the former ``order`` value (which is no longer written).
- A transform constraint names its ``source`` bone (formerly ``target``) and lists the channels it drives in
  ``properties``: ``rotate``, ``x``/``y``, ``scaleX``/``scaleY`` and ``shearY``, each mapping to itself.  A
  channel is listed when its setup mix or any keyed mix is non-zero (an omitted key mix is 1); setup mixes of
  unlisted channels are not written.  A constraint that drives no channel is not written, nor are its
  timelines or skin entries.
- Setup offsets (``rotation``, ``x``, ``y``, ``scaleX``, ``scaleY``, ``shearY``) are written only with their
  channel.
- IK target bones and clipping attachments carry the editor's colours.
- Slot names hold no ``/``: it becomes ``-`` in the slot and every reference to it.
- An attachment key naming an attachment that no skin defines for the slot is written without a name.
- A rotation step of exactly half a turn between keys is taken as negative (4.2: positive).
- A path constraint names its ``slot`` (formerly ``target``).
- A linked mesh names its ``source`` mesh (formerly ``parent``).
- Transform constraint keys write ``mixScaleY`` (no longer implied by ``mixScaleX``) and omit the mixes of
  unlisted channels.
- Numbers are the shortest text of their 32-bit value; a value whose 4.2 per-field rounding is a whole number is
  written as that number, so values that round to their default are omitted as before.
"""

import copy

from . import json42 as spine_json42

TARGET_VERSION = "4.3.26"
IK_TARGET_COLOR = "ff3f00ff"  # the editor colours IK target bones even without nonessential data
CLIPPING_COLOR = "3a3acdff"  # and clipping attachments

# Transform constraint channels: property name -> (setup/key mix fields, property entry).
CHANNELS = (
    ("rotate", ("mixRotate",), {"to": {"rotate": {"max": 100}}}),
    ("x", ("mixX", "mixY"), {"to": {"x": {"max": 100}}}),
    ("y", ("mixX", "mixY"), {"to": {"y": {"max": 100}}}),
    ("scaleX", ("mixScaleX", "mixScaleY"), {"to": {"scaleX": {}}}),
    ("scaleY", ("mixScaleX", "mixScaleY"), {"to": {"scaleY": {}}}),
    ("shearY", ("mixShearY",), {"to": {"shearY": {"max": 100}}}),
)
MIXES = ("mixRotate", "mixX", "mixY", "mixScaleX", "mixScaleY", "mixShearY")


def _mixes(record):
    """The six mixes of a 4.2 transform constraint or key, with 4.2's defaults (1; Y follows X)."""
    values = {"mixRotate": record.get("mixRotate", 1), "mixX": record.get("mixX", 1),
              "mixScaleX": record.get("mixScaleX", 1), "mixShearY": record.get("mixShearY", 1)}
    values["mixY"] = record.get("mixY", values["mixX"])
    values["mixScaleY"] = record.get("mixScaleY", values["mixScaleX"])
    return values


def _active(constraint, keys):
    used = set()
    for record in [constraint, *keys]:
        mixes = _mixes(record)
        used |= {m for m in MIXES if mixes[m] != 0}
    return [name for name, fields, _ in CHANNELS if used & set(fields)]


# Setup offsets of each channel; an offset is written only with its channel.
OFFSETS = {"rotation": "rotate", "x": "x", "y": "y", "scaleX": "scaleX", "scaleY": "scaleY", "shearY": "shearY"}


def _transform(c, channels):
    out = {"type": "transform", "name": c["name"], "source": c["target"], "bones": c["bones"]}
    for key, value in c.items():
        if key in ("name", "order", "target", "bones") or key in MIXES:
            continue
        if key in OFFSETS and OFFSETS[key] not in channels:
            continue
        out[key] = value
    out["properties"] = {name: copy.deepcopy(entry) for name, _, entry in CHANNELS if name in channels}
    mixes = {m: c[m] for m in MIXES if m in c}
    live = {f for name, fields, _ in CHANNELS if name in channels for f in fields}
    for m in MIXES:
        if m in mixes and m in live:
            out[m] = mixes[m]
    return out


def _transform_key(key, channels):
    live = {f for name, fields, _ in CHANNELS if name in channels for f in fields}
    mixes = _mixes(key)
    out = {}
    for field, value in key.items():
        if field in MIXES:
            continue
        out[field] = value
    for m in MIXES:
        if m in live and (m in key or m == "mixScaleY" and "mixScaleX" in key):
            out[m] = mixes[m]
    curve = out.pop("curve", None)
    if curve is not None:
        out["curve"] = curve
    return out


def _slot_names(data):
    """4.3 slot names hold no ``/``: the editor writes ``-`` instead.  Return old -> new for renamed slots."""
    names = {s["name"] for s in data.get("slots", [])}
    renamed = {}
    for name in names:
        if "/" in name:
            new = name.replace("/", "-")
            if new in names or new in renamed.values():
                raise ValueError(f"Slot rename collides with an existing slot: {name} -> {new}")
            renamed[name] = new
    return renamed


def _rename_slots(data, renamed):
    if not renamed:
        return
    slot = lambda name: renamed.get(name, name)
    for s in data.get("slots", []):
        s["name"] = slot(s["name"])
    for c in data.get("path", []):
        c["target"] = slot(c["target"])
    for skin in data.get("skins", []):
        attachments = skin.get("attachments", {})
        skin["attachments"] = {slot(k): v for k, v in attachments.items()}
        for entries in skin["attachments"].values():
            for attachment in entries.values():
                if attachment.get("type") == "clipping" and "end" in attachment:
                    attachment["end"] = slot(attachment["end"])
    for anim in data.get("animations", {}).values():
        if "slots" in anim:
            anim["slots"] = {slot(k): v for k, v in anim["slots"].items()}
        for skin, slots in anim.get("attachments", {}).items():
            anim["attachments"][skin] = {slot(k): v for k, v in slots.items()}
        for key in anim.get("drawOrder", []):
            for offset in key.get("offsets", []):
                offset["slot"] = slot(offset["slot"])


def upgrade(data, target_version=TARGET_VERSION):
    """Rewrite 4.2-structured JSON (numbers already at 32-bit precision) as 4.3 JSON."""
    data = copy.deepcopy(data)
    _rename_slots(data, _slot_names(data))
    out = {}
    head = dict(data["skeleton"])
    head.pop("hash", None)
    head["spine"] = target_version
    out["skeleton"] = head
    targets = {c["target"] for c in data.get("ik", [])}
    out["bones"] = [dict(b, color=b.get("color", IK_TARGET_COLOR)) if b["name"] in targets else b for b in data["bones"]]
    if "slots" in data:
        out["slots"] = data["slots"]
    keyed = {}
    for anim in data.get("animations", {}).values():
        for name, keys in anim.get("transform", {}).items():
            keyed.setdefault(name, []).extend(keys)
    channels = {c["name"]: _active(c, keyed.get(c["name"], [])) for c in data.get("transform", [])}
    dropped = {name for name, used in channels.items() if not used}
    entries = []
    for kind in ("ik", "transform", "path"):
        for ordinal, c in enumerate(data.get(kind, [])):
            if kind == "transform" and c["name"] in dropped:
                continue
            if kind == "ik":
                record = {"type": "ik", "name": c["name"], "target": c["target"], "bones": c["bones"],
                          **{k: v for k, v in c.items() if k not in ("name", "order", "target", "bones")}}
            elif kind == "transform":
                record = _transform(c, channels[c["name"]])
            else:
                record = {"type": "path", "name": c["name"], "slot": c["target"], "bones": c["bones"],
                          **{k: v for k, v in c.items() if k not in ("name", "order", "target", "bones")}}
            entries.append((c.get("order", 0), record))
    entries.sort(key=lambda item: item[0])
    if entries:
        out["constraints"] = [record for _, record in entries]
    skins = []
    for skin in data.get("skins", []):
        skin = dict(skin)
        listed = [n for k in ("ik", "transform", "path") for n in skin.pop(k, []) if n not in dropped]
        if listed:
            skin["constraints"] = listed
        for slot in skin.get("attachments", {}).values():
            for attachment in slot.values():
                if attachment.get("type") == "linkedmesh" and "parent" in attachment:
                    attachment["source"] = attachment.pop("parent")
                if attachment.get("type") == "clipping":
                    attachment.setdefault("color", CLIPPING_COLOR)
        skins.append(skin)
    if skins:
        out["skins"] = skins
    if "events" in data:
        out["events"] = data["events"]
    if "animations" in data:
        # An attachment key naming an attachment no skin defines for its slot shows nothing; 4.3 writes it unnamed.
        defined = {}
        for skin in data.get("skins", []):
            for slot, entries in skin.get("attachments", {}).items():
                defined.setdefault(slot, set()).update(entries)
        animations = {}
        for name, anim in data["animations"].items():
            anim = dict(anim)
            for slot, timelines in anim.get("slots", {}).items():
                for key in timelines.get("attachment", []):
                    if key.get("name") is not None and key["name"] not in defined.get(slot, ()):
                        del key["name"]
            if "transform" in anim:
                timelines = {k: [_transform_key(key, channels[k]) for key in keys]
                             for k, keys in anim["transform"].items() if k not in dropped}
                if timelines:
                    anim["transform"] = timelines
                else:
                    anim.pop("transform")
            animations[name] = anim
        out["animations"] = animations
    head["hash"] = spine_json42.skeleton_hash(out)
    return out


def convert(skeleton, target_version=TARGET_VERSION):
    """Convert the dictionary returned by ``spine_binary38.read_skeleton`` to 4.3 JSON."""
    return upgrade(spine_json42.convert(skeleton, target_version, precision="float"), target_version)
