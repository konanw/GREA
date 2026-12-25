"""Texture data is checked against its size and format before a native decoder sees it."""
import struct

import pytest

from grea.kernel import unity_texture_data as data


@pytest.mark.parametrize("number, size, least", [
    (4, (5, 3), 60), (3, (5, 3), 45), (1, (5, 3), 15), (10, (5, 3), 16), (12, (5, 3), 32), (34, (8, 8), 32), (47, (8, 8), 64),
    (48, (5, 5), 64), (50, (64, 64), 1936), (54, (4, 4), 16), (59, (13, 1), 32), (69, (8, 9), 32), (32, (8, 8), 32), (30, (8, 8), 16),
])
def test_the_length_a_texture_needs(number, size, least):
    assert data.needed(*size, number) == least
    assert data.problem(bytes(least), *size, number) is None
    assert f"need {least}" in data.problem(bytes(least - 1), *size, number)


def test_every_format_the_library_decodes_is_checked():
    converter = pytest.importorskip("UnityPy.export.Texture2DConverter")
    unchecked = [number.name for number in converter.CONV_TABLE if not data.needed(8, 8, number) and number not in data.CRUNCHED]
    assert unchecked == []


def test_a_file_name_in_place_of_the_pixels():
    name = b"clothes.0a1b2c3d"
    assert "clothes.0a1b2c3d" in data.problem(bytes([len(name)]) + name, 64, 64, 50)


@pytest.mark.parametrize("size", [(0, 4), (4, 0), (-1, 4), (20000, 4)])
def test_impossible_sizes(size):
    assert "states a size" in data.problem(bytes(100), *size, 4)


def test_unknown_formats_are_refused():
    assert "format 99" in data.problem(bytes(100), 4, 4, 99)


def test_crunched_data_has_to_match_its_own_header():
    def crunched(magic=b"Hx", size=60, width=8, height=4):
        return struct.pack(">2sHHIHHH", magic, 30, 0, size, 0, width, height).ljust(60, b"\0")

    assert data.problem(crunched(), 8, 4, 29) is None
    for damaged in (crunched(magic=b"xx"), crunched(size=61), crunched(size=0), crunched(width=16), crunched()[:10]):
        assert "cut short" in data.problem(damaged, 8, 4, 29)
