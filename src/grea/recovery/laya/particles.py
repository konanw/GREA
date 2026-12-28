"""LayaAir particle systems as values for Unity's ParticleSystem. The file leaves out what equals the engine's default."""

import math

HALF_TURN = 180 / math.pi
# Source shape number -> Unity ParticleSystemShapeType: sphere, hemisphere, cone, box and circle.
SHAPES = {0: 0, 1: 2, 2: 4, 3: 5, 7: 10, 8: 10}
SHELL_SHAPES = (0, 1, 2)
CONSTANT, CURVE, TWO_CONSTANTS, TWO_CURVES = "constant", "curve", "constants", "curves"
ENDLESS = 100000.0  # seconds; the files write an unlimited lifetime as the text "Infinity"


def number(low, high=None):
    return dict(kind=CONSTANT, high=low) if high is None else dict(kind=TWO_CONSTANTS, low=low, high=high)


def curve(rows, scale=1.0):
    return [value for row in rows or [] for value in (row["key"], row["value"] * scale)] or [0, 0, 1, 0]


def curves(high, low=None, scale=1.0):
    return dict(kind=CURVE, highKeys=curve(high, scale)) if low is None else dict(kind=TWO_CURVES, highKeys=curve(high, scale), lowKeys=curve(low, scale))


def gradient(value):
    value = value or {}
    colors = [item for row in value.get("rgbs") or [] for item in (row["key"], *row["value"])] or [0, 1, 1, 1]
    alphas = [item for row in value.get("alphas") or [] for item in (row["key"], row["value"])] or [0, 1]
    return dict(colors=colors, alphas=alphas)


def convert(props):
    """(row for the importer, gaps) of one particle node."""
    gaps = []
    main, shape = props.get("main", {}), props.get("shape")
    base, three, four = main.get("bases", {}), main.get("vector3s", {}), main.get("vector4s", {})

    def start(name, default):
        return _spread(base, name, default, gaps)

    row = dict(duration=base.get("duration", 5), loop=base.get("looping", True), prewarm=base.get("prewarm", False), most=base.get("maxParticles", 1000),
               delay=number(base.get("startDelayMin", 0), base["startDelayMax"]) if base.get("startDelayType") == 1 else number(base.get("startDelay", 0)),
               lifetime=start("startLifetime", 5), speed=start("startSpeed", 5), gravity=base.get("gravityModifier", 0), rate=props.get("emission", {}).get("bases", {}).get("emissionRate", 10),
               emits=props.get("emission", {}).get("bases", {}).get("enable", False), scaling=base.get("scaleMode", 1), world=base.get("simulationSpace", 1) == 0,
               speedScale=base.get("simulationSpeed", 1), play=base.get("playOnAwake", True), seed=0 if base.get("autoRandomSeed", True) else main.get("randomSeed", 0))
    row["size"] = [start("startSize", 1)] if not base.get("threeDStartSize") else _axes(three, "startSize", base.get("startSizeType", 0), (1, 1, 1))
    if base.get("threeDStartRotation"):
        row["rotation"] = _axes(three, "startRotation", base.get("startRotationType", 0), (0, 0, 0), (1, -1, -1))
    else:
        row["rotation"] = [start("startRotation", 0)]
    if base.get("startColorType") in (1, 3, 4):
        gaps.append(("particle-start", f"startColor {base['startColorType']}"))
    if base.get("startColorType") == 2:
        row["color"] = [*four.get("startColorConstantMin", (0, 0, 0, 0)), *four.get("startColorConstantMax", (1, 1, 1, 1))]
    else:
        row["color"] = list(four.get("startColorConstant", (1, 1, 1, 1)))
    row["bursts"] = [value for burst in props.get("emission", {}).get("bursts") or [] for value in (burst["time"], burst["min"], burst["max"])]
    if shape and shape.get("bases", {}).get("enable"):
        row["shape"] = [_shape(shape, gaps)]
    _over_lifetime(props, row, gaps)
    row["renderer"] = [_renderer(props.get("renderer", {}))]
    return row, gaps


def _spread(base, name, default, gaps):
    def value(key, other):
        found = base.get(name + key, other)
        return found if isinstance(found, (int, float)) and math.isfinite(found) else ENDLESS

    kind = base.get(name + "Type", 0)
    if kind == 2:
        return number(value("ConstantMin", 0), value("ConstantMax", default))
    if kind:  # a curve over the duration: only its highest value is kept
        gaps.append(("particle-start", f"{name} {kind}"))
        return number(value("ConstantMax", default))
    return number(value("Constant", default))


def _axes(values, name, kind, default, signs=(1, 1, 1)):
    low, high = values.get(name + "ConstantMinSeparate", (0, 0, 0)), values.get(name + "ConstantMaxSeparate", default)
    single = values.get(name + "ConstantSeparate", default)
    return [number(low[axis] * signs[axis], high[axis] * signs[axis]) if kind == 2 else number(single[axis] * signs[axis]) for axis in range(3)]


