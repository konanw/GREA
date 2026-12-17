"""A typed open direct call preserves x0 and never inserts an instance check."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.io import sha

from .test_methods import Layout, definition
from .test_open_boundary import ledger, ledger_like, request_with_call


def nullable_call(tmp_path, context=0xAA1F03E2):
    request, _ = request_with_call(tmp_path)
    spec = json.loads(request.read_text())
    metadata = tmp_path / "metadata.dat"
    raw = bytearray(metadata.read_bytes())
    start = struct.unpack_from("<I", raw, 8 + 5 * 8)[0]
    struct.pack_into("<H", raw, start + 24, 16)
    struct.pack_into("<H", raw, start + 32 + 24, 0)
    start = struct.unpack_from("<I", raw, 8 + 10 * 8)[0]
    struct.pack_into("<i", raw, start + 8, 1)
    metadata.write_bytes(raw)
    binary = tmp_path / "libil2cpp.so"
    data = bytearray(binary.read_bytes())
    struct.pack_into("<QI", data, 0x2420, 0, 0x12 << 16)
    # static Forward(Counter arg) -> Identity(arg, 3, null MethodInfo)
    struct.pack_into("<II", data, 0x1100, 0x52800061, context)
    struct.pack_into("<II", data, 0x1120, 0xB4000020, 0xD65F03C0)
    struct.pack_into("<I", data, 0x2700 + 20 + 17 + 12, 8)
    binary.write_bytes(data)
    spec["metadata"]["sha256"] = sha(raw)
    spec["binary"]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("op", ["cbz", "cbnz"])
def test_full_zero_has_only_one_reachable_arm(op):
    dest = "#0x100c" if op == "cbz" else "#0x1010"
    code = [(0x1000, "mov", "x0, xzr"), (0x1004, op, "x0, " + dest),
            (0x1008, "nop" if op == "cbnz" else "brk", ""), (0x100c, "ret", ""), (0x1010, "brk", "")]
    assert Lowerer(Layout(), 0, definition(), code, {}, ()).lower() == ["return (int)(0u);"]


def test_nullable_requires_open_closure_and_zero_method_info(tmp_path):
    request, pin = nullable_call(tmp_path)
    recover(request, pin, tmp_path / "strict")
    assert ledger(tmp_path / "strict")[0]["status"] == "unsupported"
    recover(request, pin, tmp_path / "open", closure="open")
    assert ledger(tmp_path / "open")[0]["openCallees"] == [{"methodIndex": 1, "nullableReceiver": True}]
    (tmp_path / "other").mkdir()
    request, pin = nullable_call(tmp_path / "other", 0xD2800022)
    recover(request, pin, tmp_path / "invalid", closure="open")
    assert ledger(tmp_path / "invalid")[0]["status"] == "unsupported"


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn and .NET")
def test_nullable_boundary_compares_null_identity_return_and_throw(tmp_path):
    request, pin = nullable_call(tmp_path)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    key = "NullableReceiverMethodDef_1"
    steps = [dict(method=0, args=[arg], boundaryOutcomes={key: [outcome]})
             for arg, outcome in [(None, {"return": "5"}), ("live", {"exception": "InvalidOperationException"}), (None, {})]]
    sequence = dict(objects={"live": dict(typeIndex=0, fields={})}, steps=steps)
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[sequence])))
    out = tmp_path / "verified"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    first, second, _ = ledger_like(out / "arm64.jsonl")
    assert first["result"] == "5" and second["exception"] == "InvalidOperationException"
    assert first["boundary"][0]["args"] != second["boundary"][0]["args"]
