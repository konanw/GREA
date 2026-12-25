"""Sample a legacy ``AnimationClip``, the kind an ``Animation`` component plays.

A legacy clip keeps one list of key frames per animated property, under the plain path of the node, instead of the packed
stores ``unity_animation.sample_clip`` reads. Rotations may also be stored compressed: key times as whole hundredths of
a second, each as the step from the one before, and quaternions of 32 bits without their largest component. The result has the shape
``sample_clip`` returns, so the caller does not have to know which kind a clip is.
"""
import math
import zlib
from bisect import bisect_right

TIME_UNIT = 0.01  # a compressed key time is stored in hundredths of a second


def path_hash(path):
    """The number a packed clip, an Avatar and a mesh use for a node path."""
    return zlib.crc32(path.encode("utf-8", "surrogateescape"))


def _number(data, bit, count):
    """``count`` bits of ``data`` from position ``bit``, the lowest first."""
    first, last = bit >> 3, (bit + count + 7) >> 3
    return int.from_bytes(data[first:last], "little") >> (bit & 7) & ((1 << count) - 1)


def unpack_integers(packed):
    data, bits = bytes(packed["m_Data"]), packed["m_BitSize"]
    return [_number(data, i * bits, bits) if bits else 0 for i in range(packed["m_NumItems"])]


def unpack_quaternions(packed):
    """32 bits per quaternion: two for the component left out, one for its sign, then the others at 10, 10 and 9 bits."""
    data, result = bytes(packed["m_Data"]), []
    for i in range(packed["m_NumItems"]):
        bit = i * 32
        flags, bit = _number(data, bit, 3), bit + 3
        largest, total, value = flags & 3, 0.0, [0.0] * 4
        for part in range(4):
            if part == largest:
                continue
            size = 9 if (largest + 1) % 4 == part else 10
            value[part] = _number(data, bit, size) / (0.5 * ((1 << size) - 1)) - 1
            total += value[part] ** 2
            bit += size
        value[largest] = math.sqrt(max(0.0, 1 - total)) * (-1 if flags & 4 else 1)
        result.append(value)
    return result


def _components(value):
    return [value[key] for key in "xyzw" if key in value]


def _sample_curve(keys, times):
    """The value of one Unity curve at each time: cubic Hermite segments, held flat where a slope is infinite."""
    starts = [key["time"] for key in keys]
    points = [(_components(key["value"]), _components(key["inSlope"]), _components(key["outSlope"])) for key in keys]
    result = []
    for moment in times:
        i = bisect_right(starts, moment) - 1
        if i < 0 or i >= len(keys) - 1:
            result.append(points[0 if i < 0 else -1][0])
            continue
        length = max(starts[i + 1] - starts[i], 1e-9)
        u = (moment - starts[i]) / length
        (begin, _, leave), (end, arrive, _) = points[i], points[i + 1]
        if not all(math.isfinite(slope) for slope in (*leave, *arrive)):
            result.append(begin)
            continue
        a, b = 2 * u**3 - 3 * u**2 + 1, (u**3 - 2 * u**2 + u) * length
        c, d = -2 * u**3 + 3 * u**2, (u**3 - u**2) * length
        result.append([a * p + b * m + c * q + d * n for p, m, q, n in zip(begin, leave, end, arrive)])
    return result


def _sample_quaternions(starts, values, times):
    """Compressed rotation keys at each time, blended along the shorter way."""
    aligned = [values[0]]
    for value in values[1:]:
        aligned.append([-part for part in value] if sum(a * b for a, b in zip(value, aligned[-1])) < 0 else value)
    result = []
    for moment in times:
        i = min(max(bisect_right(starts, moment) - 1, 0), len(starts) - 1)
        j = min(i + 1, len(starts) - 1)
        length = starts[j] - starts[i]
        u = min(max((moment - starts[i]) / length, 0.0), 1.0) if length > 0 else 0.0
        result.append([a * (1 - u) + b * u for a, b in zip(aligned[i], aligned[j])])
    return result


def curve_paths(clip):
    """``(paths with a rotation, every path)`` of the nodes a legacy clip moves."""
    turned = [row["path"] for name in ("m_RotationCurves", "m_EulerCurves") for row in clip.get(name) or ()]
    turned += [row["m_Path"] for row in clip.get("m_CompressedRotationCurves") or ()]
    moved = [row["path"] for name in ("m_PositionCurves", "m_ScaleCurves") for row in clip.get(name) or ()]
    return turned, turned + moved


def sample_legacy_clip(clip, frame_times, euler_to_quat, *, fps=None):
    """As ``unity_animation.sample_clip``, which hands in its own ``frame_times`` and ``euler_to_quat``."""
    curves = [(kind, row["path"], row["curve"]["m_Curve"]) for name, kind in (
        ("m_PositionCurves", "translation"), ("m_ScaleCurves", "scale"), ("m_EulerCurves", "euler"),
        ("m_RotationCurves", "rotation")) for row in clip.get(name) or () if row["curve"]["m_Curve"]]
    compressed = []
    for row in clip.get("m_CompressedRotationCurves") or ():
        clock, starts = 0, []
        for step in unpack_integers(row["m_Times"]):
            clock += step
            starts.append(clock * TIME_UNIT)
        values = unpack_quaternions(row["m_Values"])
        if len(starts) != len(values):
            raise ValueError("%d key times for %d compressed rotations" % (len(starts), len(values)))
        if starts:
            compressed.append((row["m_Path"], starts, values))
    end = max([keys[-1]["time"] for _, _, keys in curves] + [starts[-1] for _, starts, _ in compressed] + [0.0])
    times = frame_times(0.0, end, fps or clip.get("m_SampleRate"))

    transforms, deviation = {}, 0.0

    def put(path, kind, frames):
        nonlocal deviation
        if kind == "rotation":
            lengths = [math.sqrt(sum(part * part for part in frame)) or 1.0 for frame in frames]
            deviation = max([deviation, *(abs(length - 1) for length in lengths)])
            frames = [[part / length for part in frame] for frame, length in zip(frames, lengths)]
        transforms.setdefault(path_hash(path), {})[kind] = frames

    for kind, path, keys in curves:
        frames = _sample_curve(keys, times)
        if kind == "euler":
            kind, frames = "rotation", [list(euler_to_quat(*frame)) for frame in frames]
        put(path, kind, frames)
    for path, starts, values in compressed:
        put(path, "rotation", _sample_quaternions(starts, values, times))
    other = len(clip.get("m_FloatCurves") or ()) + len(clip.get("m_PPtrCurves") or ())
    return dict(times=times, transforms=transforms, other=other, maxQuaternionDeviation=deviation)
