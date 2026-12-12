"""Test bounded ARM64 code offsets against synthetic immutable table bytes."""

from types import SimpleNamespace

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
import pytest

from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer

from .test_aggregate_abi import code
from .test_methods import Layout, definition


BYTE_CODE = code("71000c1f 54000188 100001a9 1000008a 3860492b 8b0b094a d61f0140 "
                 "52800240 d65f03c0 52801e80 d65f03c0 52800c60 d65f03c0 52801fe0 d65f03c0")
HALF_CODE = code("71000c1f 540001a8 2a0003e0 100001a9 1000008a 7860792b 8b2bc94a d61f0140 "
                 "52800240 d65f03c0 52801e80 d65f03c0 52800c60 d65f03c0 52801fe0 d65f03c0")


def translate(raw, entry_width, entries=(0, 2, 2, 4), *, replace_op=None):
    layout = Layout()
    table = 0x1000 + len(raw)
    readonly = (b"".join(i.to_bytes(entry_width, "little") for i in entries)
                if entries is not None else b"")

    def scalar_data(addr, width):
        offset = addr - table
        if width == entry_width and 0 <= offset <= len(readonly) - width:
            return int.from_bytes(readonly[offset:offset+width], "little")
        return None

    layout.elf = SimpleNamespace(scalar_data=scalar_data)
    instructions = [(pc, op, value) for pc, _, op, value in
                    Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(raw, 0x1000)]
    if replace_op is not None:
        pos, op, operands = replace_op
        instructions[pos] = instructions[pos][0], op, operands
    method = definition(result="uint", inputs=("uint",))
    lifter = Lowerer(layout, 0, method, instructions, {}, ())
    return lifter, lifter.lower()


@pytest.mark.parametrize("body, width", ((BYTE_CODE, 1), (HALF_CODE, 2)))
def test_relative_switch_preserves_unsigned_default_and_duplicate_labels(body, width):
    lift, lines = translate(body, width)
    assert f"relative-switch-{width*8}" in lift.features
    assert lines[:5] == ["if ((@p0 > 3u))", "{", "    return 255u;", "}", "switch (@p0)"]
    first = lines.index("    case 1u:")
    assert lines[first:first+3] == ["    case 1u:", "    case 2u:", "        return 244u;"]


@pytest.mark.parametrize("entries, reason", ((None, "non-immutable"), ((0, 2, 127, 4), "forward instruction")))
def test_jump_table_needs_immutable_in_extent_entries(entries, reason):
    with pytest.raises(Gap, match=reason):
        translate(BYTE_CODE, 1, entries)


def test_jump_table_without_dominating_guard_is_rejected():
    with pytest.raises(Gap, match="unsupported memory addressing"):
        translate(BYTE_CODE, 1, replace_op=(1, "nop", ""))


def test_switch_case_preserves_shifted_logical_instructions():
    lifter, _ = translate(BYTE_CODE, 1, replace_op=(9, "orr", "w0, w0, w0, lsl #3"))
    assert {"relative-switch-8", "shifted-register"} <= lifter.features


def test_jump_table_rejects_unspecified_upper_register_bits():
    with pytest.raises(Gap, match="upper bits"):
        translate(HALF_CODE, 2, replace_op=(2, "nop", ""))
