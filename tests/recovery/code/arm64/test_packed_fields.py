"""Check complete little-endian transfers across adjacent instance fields."""

import struct

import pytest

from grea.recovery.code.arm64.layout import ByReference, Field, Gap

from .test_aggregate_abi import RegisteredLayout, lower


def instance(*members, size=40):
    layout = RegisteredLayout()
    layout.elf.data = struct.pack("<I", size) + layout.elf.data[4:]
    layout.members[0] = tuple(Field(i + 100, 0, f"slot{i}", kind, offset)
                              for i, (kind, offset) in enumerate(members))
    return layout


def test_combined_store_through_proven_field_address():
    layout = instance(("int", 16), ("uint", 20))
    lift, body = lower(layout, 0, "void", (0, "double"), "b4000060 91004008 fd000100 d65f03c0")
    assert {"managed-field-address", "packed-instance-fields"} <= lift.features
    assert lift.fields == set(layout.members[0])
    assert any("@p0.@slot0" in line for line in body)
    assert any("@p0.@slot1" in line and ">> 32" in line for line in body)
    with pytest.raises(Gap, match="field access width"):
        lower(layout, 0, "void", (ByReference("int", "ref"), "double"), "fd000000 d65f03c0")


def test_packed_load_captures_fields_before_overwrite():
    layout = instance((1, 16))
    lift, body = lower(layout, 0, "ulong", (0,), "f9400808 f900081f aa0803e0 d65f03c0")
    assert {"nested-value-field", "packed-instance-fields"} <= lift.features
    assert "@slot0.@A" in body[0] and "@slot0.@B" in body[0]
    assert body[-1] == "return v1;"


def test_packed_boolean_store_proves_each_byte():
    layout = instance(("bool", 16), ("bool", 17))
    _, body = lower(layout, 0, "void", (0,), "52802008 79002008 d65f03c0")
    assert body[:2] == ["@p0.@slot0 = false;", "@p0.@slot1 = true;"]
    with pytest.raises(Gap, match="boolean"):
        lower(layout, 0, "void", (0,), "52804008 79002008 d65f03c0")
    with pytest.raises(Gap, match="boolean"):
        lower(layout, 0, "void", (0, "uint"), "79002001 d65f03c0")


@pytest.mark.parametrize("members", [
    (("int", 16), ("uint", 24)), (("int", 16), ("ushort", 18), ("uint", 20)),
    (("int", 16), ("long", 20)), (("int", 16), ("int", 20), ("int", 20)), ((9, 16),),
])
def test_packed_rejects_padding_aliases_and_partial_fields(members):
    with pytest.raises(Gap, match="packed|padding"):
        lower(instance(*members), 0, "void", (0,), "f900081f d65f03c0")


def test_packed_rejects_extent_and_unknown_source_bits():
    with pytest.raises(Gap, match="outside registered instance"):
        lower(instance(("int", 16), ("uint", 20), size=22), 0, "void", (0,), "f900081f d65f03c0")
    with pytest.raises(Gap, match="unspecified high bits"):
        lower(instance(("int", 16), ("uint", 20)), 0, "void", (0, "int"), "f9000801 d65f03c0")


def test_vector_load_requires_both_immutable_words_and_rejects_reference_slots():
    layout = instance((2, 16))
    layout.elf.scalar_data = lambda addr, width: 17 if (addr, width) == (0x1100, 8) else None
    with pytest.raises(Gap, match="outside immutable data"):
        lower(layout, 0, "void", (0,), "90000008 3dc04100 3d800400 d65f03c0")
    with pytest.raises(Gap, match="reference lane"):
        lower(instance(("object", 16), ("long", 24)), 0, "void", (0,), "3dc00400 d65f03c0")


def test_vector_store_needs_a_full_width_source():
    layout = instance(("long", 16), ("long", 24))
    lift, body = lower(layout, 0, "void", (0,), "4f00e420 3d800400 d65f03c0")
    assert "packed-instance-fields" in lift.features
    assert all("72340172838076673UL" in line for line in body[:2])
    with pytest.raises(Gap, match="unbound aggregate vector"):
        lower(layout, 0, "void", (0,), "0f00e420 3d800400 d65f03c0")


