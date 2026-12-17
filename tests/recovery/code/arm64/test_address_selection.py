"""A selected address must preserve its type, bounds and storage identity."""

from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.address_arguments import field_address
from grea.recovery.code.arm64.address_selection import read_table_address, select_address, table_address
from grea.recovery.code.arm64.layout import Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import ManagedAddress, Value, integer
from grea.recovery.code.arm64.scalar_addressing import select_string_slot

from .test_array_elements import lift
from .test_methods import Layout, definition, lower


def test_conditional_field_address_is_a_live_alias():
    method = definition(static=False, inputs=("int",))
    ops = ["add x8, x0, #0x10", "add x9, x0, #0x14", "cmp w1, #0", "csel x10, x8, x9, eq",
           "str w1, [x10]", "ldr w0, [x8]", "ret"]
    projection, body = lower(ops, method=method)
    assert "conditional-managed-address" in projection.features
    assert "? ref this.@first : ref this.@second" in body[0]
    assert "v1 = @p0;" in body and "var v2 = this.@first;" in body
    for other in (ManagedAddress("float", "ref"), ManagedAddress("int", "in"), ManagedAddress("int", "out")):
        with pytest.raises(Gap):
            select_address(projection, Value(ManagedAddress("int", "ref"), "a", 64),
                           Value(other, "b", 64), "true", [], None, "eq")


def test_string_table_requires_unsigned_condition_same_index_and_published_slots():
    index = Value("uint", "i", 32)
    regs = {"g1": index, "g2": Value("literal-address", "", 64, address=0x2000),
            "g3": Value("framework-string-class", "", 64, literal_slot=0x4000)}
    table = table_address(["x8", "x2", "w1", "sxtw #3"], regs)
    empty = table_address(["x9", "x3", "#0xb8"], regs)
    flags = (index, integer(2, 32), 32)
    slots = SimpleNamespace(pointer=lambda addr: addr + 0x1000, direct_slot=lambda addr: (addr, 5, 0))
    memory = SimpleNamespace(index=slots, slot_value=lambda addr: Value("string", f'"{addr}"', 64))
    projection = SimpleNamespace(global_memory=memory, features=set(), locals=0, local_prefix="v")
    frame = SimpleNamespace(initialized={0x3000, 0x3008, 0x4000})
    chosen = select_address(projection, table, empty, "unused", [], flags, "lo")
    pointer = read_table_address(projection, chosen.kind, "ldr", "x8", 0, frame)
    lines = []
    select_string_slot(projection, "ldr", "x0", pointer, 0, regs, lines)
    assert '"12288"' in lines[0] and '"12296"' in lines[0] and "String.Empty" in lines[0]
    for condition, source in [("lt", index), ("lo", Value("uint", "j", 32))]:
        with pytest.raises(Gap):
            select_address(projection, table, empty, "", [], (source, *flags[1:]), condition)
    frame.initialized.remove(0x3008)
    with pytest.raises(Gap):
        read_table_address(projection, chosen.kind, "ldr", "x8", 0, frame)


def test_table_guard_includes_strict_unsigned_and_extended_x(monkeypatch):
    monkeypatch.setattr(Layout, "elf", SimpleNamespace(constant=lambda addr, size: {
        (8192, 4): 11, (8196, 4): 22}.get((addr, size))))
    ops = ["sxtw x1, w0", "cmp w1, #2", "b.hs #0x1018", "adrp x8, #0x2000",
           "ldr w0, [x8, x1, lsl #2]", "ret", "mov w0, wzr", "ret"]
    method = definition(inputs=("int", "long"))
    assert "22u" in lower(ops, method=method)[1][-1]
    for i, change in [(0, "nop"), (1, "cmp w0, #2"), (2, "b.ge #0x1018"), (1, "cmp w1, #3")]:
        with pytest.raises(Gap):
            lower([*ops[:i], change, *ops[i+1:]], method=method)


def test_constant_array_lvalue_checks_alignment_length_and_covariance():
    projection, _ = lift(["ret"])
    array = Value(ReferenceVector("uint"), "a", 64, nonnull=True, minimum_length=2)
    assert field_address(projection, array, 36).text == "a[(int)(1u)]"
    for offset in (31, 33, 40):
        with pytest.raises(Gap):
            field_address(projection, array, offset)
    with pytest.raises(Gap):
        field_address(projection, Value(ReferenceVector("object"), "b", 64, nonnull=True, minimum_length=1), 32)
    ops = ["add x8, x0, #0x20", "cbz x0, #0x1018", "ldr w9, [x0, #0x18]",
           "cmp w9, #2", "b.lt #0x1018", "str wzr, [x8, #4]", "ret"]
    assert "array-element-write" in lift(ops)[0].features
    with pytest.raises(Gap):
        lift([*ops[:3], "cmp w9, #1", *ops[4:]])


def test_checked_word_and_extended_counter_must_agree_on_every_trip():
    ops = ["cbz x0, #0x1030", "ldr w9, [x0, #0x18]", "mov x8, xzr", "mov w10, wzr",
           "cmp w10, w9", "b.hs #0x1030", "add x11, x0, x8, lsl #2", "ldr w11, [x11, #0x20]",
           "add w10, w10, #1", "sxtw x8, w10", "cmp w10, #4", "b.lt #0x1010", "ret"]
    assert "paired-array-index" in lift(ops)[0].features
    for i, change in [(2, "mov x8, #1"), (3, "mov w10, #1"), (9, "sxtw x8, w9"), (10, "add w10, w10, #1")]:
        with pytest.raises(Gap):
            lift([*ops[:i], change, *ops[i+1:]])


def test_reloaded_length_can_guard_a_data_load_but_not_grant_reference_store_rights():
    ops = ["cbz x0, #0x1030", "ldr x9, [x0, #0x18]", "mov x8, xzr", "add x10, x0, #0x20",
           "cmp w8, w9", "b.hs #0x1030", "ldr x11, [x10, x8, lsl #3]", "str xzr, [x10, x8, lsl #3]",
           "ldr x9, [x0, #0x18]", "add x8, x8, #1", "cmp w8, #4", "b.lt #0x1010", "ret"]
    assert "loop-data-length" in lift(ops, "object")[0].features
    with pytest.raises(Gap, match="covariant"):
        lift([*ops[:7], "str x11, [x10, x8, lsl #3]", *ops[8:]], "object")
    with pytest.raises(Gap, match="unstable loop array length"):
        lift([*ops[:8], "mov x9, #4", *ops[9:]], "object")


def test_rebased_closed_field_revalidates_final_offset_and_access_width():
    from .test_receiver_fields import ContainerLayout, lift as closed_lift

    ops = ["cbz x0, #0x100c", "add x8, x0, #0x18", "str wzr, [x8, #4]", "ret"]
    projection, lines = closed_lift(ContainerLayout(), ops)
    assert "closed-receiver-address" in projection.features
    assert "@p0.@revision = (int)(0u);" in lines
    for i, change in [(0, "nop"), (1, "add x8, x0, #0x19"), (2, "str xzr, [x8]"), (2, "str wzr, [x8, #8]")]:
        with pytest.raises(Gap):
            closed_lift(ContainerLayout(), [*ops[:i], change, *ops[i+1:]])
