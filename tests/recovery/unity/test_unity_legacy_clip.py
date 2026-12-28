"""Curves of legacy animation clips. Expected values are worked out by hand or by packing known numbers here."""
import math

import pytest

from grea.recovery.unity import unity_legacy_clip as legacy
from grea.recovery.unity.unity_animation import _frame_times, euler_to_quat

INFINITE = float("inf")


def packed_integers(values, bits):
    number = sum(value << (bits * i) for i, value in enumerate(values))
    return dict(m_NumItems=len(values), m_BitSize=bits, m_Data=list(number.to_bytes((len(values) * bits + 7) // 8, "little")))


def packed_quaternions(values):
    """The inverse of ``unpack_quaternions``, written from the description of the format."""
    data = b""
    for value in values:
        largest = max(range(4), key=lambda i: abs(value[i]))
        word, bit = largest | (4 if value[largest] < 0 else 0), 3
        for part in range(4):
            if part != largest:
                size = 9 if part == (largest + 1) % 4 else 10
                word |= round((value[part] + 1) * 0.5 * ((1 << size) - 1)) << bit
                bit += size
        assert bit == 32
        data += word.to_bytes(4, "little")
    return dict(m_NumItems=len(values), m_Data=list(data))


def vector(*parts):
    return dict(zip("xyzw", parts))


def key(time, value, before=None, after=None):
    flat = [0.0] * len(value)
    return dict(time=time, value=vector(*value), inSlope=vector(*(before or flat)), outSlope=vector(*(after or flat)))


def curve(path, *keys):
    return dict(path=path, curve=dict(m_Curve=list(keys)))


def sample(rate=2, **curves):
    return legacy.sample_legacy_clip(dict(curves, m_SampleRate=rate), _frame_times, euler_to_quat)


def test_compressed_quaternions_come_back():
    half = math.sqrt(0.5)
    given = [(0, 0, 0, 1), (half, 0, -half, 0), (0.1, -0.2, -0.9, math.sqrt(1 - 0.86)), (0.5, 0.5, 0.5, -0.5)]
    for expected, found in zip(given, legacy.unpack_quaternions(packed_quaternions(given)), strict=True):
        assert found == pytest.approx(expected, abs=0.004)


def test_compressed_key_times_are_steps_of_a_hundredth():
    turn = (0, math.sqrt(0.5), 0, math.sqrt(0.5))
    result = sample(m_CompressedRotationCurves=[dict(
        m_Path="a", m_Times=packed_integers([0, 50, 50], 6), m_Values=packed_quaternions([(0, 0, 0, 1), turn, turn]))])
    assert result["times"] == [0.0, 0.5, 1.0]
    frames = result["transforms"][legacy.path_hash("a")]["rotation"]
    assert frames[0] == pytest.approx((0, 0, 0, 1), abs=0.004)
    assert frames[1] == pytest.approx(turn, abs=0.004) == frames[2]


def test_a_smooth_and_a_stepped_segment():
    smooth = curve("a", key(0, (0, 0, 0), after=(2, 0, 0)), key(1, (2, 4, 0), before=(2, 0, 0)))
    stepped = curve("b", key(0, (1, 1, 1), after=(INFINITE,) * 3), key(1, (3, 3, 3)))
    result = sample(m_PositionCurves=[smooth], m_ScaleCurves=[stepped])
    assert result["transforms"][legacy.path_hash("a")]["translation"] == [[0, 0, 0], [1, 2, 0], [2, 4, 0]]
    assert result["transforms"][legacy.path_hash("b")]["scale"] == [[1, 1, 1], [1, 1, 1], [3, 3, 3]]


def test_the_shorter_curve_holds_its_last_value():
    result = sample(m_PositionCurves=[curve("a", key(0, (7, 0, 0))), curve("b", key(0, (0, 0, 0)), key(1, (1, 0, 0)))])
    assert result["transforms"][legacy.path_hash("a")]["translation"] == [[7, 0, 0]] * 3


def test_euler_angles_and_other_curves():
    result = sample(m_EulerCurves=[curve("a", key(0, (0, 90, 0)))], m_FloatCurves=[{}], m_PPtrCurves=[{}])
    assert result["transforms"][legacy.path_hash("a")]["rotation"][0] == pytest.approx((0, math.sqrt(0.5), 0, math.sqrt(0.5)))
    assert (result["other"], result["times"]) == (2, [0.0])


def test_times_and_values_that_do_not_match_are_refused():
    with pytest.raises(ValueError, match="2 key times for 1"):
        sample(m_CompressedRotationCurves=[dict(m_Path="a", m_Times=packed_integers([0, 5], 6), m_Values=packed_quaternions([(0, 0, 0, 1)]))])
