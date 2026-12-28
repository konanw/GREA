"""Read LayaAir animation clips: every track with its path, target, properties and keys, as stored."""

from grea.kernel.errors import fail

from .chunks import Chunks

VERSIONS = {"LAYAANIMATION:04": "f", "LAYAANIMATION:COMPRESSION_04": "e", "LAYAANIMATION:COMPRESSION_X4": "e", "LAYAANIMATION:WEIGHT_04": "f"}
NUMBER, POSITION, ROTATION, SCALE, ANGLES = range(5)
WIDTH = {NUMBER: 1, POSITION: 3, ROTATION: 4, SCALE: 3, ANGLES: 3}


def read(data, name=""):
    """dict(name, duration, loop, rate, tracks=[dict(path, owner, properties, kind, keys)], events) of one clip.

    Tracks of a weighted clip also have ``weights``: for each key its modes (0 none, 1 in, 2 out, 3 both) and the two weights."""
    chunks = Chunks(data, name)
    code = VERSIONS.get(chunks.version)
    if not code:
        fail("LAYA_CLIP_VERSION", name, f"Unsupported animation version {chunks.version}")
    short = chunks.version.endswith("_X4")
    broken = None  # numbers of the keys whose two tangents differ; None when every key stores both
    if short:
        offset = chunks.take("I")
        if offset:
            back, chunks.position = chunks.position, offset
            broken = {chunks.take("H") for _ in range(chunks.take("H"))}
            chunks.position = back
    clip = None
    for _ in range(chunks.blocks):  # the engine reads clips in order; their block table is not kept up to date
        block = chunks.string()
        if block != "ANIMATIONS":
            fail("LAYA_FILE", name, f"Unknown block {block}")
        clip = _clip(chunks, code, short, broken, chunks.version.endswith("WEIGHT_04"))
    return clip


def _clip(chunks, code, short, broken, weighted=False):
    times = [chunks.take("f") for _ in range(chunks.take("H"))]
    small = short and len(times) <= 256
    clip = dict(name=chunks.string(), duration=chunks.take("f"), loop=bool(chunks.take("B")), rate=chunks.take("h"), tracks=[], events=[])
    number = 0
    for _ in range(chunks.take("h")):
        kind = chunks.take("B")
        if kind not in WIDTH:
            fail("LAYA_CLIP_TRACK", chunks.name, f"Unknown track type {kind}")
        width = WIDTH[kind]
        path = [chunks.string() for _ in range(chunks.take("H"))]
        owner = chunks.string()
        properties = [chunks.string() for _ in range(chunks.take("H"))]
        keys, weights = [], []
        for _ in range(chunks.take("H")):
            number += 1
            time = times[chunks.take("B" if small else "H")]
            entering = _values(chunks, code, width)
            # A packed rotation key always stores one tangent.
            same = short and (kind == ROTATION or (broken is not None and number not in broken))
            leaving = entering if same else _values(chunks, code, width)
            keys.append((time, entering, leaving, _values(chunks, code, width)))
            if weighted:
                weights.append((_values(chunks, "B", width), _values(chunks, code, width), _values(chunks, code, width)))
        clip["tracks"].append(dict(path="/".join(part for part in path if part), owner=owner, properties=properties, kind=kind, keys=keys, **(dict(weights=weights) if weighted else {})))
    for _ in range(chunks.take("H")):
        event = dict(time=min(clip["duration"], chunks.take("f")), name=chunks.string(), values=[])
        for _ in range(chunks.take("H")):
            what = chunks.take("B")
            event["values"].append(bool(chunks.take("B")) if what == 0 else chunks.take("i") if what == 1 else chunks.take("f") if what == 2 else chunks.string())
        clip["events"].append(event)
    return clip


def _values(chunks, code, width):
    values = chunks.take(f"{width}{code}")
    return (values,) if width == 1 else values
