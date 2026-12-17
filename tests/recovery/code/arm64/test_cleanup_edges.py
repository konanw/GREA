"""Compare duplicated cleanup paths, including a throwing cleanup."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64 import scalar_eh
from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.image import Image
from grea.recovery.io import sha

from .test_open_boundary import ledger, ledger_like, request_with_call
from .test_scalar_eh import table


def cleanup_fixture(tmp_path, monkeypatch, change=None):
    request, _ = request_with_call(tmp_path)
    spec = json.loads(request.read_text())
    metadata = tmp_path / "metadata.dat"
    raw = bytearray(metadata.read_bytes())
    start, _ = struct.unpack_from("<II", raw, 8 + 5 * 8)
    # void Add(int), void Identity(). Call the same boundary twice.
    for at in (start, start + 32):
        struct.pack_into("<i", raw, at + 8, 1)
    struct.pack_into("<4H", raw, start + 32 + 24, 0, 0, 0, 0)
    metadata.write_bytes(raw)
    spec["metadata"]["sha256"] = sha(raw)
    binary = tmp_path / "libil2cpp.so"
    data = bytearray(binary.read_bytes())
    struct.pack_into("<QI", data, 0x2420, 0, 1 << 16)
    struct.pack_into("<Q", data, 0x2380, 0x4300)
    # X19 retains this. The normal path restores LR and tail-calls.
    # Selector 1 extracts the exception into X21 and cleans up before rethrow.
    words = [
        0xa9be53f5, 0xa9017bf3, 0xaa0003f3, 0x97ffff85,
        0xaa1303e0, 0xa9417bf3, 0xa8c253f5, 0x17ffff81,
        0xaa0003f4, 0x7100043f, 0x54000161, 0xaa1403e0,
        0x94000016, 0xf9400015, 0x94000017, 0xaa1303e0,
        0x97ffff78, 0xb5000055, 0xd65f03c0, 0xaa1503e0, 0x9400001c, 0xd65f03c0,
    ]
    if change:
        words[change[0]] = change[1]
    struct.pack_into(f"<{len(words)}I", data, 0x1300, *words)
    lsda = bytearray(table([12, 4, 32, 3, 16, 72, 0, 0]))
    lsda[-17:-13] = bytes.fromhex("0000017d")
    struct.pack_into("<q", lsda, len(lsda)-9, 0x6530 - (0x4500 + len(lsda)-9))
    data[0x1500:0x1500 + len(lsda)] = lsda
    struct.pack_into("<Q", data, 0x2530, 0x6580)
    struct.pack_into("<Q", data, 0x2588, 0x65a0)
    data[0x25a0:0x25b9] = b"22Il2CppExceptionWrapper\0"
    binary.write_bytes(data)
    spec["binary"]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    original = Image.__init__

    def bind_image(self, data):
        original(self, data)
        self.exception_tables[0x4300] = 0x4500
        self.extents[0x4300] = (0x1300, len(words)*4)

    imports = {0x4388: "__cxa_begin_catch", 0x4394: "__cxa_end_catch"}
    monkeypatch.setattr(Image, "__init__", bind_image)
    monkeypatch.setattr(scalar_eh, "plt_name", lambda elf, decoder, addr: imports.get(addr))
    monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda _, addr, page, add, **kw:
                        (addr, page, add) == (0x43c0, "x1, #0x6000", "x1, x1, #0x580"))
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("change", [(4, 0xaa1403e0), (7, 0x17ffff82), (19, 0xaa1403e0), (2, 0xaa0103f3)])
def test_cleanup_rejects_different_receiver_target_or_payload(tmp_path, monkeypatch, change):
    request, pin = cleanup_fixture(tmp_path, monkeypatch, change)
    recover(request, pin, tmp_path / "run", closure="open")
    assert ledger(tmp_path / "run")[0]["status"] == "unsupported"


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_cleanup_exception_replaces_pending_exception(tmp_path, monkeypatch):
    request, pin = cleanup_fixture(tmp_path, monkeypatch)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = ledger(run)[0]
    assert row["status"] == "generated", row
    assert "finally" in (run / row["source"]).read_text()
    fail = dict(exception="IOException")
    cleanup = dict(exception="SecurityException")
    steps = [dict(method=0, receiver="obj", args=["1"], boundaryOutcomes={"MethodDef_1": pair})
             for pair in ([{}, {}], [fail, {}], [{}, cleanup], [fail, cleanup])]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={"obj": dict(typeIndex=0, fields={})}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [r.get("exception") for r in trace] == [None, "IOException", "SecurityException", "SecurityException"]
    assert all([b["callee"] for b in r["boundary"]] == ["MethodDef_1", "Finally", "MethodDef_1"] for r in trace)
