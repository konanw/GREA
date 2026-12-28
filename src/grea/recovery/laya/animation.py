"""Decode a LayaAir ``LAYAANIMATION`` clip (WEIGHT_05 / WEIGHT_04 / 04).

Each clip holds a shared time table and a list of channels. A channel targets a
node by a path of names and animates one transform property; its keys carry a
value plus an in- and out-tangent per component. Interpolation is Hermite, and an
infinite tangent marks a stepped segment. WEIGHT_05 adds an optional per-channel
prelude and per-key weight data, which are read past but not used here.

Format from the public MIT LayaAir 3.x source ``AnimationClipParser04.ts``.
"""

import struct

from .model import LayaModelError, read_header

# Track type -> number of value components.
_TYPE_COMPONENTS = {0: 1, 1: 3, 2: 4, 3: 3, 4: 3, 5: 2, 6: 3, 7: 4, 8: 4}


class LayaAnimationError(ValueError):
    """The bytes are not a supported LAYAANIMATION clip."""


def parse_clip(data):
    """Decode a LAYAANIMATION buffer into a readable clip dict.

    Returns ``{"name", "duration", "loop", "fps", "tracks", "weightedKeys"}`` where
    each track is ``{"path", "owner", "property", "type", "times", "values",
    "inTangents", "outTangents"}``.
    """
    reader, version, _data_offset, _blocks, strings, cursor = read_header(data)
    weight05 = version.endswith("WEIGHT_05")
    if not weight05 and not version.endswith("WEIGHT_04") and version != "LAYAANIMATION:04":
        raise LayaAnimationError(f"unsupported animation variant {version!r}")
    plain04 = version == "LAYAANIMATION:04"

    def name_of(index):
        if not 0 <= index < len(strings):
            raise LayaModelError(f"string index {index} is out of range ({len(strings)})")
        return strings[index]

    position = cursor
    if name_of(reader.u16(position)) != "ANIMATIONS":
        raise LayaAnimationError("not an ANIMATIONS block")
    position += 2
    time_count = reader.u16(position)
    position += 2
    times_table = [reader.f32(position + i * 4) for i in range(time_count)]
    position += 4 * time_count

    clip_name = name_of(reader.u16(position))
    duration, loop, fps, channel_count = struct.unpack_from("<fbhh", data, position + 2)
    position += 11

    tracks = []
    weighted_keys = 0
    for _ in range(channel_count):
        position, track, weighted = _read_channel(
            reader, data, position, strings, name_of, times_table, weight05, plain04
        )
        tracks.append(track)
        weighted_keys += weighted
    return {
        "name": clip_name,
        "duration": float(duration),
        "loop": bool(loop),
        "fps": int(fps),
        "tracks": tracks,
        "weightedKeys": weighted_keys,
    }


def _read_channel(reader, data, position, strings, name_of, times_table, weight05, plain04):
    if weight05:
        for _ in range(2):  # two optional per-channel fields
            flag = data[position]
            position += 3 if flag == 1 else 1
        position += 1 + 2 * data[position]  # a parameter list

    track_type = data[position]
    path_count = reader.u16(position + 1)
    position += 3
    path = [name_of(reader.u16(position + i * 2)) for i in range(path_count)]
    position += 2 * path_count
    owner = name_of(reader.u16(position))
    property_count = reader.u16(position + 2)
    position += 4
    property_name = ".".join(name_of(reader.u16(position + i * 2)) for i in range(property_count))
    position += 2 * property_count
    key_count = reader.u16(position)
    position += 2

    if track_type not in _TYPE_COMPONENTS:
        raise LayaAnimationError(f"unknown keyframe type {track_type}")
    components = _TYPE_COMPONENTS[track_type]

    times, values, in_tangents, out_tangents = [], [], [], []
    weighted = 0
    for _ in range(key_count):
        times.append(times_table[reader.u16(position)])
        floats = [reader.f32(position + 2 + i * 4) for i in range(3 * components)]
        in_tangents.append(tuple(floats[0:components]))
        out_tangents.append(tuple(floats[components : 2 * components]))
        values.append(tuple(floats[2 * components : 3 * components]))
        position += 2 + 12 * components
        if plain04:
            continue
        position, key_weighted = _skip_weight(data, position, track_type, components, weight05)
        weighted += key_weighted
    track = {
        "path": path,
        "owner": owner,
        "property": property_name,
        "type": track_type,
        "times": times,
        "values": values,
        "inTangents": in_tangents,
        "outTangents": out_tangents,
    }
    return position, track, weighted


def _skip_weight(data, position, track_type, components, weight05):
    """Advance past a key's optional weight payload; return (position, 1 if weighted)."""
    if track_type == 0:
        weight = data[position]
        position += 1
        if weight05:
            position += 4 * ((weight in (1, 3)) + (weight in (2, 3)))
        else:
            position += 8
        return position, int(weight != 0)
    weight = 1
    if weight05:
        weight = data[position]
        position += 1
    if weight == 1:
        weighted = int(any(data[position : position + components]))
        position += 9 * components
        return position, weighted
    return position, 0
