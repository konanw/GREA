"""Reference time series from source animation data: Cocos Creator 2.x AnimationClips and cc.tween / cc.Action
timelines, sampled frame by frame for comparison with Player node states (anim compare).

Clip semantics follow the Creator 2.4 runtime: key `frame` values are seconds; each key's `curve` shapes the segment
to the next key ('linear', 'constant', a cc.easing name, or a [x1, y1, x2, y2] time Bezier); numbers, vectors and
colours interpolate, other values (active, sprite frames) hold the earlier key. Time wraps by wrapMode (Normal,
Loop, PingPong, Reverse, LoopReverse, PingPongReverse) and repeat count, and advances by clip speed.

Tween timelines are structured step lists (to, by, set, delay, call, parallel, sequence, repeat, repeatForever,
bezierTo/By, jumpTo/By, scaleBy, rotateTo/By, show, hide, removeSelf) with cc.easing names or cc.ease* action
easings. A property whose start value is unknown is written as an affine series a + b * S (`values`, `startWeights`);
anim compare resolves S from the Player value at the aligned start.
"""

import json
import math
import re
from pathlib import Path

from grea.kernel.bezier_path import sample_position_keys

CONTRACT = 'grea-anim-reference/1'
OVERSHOOT = 1.70158

# Creator 2.x cc.AnimationClip.WrapMode
WRAP_MODES = {'default': 0, 'normal': 1, 'loop': 2, 'pingpong': 22, 'reverse': 36, 'loopreverse': 38, 'pingpongreverse': 54}
WRAP_LOOP, WRAP_SHOULD_WRAP, WRAP_PINGPONG, WRAP_REVERSE = 2, 4, 22, 36

# Scalar reference properties and their kind. Colours are split into channels, positions into axes.
NUMERIC = ('x', 'y', 'z', 'scaleX', 'scaleY', 'angle', 'opacity', 'width', 'height', 'anchorX', 'anchorY',
           'skewX', 'skewY', 'color.r', 'color.g', 'color.b', 'fillRange')
DISCRETE = ('active', 'spriteFrame')


# ---- easing --------------------------------------------------------------------------------------------------

def _ease_in(family, t, overshoot=OVERSHOOT):
    if family == 'quad':
        return t * t
    if family == 'cubic':
        return t * t * t
    if family == 'quart':
        return t ** 4
    if family == 'quint':
        return t ** 5
    if family == 'sine':
        return 1 - math.cos(t * math.pi / 2)
    if family == 'expo':
        return 0.0 if t == 0 else 1024 ** (t - 1)
    if family == 'circ':
        return 1 - math.sqrt(max(0.0, 1 - t * t))
    if family == 'elastic':
        return t if t in (0, 1) else 1024 ** (t - 1) * math.cos((t - 1) * math.pi * 5)
    if family == 'back':
        return t * t * ((overshoot + 1) * t - overshoot)
    if family == 'bounce':
        return 1 - _bounce_out(1 - t)
    raise ValueError(f'Unknown easing family {family}')


def _bounce_out(t):
    width = 2.75
    offset = 0.0
    if t >= 2.5 / width:
        t -= 2.625 / width
        offset = 0.984375
    elif t >= 2 / width:
        t -= 2.25 / width
        offset = 0.9375
    elif t >= 1 / width:
        t -= 1.5 / width
        offset = 0.75
    return 7.5625 * t * t + offset


FAMILIES = ('quad', 'cubic', 'quart', 'quint', 'sine', 'expo', 'circ', 'elastic', 'back', 'bounce')
EASING_NAMES = ('constant', 'linear', 'smooth', 'fade') + tuple(
    f + s for f in FAMILIES for s in ('In', 'Out', 'InOut', 'OutIn') if (f, s) != ('elastic', 'OutIn'))
# cc.ease* action factories (Creator 2.x) without parameters, as cc.easing names.
ACTION_EASINGS = {'easeExponentialIn': 'expoIn', 'easeExponentialOut': 'expoOut', 'easeExponentialInOut': 'expoInOut',
                  'easeSineIn': 'sineIn', 'easeSineOut': 'sineOut', 'easeSineInOut': 'sineInOut',
                  'easeBounceIn': 'bounceIn', 'easeBounceOut': 'bounceOut', 'easeBounceInOut': 'bounceInOut',
                  'easeBackIn': 'backIn', 'easeBackOut': 'backOut', 'easeBackInOut': 'backInOut',
                  'easeQuadraticActionIn': 'quadIn', 'easeQuadraticActionOut': 'quadOut', 'easeQuadraticActionInOut': 'quadInOut',
                  'easeCubicActionIn': 'cubicIn', 'easeCubicActionOut': 'cubicOut', 'easeCubicActionInOut': 'cubicInOut',
                  'easeQuarticActionIn': 'quartIn', 'easeQuarticActionOut': 'quartOut', 'easeQuarticActionInOut': 'quartInOut',
                  'easeQuinticActionIn': 'quintIn', 'easeQuinticActionOut': 'quintOut', 'easeQuinticActionInOut': 'quintInOut',
                  'easeCircleActionIn': 'circIn', 'easeCircleActionOut': 'circOut', 'easeCircleActionInOut': 'circInOut'}


