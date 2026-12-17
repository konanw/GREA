"""Private copy lifetime, registered layout, and native libc effects."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64 import runtime_math
from grea.recovery.code.arm64.address_arguments import StackAddress
from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.frame import Frame
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer, ManagedAddress, Value, integer
from grea.recovery.code.arm64.record_copy import emit_copy
from grea.recovery.io import sha

from .test_address_arguments import fixture
from .test_android_pipeline import elf_fixture, make_run
from .test_methods import definition
from .test_runtime_math import imported


@pytest.mark.parametrize("fault", [None, "epoch", "range", "size", "overlap", "partial", "unknown", "move"])
def test_record_copy_requires_exact_storage_and_length(monkeypatch, fault):
    layout, _, _ = fixture()
    layout.elf.exception_tables = {}
    lower = Lowerer(layout, 0, definition(), [(0x1000, "bl", "#0x1600")], {}, ())
    frame = Frame()
    frame.adjust(-64)
    symbol = "memmove" if fault == "move" else "memcpy"
    elf = imported(symbol).layout.elf
    assert runtime_math.imported_symbol(elf, 0x1600) == symbol
    monkeypatch.setattr(runtime_math, "imported_symbol", lambda *args: symbol)
    dst = StackAddress(-8 if fault == "range" else -32, 0 if fault == "epoch" else frame.stack_epoch)
    regs = dict(g0=Value(dst, "", 64), g1=Value(ManagedAddress(5, "byval"), "input", 64),
                g2=integer(20 if fault == "size" else 24, 32))
    if fault == "move":
        regs["g0"] = Value(ManagedAddress(5, "ref"), "output", 64)
    if fault in ("overlap", "partial", "unknown"):
        regs["g1"] = Value(StackAddress(-40 if fault == "overlap" else -64, frame.stack_epoch), "", 64)
        if fault == "partial":
            frame.slots[-44, 8] = integer(1, 64)
    dest = regs["g0"]
    lines = []
    if fault == "size":
        assert not emit_copy(lower, 0x1000, 0x1600, regs, frame, lines)
        return
    if fault not in (None, "move"):
        with pytest.raises(Gap):
            emit_copy(lower, 0x1000, 0x1600, regs, frame, lines)
        return
    assert emit_copy(lower, 0x1000, 0x1600, regs, frame, lines)
    assert regs == {"g0": dest}
    if fault == "move":
        assert lines == ["output = input;"]
    else:
        assert lines == ["var v1 = input;"]
        assert set(frame.slots) == {(i, 4) for i in range(-32, -8, 4)}


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("symbol", ["memcpy", "memmove", "memset"])
def test_private_copy_native_abi(tmp_path, monkeypatch, symbol):
    raw = bytearray(elf_fixture())
    # Copy the float spill to SP or zero it. Reload after BL.
    source = 0xaa1f03e1 if symbol == "memset" else 0x910023e1
    code = [0xd10083ff, 0xf9000ffe, 0xbd000be0, 0x910003e0, source, 0x52800082,
            0x94000072, 0xbd4003e0, 0xf9400ffe, 0x910083ff, 0xd65f03c0]
    if symbol == "memset":
        code[7:8] = [0xb94003e0, 0x1e270000]  # LDR W0 then FMOV S0,W0
    struct.pack_into(f"<{len(code)}I", raw, 0x1120, *code)
    struct.pack_into("<I", raw, 0x2731, len(code) * 4)
    request, pin = make_run(tmp_path, raw)
    monkeypatch.setattr(runtime_math, "imported_symbol", lambda elf, addr: symbol if addr == 0x4300 else None)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = json.loads((run / "methods.jsonl").read_text().splitlines()[1])
    assert "bounded-record-copy" in row.get("features", ()), row.get("reason")
    bits = ["80000000", "7fc01234", "7f800000", "1"]
    steps = [dict(method=1, args=[value]) for value in bits]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
    out = tmp_path / "diff"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    traces = [json.loads(line) for line in (out / "arm64.jsonl").read_text().splitlines()]
    assert [item["result"] for item in traces] == (["0"] * len(bits) if symbol == "memset" else bits)


@pytest.mark.parametrize("missing", [True, False])
def test_private_to_out_copy_needs_all_members(monkeypatch, missing):
    layout, _, _ = fixture()
    layout.elf.exception_tables = {}
    lower = Lowerer(layout, 0, definition(), [(0x1000, "bl", "#0x1600")], {}, ())
    frame = Frame()
    frame.adjust(-32)
    for i in range(5 if missing else 6):
        frame.slots[-32 + i * 4, 4] = integer(i, 32)
    regs = dict(g0=Value(ManagedAddress(5, "out"), "output", 64),
                g1=Value(StackAddress(-32, frame.stack_epoch), "", 64), g2=integer(24, 32))
    monkeypatch.setattr(runtime_math, "imported_symbol", lambda *args: "memcpy")
    lines = []
    if missing:
        with pytest.raises(Gap):
            emit_copy(lower, 0x1000, 0x1600, regs, frame, lines)
        assert not frame.writes
        return
    assert emit_copy(lower, 0x1000, 0x1600, regs, frame, lines)
    assert lines[-1] == "output = v1;"
    assert frame.writes == {("output", i * 4) for i in range(6)}
