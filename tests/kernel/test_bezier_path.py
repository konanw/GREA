import math
import unittest

from grea.kernel.bezier_path import motion_path, sample_position_keys


def linear(curve, u):
    return u


class BezierPathTests(unittest.TestCase):
    def test_collinear_path_is_parameterized_by_arc_length(self):
        at = motion_path([0, 0], [100, 0], [[50, 0, 40, 0, 60, 0]])
        for phase in (0, .25, .5, .9, 1):
            x, y = at(phase)
            self.assertAlmostEqual(x, 100 * phase, delta=.05)
            self.assertAlmostEqual(y, 0, delta=1e-9)

    def test_overshoot_follows_creator_outer_segment_rule(self):
        # Creator: beyond the end, travel (phase-1) * last segment length along
        # end - startCtrlPoint; before the start, along start - endCtrlPoint.
        at = motion_path([0, 0], [100, 0], [[50, 50, 30, 50, 70, 50]])
        last = (at(1), (70, 50))
        x, y = at(1.1)
        length = _segment_length(((50, 50), (70, 50), (100, 0), (100, 0)))
        direction = (100 - 70, 0 - 50)
        norm = math.hypot(*direction)
        self.assertAlmostEqual(x, 100 + direction[0] / norm * .1 * length, delta=1e-6)
        self.assertAlmostEqual(y, direction[1] / norm * .1 * length, delta=1e-6)
        self.assertEqual(last[0], (100.0, 0.0))
        x, y = at(-.1)
        length = _segment_length(((0, 0), (0, 0), (30, 50), (50, 50)))
        direction = (0 - 30, 0 - 50)
        norm = math.hypot(*direction)
        self.assertAlmostEqual(x, direction[0] / norm * .1 * length, delta=1e-6)
        self.assertAlmostEqual(y, direction[1] / norm * .1 * length, delta=1e-6)

    def test_keys_are_sampled_on_the_clip_grid_and_carry_over_segments(self):
        keys = [{'frame': 0, 'value': [0, 0], 'motionPath': [[5, 5, 5, 5, 5, 5]]},
                {'frame': .25, 'value': [10, 0], 'curve': 'constant'},
                {'frame': .5, 'value': [20, 0, 0]}]
        sampled = sample_position_keys(keys, 10, list, linear)
        self.assertEqual([round(k['frame'], 9) for k in sampled], [0, .1, .2, .3, .4, .5])
        self.assertEqual(sampled[3]['value'], [10, 0])
        self.assertEqual(sampled[3]['curve'], 'constant')
        self.assertEqual(sampled[-1], {'frame': .5, 'value': [20, 0, 0]})
        plain = [{'frame': 0, 'value': [0, 0]}, {'frame': 1, 'value': [1, 1]}]
        self.assertIs(sample_position_keys(plain, 10, list, linear), plain)


def _segment_length(segment, steps=200):
    def point(t):
        a, b, c, d = segment
        u = 1 - t
        return tuple(u ** 3 * p + 3 * u * u * t * q + 3 * u * t * t * r + t ** 3 * s for p, q, r, s in zip(a, b, c, d))
    total, previous = 0.0, point(0)
    for i in range(1, steps + 1):
        current = point(i / steps)
        total += math.dist(previous, current)
        previous = current
    return total


if __name__ == '__main__':
    unittest.main()