def _named(name, t):
    if name == 'constant':
        return 0.0
    if name == 'linear':
        return t
    if name == 'smooth':
        t = min(1.0, max(0.0, t))
        return t * t * (3 - 2 * t)
    if name == 'fade':
        t = min(1.0, max(0.0, t))
        return t * t * t * (t * (6 * t - 15) + 10)
    match = re.fullmatch(r'([a-z]+)(InOut|OutIn|In|Out)', name or '')
    if not match or match[1] not in FAMILIES or name not in EASING_NAMES:
        raise ValueError(f'Unknown easing {name!r}')
    family, suffix = match[1], match[2]
    if suffix == 'In':
        return _ease_in(family, t)
    if suffix == 'Out':
        return 1 - _ease_in(family, 1 - t)
    if suffix == 'InOut':
        return (_ease_in(family, t * 2, OVERSHOOT * 1.525) / 2 if t < 0.5
                else 1 - _ease_in(family, (1 - t) * 2, OVERSHOOT * 1.525) / 2)
    return (1 - _ease_in(family, 1 - t * 2)) / 2 if t < 0.5 else 0.5 + _ease_in(family, t * 2 - 1) / 2


def _elastic_action(kind, t, period):
    if t in (0, 1):
        return t
    if kind == 'In':
        t -= 1
        return -(2 ** (10 * t)) * math.sin((t - period / 4) * math.pi * 2 / period)
    if kind == 'Out':
        return 2 ** (-10 * t) * math.sin((t - period / 4) * math.pi * 2 / period) + 1
    t = t * 2 - 1
    s = period / 4
    if t < 0:
        return -0.5 * 2 ** (10 * t) * math.sin((t - s) * math.pi * 2 / period)
    return 2 ** (-10 * t) * math.sin((t - s) * math.pi * 2 / period) * 0.5 + 1


def bezier_by_time(controls, x):
    """Creator's time Bezier [x1, y1, x2, y2] from (0,0) to (1,1): y at curve x (inverted by bisection)."""
    x1, y1, x2, y2 = (float(v) for v in controls)
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(60):
        u = (lo + hi) / 2
        inv = 1 - u
        if 3 * inv * inv * u * x1 + 3 * inv * u * u * x2 + u * u * u < x:
            lo = u
        else:
            hi = u
    u = (lo + hi) / 2
    inv = 1 - u
    return 3 * inv * inv * u * y1 + 3 * inv * u * u * y2 + u * u * u


def ease(spec, t):
    """Eased ratio for a normalized time t in [0, 1].

    spec: None/'linear', a cc.easing name, a [x1, y1, x2, y2] time Bezier (clip curves), a cc.ease* factory name,
    or an action easing object {"fn": "easeIn"|"easeOut"|"easeInOut", "rate": r}, {"fn": "easeElasticIn"|...,
    "period": p}, {"fn": "easeBezierAction", "p": [a, b, c, d]}."""
    if spec is None or spec == 'linear':
        return t
    if isinstance(spec, list):
        if len(spec) != 4:
            raise ValueError(f'Bezier curve needs four controls: {spec!r}')
        if spec[0] == spec[1] and spec[2] == spec[3]:
            return t
        return bezier_by_time(spec, t)
    if isinstance(spec, str):
        return _named(ACTION_EASINGS.get(spec, spec), t)
    if isinstance(spec, dict):
        fn = spec.get('fn')
        if fn in ACTION_EASINGS:
            return _named(ACTION_EASINGS[fn], t)
        if fn in ('easeIn', 'easeOut', 'easeInOut'):
            rate = float(spec.get('rate', 2))
            if fn == 'easeIn':
                return t ** rate
            if fn == 'easeOut':
                return t ** (1 / rate)
            t *= 2
            return 0.5 * t ** rate if t < 1 else 1 - 0.5 * (2 - t) ** rate
        if fn in ('easeElasticIn', 'easeElasticOut', 'easeElasticInOut'):
            default = 0.3 * 1.5 if fn == 'easeElasticInOut' else 0.3
            return _elastic_action(fn[len('easeElastic'):], t, float(spec.get('period') or default))
        if fn == 'easeBezierAction':
            a, b, c, d = (float(v) for v in spec['p'])
            return (1 - t) ** 3 * a + 3 * t * (1 - t) ** 2 * b + 3 * t * t * (1 - t) * c + t ** 3 * d
        if 'name' in spec:
            return _named(spec['name'], t)
    raise ValueError(f'Unknown easing {spec!r}')


def check_easing(spec):
    ease(spec, 0.5)
    return spec


# ---- clip loading ----------------------------------------------------------------------------------------------

