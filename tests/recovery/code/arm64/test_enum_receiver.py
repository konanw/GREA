"""A temporary enum box must carry its own type, monitor marker and complete payload."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.io import sha

from .test_open_boundary import ledger, ledger_like
from .test_runtime_boxing import box_request


def enum_request(tmp_path, monkeypatch, change=None):
    request, _ = box_request(tmp_path, monkeypatch, "struct")
    spec = json.loads(request.read_text())
    binary = bytearray((tmp_path / "binary").read_bytes())
    raw = bytearray((tmp_path / "metadata").read_bytes())
    methods, types, images = (struct.unpack_from("<I", raw, 8 + i * 8)[0] for i in (5, 19, 20))
    start, size = struct.unpack_from("<II", raw, 8 + 2 * 8)
    extra = b"Enum\0System\0CompareTo\0"
    struct.pack_into("<II", raw, 8 + 2 * 8, len(raw), size + len(extra))
    raw.extend(raw[start:start + size] + extra)
    struct.pack_into("<I", raw, images + 12, 2)
    struct.pack_into("<I", raw, types + 80, 3)
    struct.pack_into("<i", raw, types + 16, -1 if change == "parent" else 3)
    struct.pack_into("<H", raw, types + 64, 0)
    struct.pack_into("<II", raw, 8 + 19 * 8, len(raw), 176)
    raw.extend(raw[types:types + 88])
    raw.extend(struct.pack("<IIiiiiiIiiiiiiiiHHHHHHHHII", size, size + 5, 3, -1, -1, -1, -1, 0,
                           -1, 0, -1, -1, -1, -1, -1, -1, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0x02000002))
    struct.pack_into("<ii", raw, methods + 4, 1, 2)
    struct.pack_into("<Iii", raw, methods + 32, size + 12, 1, 2)
    struct.pack_into("<H", raw, methods + 32 + 24, 0x46)
    struct.pack_into("<Q", binary, 0x2230, 4)
    struct.pack_into("<Q", binary, 0x2358, 0x64a0)
    struct.pack_into("<QI", binary, 0x24a0, 1, 0x120000)
    struct.pack_into("<Q", binary, 0x2250, 2)
    struct.pack_into("<Q", binary, 0x2260, 2)
    struct.pack_into("<Q", binary, 0x2368, 0x64b0)
    struct.pack_into("<I", binary, 0x24b0, 16)
    # Guard the class slot, spill (class, -1, input) at SP, then invoke CompareTo(null).
    code = [0xd100c3ff, 0xa9027bf3, 0xb90013e0, 0xd0000013, 0x39542268, 0x370000c8,
            0xd0000000, 0x91140000, 0x94000038, 0x52800028, 0x39142268,
            0xf9428268, 0x92800009, 0xa90027e8, 0x910003e0, 0xaa1f03e1,
            0xaa1f03e2, 0x9400000f, 0xa9427bf3, 0x9100c3ff, 0xd65f03c0]
    if change == "marker":
        code[12] = 0xd2800009
    if change == "partial":
        code[2] = 0x790023e0
    struct.pack_into(f"<{len(code)}I", binary, 0x1100, *code)
    struct.pack_into("<I", binary, 0x2720, len(code) * 4)
    for key, data in (("binary", binary), ("metadata", raw)):
        (tmp_path / key).write_bytes(data)
        spec[key]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("change", [None, "marker", "partial", "parent"])
def test_enum_slot_proof(tmp_path, monkeypatch, change):
    request, pin = enum_request(tmp_path, monkeypatch, change)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row, = ledger(run)
    if change:
        assert row["status"] == "unsupported"
    else:
        assert row.get("openCallees") == [{"methodIndex": 1, "stackEnum": 0}], row.get("reason")


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn and .NET")
def test_enum_box_payload_at_boundary(tmp_path, monkeypatch):
    request, pin = enum_request(tmp_path, monkeypatch)
    run, suite, out = tmp_path / "run", tmp_path / "suite.json", tmp_path / "verified"
    recover(request, pin, run, closure="open")
    values = ["0", "80000000", "ffffffff"]
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={}, typedHeap=True, steps=[dict(method=0, args=[bits]) for bits in values])])))
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    assert [row["boundary"][0]["args"] for row in ledger_like(out / "arm64.jsonl")] == [[v, None] for v in values]
