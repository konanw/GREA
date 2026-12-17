"""Keep enum bits and managed references distinct in aggregate register lanes."""

from types import SimpleNamespace
import struct

import pytest

from grea.recovery.code.arm64.behavior_records import bank_size, record_description
from grea.recovery.code.arm64.layout import Field, Gap

from .test_aggregate_abi import RegisteredLayout, lower


def registered_layout():
    layout = RegisteredLayout()
    extra = [
        ("Mode", 0x3, 4, (Field(105, 11, "value__", "int", 0),)),
        ("Context", 0xc01, 16, (Field(106, 12, "Value", "object", 0), Field(107, 12, "Mode", 11, 8))),
        ("Nested", 0xc01, 16, (Field(108, 13, "Inner", 12, 0),)),
        ("Gapped", 0xc01, 16, (Field(109, 14, "Mode", 11, 0), Field(110, 14, "Value", "object", 8))),
    ]
    for name, bits, size, fields in extra:
        tid = len(layout.types)
        layout.types.append(dict(name=name, flags=8, genericContainerIndex=-1))
        layout.bits.append(bits)
        layout.names[tid] = ("", name)
        layout.assembly[tid] = "Example"
        layout.members[tid] = fields
        layout.elf.data += struct.pack("<I", size+16)
    return layout


def test_reference_word_and_enum_with_trailing_padding_preserve_their_types():
    layout = registered_layout()
    lift, body = lower(layout, 0, 13, (13,), "11000421 d65f03c0")
    assert {"enum-value-lane", "reference-value-lane"} <= lift.features
    assert "new Nested_T13 { @Inner = new Context_T12" in body[-1]
    assert "@Value = @p0.@Inner.@Value" in body[-1]
    assert "(Mode_T11)" in body[-1]
    record = record_description(layout, 13)
    assert bank_size("record", record) == (2, 0)
    assert [(leaf["path"], leaf["offset"], leaf["kind"]) for leaf in record["leaves"]] == [
        (["Inner", "Value"], 0, "ref:System.Object"), (["Inner", "Mode"], 8, "int"),
    ]


def test_enum_leaves_are_addressable_inside_nested_instance_values():
    lift, body = lower(registered_layout(), 13, "int", (), "b9400800 d65f03c0")
    assert "nested-value-field" in lift.features
    assert body == ["var v1 = this.@Inner.@Mode;", "return (int)(v1);"]


def test_typed_lanes_reject_internal_padding_and_pointer_arithmetic():
    layout = registered_layout()
    _, body = lower(layout, 0, 14, (14,), "d65f03c0")
    assert "@Value = @p0.@Value" in body[-1]
    with pytest.raises(Gap, match="unspecified argument extension"):
        lower(layout, 0, "ulong", (14,), "d65f03c0")
    with pytest.raises(Gap, match="non-integer"):
        lower(layout, 0, 13, (13,), "91000400 d65f03c0")