def _clip_object(data):
    """The cc.AnimationClip object of a clip file: the object itself, a serialized instance list, a {instances, root}
    document or a source-manifest asset entry with `document`."""
    if isinstance(data, dict) and isinstance(data.get('document'), dict):
        data = data['document']
    if isinstance(data, dict) and isinstance(data.get('instances'), list):
        root = data.get('root', 0)
        data = data['instances'][root] if isinstance(root, int) else data['instances']
    if isinstance(data, list):
        clips = [item for item in data if isinstance(item, dict) and item.get('__type__') == 'cc.AnimationClip']
        if len(clips) != 1:
            raise ValueError(f'Expected one cc.AnimationClip in the serialized list, found {len(clips)}')
        data = clips[0]
    if not isinstance(data, dict) or data.get('__type__', 'cc.AnimationClip') != 'cc.AnimationClip' or 'curveData' not in data and '_duration' not in data:
        raise ValueError('Not a Cocos Creator AnimationClip')
    return data


def manifest_assets(manifest):
    data = json.loads(Path(manifest).read_text(encoding='utf-8')) if not isinstance(manifest, dict) else manifest
    assets = data.get('assets') if isinstance(data, dict) else None
    if not isinstance(assets, list):
        raise ValueError('Expected a source manifest with an assets list')
    return assets


def sprite_names_from_manifest(assets):
    """Sprite frame uuid -> name (last logical path segment) from source-manifest assets."""
    names = {}
    for asset in assets:
        if isinstance(asset, dict) and asset.get('kind') == 'cc.SpriteFrame' and asset.get('key'):
            logical = asset.get('logicalPath') or ''
            names[asset['key']] = logical.rsplit('/', 1)[-1] if logical else asset['key']
    return names


def find_manifest_clip(assets, name):
    """Clip asset by sourceId, key (uuid), logical path, logical path suffix or clip _name; ambiguous names fail."""
    clips = [a for a in assets if isinstance(a, dict) and a.get('kind') == 'cc.AnimationClip']
    for test in (lambda a: a.get('sourceId') == name or a.get('key') == name,
                 lambda a: a.get('logicalPath') == name,
                 lambda a: (a.get('logicalPath') or '').endswith('/' + name),
                 lambda a: _clip_name(a) == name):
        found = [a for a in clips if test(a)]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            listed = ', '.join(sorted(str(a.get('logicalPath') or a.get('sourceId')) for a in found)[:10])
            raise ValueError(f'Clip name {name!r} is ambiguous: {listed}')
    raise ValueError(f'No cc.AnimationClip named {name!r} in the manifest')


def _clip_name(asset):
    try:
        return _clip_object(asset).get('_name')
    except (ValueError, KeyError, IndexError, TypeError):
        return None


def decode_value(raw, sprite_names=None):
    """Plain Python value of a serialized Creator value: numbers, bools and strings as they are; vectors as lists;
    colours as [r, g, b, a] (0..255); asset references as the sprite frame name (or uuid)."""
    if isinstance(raw, dict):
        if '__value_type__' in raw:
            kind, values = raw['__value_type__'], raw.get('values') or []
            if kind == 4:
                v = int(values[0])
                return [v & 0xff, (v >> 8) & 0xff, (v >> 16) & 0xff, (v >> 24) & 0xff]
            return [float(x) for x in values]
        kind = raw.get('__type__')
        if kind in ('cc.Vec2', 'cc.Vec3', 'cc.Vec4'):
            return [float(raw.get(k, 0)) for k in 'xyzw'[:int(kind[-1])]]
        if kind == 'cc.Color':
            return [raw.get('r', 0), raw.get('g', 0), raw.get('b', 0), raw.get('a', 255)]
        if kind == 'cc.Size':
            return [float(raw.get('width', 0)), float(raw.get('height', 0))]
        if '__uuid__' in raw:
            uuid = raw['__uuid__']
            return (sprite_names or {}).get(uuid, uuid)
        if set(raw) <= {'x', 'y', 'z'} and raw:
            return [float(raw.get(k, 0)) for k in 'xyz' if k in raw]
        if set(raw) >= {'r', 'g', 'b'}:
            return [raw['r'], raw['g'], raw['b'], raw.get('a', 255)]
        return None
    if isinstance(raw, list):
        return [float(v) for v in raw]
    return raw


def _channels(prop, value):
    """Reference channels of one source property value: [(property, scalar or discrete value), ...] or None."""
    if prop == 'position':
        if isinstance(value, (int, float)):
            return None
        out = [('x', value[0]), ('y', value[1])]
        if len(value) > 2:
            out.append(('z', value[2]))
        return out
    if prop == 'scale':
        if isinstance(value, (int, float)):
            return [('scaleX', value), ('scaleY', value)]
        return [('scaleX', value[0]), ('scaleY', value[1])]
    if prop == 'rotation':
        return [('angle', -value)]
    if prop == 'color':
        return [('color.r', value[0]), ('color.g', value[1]), ('color.b', value[2])]
    if prop in ('size', 'contentSize') and isinstance(value, list):
        return [('width', value[0]), ('height', value[1])]
    return [(prop, value)]


