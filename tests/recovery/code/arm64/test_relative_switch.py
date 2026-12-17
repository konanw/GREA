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


def test_earlier_switch_target_requires_no_path_back_to_dispatch():
    # Rebase to the earlier RET, or to the ADD that falls back into BR.
    raw = code("14000003 528000e0 d65f03c0") + BYTE_CODE
    _, lines = translate(raw, 1, (0, 0, 0, 0), replace_op=(6, "adr", "x10, #0x1004"))
    assert "        return 7u;" in lines
    with pytest.raises(Gap, match="forward instruction"):
        translate(raw, 1, (0, 0, 0, 0), replace_op=(6, "adr", "x10, #0x1020"))


def test_x_mask_reuses_only_the_proven_word_selector():
    _, lines = translate(HALF_CODE, 2, replace_op=(2, "and", "x0, x0, #0xffffffff"))
    assert "switch (@p0)" in lines
    with pytest.raises(Gap, match="differs from the bounded"):
        translate(HALF_CODE, 2, replace_op=(2, "and", "x0, x0, #1"))


def test_taken_unsigned_guard_and_narrow_field_are_bounded():
    from .test_methods import lower
    from grea.recovery.code.arm64.lowering import Value
    from grea.recovery.code.arm64.relative_switch import upper_bound

    for kind in ("byte", "ushort", "char"):
        assert upper_bound((Value(kind, "n", 32), Value("uint", "5u", 32, 5), 32))
        assert not upper_bound((Value(kind, "n", 32, defined_low=8), Value("uint", "5u", 32, 5), 32))
    assert not upper_bound((Value("uint", "n", 32), Value("uint", "512u", 32, 512), 32))
    # The selector is not bounded on the fallthrough edge.
    with pytest.raises(Gap, match="unsupported memory addressing"):
        lower(["cmp w0, #5", "b.ls #0x1010", "adr x1, #0x2000", "ldrb w0, [x1, w0, uxtw]", "ret"])
    raw = code("71000c1f 54000069 52801fe0 d65f03c0") + BYTE_CODE[8:]
    _, lines = translate(raw, 1)
    assert "    switch (@p0)" in lines


def test_pc_relative_tail_needs_live_entry_and_restored_link():
    layout = Layout()
    layout.elf = SimpleNamespace(extents={0x2100: (0, 4)})

    def project(ops, target=definition(2)):
        ins = [(0x1000 + 4*i, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
        lift = Lowerer(layout, 0, definition(), ins, {0x2100: target}, ())
        return lift, lift.lower()

    tail = ["adrp x8, #0x2000", "add x9, x8, #0x100", "br x9"]
    lift, body = project(tail)
    assert "pc-relative-tail-call" in lift.features and lift.dependencies == {2}
    assert body[-1] == "return v1;"
    with pytest.raises(Gap, match="tail target"):
        project(tail, None)
    with pytest.raises(Gap, match="tail target"):
        project(["adr x9, #0x2000", "b #0x100c", "adr x9, #0x2100", "br x9"])
    with pytest.raises(Gap, match="unrestored"):
        project(["mov x30, xzr", *tail])


def test_zero_register_cannot_hold_a_branch_target():
    layout = Layout()
    layout.elf = SimpleNamespace(extents={0x1018: (0, 4)})
    raw = code("100000df d61f03e0")  # ADR XZR, 0x1018; BR XZR
    ins = [(a, op, t) for a, _, op, t in Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(raw, 0x1000)]
    with pytest.raises(Gap, match="zero register"):
        Lowerer(layout, 0, definition(), ins, {0x1018: definition(2)}, ()).lower()
