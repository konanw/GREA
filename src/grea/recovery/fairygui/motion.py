"""Transitions as animation curves: every eased step becomes keys with tangents.

Most easing functions in use are polynomials of third degree at most, which a pair of keys with the right tangents
reproduces exactly. The others are sampled. ``HOLD`` as an outgoing tangent keeps the value until the next key.
"""

import math

HOLD = 1e30
JOIN = 0.0005  # Two values at the same time: the first one is moved this much forward.
SAMPLES = 60
_BACK = 1.70158
# Pieces (from, to, value at from, value at to, slope at from, slope at to) of the polynomial functions on 0..1.
_PIECES = {
    "linear": ((0, 1, 0, 1, 1, 1),),
    "quad-in": ((0, 1, 0, 1, 0, 2),), "quad-out": ((0, 1, 0, 1, 2, 0),), "quad-in-out": ((0, .5, 0, .5, 0, 2), (.5, 1, .5, 1, 2, 0)),
    "cubic-in": ((0, 1, 0, 1, 0, 3),), "cubic-out": ((0, 1, 0, 1, 3, 0),), "cubic-in-out": ((0, .5, 0, .5, 0, 3), (.5, 1, .5, 1, 3, 0)),
    "back-in": ((0, 1, 0, 1, 0, _BACK + 3),), "back-out": ((0, 1, 0, 1, _BACK + 3, 0),),
    "back-in-out": ((0, .5, 0, .5, 0, _BACK * 1.525 + 3), (.5, 1, .5, 1, _BACK * 1.525 + 3, 0)),
}


def _bounce(t):
    if t < 1 / 2.75:
        return 7.5625 * t * t
    if t < 2 / 2.75:
        t -= 1.5 / 2.75
        return 7.5625 * t * t + .75
    if t < 2.5 / 2.75:
        t -= 2.25 / 2.75
        return 7.5625 * t * t + .9375
    t -= 2.625 / 2.75
    return 7.5625 * t * t + .984375


def _elastic(t, side):
    """The source's swing is stronger than the textbook one and not symmetrical, so each side has its own formula."""
    if t <= 0 or t >= 1:
        return float(t >= 1)
    period = .45 if side == "in-out" else .3
    lag = period / (2 * math.pi) * math.asin(1 / _BACK)
    wave = lambda at, power: _BACK * 2 ** (10 * power) * math.sin((at - lag) * 2 * math.pi / period)
    if side == "in":
        return -wave(t - 1, t - 1)
    if side == "out":
        return wave(t, -t) + 1
    t = 2 * t - 1
    return -wave(t, t) / 2 if t < 0 else wave(t, -t) / 2 + 1


_OUT = {
    "sine": lambda t: math.sin(t * math.pi / 2),
    "quart": lambda t: 1 - (1 - t) ** 4,
    "quint": lambda t: 1 - (1 - t) ** 5,
    "expo": lambda t: 1 if t >= 1 else 1 - 2 ** (-10 * t),
    "circ": lambda t: math.sqrt(max(0, 1 - (t - 1) ** 2)),
    "bounce": _bounce,
}


def eased(name, t):
    """The eased value of one moment, both from 0 to 1."""
    for start, end, low, high, rise, fall in _PIECES.get(name, ()):
        if t <= end:
            width = end - start
            u = (t - start) / width
            return ((2 * u**3 - 3 * u**2 + 1) * low + (u**3 - 2 * u**2 + u) * width * rise + (3 * u**2 - 2 * u**3) * high + (u**3 - u**2) * width * fall)
    if name in _PIECES:
        return 1.0
    family, _, side = name.partition("-")
    if family == "elastic":
        return _elastic(t, side)
    out = _OUT[family]
    if side == "out":
        return out(t)
    if side == "in":
        return 1 - out(1 - t)
    return (1 - out(1 - 2 * t)) / 2 if t < .5 else (1 + out(2 * t - 1)) / 2


def step(name, start, end, time, duration, backwards=False):
    """Keys ``[time, value, incoming tangent, outgoing tangent]`` of one eased step."""
    span = end - start
    if duration <= 0:
        return [[time, start if backwards else end, 0.0, HOLD]]
    if name in _PIECES:
        pieces = _PIECES[name]
    else:
        count = max(8, math.ceil(duration * SAMPLES))
        points = [eased(name, index / count) for index in range(count + 1)]
        slopes = [(points[min(index + 1, count)] - points[max(index - 1, 0)]) * count / (min(index + 1, count) - max(index - 1, 0)) for index in range(count + 1)]
        pieces = []
        for index in range(count):
            straight = (points[index + 1] - points[index]) * count
            # A bounce has corners, a smooth tangent would round them off.
            rise, fall = (straight, straight) if name.startswith("bounce") else (slopes[index], slopes[index + 1])
            pieces.append((index / count, (index + 1) / count, points[index], points[index + 1], rise, fall))
    keys = []
    for first, last, low, high, rise, fall in pieces:
        pair = ((first, low, rise), (last, high, fall))
        for number, (moment, value, slope) in enumerate(pair):
            key = [time + moment * duration, start + value * span, slope * span / duration, slope * span / duration]
            if number == 0 and keys:
                keys[-1][3] = key[3]
            else:
                keys.append(key)
    if backwards:
        keys = [[2 * time + duration - moment, value, -out, -into] for moment, value, into, out in reversed(keys)]
    return keys