class Track:
    def __init__(self, node, prop, source):
        self.node, self.property, self.source = node, prop, source
        self.keys = []  # (time, value, curve)
        self._discrete = None

    @property
    def discrete(self):
        if self._discrete is None:
            self._discrete = not all(isinstance(v, (int, float)) and not isinstance(v, bool) for _, v, _ in self.keys)
        return self._discrete

    def sample(self, time):
        keys = self.keys
        if time <= keys[0][0]:
            return keys[0][1]
        if time >= keys[-1][0]:
            return keys[-1][1]
        lo, hi = 0, len(keys) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if keys[mid][0] <= time:
                lo = mid
            else:
                hi = mid
        (t0, v0, curve), (t1, v1, _) = keys[lo], keys[hi]
        if self.discrete or t1 <= t0:
            return v0
        r = ease(curve, (time - t0) / (t1 - t0))
        value = v0 + (v1 - v0) * r
        if self.property.startswith('color.'):
            value = float(int(min(255.0, max(0.0, value))))  # cc.Color stores 8-bit channels (truncated)
        return value


def clip_tracks(clip, sprite_names=None, root='.'):
    """Scalar or discrete tracks of a clip plus the properties that cannot be compared."""
    tracks, unsupported = {}, []
    curve = clip.get('curveData') or {}
    sections = [('', curve)] + list((curve.get('paths') or {}).items())

    def node_path(path):
        if not path:
            return root
        return path if root == '.' else root + '/' + path

    def add(path, prop, frames, component=None):
        name = f'{component}.{prop}' if component else prop
        if component == 'cc.Sprite' and prop in ('spriteFrame', 'fillRange'):
            name = prop
        for index, frame in enumerate(frames or []):
            if not isinstance(frame, dict) or not isinstance(frame.get('frame'), (int, float)):
                unsupported.append(dict(node=node_path(path), property=name, reason=f'key {index} has no frame time'))
                return
            value = decode_value(frame.get('value'), sprite_names)
            if component and name != prop:
                channels = [(name, value)]
            else:
                channels = _channels(prop, value) if value is not None else None
            if not channels:
                unsupported.append(dict(node=node_path(path), property=name, reason=f'value not understood: {frame.get("value")!r}'[:200]))
                return
            curve_spec = frame.get('curve')
            if curve_spec is not None:
                try:
                    check_easing(curve_spec)
                except (ValueError, TypeError) as error:
                    unsupported.append(dict(node=node_path(path), property=name, reason=str(error)))
                    return
            for channel, scalar in channels:
                key = (node_path(path), channel)
                track = tracks.setdefault(key, Track(key[0], channel, 'clip:' + str(clip.get('_name', ''))))
                track.keys.append((float(frame['frame']), scalar, curve_spec))

    for path, body in sections:
        if not isinstance(body, dict):
            continue
        for prop, frames in (body.get('props') or {}).items():
            if prop == 'position' and isinstance(frames, list) and any(isinstance(f, dict) and f.get('motionPath') for f in frames):
                try:
                    # Creator samples motion paths on the clip's frame grid before playback.
                    frames = sample_position_keys(frames, float(clip.get('sample', 60)), decode_value, ease)
                except (ValueError, TypeError, KeyError, IndexError) as error:
                    unsupported.append(dict(node=node_path(path), property='position', reason=f'motion path: {error}'))
                    continue
            add(path, prop, frames)
        for component, props in (body.get('comps') or {}).items():
            for prop, frames in (props or {}).items():
                add(path, prop, frames, component)
    out = []
    for track in tracks.values():
        track.keys.sort(key=lambda k: k[0])
        if track.keys:
            out.append(track)
    return out, unsupported


def wrapped_time(elapsed, duration, wrap, speed=1.0, repeat=None):
    """Creator 2.4 AnimationState.getWrappedInfo: clip-local time (seconds) and whether playback stopped."""
    if duration <= 0:
        return 0.0, True
    loop = bool(wrap & WRAP_LOOP)
    count = repeat if repeat is not None else (math.inf if loop else 1)
    time = elapsed * speed
    iterations = abs(time / duration)
    stopped = False
    if iterations >= count:
        iterations = count
        stopped = True
        fraction = count - int(count)
        if fraction == 0:
            fraction = 1
        time = fraction * duration * (1 if time > 0 else -1)
    if time > duration:
        rest = math.fmod(time, duration)
        time = duration if rest == 0 else rest
    elif time < 0:
        time = math.fmod(time, duration)
        if time != 0:
            time += duration
    reverse = False
    if wrap & WRAP_SHOULD_WRAP:
        if (wrap & WRAP_PINGPONG) == WRAP_PINGPONG:
            current = iterations
            if current - int(current) == 0 and current > 0:
                current -= 1
            if int(current) & 1:
                reverse = not reverse
        if (wrap & WRAP_REVERSE) == WRAP_REVERSE:
            reverse = not reverse
    if wrap & WRAP_SHOULD_WRAP and reverse:
        time = duration - time
    return time, stopped


