"""Express the synthetic 3.8 skeleton model as 3.8 JSON, omitting defaults as the editor does."""

BONE = dict(rotation=0, x=0, y=0, scaleX=1, scaleY=1, shearX=0, shearY=0, length=0, transform="normal", skin=False)
CONSTRAINT = dict(order=0, skin=False)
IK = dict(CONSTRAINT, mix=1, softness=0, compress=False, stretch=False, uniform=False)
TRANSFORM = dict(CONSTRAINT, local=False, relative=False, rotation=0, x=0, y=0, scaleX=0, scaleY=0, shearY=0,
                 rotateMix=1, translateMix=1, scaleMix=1, shearMix=1)
PATH = dict(CONSTRAINT, positionMode="percent", spacingMode="length", rotateMode="tangent", rotation=0, position=0,
            spacing=0, rotateMix=1, translateMix=1)
ATTACHMENT = dict(type="region", path=None, rotation=0, x=0, y=0, scaleX=1, scaleY=1, closed=False, constantSpeed=True,
                  deform=True, skin=None, color=None)


def record(source, defaults, skip=()):
    return {k: v for k, v in source.items() if k not in skip and not (k in defaults and v == defaults[k])}


def rgba(value):
    return f"{value:08x}"


def key(frame, defaults, last, **changed):
    out = record(dict(frame, **changed), dict(defaults, time=0), ("curve", "bendDirection"))
    if frame.get("bendDirection", 1) < 0:
        out["bendPositive"] = False
    curve = frame.get("curve", "linear")
    if curve != "linear" and not last:
        if curve == "stepped":
            out["curve"] = curve
        else:
            out.update({k: v for k, v, d in zip(("curve", "c2", "c3", "c4"), curve, (None, 0, 1, 1)) if v != d})
    return out


def keys(frames, defaults, change=lambda f: {}):
    return [key(f, defaults, i == len(frames) - 1, **change(f)) for i, f in enumerate(frames)]


def attachment(name, a):
    out = record(a, ATTACHMENT, ("weighted", "name", "color"))
    if a["name"] != name:
        out["name"] = a["name"]
    if a.get("color") is not None and not (a["type"] in ("region", "mesh", "linkedmesh") and a["color"] == 0xFFFFFFFF):
        out["color"] = rgba(a["color"])
    return out


def animation(anim):
    out = {}
    for t in anim["slots"]:
        change = dict(attachment=lambda f: {}, color=lambda f: dict(color=rgba(f["color"])),
                      twoColor=lambda f: dict(light=rgba(f["light"]), dark=f"{f['dark']:06x}"))[t["type"]]
        out.setdefault("slots", {}).setdefault(t["slot"], {})[t["type"]] = keys(t["frames"], {}, change)
    for t in anim["bones"]:
        default = 1 if t["type"] == "scale" else 0
        out.setdefault("bones", {}).setdefault(t["bone"], {})[t["type"]] = keys(
            t["frames"], dict(angle=0, x=default, y=default))
    for kind, defaults in (("ik", IK), ("transform", TRANSFORM)):
        for t in anim[kind]:
            out.setdefault(kind, {})[t["constraint"]] = keys(t["frames"], defaults)
    for t in anim["path"]:
        out.setdefault("path", {}).setdefault(t["constraint"], {})[t["type"]] = keys(t["frames"], PATH)
    for t in anim["deform"]:
        out.setdefault("deform", {}).setdefault(t["skin"], {}).setdefault(t["slot"], {})[t["attachment"]] = keys(
            t["frames"], dict(offset=0, vertices=[]))
    if anim["drawOrder"]:
        out["drawOrder"] = [record(f, dict(time=0, offsets=[])) for f in anim["drawOrder"]]
    if anim["events"]:
        out["events"] = [record(f, dict(time=0)) for f in anim["events"]]
    return out


def build(model):
    head = record(model["skeleton"], dict(fps=30), ("nonessential",))
    bones = [dict(record(b, dict(BONE, parent=None), ("color",)), color=rgba(b["color"])) for b in model["bones"]]
    slots = []
    for s in model["slots"]:
        slot = record(s, dict(attachment=None, blend="normal", color=0xFFFFFFFF, dark=None))
        if "color" in slot:
            slot["color"] = rgba(slot["color"])
        if "dark" in slot:
            slot["dark"] = f"{slot['dark']:06x}"
        slots.append(slot)
    return dict(
        skeleton=head, bones=bones, slots=slots,
        ik=[dict(record(c, IK, ("bendDirection",)), **({"bendPositive": False} if c["bendDirection"] < 0 else {}))
            for c in model["ik"]],
        transform=[record(c, TRANSFORM) for c in model["transform"]],
        path=[record(c, PATH) for c in model["path"]],
        skins=[dict(record(s, dict(bones=[], ik=[], transform=[], path=[]), ("attachments",)), attachments={
            slot: {name: attachment(name, a) for name, a in entries.items()}
            for slot, entries in s["attachments"].items()}) for s in model["skins"]],
        events={e["name"]: record(e, dict(int=0, float=0, string=None, audio=None, volume=1, balance=0), ("name",))
                for e in model["events"]},
        animations={a["name"]: animation(a) for a in model["animations"]})
