"""Synthetic guarded delegate allocation, registered .ctor and callback identity."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.global_lowering import RuntimeMetadata
from grea.recovery.code.arm64.image import RuntimeFunctions
from grea.recovery.code.arm64.report import report
from grea.recovery.io import sha

from .test_delegate_dispatch import delegate_request
from .test_open_boundary import ledger, ledger_like


def request_with_constructor(tmp_path, monkeypatch, change=None):
    request, _ = delegate_request(tmp_path)
    spec = json.loads(request.read_text())
    binary = bytearray((tmp_path / "binary").read_bytes())
    raw = bytearray((tmp_path / "metadata").read_bytes())

    def table(index, extra):
        pos = 8 + index * 8
        offset, size = struct.unpack_from("<II", raw, pos)
        struct.pack_into("<II", raw, pos, len(raw), size + len(extra))
        raw.extend(raw[offset:offset + size] + extra)
        return size

    name = table(2, b".ctor\0Callback\0")
    table(10, b"".join(struct.pack("<IIi", 1, 0x08000003 + i, kind) for i, kind in enumerate((6, 4))))
    table(5, struct.pack("<IiiiiI4H", name, 0, 5, 2, -1, 0x06000003, 0x1886, 3, 65535, 2)
          + struct.pack("<IiiiiI4H", name + 6, 0, 0, 0, -1, 0x06000004, 16, 0, 65535,
                        0 if change == "signature" else 1))
    methods, = struct.unpack_from("<I", raw, 8 + 5 * 8)
    types, = struct.unpack_from("<I", raw, 8 + 19 * 8)
    struct.pack_into("<i", raw, methods + 8, 1)
    struct.pack_into("<4H", raw, methods + 24, 16, 0, 65535, 0)
    struct.pack_into("<H", raw, types + 64, 4)
    # Two metadata slots at 0x6600/0x6608, flag at 0x6610. Preserve the
    # allocated receiver in x20, pass null, MethodInfo and zero context.
    code = [0xa9be53f3, 0xf9000bfe, 0xd0000013, 0x39584268, 0x37000128,
            0xd0000000, 0x91180000, 0x94000039, 0xd0000000, 0x91182000,
            0x94000036, 0x52800028, 0x39184268, 0xf9430260, 0x94000072,
            0xaa0003f4, 0xaa1f03e1, 0xf9430662, 0xaa1f03e3, 0x9400000d,
            0xaa1403e0, 0xf9400bfe, 0xa8c253f3, 0xd65f03c0]
    virtual = change in ("abstract", "virtual", "function", "different")
    if virtual:
        # Instance caller saves this in x20. Load the second virtual slot's
        # MethodInfo through that same target and retain the new delegate.
        table(17, struct.pack("<I", 0x60000007))
        struct.pack_into("<H", raw, types + 74, 2)
        struct.pack_into("<H", raw, methods + 24, 0)
        struct.pack_into("<4H", raw, methods + 3 * 32 + 24, 0x146, 0, 1, 1)
        code.insert(2, 0xaa0003f4)
        for i in (8, 11, 15):
            code[i] -= 1
        load = 0xf940a502 if change == "function" else 0xf940a902
        target = 0xaa0003e1 if change == "different" else 0xaa1403e1
        code[16:21] = [0xf9400288, target, 0xaa0003f4, load, 0xaa1f03e3, 0x9400000b]
        # Give the callback an independent registered unwind extent.
        struct.pack_into("<IIiIB", binary, 0x2736, 13, 0x3a, 0x41a0 - 0x673e, 4, 0)
        struct.pack_into("<I", binary, 0x2808, 3)
        struct.pack_into("<ii", binary, 0x281c, 0x41a0 - 0x6800, 0x6736 - 0x6800)
        struct.pack_into("<Q", binary, 0x2c60, 0x47)
        struct.pack_into("<Q", binary, 0x2ca0, 0x24)
        struct.pack_into("<I", binary, 0x11a0, 0xd65f03c0)
    if change == "abstract":
        vtable, = struct.unpack_from("<I", raw, 8 + 17 * 8)
        struct.pack_into("<I", raw, vtable + 4, 1)
        # Separate the abstract callback owner from the sealed delegate.
        table(2, b"Source\0")
        table(19, struct.pack("<IIiiiiiIiiiiiiii8HII", name + 15, 0, 7, -1, -1, -1, -1, 0x80,
                              0, 2, -1, -1, -1, -1, 0, -1, 2, 0, 0, 0, 0, 2, 0, 0, 0, 0x02000004))
        types, = struct.unpack_from("<I", raw, 8 + 19 * 8)
        images, = struct.unpack_from("<I", raw, 8 + 20 * 8)
        struct.pack_into("<I", raw, images + 12, 4)
        struct.pack_into("<H", raw, types + 64, 2)
        struct.pack_into("<H", raw, types + 74, 1)
        struct.pack_into("<I", raw, vtable, 0x60000001)
        raw[methods:methods + 96] = raw[methods + 32:methods + 96] + raw[methods:methods + 32]
        for i in (2, 3):
            struct.pack_into("<I", raw, methods + i * 32 + 4, 3)
        spec["methodIndices"] = [2]
        struct.pack_into("<Q", binary, 0x2538, 0x64b0)
        struct.pack_into("<QI", binary, 0x24b0, 3, 0x120000)
        struct.pack_into("<Q", binary, 0x2250, 4)
        struct.pack_into("<Q", binary, 0x2260, 4)
        struct.pack_into("<Q", binary, 0x2578, 0x6580)
        struct.pack_into("<H", raw, methods + 3 * 32 + 24, 0x546)
    if change == "earlier-null":
        code[15:15] = [0x14000002, 0xd503201f, 0xb4ffffe0]  # Earlier, unreachable CBZ target.
        code[22] -= 3
    if change in ("select", "select-store"):
        # Both arms lead to the same constructor. A publication on
        # either arm invalidates the sequence even if the other is safe.
        code[16:16] = [0xeb14029f, 0x54000060, 0x52800029, 0x14000002,
                       0xf9000be0 if change == "select-store" else 0x52800049]
        code[24] -= 5
    if change in ("implicit", "read", "stale"):
        # Restore x0 from a preserved copy. Leave x3 unbound.
        code[18] = 0xaa1403e0
        if change == "stale":
            code[15] = 0xaa1f03f4
    if change in ("suffix", "backedge", "dead-alias"):
        # Jump over an unrelated predecessor (STR). W20 invalidates the
        # saved delegate, whereas an independent W9 write preserves it.
        code[16:16] = [0x17ffffff if change == "backedge" else 0x14000002,
                       0xf9000be0, 0x52800034 if change == "dead-alias" else 0x52800029]
        code[22] -= 3
        if change == "dead-alias":
            code[21] = 0xaa1403e0
    if change == "context":
        code[18] = 0xaa0003e3
    if change == "publish":
        code[15] = 0xf9000be0
    if change == "target":
        code[16] = 0xaa0003e1
    struct.pack_into(f"<{len(code)}I", binary, 0x1100, *code)
    struct.pack_into("<I", binary, 0x2720, len(code) * 4)
    struct.pack_into("<i", binary, 0x272d, 0x4180 - 0x672d)
    struct.pack_into("<i", binary, 0x2814, 0x4180 - 0x6800)
    struct.pack_into("<I", binary, 0x2731, 8)
    struct.pack_into("<II", binary, 0x1180, 0xaa0303e0 if change == "read" else 0xaa0203e0, 0xd65f03c0)
    struct.pack_into("<Q", binary, 0x2328, 4)
    struct.pack_into("<4Q", binary, 0x2380, 0x4100, 0x4190, 0x4180, 0 if change == "abstract" else 0x41a0)
    struct.pack_into("<Q", binary, 0x2230, 8 if change == "abstract" else 7)
    struct.pack_into("<QQ", binary, 0x2528, 0x6490, 0x64a0)
    struct.pack_into("<QI", binary, 0x2490, 0, 1 << 16)
    struct.pack_into("<QI", binary, 0x24a0, 0, 0x1c << 16)
    struct.pack_into("<QQ", binary, 0x2600, 0x20000003, 0x60000007 if change != "tag" else 0x20000003)
    for key, data in (("binary", binary), ("metadata", raw)):
        (tmp_path / key).write_bytes(data)
        spec[key]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    monkeypatch.setattr(RuntimeMetadata, "entry", lambda self, addr: {1, 3} if addr == 0x4200 else set())
    monkeypatch.setattr(RuntimeFunctions, "role", lambda self, addr: "objectNew" if addr == 0x4300 else None)
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("change", [None, "suffix", "earlier-null", "select", "select-store", "tag", "signature", "context", "publish", "target", "read", "stale", "function", "different",
                                    "backedge", "dead-alias"])
def test_delegate_requires_bound_constructor_and_callback(tmp_path, monkeypatch, change):
    request, pin = request_with_constructor(tmp_path, monkeypatch, change)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row, = ledger(run)
    if change and change not in ("select", "suffix", "earlier-null"):
        assert row["status"] == "unsupported" and "delegate" in row["reason"], row
        return
    assert row.get("openCallees") == [dict(methodIndex=2, delegateType=1, callback=3)], row
    assert "DelegateCtor_T1_M2_M3(v1, null)" in (run / row["source"]).read_text()
    report(run, tmp_path / "report")
    assert recover(request, pin, tmp_path / "closed")["generatedMethods"] == 0


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("change", [None, "implicit", "suffix"])
def test_delegate_construction_preserves_alias_and_exception(tmp_path, monkeypatch, change):
    request, pin = request_with_constructor(tmp_path, monkeypatch, change)
    run, suite, out = tmp_path / "run", tmp_path / "suite.json", tmp_path / "diff"
    recover(request, pin, run, closure="open")
    if change == "implicit":
        row, = ledger(run)
        assert row["callBindings"][-1]["unobservedMethodInfo"]
    step = dict(method=0, args=[])
    throwing = dict(step, boundaryOutcomes={"DelegateCtor_T1_M2_M3": [{"exception": "InvalidOperationException"}]})
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={}, typedHeap=True, steps=[step, step, throwing])])))
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    traces = ledger_like(out / "arm64.jsonl")
    assert traces[0]["boundary"][0]["args"] == ["~0", None]
    assert traces[-1]["exception"] == "InvalidOperationException"

@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("change", ["virtual", "abstract"])
def test_virtual_callback_uses_target_slot_at_construction(tmp_path, monkeypatch, change):
    request, pin = request_with_constructor(tmp_path, monkeypatch, change)
    run, suite, out = tmp_path / "run", tmp_path / "suite.json", tmp_path / "diff"
    recover(request, pin, run, closure="open")
    row, = ledger(run)
    ctor = 1 if change == "abstract" else 2
    assert row.get("openCallees") == [dict(methodIndex=ctor, delegateType=1, callback=3, virtual=True)], row.get("reason")
    assert row["callBindings"][-1]["callbackSlot"] == 1
    report(run, tmp_path / "report")
    step = dict(method=row["methodIndex"], args=[], receiver="self")
    key = f"VirtualDelegateCtor_T1_M{ctor}_M3"
    throwing = dict(step, boundaryOutcomes={key: [{"exception": "InvalidOperationException"}]})
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={"self": dict(typeIndex=row["typeIndex"], fields={})}, typedHeap=True, steps=[step, step, throwing])])))
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    traces = ledger_like(out / "arm64.jsonl")
    assert traces[0]["boundary"] == [dict(callee=key, args=["~0", "self"])]
    assert traces[-1]["exception"] == "InvalidOperationException"