def parse_wrap(value):
    if value is None:
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip().lower().replace('_', '').replace('-', '')
    if text.isdigit():
        return int(text)
    if text not in WRAP_MODES:
        raise ValueError(f'Unknown wrap mode {value!r}; use one of {", ".join(WRAP_MODES)}')
    return WRAP_MODES[text]


# ---- tween timelines -------------------------------------------------------------------------------------------

class Unknown(ValueError):
    pass


def _resolve(value, params, where, unknowns):
    """Substitute {"unknown": expr} with a --param value; record what stays unknown."""
    if isinstance(value, dict) and set(value) >= {'unknown'}:
        text = value['unknown']
        if text in params:
            return params[text]
        unknowns.append(dict(where=where, expression=text))
        return None
    if isinstance(value, dict):
        return {k: _resolve(v, params, f'{where}.{k}', unknowns) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, params, f'{where}[{i}]', unknowns) for i, v in enumerate(value)]
    return value


def _vector(value):
    if isinstance(value, dict):
        return [value.get('x'), value.get('y')] + ([value['z']] if 'z' in value else [])
    if isinstance(value, (list, tuple)):
        return list(value)
    raise ValueError(f'Expected a vector: {value!r}')


def tween_channels(props):
    """{prop: value} of a tween step as reference scalar channels {channel: value}."""
    out = {}
    for prop, value in (props or {}).items():
        if value is None and prop in ('position', 'color'):
            for channel in (('x', 'y') if prop == 'position' else ('color.r', 'color.g', 'color.b')):
                out[channel] = None
        elif prop == 'position':
            v = _vector(value)
            out['x'], out['y'] = v[0], v[1]
        elif prop == 'scale':
            if isinstance(value, (int, float)) or value is None:
                out['scaleX'] = out['scaleY'] = value
            else:
                v = _vector(value)
                out['scaleX'], out['scaleY'] = v[0], v[1]
        elif prop == 'rotation':
            out['angle'] = None if value is None else -value
        elif prop == 'color':
            v = value if isinstance(value, list) else [value.get(k) for k in 'rgb'] if isinstance(value, dict) else [None] * 3
            out['color.r'], out['color.g'], out['color.b'] = v[0], v[1], v[2]
        elif prop in ('active', 'opacity', 'angle', 'x', 'y', 'z', 'scaleX', 'scaleY', 'width', 'height',
                      'anchorX', 'anchorY', 'skewX', 'skewY'):
            out[prop] = value
        else:
            out[prop] = value
    return out


class Prim:
    def __init__(self, op, start, end, step, order):
        self.op, self.start, self.end, self.step, self.order = op, start, end, step, order


TIMED = ('to', 'by', 'scaleBy', 'rotateTo', 'rotateBy', 'bezierTo', 'bezierBy', 'jumpTo', 'jumpBy')
MARKERS = ('call', 'show', 'hide', 'removeSelf')


def _flatten(steps, start, horizon, prims, markers, notes, depth=0):
    if depth > 32:
        raise ValueError('Tween nesting is too deep')
    time = start
    for step in steps or []:
        op = step.get('op')
        if op in TIMED:
            duration = float(step.get('duration') or 0)
            prims.append(Prim(op, time, time + duration, step, len(prims)))
            time += duration
        elif op == 'set':
            prims.append(Prim(op, time, time, step, len(prims)))
        elif op == 'delay':
            time += float(step.get('duration') or 0)
        elif op in MARKERS:
            markers.append(dict(time=round(time, 6), op=op, **({'detail': step['detail']} if step.get('detail') else {})))
            if op in ('show', 'hide', 'removeSelf'):
                prims.append(Prim(op, time, time, step, len(prims)))
        elif op in ('parallel', 'spawn'):
            ends = [_flatten(branch, time, horizon, prims, markers, notes, depth + 1) for branch in step.get('branches') or []]
            time = max(ends, default=time)
        elif op == 'sequence':
            time = _flatten(step.get('steps'), time, horizon, prims, markers, notes, depth + 1)
        elif op == 'repeat':
            times = int(step.get('times') or 1)
            for _ in range(min(times, 10000)):
                end = _flatten(step.get('steps'), time, horizon, prims, markers, notes, depth + 1)
                if end <= time or end > horizon + 3600:
                    time = end
                    break
                time = end
        elif op == 'repeatForever':
            for _ in range(10000):
                end = _flatten(step.get('steps'), time, horizon, prims, markers, notes, depth + 1)
                if end <= time:
                    notes.append('repeatForever with zero duration stops after one pass')
                    break
                time = end
                if time > horizon:
                    break
        elif op in ('union', 'start', 'tag', 'stop', 'target'):
            continue
        else:
            notes.append(f'step {op!r} ignored: {step.get("text", "")}'[:200])
    return time


def _bezier(a, c1, c2, d, e):
    inv = 1 - e
    return inv ** 3 * a + 3 * inv * inv * e * c1 + 3 * inv * e * e * c2 + e ** 3 * d


