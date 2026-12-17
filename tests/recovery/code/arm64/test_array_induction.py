"""Both a checked index and a synchronized byte offset must reach the address."""

import pytest

from grea.recovery.code.arm64.layout import ByReference, Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer
from .test_array_elements import lift
from .test_array_records import project
from .test_methods import definition
from .test_nonnull import evidence


def test_record_offset_from_zero_is_checked_on_each_edge():
    ops = [
        "cbz x0, #0x1034", "mov x8, xzr", "mov x10, xzr",
        "ldr w9, [x0, #0x18]", "cmp x8, x9", "b.hs #0x1034",
        "add x11, x0, x10", "ldp d0, d1, [x11, #0x20]", "add x8, x8, #1",
        "add x10, x10, #0x18", "nop", "cmp x8, #3", "b.ne #0x100c", "ret",
    ]
    lower, body = project(ops)
    assert "array-offset-induction" in lower.features and "ref var" in body
    for i, change in [(4, "cmp w1, w9"), (7, "ldp d0, d1, [x11, #0x30]"),
                      (9, "add x10, x10, #0x10"), (10, "mov x10, xzr"),
                      (8, "cbnz w1, #0x100c"), (10, "add x8, x8, #1")]:
        with pytest.raises(Gap):
            project([*ops[:i], change, *ops[i+1:]])


def test_byte_address_needs_checked_header_difference():
    ops = ["cbz x0, #0x102c", "ldr w9, [x0, #0x18]", "mov w8, #0x20",
           "sub x10, x8, #0x20", "cmp x10, x9", "b.hs #0x102c",
           "add x11, x0, x8", "strb wzr, [x11]", "add x8, x8, #1",
           "cmp w8, #0x23", "b.ne #0x100c", "ret"]
    assert "checked-array-header-bias" in lift(ops, "byte")[0].features
    for i, change in [(3, "sub x10, x8, #8"), (4, "cmp xzr, x9"), (7, "strb wzr, [x11, #1]")]:
        with pytest.raises(Gap):
            lift([*ops[:i], change, *ops[i+1:]], "byte")


