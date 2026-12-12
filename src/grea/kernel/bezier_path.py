"""Arc-length parameterized piecewise cubic Bezier paths.

Creator 2.4 position keys may carry ``motionPath`` control points. The editor
moves the node along the cubic Bezier chain through those points, with the
segment's eased progress mapped to travelled distance. This module holds only
the geometry, so conversion and comparison tools share one definition while
each keeps its own easing table.
"""
from bisect import bisect_left
import math

ARC_SAMPLES = 200


def _point(segment, phase):
    a, b, c, d = segment
    u = 1 - phase
    return tuple(u * u * u * w + 3 * u * u * phase * x + 3 * u * phase * phase * y + phase ** 3 * z
                 for w, x, y, z in zip(a, b, c, d))


def _lengths(segment):
    distances = [0.0]
    previous = segment[0]
    for step in range(1, ARC_SAMPLES + 1):
        current = _point(segment, step / ARC_SAMPLES)
        distances.append(distances[-1] + math.dist(previous, current))
        previous = current
    return distances


def motion_path(start, end, controls):
    """Return ``at(phase)`` for the path from ``start`` to ``end`` through ``controls``.

    ``controls`` holds Creator's flat entries ``[x, y, inX, inY, outX, outY]``.
    Phases outside 0..1 (overshooting easing) extend beyond the end points.
    """
    def knot(point):
        return point, point, point

    knots = [knot(tuple(start[:2])),
             *((tuple(entry[0:2]), tuple(entry[2:4]), tuple(entry[4:6])) for entry in controls),
             knot(tuple(end[:2]))]
    segments = [(a[0], a[2], b[1], b[0]) for a, b in zip(knots, knots[1:])]
    tables = [_lengths(segment) for segment in segments]
    ends = []
    for table in tables:
        ends.append((ends[-1] if ends else 0.0) + table[-1])

    def at(phase):
        # Creator extends past either end along the outer segment's chord
        # from the opposite control point, scaled by that segment's length.
        if phase < 0 or phase > 1:
            first = phase < 0
            index = 0 if first else len(segments) - 1
            segment = segments[index]
            tip, control = (segment[0], segment[2]) if first else (segment[3], segment[1])
            span = math.dist(tip, control)
            beyond = (-phase if first else phase - 1) * tables[index][-1]
            return tuple(t + (t - c) * beyond / span for t, c in zip(tip, control)) if span else tip
        total = ends[-1]
        if not total:
            return segments[0][0]
        distance = phase * total
        index = min(bisect_left(ends, distance), len(segments) - 1)
        local = distance - (ends[index - 1] if index else 0.0)
        table = tables[index]
        step = bisect_left(table, local)
        if step and table[step] != local:
            step = step - 1 + (local - table[step - 1]) / (table[step] - table[step - 1])
        return _point(segments[index], min(step, ARC_SAMPLES) / ARC_SAMPLES)

    return at


def sample_position_keys(keys, sample_rate, value_of, progress):
    """Lower position keys that carry ``motionPath`` to dense linear keys.

    ``value_of(raw)`` returns a key value as a list of numbers and
    ``progress(curve, u)`` the eased phase of one segment. Keys are emitted on
    the clip's frame grid from the first key; a ``constant`` segment holds its
    start value. Path samples are two-dimensional, as in Creator; plain
    segments keep the depth of their keys.
    """
    if not any(key.get('motionPath') for key in keys):
        return keys
    step = 1 / sample_rate
    result = []
    time = keys[0]['frame']
    for left, right in zip(keys, keys[1:]):
        start, end = left['frame'], right['frame']
        first, last = value_of(left['value']), value_of(right['value'])
        controls = left.get('motionPath') or []
        path = motion_path(first, last, controls) if controls else None
        constant = left.get('curve') == 'constant'
        while time < end - 1e-6:
            phase = 0.0 if constant else progress(left.get('curve'), (time - start) / (end - start))
            if path:
                # Path samples are Vec2: Creator leaves depth untouched there.
                value = list(path(phase))
            else:
                value = [a + (b - a) * phase for a, b in zip(first, last)]
            result.append({'frame': time, 'value': value, 'curve': 'constant' if constant else 'linear'})
            time += step
        time = max(time, end)
    result.append({'frame': keys[-1]['frame'], 'value': value_of(keys[-1]['value'])})
    return result