def _apply(prim, channel, current, e, raw, notes):
    """Apply one primitive to channel state current = (a, b) meaning a + b * S, at eased ratio e."""
    a, b = current
    step = prim.step
    op = prim.op
    if op == 'set':
        value = tween_channels(step.get('props')).get(channel)
        return (value, 0.0) if not isinstance(value, bool) else (value, 0.0)
    if op in ('show', 'hide', 'removeSelf'):
        if channel == 'active' and op == 'removeSelf':
            return (False, 0.0)
        return current
    if op in ('to', 'by'):
        value = tween_channels(step.get('props')).get(channel)
        if value is None:
            return current
        if isinstance(value, bool) or isinstance(a, bool) or channel == 'active':
            return (value, 0.0) if e >= 1 or op == 'to' and prim.end == prim.start else current
        if op == 'to':
            return (a * (1 - e) + value * e, b * (1 - e))
        return (a + value * e, b)
    if op == 'scaleBy':
        factor = {'scaleX': step.get('scaleX'), 'scaleY': step.get('scaleY', step.get('scaleX'))}.get(channel)
        if factor is None:
            return current
        k = 1 + (factor - 1) * e
        return (a * k, b * k)
    if op in ('rotateTo', 'rotateBy') and channel == 'angle':
        degrees = float(step.get('angle', 0))
        if op == 'rotateBy':
            return (a - degrees * e, b)
        if b != 0:
            notes.append('rotateTo from an unknown start angle assumes 0')
        start = math.fmod(a if b == 0 else 0.0, 360)
        delta = degrees + start
        if delta > 180:
            delta -= 360
        if delta < -180:
            delta += 360
        return (start - delta * e, 0.0)
    if op in ('bezierTo', 'bezierBy') and channel in ('x', 'y'):
        axis = 0 if channel == 'x' else 1
        c1, c2, end = (_vector(step[k])[axis] for k in ('c1', 'c2', 'to'))
        if op == 'bezierBy':
            return (a + _bezier(0, c1, c2, end, e), b)
        w0 = (1 - e) ** 3
        return (a * w0 + _bezier(0, c1, c2, end, e), b * w0)
    if op in ('jumpTo', 'jumpBy') and channel in ('x', 'y'):
        target = _vector(step['to'])[0 if channel == 'x' else 1]
        if op == 'jumpTo':
            value = (a * (1 - e) + target * e, b * (1 - e))
        else:
            value = (a + target * e, b)
        if channel == 'y':
            frac = math.fmod(e * float(step.get('jumps', 1)), 1.0)
            value = (value[0] + float(step.get('height', 0)) * 4 * frac * (1 - frac), value[1])
        return value
    return current


def _prim_channels(prim):
    step = prim.step
    if prim.op in ('to', 'by', 'set'):
        return set(tween_channels(step.get('props')))
    if prim.op == 'scaleBy':
        return {'scaleX', 'scaleY'}
    if prim.op in ('rotateTo', 'rotateBy'):
        return {'angle'}
    if prim.op in ('bezierTo', 'bezierBy', 'jumpTo', 'jumpBy'):
        return {'x', 'y'}
    if prim.op == 'removeSelf':
        return {'active'}
    return set()


def _prim_easing(prim, channel):
    easing = prim.step.get('easing')
    if isinstance(easing, dict) and 'fn' not in easing and 'name' not in easing:
        source = {'scaleX': 'scale', 'scaleY': 'scale', 'x': 'position', 'y': 'position'}.get(channel, channel)
        easing = easing.get(channel, easing.get(source))
    return easing


class TweenTimeline:
    def __init__(self, tween, params, horizon, index):
        self.id = str(tween.get('id', index))
        unknowns, open_start = [], []
        initial = _resolve(tween.get('initial') or {}, params, 'initial', open_start)
        tween = _resolve({k: v for k, v in tween.items() if k not in ('initial', 'unknowns', 'text', 'resolved', 'notes')},
                         params, f'tween {self.id}', unknowns)
        tween['initial'] = initial
        self.open_start = open_start
        if unknowns:
            raise Unknown(json.dumps(unknowns, ensure_ascii=False))
        self.node = tween.get('node') or tween.get('target') or '.'
        self.start = float(tween.get('start') or 0)
        self.initial = tween_channels(tween.get('initial') or {})
        self.prims, self.markers, self.notes = [], [], []
        self.end = _flatten(tween.get('steps'), self.start, horizon, self.prims, self.markers, self.notes)
        for prim in self.prims:
            if prim.op not in ('set',):
                for channel in _prim_channels(prim):
                    check_easing(_prim_easing(prim, channel))
        self.prims.sort(key=lambda p: (p.start, p.order))
        self.channels = sorted(set(self.initial) | {c for p in self.prims for c in _prim_channels(p)})

    def sample(self, channel, time):
        """(a, b): the channel value is a + b * S at `time` (seconds on the reference clock)."""
        if channel in self.initial and self.initial[channel] is not None:
            current = (self.initial[channel], 0.0)
        else:
            current = (0.0, 1.0) if channel != 'active' else (None, 0.0)
        for prim in self.prims:
            if prim.start > time + 1e-9:
                break
            if channel not in _prim_channels(prim):
                continue
            if prim.end > prim.start:
                ratio = min(1.0, max(0.0, (time - prim.start) / (prim.end - prim.start)))
            else:
                ratio = 1.0
            e = ease(_prim_easing(prim, channel), ratio) if prim.op not in ('set', 'show', 'hide', 'removeSelf') else ratio
            current = _apply(prim, channel, current, e, ratio, self.notes)
        return current