@pytest.mark.parametrize("element", ["string", "object"])
def test_byref_string_array_cannot_have_a_narrower_element(element):
    ops = [
        "stp x19, x30, [sp, #-0x20]!", "stp x20, x21, [sp, #0x10]", "mov x19, x0",
        "cbz x19, #0x1038", "mov x20, xzr", "mov w21, #0x20",
        "ldr w9, [x19, #0x18]", "cmp x20, x9", "b.hs #0x1038",
        "add x0, x19, x21", "bl #0x2000", "add x20, x20, #1", "add x21, x21, #8",
        "cbnz x20, #0x1018", "ldp x20, x21, [sp, #0x10]", "ldp x19, x30, [sp], #0x20", "ret",
    ]
    method = definition(result="void", inputs=(ReferenceVector(element),))
    targets = {0x2000: definition(2, "Update", result="void", inputs=(ByReference(element, "ref"),))}
    layout, proof = evidence({}, targets)
    code = [(0x1000 + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
    lower = Lowerer(layout, 0, method, code, targets, (), receivers=proof)
    if element == "string":
        assert "Update_M2(ref @p0[(int)(" in "\n".join(lower.lower())
    else:
        with pytest.raises(Gap):
            lower.lower()


def test_predecessor_must_be_one_below_an_extended_word():
    ops = ["cbz x0, #0x1020", "ldr w9, [x0, #0x18]", "sxtw x8, w9", "sub x8, x8, #1",
           "cmp w8, w9", "b.hs #0x1020", "add x11, x0, x8, lsl #2", "str wzr, [x11, #0x20]", "ret"]
    assert "checked-predecessor-index" in lift(ops)[0].features
    for i, change in [(2, "mov x8, #-0x80000000"), (3, "sub x8, x8, #2"), (5, "b.gt #0x1020")]:
        with pytest.raises(Gap):
            lift([*ops[:i], change, *ops[i+1:]])


def test_split_shift_must_preserve_length_distance_and_scale():
    ops = ["cbz x0, #0x1024", "ldr x9, [x0, #0x18]", "cbz w9, #0x1024",
           "lsl x8, x9, #0x20", "mov x10, #-0x100000000", "add x8, x8, x10",
           "asr x8, x8, #0x1e", "add x11, x0, #0x20", "str wzr, [x11, x8]", "ret"]
    assert "checked-array-tail" in lift(ops)[0].features
    for i, change in [(3, "lsl x8, x9, #0x21"), (4, "mov x10, #-0x200000000"),
                      (4, "mov x10, #-1"), (6, "asr x8, x8, #0x1d")]:
        with pytest.raises(Gap):
            lift([*ops[:i], change, *ops[i+1:]])


def test_counted_latch_uses_actual_flags_and_compared_value():
    from .test_array_elements import COUNTED

    ops = [op.replace("1028", "102c") for op in COUNTED]
    ops.insert(9, "mov w11, wzr")
    assert "array-element-read" in lift(ops)[0].features
    for change in ("add x8, x8, #1", "cmp w8, w11", "tst w8, #1"):
        with pytest.raises(Gap):
            lift([*ops[:9], change, *ops[10:]])


def test_reloaded_length_withdraws_the_counted_bound():
    # The same register holds the other vector's length inside the body.
    end = "#0x1044"
    ops = [f"cbz x0, {end}", f"cbz x1, {end}", "ldr w9, [x0, #0x18]", "cmp w9, #1", f"b.lt {end}", "mov x8, xzr",
           "add x10, x0, #0x20", "cmp w8, w9", f"b.hs {end}", "ldr w9, [x1, #0x18]", "cmp w8, w9", f"b.hs {end}",
           "str wzr, [x10, x8, lsl #2]", "ldr w9, [x0, #0x18]", "add x8, x8, #1", "cmp w8, w9", "b.lt #0x101c", "ret"]

    def create():
        layout, proof = evidence({}, {})
        layout.scalar = lambda kind: kind
        method = definition(result="void", inputs=(ReferenceVector("uint"), ReferenceVector("uint")))
        code = [(0x1000 + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
        return Lowerer(layout, 0, method, code, {}, (), receivers=proof)

    first = create()
    with pytest.raises(Gap, match="unstable loop-carried array bound"):
        first.lower()
    assert (7, "g8", "uncounted") in first.loop_register_candidates
    # Every access in the loop body still needs its own comparison.
    retry = create()
    retry.loop_register_facts = frozenset(first.loop_register_candidates)
    assert retry.lower() and "array-element-write" in retry.features
    ops[8] = "nop"
    unchecked = create()
    unchecked.loop_register_facts = retry.loop_register_facts
    with pytest.raises(Gap):
        unchecked.lower()


def test_equal_word_cannot_supply_the_high_half_or_survive_arithmetic():
    ops = ["cbz x0, #0x102c", "ldr w9, [x0, #0x18]", "sub w10, w9, #1", "mov w12, w1",
           "cmp w10, w12", "b.ne #0x102c", "cmp w10, w9", "b.hs #0x102c", "nop",
           "add x11, x0, x12, lsl #2", "str wzr, [x11, #0x20]", "ret"]
    assert "array-element-write" in project(ops, "uint", "long")[0].features
    for i, change in [(3, "mov x12, x1"), (5, "b.eq #0x102c"), (8, "add w12, w12, #1")]:
        with pytest.raises(Gap):
            project([*ops[:i], change, *ops[i+1:]], "uint", "long")


def test_loop_length_is_paired_with_the_array_on_every_edge():
    ops = ["cbz x0, #0x1038", "cbz x1, #0x1038", "mov x8, x0", "ldr x9, [x8, #0x18]",
           "mov w10, wzr", "cmp w10, w9", "b.hs #0x1038", "add x11, x8, w10, sxtw #2",
           "ldr w12, [x11, #0x20]", "mov x8, x1", "ldr w9, [x8, #0x18]", "add w10, w10, #1",
           "cmp w10, #3", "b.lt #0x1014", "ret"]
    assert "paired-array-length" in project(ops, "uint", ReferenceVector("uint"))[0].features
    with pytest.raises(Gap):
        project([*ops[:10], "ldr w9, [x0, #0x18]", *ops[11:]], "uint", ReferenceVector("uint"))


def test_address_before_bounds_check_must_revalidate_the_original_operands():
    ops = ["add x11, x0, w1, sxtw #2", "add x11, x11, #0x20", "cbz x0, #0x1020",
           "ldr w9, [x0, #0x18]", "cmp w1, w9", "b.hs #0x1020", "nop", "str wzr, [x11]", "ret"]
    assert "deferred-array-address" in project(ops, "uint")[0].features
    for i, change in [(0, "add x11, x0, w1, sxtw #3"), (1, "add x11, x11, #0x24"),
                      (2, "nop"), (5, "b.gt #0x1020"), (6, "add w1, w1, #1")]:
        with pytest.raises(Gap):
            project([*ops[:i], change, *ops[i+1:]], "uint")
