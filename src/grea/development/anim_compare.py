"""Compare a reference time series (anim reference) with Player node states recorded frame by frame (play probe
capture-sequence with `track`).

Reference node paths map to Player paths through an explicit table, a root path (reference "." = the root,
"a/b" = <root>/a/b) and unique name suffixes. The Player frame that matches reference time 0 is given (--align
start) or searched (--align auto: the offset with the smallest normalized deviation). Each Player frame is paired
with the reference at the same elapsed time on the chosen clock (game time by default, so fixed-step captures pair
one to one). Per track: maximum and mean deviation, the frame of the maximum, frames over tolerance; per node and
property: start and end of motion on both sides; overall: animation duration on both sides and their difference.
Writes anim-compare.json, frames.csv (every compared value) and one curve plot per track.
"""

import csv
import json
import math
import re
from pathlib import Path

CONTRACT = 'grea-anim-compare/1'
DEFAULT_TOLERANCE = dict(position=2.0, scale=0.02, angle=1.0, opacity=8.0, color=8.0, size=2.0, fill=0.02, other=0.01)
PROPERTY_GROUP = {'x': 'position', 'y': 'position', 'z': 'position', 'scaleX': 'scale', 'scaleY': 'scale', 'angle': 'angle',
                  'opacity': 'opacity', 'color.r': 'color', 'color.g': 'color', 'color.b': 'color', 'width': 'size',
                  'height': 'size', 'fillRange': 'fill', 'active': 'active', 'spriteFrame': 'sprite'}
MISSING_PENALTY = 10.0


# ---- inputs ----------------------------------------------------------------------------------------------------