# ---- reference assembly ----------------------------------------------------------------------------------------

def _round(value, digits=6):
    if isinstance(value, float):
        return round(value, digits)
    return value


def _timing(values, weights, fps, threshold=1e-6):
    """First and last reference frame at which a track changes (None if constant)."""
    first = last = None
    for i in range(1, len(values)):
        a, b = values[i - 1], values[i]
        changed = (a != b) if not isinstance(a, (int, float)) or isinstance(a, bool) or not isinstance(b, (int, float)) \
            else abs(a - b) > threshold
        if weights and abs(weights[i] - weights[i - 1]) > threshold:
            changed = True
        if changed:
            first = i if first is None else first
            last = i
    return dict(startFrame=first, endFrame=last,
                start=None if first is None else round((first - 1) / fps, 4),
                end=None if last is None else round(last / fps, 4))


def load_tweens(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get('tweens'), list):
        return data['tweens']
    if isinstance(data, dict) and isinstance(data.get('chains'), list):
        return data['chains']
    if isinstance(data, dict) and 'steps' in data:
        return [data]
    raise ValueError('Expected a tween list, {"tweens": [...]} or an anim extract-tweens result')


def parse_pairs(items, number=False):
    out = {}
    for item in items or []:
        if '=' not in item:
            raise ValueError(f'Expected KEY=VALUE: {item!r}')
        key, value = item.rsplit('=', 1) if number else item.split('=', 1)
        if number:
            try:
                value = json.loads(value)
            except ValueError:
                pass
        out[key.strip()] = value
    return out