def _shape(shape, gaps):
    base, kind = shape["bases"], shape.get("shapeType", 0)
    if kind not in SHAPES:
        gaps.append(("particle-shape", str(kind)))
    row = dict(kind=SHAPES.get(kind, 0), radius=base.get("radius", 1), angle=base.get("angle", 25 / HALF_TURN) * HALF_TURN, length=base.get("length", 5),
               arc=base.get("arc", 2 * math.pi) * HALF_TURN, box=[base.get(axis, 1) for axis in "xyz"], random=bool(base.get("randomDirection")), shell=bool(base.get("emitFromShell") or base.get("emitFromEdge")))
    if kind == 2 and base.get("emitType", 0):  # 1: base shell, 2: volume, 3: volume shell
        row["kind"], row["shell"] = (8 if base["emitType"] in (2, 3) else 4), base["emitType"] in (1, 3)
    return row


def _over_lifetime(props, row, gaps):
    def enabled(name):
        value = props.get(name)
        return value if value and value.get("bases", {}).get("enable") else None

    if value := enabled("colorOverLifetime"):
        color = value["color"]
        kind = color.get("type", 0)
        if kind in (1, 3):
            row["colorOver"] = [gradient(color.get("gradientMax") if kind == 3 else color.get("gradient")), *([gradient(color.get("gradientMin"))] if kind == 3 else [])]
        else:
            pick = [color.get("constantMax" if kind == 2 else "constant", (1, 1, 1, 1)), *([color.get("constantMin", (1, 1, 1, 1))] if kind == 2 else [])]
            row["colorOver"] = [dict(colors=[0, *tint[:3]], alphas=[0, tint[3]]) for tint in pick]
    if value := enabled("sizeOverLifetime"):
        size = value["size"]
        kind, apart = size.get("type", 0), size.get("separateAxes")
        names = ("gradientX", "gradientY", "gradientZ") if apart else ("gradient",)
        if kind == 1:
            low, high = (size.get(name) for name in (("constantMinSeparate", "constantMaxSeparate") if apart else ("constantMin", "constantMax")))
            row["sizeOver"] = [number(a, b) for a, b in zip(low, high)] if apart else [number(low or 0, high or 1)]
        else:
            row["sizeOver"] = [curves((size.get(name + "Max") or size.get(name) or {}).get("sizes"), (size.get(name + "Min") or {}).get("sizes")) if kind == 2
                               else curves((size.get(name) or {}).get("sizes")) for name in names]
    if value := enabled("velocityOverLifetime"):
        row["velocityOver"], row["velocityWorld"] = _vector(value["velocity"], "velocitys", (-1, 1, 1)), value["bases"].get("space", 0) == 1
    if value := enabled("rotationOverLifetime"):
        turn = value["angularVelocity"]
        # Without separate axes the billboard turns around the view direction.
        row["rotationOver"] = _vector(turn, "angularVelocitys", (1, -1, -1)) if turn.get("separateAxes") else [_single(turn, "angularVelocitys")]
    if value := enabled("textureSheetAnimation"):
        frame, tiles = value.get("frame", {}), value.get("vector2s", {}).get("tiles", (1, 1))
        count = max(1, tiles[0] * tiles[1])
        kind = frame.get("type", 0)
        if kind in (1, 3):
            over = curves(((frame.get("overTimeMax") if kind == 3 else frame.get("overTime")) or {}).get("frames"), (frame.get("overTimeMin") or {}).get("frames") if kind == 3 else None, 1 / count)
        else:
            over = number(frame.get("constantMin", 0) / count, frame.get("constantMax", 0) / count) if kind == 2 else number(frame.get("constant", 0) / count)
        first = value.get("startFrame", {})
        begin = number(first.get("constantMin", 0) / count, first.get("constantMax", 0) / count) if first.get("type") == 1 else number(first.get("constant", 0) / count)
        row["sheet"] = [dict(tiles=[int(tile) for tile in tiles], frame=over, start=begin, cycles=value.get("bases", {}).get("cycles", 1))]


def _single(value, rows, scale=1.0):
    kind = value.get("type", 0)
    if kind == 0:
        return number(value.get("constant", 0) * scale)
    if kind == 2:
        return number(value.get("constantMin", 0) * scale, value.get("constantMax", 0) * scale)
    if kind == 3:
        return curves((value.get("gradientMax") or {}).get(rows), (value.get("gradientMin") or {}).get(rows), scale)
    return curves((value.get("gradient") or {}).get(rows), None, scale)


def _vector(value, rows, signs):
    kind = value.get("type", 0)
    plain = (0, 0, 0)

    def constants(name):
        found = value.get(name + "Separate", value.get(name, plain))
        return found if isinstance(found, (list, tuple)) else plain

    if kind == 0:
        return [number(part * sign) for part, sign in zip(constants("constant"), signs)]
    if kind == 2:
        return [number(low * sign, high * sign) for low, high, sign in zip(constants("constantMin"), constants("constantMax"), signs)]
    return [curves((value.get(f"gradient{axis}Max") or value.get(f"gradient{axis}") or {}).get(rows), (value.get(f"gradient{axis}Min") or {}).get(rows), sign) if kind == 3
            else curves((value.get(f"gradient{axis}") or {}).get(rows), None, sign) for axis, sign in zip("XYZ", signs)]


def _renderer(value):
    base, files = value.get("bases", {}), value.get("resources", {})
    return dict(mode=base.get("renderMode", 0), stretch=base.get("stretchedBillboardLengthScale", 2), stretchSpeed=base.get("stretchedBillboardSpeedScale", 0),
                order=base.get("sortingFudge", 0), align=base.get("alignment", 0), material=files.get("material"), mesh=files.get("mesh"))