def load_reference(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not isinstance(data.get('tracks'), list) or not data.get('fps'):
        raise ValueError('Expected an anim reference document (anim-reference.json)')
    return data


def load_states(path):
    """Frames [{index, time, unscaledTime, real, nodes: {path: node}}] and the capture manifest."""
    path = Path(path)
    if path.is_dir():
        manifest_path = path / 'sequence.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.is_file() else {}
        files = sorted(path.glob('state-*.json'), key=lambda p: int(re.sub(r'\D', '', p.stem) or 0))
        if not files:
            raise ValueError(f'No state-NNNNN.json in {path}; capture with track paths')
        frames = [json.loads(f.read_text(encoding='utf-8')) for f in files]
    else:
        data = json.loads(path.read_text(encoding='utf-8'))
        manifest = {k: v for k, v in data.items() if k != 'frames'} if isinstance(data, dict) else {}
        frames = data['frames'] if isinstance(data, dict) else data
    out = []
    for i, frame in enumerate(frames):
        nodes = frame.get('nodes') or []
        out.append(dict(index=frame.get('index', i), time=frame.get('time'), unscaledTime=frame.get('unscaledTime'),
                        real=frame.get('real'), timeScale=frame.get('timeScale'), tweens=frame.get('tweens'),
                        nodes={n['p']: n for n in nodes if isinstance(n, dict) and 'p' in n}))
    if not out:
        raise ValueError('No state frames')
    return out, manifest


def parse_tolerances(text):
    tolerance = dict(DEFAULT_TOLERANCE)
    if not text:
        return tolerance
    items = json.loads(text) if text.strip().startswith('{') else dict(part.split('=', 1) for part in text.split(','))
    for key, value in items.items():
        if key.strip() not in tolerance:
            raise ValueError(f'Unknown tolerance {key!r}; use {", ".join(tolerance)}')
        tolerance[key.strip()] = float(value)
    return tolerance


# ---- node mapping ----------------------------------------------------------------------------------------------

def _plain(path):
    return re.sub(r'#\d+(?=/|$)', '', path)


def resolve_mapping(reference_nodes, test_paths, mapping=None, root=None):
    """reference node -> (test path or None, how)."""
    mapping = mapping or {}
    resolved = {}
    plain = {}
    for path in test_paths:
        plain.setdefault(_plain(path), []).append(path)
    for node in reference_nodes:
        target, how = None, None
        if node in mapping:
            wanted = mapping[node]
            if wanted.startswith('re:'):
                regex = re.compile(wanted[3:])
                found = sorted(p for p in test_paths if regex.search(p))
                target, how = (found[0], 'map-regex') if found else (None, 'map-regex-unmatched')
            else:
                target, how = wanted, 'map' if wanted in test_paths else 'map-missing'
        elif root and node == '.':
            target, how = root, 'root' if root in test_paths else 'root-missing'
        elif root and (root + '/' + node) in test_paths:
            target, how = root + '/' + node, 'root'
        else:
            suffix = '/' + node.lstrip('./')
            scope = [p for p in test_paths if not root or p == root or p.startswith(root + '/')]
            found = [p for p in scope if p.endswith(suffix) or _plain(p).endswith(suffix)] if node != '.' else []
            if len(found) == 1:
                target, how = found[0], 'name'
            elif found:
                found.sort(key=len)
                target, how = found[0], f'name-ambiguous({len(found)})'
            else:
                how = 'unmapped'
        resolved[node] = (target, how)
    return resolved


# ---- values ----------------------------------------------------------------------------------------------------

def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def test_value(node, prop, options):
    """The Player value matching a reference property, in reference units, or None."""
    if node is None:
        return None
    position = {'local': 'lp', 'anchored': 'ap', 'screen': 'sc'}[options['position']]
    if prop in ('x', 'y', 'z'):
        vector = node.get(position)
        axis = 'xyz'.index(prop)
        return vector[axis] if isinstance(vector, list) and len(vector) > axis else None
    if prop in ('scaleX', 'scaleY'):
        scale = node.get('s')
        return scale['XY'.index(prop[-1])] if isinstance(scale, list) else None
    if prop == 'angle':
        return node.get('rz')
    if prop == 'opacity':
        alpha = node.get('ea' if options['alpha'] == 'effective' else 'a')
        return alpha * 255 if _num(alpha) else None
    if prop.startswith('color.'):
        color = node.get('col')
        return color['rgb'.index(prop[-1])] * 255 if isinstance(color, list) else None
    if prop == 'active':
        return node.get('on')
    if prop == 'spriteFrame':
        return node.get('spr')
    if prop in ('width', 'height'):
        size = node.get('sz')
        return size[0 if prop == 'width' else 1] if isinstance(size, list) else None
    if prop == 'fillRange':
        return node.get('fill')
    members = node.get('m') or {}
    return members.get(prop)


def deviation(prop, reference, test):
    """Signed or absolute difference in reference units; None when one side is missing."""
    if reference is None or test is None:
        return None
    if prop == 'active':
        return 0.0 if bool(reference) == bool(test) else 1.0
    if prop == 'spriteFrame':
        a, b = str(reference).lower(), str(test).lower()
        return 0.0 if a == b or a.rsplit('/', 1)[-1] == b.rsplit('/', 1)[-1] else 1.0
    if not (_num(reference) and _num(test)):
        return 0.0 if reference == test else 1.0
    if prop == 'angle':
        return abs((test - reference + 180) % 360 - 180)
    if prop == 'fillRange':
        return abs(abs(test) - abs(reference))
    return abs(test - reference)


def tolerance_for(prop, tolerances):
    group = PROPERTY_GROUP.get(prop, 'other')
    if group in ('active', 'sprite'):
        return 0.5
    return tolerances[group]


class Series:
    """A reference track sampled at arbitrary times; numeric values interpolate linearly, others hold."""

    def __init__(self, track, fps):
        self.track, self.fps = track, fps
        self.values = track['values']
        self.weights = track.get('startWeights')
        self.numeric = track.get('type') == 'number'
        self.start_value = None

    def at(self, time):
        f = time * self.fps
        i = max(0, min(len(self.values) - 1, int(math.floor(f + 1e-6))))
        if not self.numeric or i + 1 >= len(self.values):
            return self._value(i)
        u = f - i
        if u < 1e-6:
            return self._value(i)
        a, b = self._value(i), self._value(i + 1)
        if not (_num(a) and _num(b)):
            return a
        return a + (b - a) * u

    def _value(self, i):
        value = self.values[i]
        if self.weights and _num(value):
            weight = self.weights[i]
            if weight:
                if self.start_value is None:
                    return None
                return value + weight * self.start_value
        return value

    def resolve_start(self, observe, times):
        """S for a start-unknown track: the Player value at the first reference frame weighted by S."""
        self.start_value = None
        if not self.weights:
            return None
        for i, weight in enumerate(self.weights):
            if abs(weight) >= 0.5:
                observed = observe(i / self.fps)
                if _num(observed):
                    self.start_value = (observed - self.values[i]) / weight
                return self.start_value
        return None


def _clock(frame, origin, clock, fps, index):
    if clock == 'index':
        return (index - origin['position']) / fps
    key = dict(game='time', unscaled='unscaledTime', real='real')[clock]
    a, b = frame.get(key), origin['frame'].get(key)
    if not (_num(a) and _num(b)):
        return (index - origin['position']) / fps
    return a - b


# ---- comparison ------------------------------------------------------------------------------------------------

def compare_window(reference, frames, mapping, start, options, tolerances, record=False):
    """Deviation statistics for the Player frames from `start` on, paired with the reference by elapsed time."""
    fps = reference['fps']
    duration = (reference['frames'] - 1) / fps + options['tail']
    origin = dict(frame=frames[start], position=start)
    times = []
    for k in range(start, len(frames)):
        t = _clock(frames[k], origin, options['clock'], options['test_fps'], k)
        if t > duration + 1e-6:
            break
        times.append((k, t))
    tracks, score, count = [], 0.0, 0
    for track in reference['tracks']:
        prop = track['property']
        if options['properties'] and prop not in options['properties'] and PROPERTY_GROUP.get(prop) not in options['properties']:
            continue
        if PROPERTY_GROUP.get(prop) is None and not prop.startswith('m:'):
            if not record:
                continue
        path, how = mapping.get(track['node'], (None, 'unmapped'))
        series = Series(track, fps)
        tolerance = tolerance_for(prop, tolerances)

        def observe(t, path=path, prop=prop):
            k = next((k for k, kt in times if kt >= t - 0.5 / fps), None)
            return None if k is None else test_value(frames[k]['nodes'].get(path), prop, options)

        series.resolve_start(observe, times)
        offset = 0.0
        if options['position_mode'] == 'relative' and prop in ('x', 'y', 'z') and not series.weights:
            # Median Player - reference difference before the reference starts moving (a constant layout offset,
            # robust to a frame shown before the first sample); the whole window when it moves at once.
            pairs = [(t, series.at(t), test_value(frames[k]['nodes'].get(path), prop, options)) for k, t in times]
            pairs = [(t, r, v) for t, r, v in pairs if _num(r) and _num(v)]
            moved = departure([r for _, r, _ in pairs], prop, _threshold(prop, tolerance), pairs[0][1]) if pairs else None
            diffs = sorted(v - r for _, r, v in (pairs[:moved] if moved else pairs))
            if diffs:
                offset = diffs[len(diffs) // 2]
        rows, worst, total, over, missing, compared = [], None, 0.0, 0, 0, 0
        for k, t in times:
            r = series.at(t)
            v = test_value(frames[k]['nodes'].get(path), prop, options) if path else None
            if _num(v) and prop in ('x', 'y', 'z'):
                v -= offset
            d = deviation(prop, r, v)
            if d is None:
                missing += 1
                score += MISSING_PENALTY if r is not None else 0
                count += 1 if r is not None else 0
            else:
                compared += 1
                total += d
                score += min(MISSING_PENALTY, d / tolerance if tolerance else d)
                count += 1
                if d > tolerance + 1e-9:
                    over += 1
                if worst is None or d > worst[0]:
                    worst = (d, k, t, r, v)
            if record:
                rows.append((k, t, r, v, d))
        row = dict(node=track['node'], test=path, mapping=how, property=prop, tolerance=tolerance,
                   source=track.get('source'), compared=compared, missing=missing, framesOver=over,
                   maxDeviation=None if worst is None else round(worst[0], 4),
                   atTestFrame=None if worst is None else worst[1], atTime=None if worst is None else round(worst[2], 4),
                   referenceAtMax=None if worst is None else _round(worst[3]), testAtMax=None if worst is None else _round(worst[4]),
                   meanDeviation=None if not compared else round(total / compared, 4))
        if series.weights:
            row['resolvedStart'] = _round(series.start_value)
        if offset:
            row['positionOffset'] = round(offset, 3)
        unsupported = PROPERTY_GROUP.get(prop) is None
        if path is None:
            row['status'] = 'unmapped'
        elif unsupported and compared == 0:
            row['status'] = 'not-compared'
        elif compared == 0:
            row['status'] = 'missing'
        else:
            row['status'] = 'passed' if over == 0 and missing == 0 else 'failed'
        if record:
            row['rows'] = rows
        tracks.append(row)
    # Reference time not covered by Player frames (capture ends early) counts as missing for alignment scores.
    covered = times[-1][1] if times else 0.0
    uncovered = max(0, int(round((duration - options['tail'] - covered) * fps)))
    scored = sum(1 for row in tracks if row['test'] is not None and PROPERTY_GROUP.get(row['property']))
    score += uncovered * scored * MISSING_PENALTY
    count += uncovered * scored
    return tracks, (score / count if count else math.inf), times


def _round(value, digits=4):
    return round(value, digits) if _num(value) else value


def _threshold(prop, tolerance):
    return 0.25 * tolerance if PROPERTY_GROUP.get(prop) not in ('active', 'sprite') else 0.5


def departure(values, prop, threshold, initial):
    """First index whose value leaves `initial` by more than `threshold`, after at least one frame at `initial`
    (frames before the series reaches its start value, e.g. a node shown once before its first sample, are skipped).
    Slow motions count once their accumulated change passes the threshold."""
    settled = False
    for i, value in enumerate(values):
        d = deviation(prop, initial, value)
        if d is None:
            settled = False
            continue
        if d <= threshold:
            settled = True
        elif settled:
            return i
    return None


def motion_start(reference, frames, mapping, options, tolerances):
    """Player frame matching reference time 0: per mapped track, the frame at which the Player value leaves the
    reference value of time 0 minus the frame at which the reference leaves it. The largest cluster of these
    offsets (within one frame) wins, earliest on ties, so tracks that are missing or broken on the Player side do
    not move the start. None when no Player track leaves its start value."""
    candidates = []
    fps = options['test_fps']
    for track in reference['tracks']:
        prop = track['property']
        path = mapping.get(track['node'], (None,))[0]
        if path is None or PROPERTY_GROUP.get(prop) is None:
            continue
        if options['properties'] and prop not in options['properties'] and PROPERTY_GROUP.get(prop) not in options['properties']:
            continue
        if track.get('startWeights') and track['startWeights'][0]:
            continue  # start value unknown until aligned
        threshold = _threshold(prop, tolerance_for(prop, tolerances))
        series = Series(track, reference['fps'])
        reference_values = [series.at(i / fps) for i in range(int(round((reference['frames'] - 1) / reference['fps'] * fps)) + 1)]
        values = [test_value(f['nodes'].get(path), prop, options) for f in frames]
        if prop in ('x', 'y', 'z') and options['position_mode'] == 'relative':
            initial_test = next((v for v in values if v is not None), None)
            initial_ref = reference_values[0]
        else:
            initial_test = initial_ref = reference_values[0]
        ref_departure = departure(reference_values, prop, threshold, initial_ref)
        if ref_departure is None or initial_test is None:
            continue
        player_departure = departure(values, prop, threshold, initial_test)
        if player_departure is not None:
            candidates.append(player_departure - ref_departure)
    if not candidates:
        return None
    clusters = sorted(((sum(1 for c in candidates if abs(c - center) <= 1), -center) for center in set(candidates)), reverse=True)
    best = -clusters[0][1]
    return max(0, best), dict(motionCandidates=len(candidates), motionAgreeing=clusters[0][0],
                              motionSpread=[min(candidates), max(candidates)])


def align(reference, frames, mapping, options, tolerances, search, start=None):
    if start is not None:
        return start, None
    best, curve = None, []
    for offset in range(0, max(0, min(search, len(frames) - 2)) + 1):
        _, score, times = compare_window(reference, frames, mapping, offset, options, tolerances)
        if len(times) < 2:
            break
        curve.append(dict(offset=offset, score=round(score, 4) if math.isfinite(score) else None))
        if best is None or score < best[0] - 1e-9:
            best = (score, offset)
    if best is None:
        raise ValueError('Too few Player frames to align')
    return best[1], curve


def motion(values, times, prop, tolerance):
    """(start, end) in seconds of the motion of a value series: start is the last frame at the first value before
    it moves away, end the first frame from which it stays at its final value; (None, None) when it never moves."""
    threshold = _threshold(prop, tolerance)
    present = [i for i, v in enumerate(values) if v is not None]
    if len(present) < 2:
        return None, None
    first_value, last_value = values[present[0]], values[present[-1]]
    start = departure(values, prop, threshold, first_value)
    if start is None:
        return None, None
    end = max(i for i in present if (deviation(prop, last_value, values[i]) or 0) > threshold)
    following = next((i for i in present if i > end), end)
    return round(times[start - 1], 4), round(times[following], 4)


def timing_summary(reference, frames, mapping, start, options, tolerances, series_by_track):
    """Start and end of motion per node and property, reference vs Player (all Player frames after the start)."""
    fps = reference['fps']
    origin = dict(frame=frames[start], position=start)
    test_times = [_clock(frames[k], origin, options['clock'], options['test_fps'], k) for k in range(start, len(frames))]
    rows = []
    for track in reference['tracks']:
        prop = track['property']
        if PROPERTY_GROUP.get(prop) is None:
            continue
        path = mapping.get(track['node'], (None, None))[0]
        if path is None:
            continue
        tolerance = tolerance_for(prop, tolerances)
        series = series_by_track.get((track['node'], prop))
        ref_times = [i / fps for i in range(len(track['values']))]
        ref_values = [series.at(t) if series else v for t, v in zip(ref_times, track['values'])]
        test_values = [test_value(frames[k]['nodes'].get(path), prop, options) for k in range(start, len(frames))]
        rs, re_ = motion(ref_values, ref_times, prop, tolerance)
        ts, te = motion(test_values, test_times, prop, tolerance)
        changing_at_end = len(test_values) > 1 and deviation(prop, test_values[-2], test_values[-1]) not in (None, 0.0) \
            and (deviation(prop, test_values[-2], test_values[-1]) or 0) > 0.25 * tolerance
        rows.append(dict(node=track['node'], test=path, property=prop,
                         reference=dict(start=rs, end=re_), player=dict(start=ts, end=te),
                         startDiff=None if rs is None or ts is None else round(ts - rs, 4),
                         endDiff=None if re_ is None or te is None else round(te - re_, 4),
                         startDiffFrames=None if rs is None or ts is None else round((ts - rs) * fps, 1),
                         endDiffFrames=None if re_ is None or te is None else round((te - re_) * fps, 1),
                         playerChangingAtCaptureEnd=bool(changing_at_end)))
    return rows


# ---- plots -----------------------------------------------------------------------------------------------------

def _safe_name(text):
    return re.sub(r'[^A-Za-z0-9_.-]+', '_', text).strip('_')[:80] or 'root'


def plot(row, path, fps):
    from PIL import Image, ImageDraw

    width, height, pad_l, pad_r, pad_t, pad_b = 720, 260, 56, 12, 26, 26
    image = Image.new('RGB', (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    rows = row['rows']
    labels = {}

    def y_of(value):
        if _num(value):
            return float(value)
        if isinstance(value, bool):
            return 1.0 if value else 0.0
        if value is None:
            return None
        return float(labels.setdefault(str(value), len(labels)))

    ref = [(t, y_of(r)) for _, t, r, _, _ in rows]
    test = [(t, y_of(v)) for _, t, _, v, _ in rows]
    values = [y for _, y in ref + test if y is not None]
    tolerance = row['tolerance'] if PROPERTY_GROUP.get(row['property']) not in ('active', 'sprite') else 0
    if not values or not rows:
        draw.text((pad_l, height // 2), 'no data', fill=(0, 0, 0))
        image.save(path)
        return
    low, high = min(values) - tolerance, max(values) + tolerance
    if high - low < 1e-9:
        low, high = low - 1, high + 1
    t0, t1 = rows[0][1], max(rows[-1][1], rows[0][1] + 1e-6)

    def xy(t, y):
        return (pad_l + (t - t0) / (t1 - t0) * (width - pad_l - pad_r),
                pad_t + (1 - (y - low) / (high - low)) * (height - pad_t - pad_b))

    # Tolerance band around the reference.
    if tolerance:
        for (ta, ya), (tb, yb) in zip(ref, ref[1:]):
            if ya is None or yb is None:
                continue
            polygon = [xy(ta, ya + tolerance), xy(tb, yb + tolerance), xy(tb, yb - tolerance), xy(ta, ya - tolerance)]
            draw.polygon(polygon, fill=(214, 228, 247))
    draw.rectangle((pad_l, pad_t, width - pad_r, height - pad_b), outline=(160, 160, 160))
    for frac in (0, 0.5, 1):
        y = low + (high - low) * frac
        _, py = xy(t0, y)
        draw.text((4, py - 6), f'{y:.3g}', fill=(90, 90, 90))
    for frac in (0, 0.25, 0.5, 0.75, 1):
        t = t0 + (t1 - t0) * frac
        px, _ = xy(t, low)
        draw.text((px - 12, height - pad_b + 6), f'{t:.2f}s', fill=(90, 90, 90))
    discrete = PROPERTY_GROUP.get(row['property']) in ('active', 'sprite')

    def line(points, color):
        previous = None
        for t, y in points:
            if y is None:
                previous = None
                continue
            point = xy(t, y)
            if previous is not None:
                if discrete:
                    draw.line([previous, (point[0], previous[1]), point], fill=color, width=2)
                else:
                    draw.line([previous, point], fill=color, width=2)
            previous = point

    line(ref, (31, 119, 180))
    line(test, (230, 110, 20))
    if row.get('atTime') is not None:
        px, _ = xy(row['atTime'], low)
        draw.line([(px, pad_t), (px, height - pad_b)], fill=(200, 0, 0), width=1)
    title = f"{row['node']} . {row['property']}   max {row['maxDeviation']} (tol {row['tolerance']})  {row['status']}"
    draw.text((pad_l, 6), title[:110], fill=(0, 0, 0))
    draw.text((width - 170, 6), 'reference', fill=(31, 119, 180))
    draw.text((width - 95, 6), 'player', fill=(230, 110, 20))
    if labels:
        draw.text((pad_l + 4, pad_t + 2), ' '.join(f'{v}={k}' for k, v in list(labels.items())[:6])[:100], fill=(60, 60, 60))
    image.save(path)


# ---- entry -----------------------------------------------------------------------------------------------------

def compare(reference_path, test_path, out, mapping=None, root=None, align_mode='motion', test_start=0, search=120,
            clock='game', tolerances=None, position='local', position_mode='relative', alpha='own', properties=None,
            tail=0.0, test_fps=None, plots=True, allow_unmapped=False):
    from grea.kernel.io import new_output

    reference = load_reference(reference_path)
    frames, manifest = load_states(test_path)
    tolerance = parse_tolerances(tolerances)
    table = {}
    if mapping:
        raw = json.loads(Path(mapping).read_text(encoding='utf-8')) if Path(mapping).is_file() else json.loads(mapping)
        if isinstance(raw, list):
            raw = {row['reference']: row['test'] for row in raw}
        table = dict(raw)
    track_roots = [t.lstrip('=') for t in manifest.get('track') or []]
    if root is None and len(track_roots) == 1:
        root = track_roots[0]
    test_paths = sorted({p for f in frames for p in f['nodes']})
    nodes = sorted({t['node'] for t in reference['tracks']})
    resolved = resolve_mapping(nodes, test_paths, table, root)
    options = dict(position=position, position_mode=position_mode, alpha=alpha, clock=clock, tail=float(tail),
                   test_fps=test_fps or manifest.get('fps') or reference['fps'],
                   properties=set(properties.split(',')) if properties else set())
    if clock not in ('game', 'unscaled', 'real', 'index'):
        raise ValueError('clock is game, unscaled, real or index')
    if align_mode not in ('start', 'auto', 'motion'):
        raise ValueError('align is motion, auto or start')
    detail = {}
    if align_mode == 'motion':
        found = motion_start(reference, frames, resolved, options, tolerance)
        auto_start, curve = align(reference, frames, resolved, options, tolerance, search)
        detail['autoStart'] = auto_start
        if found is None:
            start, detail['fallback'] = auto_start, 'no Player motion found; used auto'
        else:
            start, motion_detail = found
            detail.update(motion_detail)
            if motion_detail['motionAgreeing'] < motion_detail['motionCandidates']:
                detail['note'] = 'tracks start moving at different offsets; see timing'
    else:
        start, curve = align(reference, frames, resolved, options, tolerance, search, test_start if align_mode == 'start' else None)
    tracks, score, times = compare_window(reference, frames, resolved, start, options, tolerance, record=True)
    stage = new_output(out, [reference_path, test_path] + ([mapping] if mapping and Path(mapping).exists() else []))
    series = {}
    for track in reference['tracks']:
        s = Series(track, reference['fps'])
        row = next((r for r in tracks if r['node'] == track['node'] and r['property'] == track['property']), None)
        if row is not None and track.get('startWeights'):
            s.start_value = row.get('resolvedStart')
        series[(track['node'], track['property'])] = s
    timing = timing_summary(reference, frames, resolved, start, options, tolerance, series)
    with (stage / 'frames.csv').open('w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(['testFrame', 'time', 'referenceFrame', 'node', 'test', 'property', 'reference', 'player', 'deviation', 'overTolerance'])
        for row in tracks:
            for k, t, r, v, d in row['rows']:
                writer.writerow([k, round(t, 4), round(t * reference['fps'], 2), row['node'], row['test'], row['property'],
                                 _round(r), _round(v), None if d is None else round(d, 4), int(d is not None and d > row['tolerance'] + 1e-9)])
    plot_files = []
    if plots:
        (stage / 'plots').mkdir()
        for n, row in enumerate(tracks):
            if row['status'] in ('unmapped', 'not-compared'):
                continue
            name = f"plots/{n:03d}-{_safe_name(row['node'])}-{_safe_name(row['property'])}.png"
            plot(row, stage / name, reference['fps'])
            row['plot'] = name
            plot_files.append(name)
    for row in tracks:
        row.pop('rows', None)
    ref_end = reference.get('activity', {}).get('end')
    ref_start = reference.get('activity', {}).get('start')
    player_ends = [r['player']['end'] for r in timing if r['player']['end'] is not None]
    player_starts = [r['player']['start'] for r in timing if r['player']['start'] is not None]
    mapped_ref_ends = [r['reference']['end'] for r in timing if r['reference']['end'] is not None]
    reference_duration = max(mapped_ref_ends, default=ref_end)
    player_duration = max(player_ends, default=None)
    compared = [r for r in tracks if r['status'] in ('passed', 'failed')]
    worst = max(compared, key=lambda r: (r['maxDeviation'] or 0) / (r['tolerance'] or 1), default=None)
    summary = dict(tracks=len(tracks), passed=sum(r['status'] == 'passed' for r in tracks),
                   failed=sum(r['status'] == 'failed' for r in tracks), unmapped=sum(r['status'] == 'unmapped' for r in tracks),
                   missing=sum(r['status'] == 'missing' for r in tracks), notCompared=sum(r['status'] == 'not-compared' for r in tracks),
                   referenceDuration=reference_duration, playerDuration=player_duration,
                   durationDiff=None if reference_duration is None or player_duration is None else round(player_duration - reference_duration, 4),
                   referenceStart=ref_start, playerStart=min(player_starts, default=None), playerMoved=bool(player_ends),
                   playerChangingAtCaptureEnd=any(r['playerChangingAtCaptureEnd'] for r in timing),
                   worst=None if worst is None else dict(node=worst['node'], property=worst['property'], maxDeviation=worst['maxDeviation'],
                                                         tolerance=worst['tolerance'], atTestFrame=worst['atTestFrame'], atTime=worst['atTime']),
                   maxNormalized=None if worst is None else round((worst['maxDeviation'] or 0) / (worst['tolerance'] or 1), 3))
    alignment = dict(mode=align_mode, testStart=start, testStartFrame=frames[start].get('index'), score=round(score, 4) if math.isfinite(score) else None,
                     clock=clock, pairedFrames=len(times))
    alignment.update(detail)
    if curve is not None:
        alignment['curve'] = curve
    report = dict(contract=CONTRACT, reference=str(reference_path), test=str(test_path), referenceFps=reference['fps'],
                  referenceFrames=reference['frames'], playerFrames=len(frames), playerFps=options['test_fps'],
                  options=dict(position=position, positionMode=position_mode, alpha=alpha, clock=clock, tail=tail,
                               properties=sorted(options['properties'])),
                  tolerances=tolerance, mapping={k: dict(test=v[0], how=v[1]) for k, v in resolved.items()},
                  alignment=alignment, summary=summary, tracks=tracks, timing=timing, events=reference.get('events', []),
                  plots=plot_files, frames='frames.csv',
                  scope='Reference values come from source animation data, not from a recording: rendering, parent '
                        'opacity, layout and code that runs during the animation are compared only through the '
                        'recorded node states. Positions are compared in node-local units (offset removed in relative mode).')
    (stage / 'anim-compare.json').write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline="\n")
    unmapped_ok = allow_unmapped or summary['unmapped'] == 0
    good = summary['failed'] == 0 and unmapped_ok and summary['missing'] == 0
    status = 'issues' if not good else 'passed' if compared else 'not_checked'
    return dict(status=status, summary=summary, alignment={k: v for k, v in alignment.items() if k != 'curve'},
                report=str(stage / 'anim-compare.json'), frames=str(stage / 'frames.csv'), plots=len(plot_files),
                unmapped=[k for k, v in resolved.items() if v[0] is None])