class Curve:
    """One animated number over the whole transition."""

    def __init__(self, resting):
        self.keys, self.resting = [], resting

    def add(self, keys):
        if not keys:
            return
        if self.keys:
            # A later step that starts before the previous one ended takes over.
            while self.keys and self.keys[-1][0] > keys[0][0] + 1e-6:
                self.keys.pop()
            if self.keys and abs(self.keys[-1][0] - keys[0][0]) <= JOIN:
                if abs(self.keys[-1][1] - keys[0][1]) < 1e-6:
                    keys = [[self.keys[-1][0], keys[0][1], self.keys[-1][2], keys[0][3]], *keys[1:]]
                    self.keys.pop()
                else:
                    self.keys[-1][0] = max(0, keys[0][0] - JOIN)
                    self.keys[-1][3] = HOLD
                    if self.keys[-1][0] >= keys[0][0] or len(self.keys) > 1 and self.keys[-2][0] >= self.keys[-1][0]:
                        self.keys.pop()
            elif self.keys:
                self.keys[-1][3] = HOLD
        elif keys[0][0] > JOIN and abs(self.resting - keys[0][1]) > 1e-6:
            self.keys.append([0.0, self.resting, 0.0, HOLD])
        self.keys += [list(key) for key in keys]

    def finished(self):
        keys = [[round(moment, 5), round(value, 5), into if into == HOLD else round(into, 5), out if out == HOLD else round(out, 5)] for moment, value, into, out in self.keys]
        if keys:
            keys[-1][3] = 0.0
        return keys


def cycle(item):
    """Seconds one round of a repeating step takes; a yoyo needs the way back."""
    return item["tween"]["duration"] * (2 if item["tween"].get("yoyo") else 1)


def length(transition):
    """(seconds of one run, whether it has to loop, whether an endless step had to be cut to fit)."""
    ends, endless = [0.0], []
    for item in transition["items"]:
        tween = item.get("tween")
        if not tween:
            ends.append(item["time"] + (item["value"].get("duration", 0) if item["action"] == "shake" else 0))
        elif tween.get("repeat", 0) < 0:
            endless.append(item)
        else:
            ends.append(item["time"] + tween["duration"] * (tween.get("repeat", 0) + 1))
    longest = max(ends)
    if not endless:
        return longest, False, False
    rounds = [cycle(item) for item in endless if cycle(item) > 0] or [0.0]
    whole = max(rounds)
    while whole and whole < longest:
        whole += max(rounds)
    exact = longest <= max(rounds) and all(item["time"] == 0 for item in endless) and all(abs(whole / one - round(whole / one)) < 1e-6 for one in rounds)
    return whole, True, not exact


def repeated(item, start, end, total):
    """Keys of a tweened step with all its rounds, for a number that goes from ``start`` to ``end``."""
    tween = item["tween"]
    duration, rounds = tween["duration"], tween.get("repeat", 0) + 1
    if tween.get("repeat", 0) < 0:
        rounds = max(1, math.ceil((total - item["time"]) / duration - 1e-6)) if duration > 0 else 1
    curve = Curve(start)
    name = tween["ease"] if tween["ease"] != "custom" else "linear"
    for number in range(rounds):
        curve.add(step(name, start, end, item["time"] + number * duration, duration, backwards=bool(tween.get("yoyo")) and number % 2 == 1))
    return curve.keys if curve.keys[0][0] >= item["time"] - 1e-6 else curve.keys[1:]


def shaken(item, rate=30):
    """A shake as a fixed row of offsets: the source draws new random ones each time, the size of the movement is the same."""
    amplitude, duration = item["value"]["amplitude"], item["value"]["duration"]
    count = max(1, math.ceil(duration * rate))
    # A short multiplicative sequence: evenly spread, and the same in every conversion.
    state, offsets = 7, []
    for index in range(count):
        pair = []
        for _ in range(2):
            state = state * 16807 % 2147483647
            pair.append(amplitude * (1 - index / count) * (1 if state % 2 else -1))
        offsets.append(pair)
    times = [item["time"] + index * duration / count for index in range(count + 1)]
    offsets.append([0.0, 0.0])
    return [[[moment, offset[axis], 0.0, HOLD] for moment, offset in zip(times, offsets)] for axis in (0, 1)]


def frames(clip):
    """``(time, frame index)`` of a frame animation and the length of one round. The pause between two rounds shows the first frame."""
    count = len(clip["frames"])
    order = list(range(count)) + (list(range(count - 2, 0, -1)) if clip.get("swing") else [])
    found, time = [], 0.0
    for index in order:
        found.append((round(time, 5), index))
        time += (clip["interval"] + clip["frames"][index]["delay"]) / 1000
    if clip.get("repeatDelay") and count:
        found.append((round(time, 5), 0))
        time += clip["repeatDelay"] / 1000
    return found, round(time, 5)
