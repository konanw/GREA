"""asset extract-fmod-banks on banks put together here: 16-bit samples, so no encoder is needed."""
import json
import struct

import pytest

from grea.commands.interface import route
from grea.features.asset.fmod_banks import _sixteen_bits
from grea.kernel import fsb5

RATE = 44100


def block(sounds, titles=()):
    """One FSB5 block of mono 16-bit sounds, each ``[sample, ...]``."""
    headers, data = b"", b""
    for samples in sounds:
        # Bits: 0 more headers follow, 1-4 the rate (8 is 44100), 5-6 channels, 7-33 the data offset in units of 32 bytes, then samples.
        headers += (8 << 1 | 0 << 5 | len(data) // 32 << 7 | len(samples) << 34).to_bytes(8, "little")
        data += struct.pack("<%dh" % len(samples), *samples)
        data += bytes(-len(data) % 32)
    table = b""
    if titles:
        texts = [title.encode() + b"\0" for title in titles]
        starts = [4 * len(texts) + sum(map(len, texts[:i])) for i in range(len(texts))]
        table = struct.pack("<%dI" % len(starts), *starts) + b"".join(texts)
        table += bytes(-len(table) % 16)
    padding = -(60 + len(headers) + len(table)) % 32
    table += bytes(padding) if titles else b""
    return b"FSB5" + struct.pack("<6I", 1, len(sounds), len(headers), len(table), len(data), 2) + bytes(32) + headers + table + data


RAMP, STEP = [i * 100 for i in range(64)], [1000, -1000] * 48


def test_blocks_are_found_inside_a_bank_and_named():
    first, second = block([RAMP, STEP], ["ramp", "step"]), block([RAMP])
    data = b"RIFF....FEV FSB5 is only text here" + first + b"between" + second
    found = fsb5.find_blocks(data)
    assert [(size, count) for _, size, count in found] == [(len(first), 2), (len(second), 1)]
    assert fsb5.names(data[found[0][0]:][:found[0][1]]) == ["ramp", "step"]
    assert fsb5.names(second) == []


def test_a_cut_block_and_a_bad_name_table_are_refused():
    whole = block([RAMP], ["ramp"])
    with pytest.raises(fsb5.BankError, match="cut off"):
        fsb5.find_blocks(whole[:-1])
    broken = bytearray(whole)
    struct.pack_into("<I", broken, 60 + 8, 10**6)
    with pytest.raises(fsb5.BankError, match="outside"):
        fsb5.names(bytes(broken))


def test_float_samples_become_16_bits():
    values = [0.0, 0.5, -1.0, 2.0]
    data = struct.pack("<4f", *values)
    wav = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(data), b"WAVE", b"fmt ", 16, 3, 1, RATE, RATE * 4, 4, 32, b"data", len(data)) + data
    small = _sixteen_bits(wav)
    assert struct.unpack_from("<HHIIHH", small, 20) == (1, 1, RATE, RATE * 2, 2, 16)
    assert struct.unpack("<4h", small[44:]) == (0, 16384, -32768, 32767)
    assert _sixteen_bits(small) is small


def test_the_sounds_are_written_under_their_names(tmp_path, capsys):
    pytest.importorskip("fmod_toolkit")
    banks = tmp_path / "banks/ui"
    banks.mkdir(parents=True)
    (banks / "Menu.bank").write_bytes(b"RIFF header " + block([RAMP, STEP, RAMP], ["click", "Click", "a/b"]))
    (banks / "plain.fsb").write_bytes(block([STEP]))
    (tmp_path / "banks/Menu.strings.bank").write_bytes(b"RIFF only events")
    assert route(["asset", "extract-fmod-banks", "--source", str(tmp_path / "banks"), "--output", str(tmp_path / "out")]) == 0
    result = json.loads(capsys.readouterr().out)["result"]
    assert [row["file"] for row in result["sounds"]] == ["ui/Menu/click.wav", "ui/Menu/Click~2.wav", "ui/Menu/a_b.wav", "ui/plain/sound_1.wav"]
    assert result["withoutSounds"] == ["Menu.strings.bank"]
    wav = (tmp_path / "out/ui/Menu/click.wav").read_bytes()
    assert list(struct.unpack_from("<64h", wav, 44)) == RAMP
    assert (result["sounds"][0]["frequency"], result["sounds"][0]["channels"]) == (RATE, 1)


def test_a_damaged_bank_does_not_stop_the_others(tmp_path, capsys):
    pytest.importorskip("fmod_toolkit")
    (tmp_path / "banks").mkdir()
    (tmp_path / "banks/a.bank").write_bytes(block([RAMP])[:-10])
    (tmp_path / "banks/b.bank").write_bytes(block([RAMP]))
    assert route(["asset", "extract-fmod-banks", "--source", str(tmp_path / "banks"), "--output", str(tmp_path / "out")]) == 1
    result = json.loads(capsys.readouterr().out)["result"]
    assert (result["counts"]["sounds"], [row["source"] for row in result["failures"]]) == (1, ["a.bank"])
