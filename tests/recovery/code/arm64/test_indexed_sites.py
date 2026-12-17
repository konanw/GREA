"""Per-site evidence for displaced fields, vector allocation and shared tables."""

import struct
from types import SimpleNamespace

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
import pytest

from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.metadata_tables import table_site
from grea.recovery.code.arm64.vector_overflow import overflow_escapes
from .test_metadata_tables import indexed_caller
from .test_methods import definition, lower
from .test_scalar_eh import table


def test_length_overflow_requires_an_unprotected_whole_call():
    data = table([0, 4, 12, 1, 4, 4, 0, 0, 8, 2, 0, 0])
    elf = SimpleNamespace(exception_tables={0x1000: 1}, data=data, offset=lambda *_: 0)
    assert overflow_escapes(elf, 0x1000, 20, 0x1004)
    for at in (0x1000, 0x1008, 0x100c):
        assert not overflow_escapes(elf, 0x1000, 20, at)


def test_displaced_instance_field_is_resolved_on_the_original_object():
    ops = ["ldr w8, [x0, #0x10]!", "add x9, x0, #4", "ldr w0, [x9]", "ret"]
    method = definition(static=False, inputs=())
    projection, body = lower(ops, method=method)
    assert "rebased-instance-field" in projection.features
    assert "this.@second" in "\n".join(body)
    with pytest.raises(Gap):
        lower([ops[0], "add x9, x0, #2", *ops[2:]], method=method)


def test_method_table_branch_rejoins_the_default_at_the_context_load():
    source = indexed_caller()
    ops = [ins[1:] for ins in source.code]
    ops[19] = ("b.hi", "#0x105c")
    ops[22:22] = [("b", "#0x1064"), ("adrp", "x2, #0x2000"), ("ldr", "x2, [x2]")]
    code = [(0x1000 + 4*i, *ins) for i, ins in enumerate(ops)]
    projection = Lowerer(source.layout, 0, source.method, code, {}, (), source.bindings)
    assert "switch (" in "\n".join(projection.lower())
    elf = source.layout.elf
    struct.pack_into("<IIII", elf.data, 0x1058, 0x14000003, 0xb0000002, 0xf9400042, 0xf9400042)
    row = dict(rva=0x1000, metadataGuards={"12304": [0x3000, 0x3008]})
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    calls = [call for call in projection.call_bindings if "methodTable" in call]
    assert len(calls) == 2
    for call in calls:
        site = table_site(source.layout, decoder, row, call, {})
        assert site["mode"] == "shared" and site["key"] == call["openBoundary"]
    for jump in (0x14000000, 0x14000004, 0x17ffffff):
        struct.pack_into("<I", elf.data, 0x1058, jump)
        with pytest.raises(Gap):
            table_site(source.layout, decoder, row, calls[0], {})


def test_cset_bounds_exactly_two_immutable_words(monkeypatch):
    from .test_methods import Layout

    ops = ["cmp w0, #0", "cset w8, eq", "adrp x9, #0x2000", "ldr s0, [x9, w8, uxtw #2]", "ret"]
    method = definition(result="float")
    with pytest.raises(Gap):
        lower(ops, method=method)
    words = {(8192, 4): 0x3f800000, (8196, 4): 0x40000000}
    monkeypatch.setattr(Layout, "elf", SimpleNamespace(constant=lambda addr, size: words.get((addr, size))))
    assert "bounded-immutable-indexed-load" in lower(ops, method=method)[0].features
    with pytest.raises(Gap):
        lower([ops[0], "csetm w8, eq", *ops[2:]], method=method)


def test_static_writeback_rechecks_the_effective_displacement():
    from .test_global_memory import EPILOGUE, Fixture, LOAD_SLOT, PROLOGUE, SLOT, lift

    layout = Fixture(1)
    struct.pack_into("<I", layout.elf.data, 0x3050, 4)
    struct.pack_into("<I", layout.elf.data, 0x3328, 8)
    prefix = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "ldr w0, [x8, #4]!"]
    projection, _ = lift(layout, [*prefix, "ldr w0, [x8]", *EPILOGUE], "int")
    assert projection.global_memory.static_fields == {(SLOT, 0, 4)}
    with pytest.raises(Gap):
        lift(layout, [*prefix, "ldr w0, [x8, #4]", *EPILOGUE], "int")


def test_null_guard_selects_field_addresses_without_reading_the_null_arm():
    ops = ["add x9, x0, #0x10", "add x10, x0, #0x14", "add x11, x1, #0x14",
           "add x12, x1, #0x10", "cmp x1, #0", "csel x9, x9, x11, eq", "csel x10, x10, x12, eq",
           "cmp w2, #0", "csel x9, x9, x10, ne", "ldr w0, [x9]", "ret"]
    method = definition(static=False, inputs=(0, "int"))
    projection, body = lower(ops, method=method)
    assert "guarded-field-address" in projection.features
    assert "object.ReferenceEquals(@p0, null) ? ref this.@first : ref @p0.@second" in body[0]
    for i, change in [(2, "add x11, x1, #0x12"), (4, "cmp x0, #0"), (4, "cmp w1, #0"),
                      (5, "csel x9, x9, x11, ne"), (5, "csel x12, x9, x11, eq")]:
        with pytest.raises(Gap):
            lower([*ops[:i], change, *ops[i+1:]], method=method)
