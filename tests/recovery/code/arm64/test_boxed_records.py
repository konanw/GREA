"""An exact object comparison can prove the subsequent typed unbox."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.image import RuntimeFunctions
from grea.recovery.io import sha

from .test_open_boundary import ledger, ledger_like
from .test_runtime_boxing import box_request


def unbox_run(tmp_path, monkeypatch, change=None):
    request, _ = box_request(tmp_path, monkeypatch, "struct")
    binary = bytearray((tmp_path / "binary").read_bytes())
    metadata = bytearray((tmp_path / "metadata").read_bytes())
    methods, params, types = (struct.unpack_from("<I", metadata, 8 + 8 * i)[0] for i in (5, 10, 19))
    struct.pack_into("<i", metadata, methods + 8, 2)
    struct.pack_into("<H", metadata, methods + 24, 0)
    struct.pack_into("<i", metadata, params + 8, 1)
    struct.pack_into("<I", metadata, types + 28, 8)
    struct.pack_into("<I", metadata, types + 80, 0x401)
    # Keep this and the object in X19/X20. Test for null, then compare
    # the object's class with the resolved descriptor before unboxing.
    code = [0xa9be53f3, 0xa9017bf5, 0xaa0003f3, 0xaa0103f4,
            0xd0000015, 0x395422a8, 0x370000c8,
            0xd0000000, 0x91140000, 0x94000037, 0x52800028, 0x391422a8,
            0xb4000194, 0xd0000008, 0xf9428108, 0xf9400289,
            0xeb08013f, 0x540000e1, 0xaa1403e0, 0x9400006d,
            0xb9400008, 0xb9400269, 0x4b090100, 0x14000002,
            0x2a1f03e0, 0xa9417bf5, 0xa8c253f3, 0xd65f03c0]
    if change == "other":
        code[18] = 0xaa1303e0
    if change == "store":
        code[20] = 0xb900001f
    if change == "partial":
        code[20] = 0x39400008
    if change == "padding":
        struct.pack_into("<I", binary, 0x2430, 24)
    if change == "explicit":
        struct.pack_into("<I", metadata, types + 28, 16)
    struct.pack_into(f"<{len(code)}I", binary, 0x1100, *code)
    struct.pack_into("<I", binary, 0x2720, len(code) * 4)
    spec = json.loads(request.read_text())
    for key, data in (("binary", binary), ("metadata", metadata)):
        (tmp_path / key).write_bytes(data)
        spec[key]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    pin = sha(request.read_bytes())
    monkeypatch.setattr(RuntimeFunctions, "role", lambda self, addr:
                        "unbox" if addr == 0x4300 and change != "helper" else None)
    run = tmp_path / "run"
    recover(request, pin, run)
    return request, pin, run


@pytest.mark.parametrize("change", [None, "other", "store", "partial", "padding", "explicit", "helper"])
def test_box_identity_member_width_and_lifetime(tmp_path, monkeypatch, change):
    _, _, run = unbox_run(tmp_path, monkeypatch, change)
    row, = ledger(run)
    if change:
        assert row["status"] == "unsupported", row
    else:
        assert "boxed-record-read" in row.get("features", ()), row.get("reason")
        assert row["callBindings"][-1]["runtime"] == "unbox"
        assert "((Meter_T0)(@delta)).@value" in (run / row["source"]).read_text()


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_box_compares_same_identity_distinct_values_and_null(tmp_path, monkeypatch):
    request, pin, run = unbox_run(tmp_path, monkeypatch)
    suite, out = tmp_path / "suite.json", tmp_path / "diff"
    objects = {name: dict(typeIndex=0, boxed=True, fields={"0": bits})
               for name, bits in (("a", "2"), ("b", "9"))}
    steps = [dict(method=0, receiver="a", args=[arg]) for arg in ("@a", "@b", None, "@b")]
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects=objects, typedHeap=True, steps=steps)])))
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    assert result["heapFixtureCalls"]["unbox"] == 3
    assert [row["result"] for row in ledger_like(out / "arm64.jsonl")] == ["0", "7", "0", "7"]


def test_box_packed_read_uses_complete_fields_and_rejects_overlaps():
    from grea.recovery.code.arm64.boxed_records import BoxInterior, payload, read_member
    from grea.recovery.code.arm64.layout import Gap
    from grea.recovery.code.arm64.lowering import Lowerer
    from .test_aggregate_abi import RegisteredLayout
    from .test_methods import definition

    layout = RegisteredLayout(with_holder=True)
    lower = Lowerer(layout, 1, definition(result="void", inputs=()), [], {}, ())
    lower.fields.update(payload(layout, 1))
    regs, lines = {}, []
    read_member(lower, BoxInterior(1, "@arg"), "ldr", "x9", 0, regs, lines)
    assert regs["g9"].width == 64 and ".@A" in lines[0] and ".@B" in lines[0]
    with pytest.raises(Gap):
        read_member(lower, BoxInterior(1, "@arg"), "ldr", "x9", 4, regs, lines)
    for owner in (2, 6, 7, 9, 12):
        with pytest.raises(Gap):
            payload(layout, owner)
