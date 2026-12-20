import math
import unittest

from grea.recovery.fairygui.motion import HOLD, Curve, eased, frames, length, repeated, shaken, step
from grea.recovery.fairygui.reader import EASES


def sampled(keys, time):
    """What Unity's AnimationCurve returns for these keys."""
    if time <= keys[0][0]:
        return keys[0][1]
    for (start, low, _, out), (end, high, into, _) in zip(keys, keys[1:]):
        if time < end:
            if out == HOLD:
                return low
            width = end - start
            u = (time - start) / width
            return (2 * u**3 - 3 * u**2 + 1) * low + (u**3 - 2 * u**2 + u) * width * out + (3 * u**2 - 2 * u**3) * high + (u**3 - u**2) * width * into
    return keys[-1][1]


def tween(start, end, time=0, duration=1, ease="linear", **more):
    return dict(action="alpha", time=time, object=0, tween=dict(duration=duration, ease=ease, repeat=0, yoyo=False) | more, start=dict(value=start), end=dict(value=end))


class EaseTests(unittest.TestCase):
    def test_known_functions(self):
        s = 1.70158
        formulas = {"quad-in": lambda t: t * t, "quad-out": lambda t: t * (2 - t), "cubic-in": lambda t: t**3, "back-out": lambda t: (t - 1) ** 2 * ((s + 1) * (t - 1) + s) + 1,
                    "back-in": lambda t: t * t * ((s + 1) * t - s), "sine-in": lambda t: 1 - math.cos(t * math.pi / 2), "quart-in": lambda t: t**4,
                    "quad-in-out": lambda t: 2 * t * t if t < .5 else 1 - 2 * (1 - t) ** 2}
        for name, formula in formulas.items():
            for index in range(11):
                with self.subTest(name, t=index / 10):
                    self.assertAlmostEqual(eased(name, index / 10), formula(index / 10), 6)

    def test_curves_follow_every_function(self):
        for name in EASES[:-1]:
            keys = step(name, 10, 30, 2, .5)
            with self.subTest(name):
                self.assertAlmostEqual(keys[0][1], 10, 3)
                self.assertAlmostEqual(keys[-1][1], 30, 3)
                for index in range(21):
                    self.assertAlmostEqual(sampled(keys, 2 + index / 40), 10 + 20 * eased(name, index / 20), delta=.5)

    def test_the_way_back_runs_the_same_function_backwards(self):
        keys = step("quad-in", 0, 1, 0, 1, backwards=True)
        for index in range(11):
            self.assertAlmostEqual(sampled(keys, index / 10), (1 - index / 10) ** 2)


class CurveTests(unittest.TestCase):
    def test_steps_hold_until_the_next_one(self):
        curve = Curve(resting=5)
        curve.add(step("linear", 0, 1, 1, 1))
        curve.add(step("linear", 3, 4, 3, 1))
        keys = curve.finished()
        self.assertEqual([round(sampled(keys, time), 3) for time in (0, .9, 1.5, 2.5, 3.5, 9)], [5, 5, .5, 1, 3.5, 4])

    def test_a_jump_at_the_same_moment(self):
        curve = Curve(0)
        curve.add(step("linear", 0, 1, 0, 1))
        curve.add(step("linear", 5, 6, 1, 1))
        keys = curve.finished()
        self.assertEqual([round(sampled(keys, time), 2) for time in (.5, 1, 1.5)], [.5, 5, 5.5])
        self.assertEqual(sorted({key[0] for key in keys}), [key[0] for key in keys])

    def test_rounds(self):
        keys = repeated(tween(0, 1, repeat=1, yoyo=True), 0, 1, 2)
        self.assertEqual([round(sampled(keys, time), 3) for time in (.5, 1, 1.5, 2)], [.5, 1, .5, 0])
        self.assertEqual(length(dict(items=[tween(0, 1, time=.5, repeat=2)])), (3.5, False, False))
        self.assertEqual(length(dict(items=[tween(0, 1, repeat=-1, yoyo=True)])), (2, True, False))
        self.assertEqual(length(dict(items=[tween(0, 1, repeat=-1), tween(0, 1, duration=2.5)])), (3, True, True))

    def test_shake_ends_where_it_began(self):
        across, down = shaken(dict(time=1, value=dict(amplitude=4, duration=.5)))
        self.assertEqual((across[-1][1], down[-1][1], abs(across[0][1])), (0, 0, 4))

    def test_frame_animations(self):
        clip = dict(interval=100, swing=False, repeatDelay=0, frames=[dict(delay=0), dict(delay=50), dict(delay=0)])
        self.assertEqual(frames(clip), ([(0, 0), (.1, 1), (.25, 2)], .35))
        self.assertEqual(frames(dict(clip, swing=True, repeatDelay=200)), ([(0, 0), (.1, 1), (.25, 2), (.35, 1), (.5, 0)], .7))


if __name__ == "__main__":
    unittest.main()