def test_vector_copy_preserves_reference_identity_and_the_adjacent_scalar():
    layout = instance(("object", 16), ("long", 24), ("object", 32), ("long", 40), size=48)
    lift, body = lower(layout, 0, "void", (0,), "b4000060 3dc00400 3d800800 d65f03c0")
    assert "managed-vector-snapshot" in lift.features
    assert body[-5] == "var v1 = @p0.@slot0;"
    assert body[-3] == "@p0.@slot2 = v1;"
    assert "@slot3" in body[-2] and "v2" in body[-2]


@pytest.mark.parametrize("kind, words", [
    ("ulong", "3dc00400 3d800800"),   # reference to scalar
    ("string", "3dc00400 3d800800"),  # downcast
    ("object", "4f00e420 3d800800"),  # nonzero bits to reference
    ("object", "3dc00400 fd001400"),  # scalar view of a reference snapshot
])
def test_reference_snapshot_rejects_untyped_or_incompatible_lanes(kind, words):
    layout = instance(("object", 16), ("long", 24), (kind, 32), ("long", 40), size=48)
    with pytest.raises(Gap, match="reference|floating register"):
        lower(layout, 0, "void", (0,), "b4000060 " + words + " d65f03c0")


def test_enum_read_uses_the_underlying_integer_prefix_only():
    from .test_record_lanes import registered_layout

    lift, body = lower(registered_layout(), 13, "uint", (), "39402000 d65f03c0")
    assert "integer-field-prefix" in lift.features
    assert "(byte)(this.@Inner.@Mode)" in body[0]
    _, body = lower(registered_layout(), 13, "long", (), "39802000 d65f03c0")
    assert "(long)((sbyte)(this.@Inner.@Mode))" in body[0]
    with pytest.raises(Gap, match="field access width"):
        lower(registered_layout(), 13, "void", (), "3900201f d65f03c0")


@pytest.mark.parametrize("members, op", [
    ((("uint", 16), ("uint", 20)), "78413000"),  # halfword straddles two slots
    ((("object", 16),), "39404400"),
    ((("uint", 16), ("ushort", 18)), "39404400"),
])
def test_interior_read_rejects_crossing_references_and_overlap(members, op):
    with pytest.raises(Gap):
        lower(instance(*members), 0, "void", (0,), f"b4000040 {op} d65f03c0")


def test_call_only_preserves_low_word_of_callee_saved_broadcast():
    from grea.recovery.code.arm64.lowering import clobber_call_registers, read_reg
    from grea.recovery.code.arm64.player_blocks_support import scalar_movi

    regs = dict([scalar_movi("v8.16b, #1")])
    clobber_call_registers(regs)
    assert "72340172838076673UL" in read_reg(regs, "d8").text
    assert not regs["v8"].parts


def test_preceding_member_cannot_overlap_the_packed_access():
    layout = instance(("long", 16), ("int", 20), ("int", 24))
    with pytest.raises(Gap, match="preceding field"):
        lower(layout, 0, "void", (0,), "f801401f d65f03c0")


@pytest.mark.parametrize("flags", [0x80180000, 0x80190000])
def test_native_integer_extent_does_not_project_the_pointer(flags):
    layout = instance((None, 16), ("uint", 24), ("int", 28))
    layout.fields = {100: {"typeIndex": 1}}
    layout.descriptor = lambda index: (0, flags)
    lift, _ = lower(layout, 0, "void", (0,), "f9000c1f d65f03c0")
    assert {field.index for field in lift.fields} == {101, 102}
    layout.descriptor = lambda index: (0, flags | 0x20000000)
    with pytest.raises(Gap, match="preceding field"):
        lower(layout, 0, "void", (0,), "f9000c1f d65f03c0")