def build(clip=None, tweens=None, fps=60, duration=None, speed=None, wrap=None, repeat=None, root='.', sprite_names=None,
          params=None, targets=None, chains=None, clip_start=0.0, clip_meta=None):
    """Reference document (dict) from a clip object and/or tween descriptions."""
    if not clip and not tweens:
        raise ValueError('Give a clip, tweens or both')
    if not 1 <= fps <= 240:
        raise ValueError('fps must be 1..240')
    params, targets = params or {}, targets or {}
    sources, tracks, unsupported, events, notes = [], [], [], [], []
    length = 0.0
    clip_tracks_ = []
    if clip:
        clip_duration = float(clip.get('_duration') or 0)
        clip_speed = float(speed if speed is not None else clip.get('speed', 1) or 1)
        clip_wrap = parse_wrap(wrap) if wrap is not None else int(clip.get('wrapMode') or 1)
        if clip_wrap == 0:
            clip_wrap = 1
        loop = bool(clip_wrap & WRAP_LOOP)
        count = repeat if repeat is not None else 1
        clip_length = clip_duration / abs(clip_speed) * count if clip_speed else 0.0
        length = max(length, clip_start + clip_length)
        clip_tracks_, skipped = clip_tracks(clip, sprite_names, root)
        unsupported += skipped
        for i, event in enumerate(clip.get('events') or []):
            if isinstance(event, dict) and isinstance(event.get('frame'), (int, float)):
                time = clip_start + event['frame'] / abs(clip_speed) if clip_speed else clip_start
                events.append(dict(time=round(time, 6), frame=round(time * fps, 3), function=event.get('func'),
                                   params=event.get('params', []), source='clip'))
        sources.append(dict(kind='clip', name=clip.get('_name'), duration=clip_duration, speed=clip_speed, wrapMode=clip_wrap,
                            repeatCount=repeat if repeat is not None else ('infinite' if loop else 1), sample=clip.get('sample'),
                            start=clip_start, keyTracks=len(clip_tracks_), **(clip_meta or {})))
    timelines = []
    for index, tween in enumerate(tweens or []):
        tid = str(tween.get('id', index))
        if chains and tid not in chains:
            continue
        tween = dict(tween)
        target = tween.get('node') or tween.get('target') or '.'
        tween['node'] = targets.get(target, target)
        horizon = duration if duration is not None else 3600.0
        try:
            timeline = TweenTimeline(tween, params, horizon, index)
        except Unknown as error:
            raise ValueError(f'Tween {tid} has unknown values; pass --param EXPRESSION=VALUE: {error}') from None
        timelines.append(timeline)
        finite = timeline.end if timeline.end < horizon else timeline.start
        length = max(length, finite)
        events += [dict(m, time=m['time'], frame=round(m['time'] * fps, 3), source='tween:' + timeline.id) for m in timeline.markers]
        notes += [f'tween {timeline.id}: {n}' for n in dict.fromkeys(timeline.notes)]
        sources.append(dict(kind='tween', id=timeline.id, node=timeline.node, start=timeline.start, end=round(timeline.end, 6),
                            channels=timeline.channels, steps=len(timeline.prims), method=tween.get('method'),
                            file=tween.get('file')))
    if chains and not timelines:
        raise ValueError(f'No tween with id in {sorted(chains)}')
    if duration is not None:
        length = float(duration)
    frames = int(math.floor(length * fps + 1e-9)) + 1
    times = [i / fps for i in range(frames)]
    tween_keys = {(t.node, c) for t in timelines for c in t.channels}
    for track in clip_tracks_:
        if (track.node, track.property) in tween_keys:
            notes.append(f'{track.node} {track.property}: animated by the clip and a tween; the tween wins from its start')
    by_key = {}
    if clip:
        for track in clip_tracks_:
            values = []
            for t in times:
                local, _ = wrapped_time(t - clip_start, clip_duration, clip_wrap, clip_speed, repeat) if t >= clip_start else (0.0, False)
                values.append(_round(track.sample(local)))
            by_key[(track.node, track.property)] = dict(node=track.node, property=track.property,
                                                        type='discrete' if track.discrete else 'number',
                                                        values=values, source=track.source, keys=len(track.keys),
                                                        curves=sorted({json.dumps(k[2]) if isinstance(k[2], list) else str(k[2] or 'linear') for k in track.keys[:-1]}))
    for timeline in timelines:
        for channel in timeline.channels:
            key = (timeline.node, channel)
            pairs = [timeline.sample(channel, t) for t in times]
            values = [_round(a) for a, _ in pairs]
            weights = [_round(b) for _, b in pairs]
            row = dict(node=timeline.node, property=channel, type='discrete' if channel in DISCRETE else 'number',
                       source='tween:' + timeline.id)
            if key in by_key:
                base = by_key[key]
                start = next((p.start for p in timeline.prims if channel in _prim_channels(p)), timeline.start)
                values = [b if t < start - 1e-9 else v for t, b, v in zip(times, base['values'], values)]
                weights = [0.0 if t < start - 1e-9 else w for t, w in zip(times, weights)]
                row['source'] = base['source'] + '+' + row['source']
            row['values'] = values
            if any(abs(w) > 1e-9 for w in weights if isinstance(w, (int, float))):
                row['startWeights'] = weights
                row['startUnknown'] = True
            by_key[key] = row
    for row in by_key.values():
        row['timing'] = _timing(row['values'], row.get('startWeights'), fps)
        tracks.append(row)
    tracks.sort(key=lambda r: (r['node'], r['property']))
    starts = [r['timing']['start'] for r in tracks if r['timing']['start'] is not None]
    ends = [r['timing']['end'] for r in tracks if r['timing']['end'] is not None]
    return dict(contract=CONTRACT, fps=fps, frames=frames, duration=round(length, 6), sources=sources, tracks=tracks,
                events=sorted(events, key=lambda e: e['time']), unsupported=unsupported, notes=notes,
                activity=dict(start=min(starts, default=None), end=max(ends, default=None)),
                scope='Values follow the source runtime semantics for the listed sources only; parent opacity, Widget/'
                      'Layout updates, code that runs while the animation plays and engine frame timing are not modelled.')


def run(out, clip=None, manifest=None, clip_name=None, tweens=None, fps=60, duration=None, speed=None, wrap=None,
        repeat=None, root='.', sprite_names=None, params=None, targets=None, chains=None, clip_start=0.0):
    from grea.kernel.io import new_output

    clip_obj, meta, names = None, {}, {}
    assets = manifest_assets(manifest) if manifest else None
    if assets is not None:
        names.update(sprite_names_from_manifest(assets))
    if sprite_names:
        names.update(json.loads(Path(sprite_names).read_text(encoding='utf-8')))
    if clip_name:
        if assets is None:
            raise ValueError('--clip-name needs --manifest')
        asset = find_manifest_clip(assets, clip_name)
        clip_obj = _clip_object(asset)
        meta = dict(sourceId=asset.get('sourceId'), logicalPath=asset.get('logicalPath'), bundle=asset.get('bundle'))
    elif clip:
        clip_obj = _clip_object(json.loads(Path(clip).read_text(encoding='utf-8')))
        meta = dict(file=str(clip))
    tween_rows = load_tweens(tweens) if tweens else None
    document = build(clip_obj, tween_rows, fps, duration, speed, wrap, repeat, root, names, parse_pairs(params, True),
                     parse_pairs(targets), set(chains or []), clip_start, meta)
    inputs = [p for p in (clip, manifest, tweens, sprite_names) if p]
    stage = new_output(out, inputs)
    (stage / 'anim-reference.json').write_text(json.dumps(document, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline="\n")
    return dict(status='ok', report=str(stage / 'anim-reference.json'), fps=fps, frames=document['frames'],
                duration=document['duration'], tracks=len(document['tracks']), unsupported=len(document['unsupported']),
                startUnknown=sum(1 for t in document['tracks'] if t.get('startUnknown')), activity=document['activity'],
                notes=document['notes'][:20])
