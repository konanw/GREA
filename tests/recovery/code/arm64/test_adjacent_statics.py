"""Whole-field static transfers keep the original little-endian register bits."""

import pytest

from grea.recovery.code.arm64.layout import Gap
from .test_global_memory import EPILOGUE, LOAD_SLOT, PROLOGUE, SLOT, lift, packed_fixture


def external(layout, *ops):
    layout.types[0]["methodCount"] = 0
    return lift(layout, [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", *ops, *EPILOGUE], "void")


def test_external_wide_read_and_store_record_each_field():
    lower, lines = external(packed_fixture(), "ldr d0, [x8]", "str d0, [x8]")
    assert lower.global_memory.static_fields == {(SLOT, 0, 0), (SLOT, 1, 4)}
    assert "packed-static-fields" in lower.features
    assert "<< 32" in lines[0] and ">> 32" in lines[2]
    assert {f.index for f in lower.fields} == {0, 1}


@pytest.mark.parametrize("case", ["gap", "overlap", "readonly", "reference", "partial", "uninitialized"])
def test_adjacent_access_checks_every_lane(case):
    layout = packed_fixture(second={"gap": 8, "overlap": 2}.get(case, 4))
    if case == "readonly":
        layout.fields[1]["typeIndex"] = 2
        original = layout.descriptor
        layout.descriptor = lambda i: (0, 0x80030) if i == 2 else original(i)
    if case in ("reference", "partial"):
        layout.fields[1]["typeIndex"] = 2
        layout.descriptor = lambda i: (0, 0x120010 if i == 2 else (0x80010 if i else 0x120000))
        original = layout.kind
        layout.kind = layout.signature_kind = lambda i: (0 if case == "reference" else "long") if i == 2 else original(i)
    with pytest.raises(Gap):
        if case == "uninitialized":
            lift(layout, [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "ldr x0, [x8]", *EPILOGUE], "ulong")
        else:
            external(layout, "str xzr, [x8]")


@pytest.mark.parametrize("bits", [1, 0x201])
def test_two_boolean_bytes_must_both_be_canonical(bits):
    layout = packed_fixture("bool", 1)
    ops = [f"mov w9, #{bits}", "strh w9, [x8]"]
    if bits == 1:
        _, lines = external(layout, *ops)
        assert lines[0].endswith(" = true;") and lines[1].endswith(" = false;")
    else:
        with pytest.raises(Gap, match="boolean"):
            external(layout, *ops)
