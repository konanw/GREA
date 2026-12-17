"""Dynamic allocation consumes W1, independent of the upper half of X1."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Value, integer
from grea.recovery.code.arm64.vector_bounds import merged_bound

from .test_global_memory import EPILOGUE, LOAD_SLOT, PROLOGUE
from .test_methods import definition
from .test_runtime_allocations import AllocationFixture, lift


def vector(steps):
    # Preserve the input across the metadata guard.
    code = [*PROLOGUE[:1], "mov w20, w0", *PROLOGUE[1:3], "tbnz w8, #0, #0x1028",
            *PROLOGUE[4:], *LOAD_SLOT, *steps, "bl #0x1300", *EPILOGUE]
    return lift(AllocationFixture(1, 2), code, definition(result=2))


@pytest.mark.parametrize(("ops", "maximum"), [
    (["and w1, w20, #7"], 7),
    (["and x1, x20, #0x7fff"], 32767),
    (["ubfx w1, w20, #2, #8"], 255),
    (["lsr w1, w20, #1"], 0x7fffffff),
    (["and w8, w20, #7", "lsl w1, w8, #3"], 56),
    (["cmp w20, #1", "mov w8, #30", "csel w1, w20, w8, gt"], 0x7fffffff),
    (["cmp w20, #40", "mov w8, #30", "csel w1, w20, w8, lo"], 39),
    (["cmp w20, #0", "b.lt #0x1044", "mov w1, w20", "b #0x1048", "mov w1, #0"], 0x7fffffff),
    (["tbnz w20, #0x1f, #0x1040", "mov w1, w20", "b #0x1044", "mov w1, #2"], 0x7fffffff),
])
def test_vector_requires_a_bound_on_every_reaching_word(ops, maximum):
    lower, lines = vector(ops)
    assert "dynamic-vector-length" in lower.features
    assert any("new int[unchecked((int)" in line for line in lines)
    assert all(b["length"] is None and b["lengthMax"] == maximum
               for b in lower.call_bindings if b.get("lengthMax") is not None)
    assert any(b.get("lengthMax") == maximum for b in lower.call_bindings)


@pytest.mark.parametrize("ops", [
    ["mov w1, w20"], ["and w1, w20, #0x80000000"], ["lsr w1, w20, #0"],
    ["and w8, w20, #0x7fffffff", "add w1, w8, #1"],
    ["cmp w20, #1", "mov w8, #30", "csel w1, w20, w8, lt"],
    ["cmp w20, #1", "mov w20, #-1", "csel w1, w20, wzr, gt"],
    ["tbnz w20, #1, #0x1040", "mov w1, w20", "b #0x1044", "mov w1, #0"],
])
def test_vector_rejects_unbounded_stale_or_wrapping_counts(ops):
    with pytest.raises(Gap, match="vector length"):
        vector(ops)


def test_merge_does_not_launder_missing_or_partial_words():
    length = Value("int", "v", 32, length_of="@array")
    assert merged_bound(length, integer(8, 32)) == 0x7fffffff
    assert merged_bound(length, Value("uint", "other", 32)) is None
    assert merged_bound(length, Value("byte", "other", 32, defined_low=8)) is None
    assert merged_bound(length, integer(-1, 32)) is None


@pytest.mark.parametrize("masked", [True, False])
@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_dynamic_vector_mask_compares_native_and_managed_lengths(tmp_path, monkeypatch, masked):
    from grea.recovery.code.arm64.behavior import verify
    from grea.recovery.code.arm64.corpus import recover
    from grea.recovery.code.arm64.global_lowering import RuntimeMetadata
    from grea.recovery.code.arm64.image import RuntimeFunctions
    from grea.recovery.io import sha
    from .test_android_pipeline import elf_fixture, make_run, metadata_fixture

    raw = bytearray(elf_fixture())
    # Save W0, resolve the int[] slot, mask or copy W20 and allocate via BL.
    prepare = 0x12000a81 if masked else 0x2a1403e1
    code = (0xa9be53f3, 0xf9000bfe, 0x2a0003f4, 0xd0000013, 0x39542268, 0x370000c8,
            0xd0000000, 0x91140000, 0x94000038, 0x52800028, 0x39142268,
            0xf9428260, prepare, 0x94000073, 0xf9400bfe, 0xa8c253f3, 0xd65f03c0)
    struct.pack_into(f"<{len(code)}I", raw, 0x1100, *code)
    struct.pack_into("<I", raw, 0x2720, len(code) * 4)
    struct.pack_into("<Q", raw, 0x2388, 0x4180)
    struct.pack_into("<i", raw, 0x272d, 0x4180 - 0x672d)
    struct.pack_into("<i", raw, 0x2814, 0x4180 - 0x6800)
    struct.pack_into("<I", raw, 0x1180, 0xd65f03c0)
    request, _ = make_run(tmp_path, raw)
    struct.pack_into("<QQ", raw, 0x2230, 3, 0x6460)
    struct.pack_into("<3Q", raw, 0x2460, 0x6410, 0x6420, 0x6440)
    struct.pack_into("<QI", raw, 0x2440, 0x6410, 0x1d << 16)
    struct.pack_into("<Q", raw, 0x2500, 0x20000005)
    metadata = bytearray(metadata_fixture())
    methods, = struct.unpack_from("<I", metadata, 8 + 5 * 8)
    struct.pack_into("<i", metadata, methods + 8, 2)
    struct.pack_into("<H", metadata, methods + 24, 16)
    spec = json.loads(request.read_text())
    for key, data in (("binary", raw), ("metadata", metadata)):
        (request.parent / spec[key]["path"]).write_bytes(data)
        spec[key]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    pin = sha(request.read_bytes())
    monkeypatch.setattr(RuntimeMetadata, "entry", lambda self, addr: {1} if addr == 0x4200 else set())
    monkeypatch.setattr(RuntimeFunctions, "role", lambda self, addr: "arrayNew" if addr == 0x4300 else None)
    if not masked:
        from grea.recovery.code.arm64 import vector_overflow
        from .test_vector_overflow import allocation_adapter

        # The tiny ELF carries only the caller. Bind the separate synthetic
        # allocator for both the translation and independent fixture recheck.
        check = vector_overflow.overflow_site
        monkeypatch.setattr(vector_overflow, "overflow_site",
                            lambda runtime, addr: check(allocation_adapter(), 0x1600) if addr == 0x4300 else None)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = json.loads((run / "methods.jsonl").read_text().splitlines()[0])
    assert "dynamic-vector-length" in row.get("features", ()), row
    suite = tmp_path / "suite.json"
    steps = [dict(method=0, args=[arg]) for arg in ("0", "ffffffff", "80000003")]
    suite.write_text(json.dumps(dict(schemaVersion=1, addressFixtures=True,
                                     sequences=[dict(objects={}, typedHeap=True, steps=steps)])))
    out = tmp_path / "diff"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    rows = [json.loads(line) for line in (out / "arm64.jsonl").read_text().splitlines()]
    if masked:
        assert [r["result"]["length"] for r in rows] == [0, 7, 3]
    else:
        assert "checked-vector-length" in row["features"]
        assert rows[0]["result"]["length"] == 0
        assert [r["exception"] for r in rows[1:]] == ["OverflowException"] * 2


def test_word_refinement_keeps_the_same_jump_table_selector():
    from .test_relative_switch import BYTE_CODE, translate

    _, lines = translate(BYTE_CODE, 1, (0,) * 129, replace_op=(0, "cmp", "w0, #128"))
    assert "switch (@p0)" in lines
