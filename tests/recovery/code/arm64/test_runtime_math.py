"""PLT binding and typed, non-escaping math outputs."""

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
from grea.recovery.code.arm64.lowering import Value
from grea.recovery.code.arm64.open_closure import Boundary
from grea.recovery.io import sha

from .test_android_pipeline import elf_fixture, make_run
from .test_raise_boundary import fixture


def imported(symbol):
    lower, _ = fixture()
    elf = lower.layout.elf
    elf.plt = {0x3010: symbol}
    elf.plt_range = (0x1600, 0x1650)
    elf.imported_functions = {0x3010}
    elf.relocations[0x3010] = None
    struct.pack_into("<4I", elf.data, 0x1600, 0xd0000010, 0xf9400a11, 0x91004210, 0xd61f0220)
    return lower


@pytest.mark.parametrize("fault", ["unknown", "load", "shift", "branch", "overlap", "relocation", "local", "mutable"])
def test_math_import_is_bound_to_exact_plt_slot(fault):
    elf = imported("exp2f").layout.elf
    assert runtime_math.math_import(elf, 0x1600) == "exp2f"
    if fault == "unknown":
        elf.plt[0x3010] = "unrecognized"
    elif fault == "overlap":
        elf.relocations[0x15fd] = 1
    elif fault == "relocation":
        elf.relocations[0x3010] = 0x2000
    elif fault == "local":
        elf.imported_functions.clear()
    elif fault == "mutable":
        elf.relro = []
    else:
        address, word = {"load": (0x1604, 0xf9400e11), "shift": (0x1608, 0x91404210),
                         "branch": (0x160c, 0xd61f0200)}[fault]
        struct.pack_into("<I", elf.data, address, word)
    assert runtime_math.math_import(elf, 0x1600) is None


@pytest.mark.parametrize("fault", [None, "epoch", "alias", "alignment", "range", "numeric"])
def test_sincos_outputs_need_independent_private_slots(fault):
    lower = imported("sincosf")
    frame = Frame()
    frame.adjust(-16)
    first = StackAddress(-16, frame.stack_epoch)
    second = StackAddress({"alias": -16, "alignment": -10, "range": 0}.get(fault, -12),
                          0 if fault == "epoch" else frame.stack_epoch)
    regs = dict(v0=Value("float", "arg", 32), g0=Value(first, "", 64),
                g1=Value("ulong" if fault == "numeric" else second, "", 64))
    lines = []
    if fault:
        with pytest.raises(Gap):
            lower.direct_call(0x1000, 0x1600, regs, lines, frame)
        return
    assert lower.direct_call(0x1000, 0x1600, regs, lines, frame) is False
    assert "Libm_sincosf_M0(arg, out " in lines[-1]
    assert set(frame.slots) == {(-16, 4), (-12, 4)}
    boundary, = lower.open_specs
    assert boundary == Boundary.from_evidence(boundary.evidence())


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_math_boundary_preserves_input_bits_and_private_writeback(tmp_path, monkeypatch):
    raw = bytearray(elf_fixture())
    # Float method: Modff(input, out stack[8]); reload the integral part.
    code = [0xa9bf7bf3, 0xd10043ff, 0x910023e0, 0x94000075, 0xbd400be0,
            0x910043ff, 0xa8c17bf3, 0xd65f03c0]
    struct.pack_into("<8I", raw, 0x1120, *code)
    struct.pack_into("<I", raw, 0x2731, len(code) * 4)
    request, pin = make_run(tmp_path, raw)
    monkeypatch.setattr(runtime_math, "math_import", lambda elf, addr: "modff" if addr == 0x4300 else None)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = json.loads((run / "methods.jsonl").read_text().splitlines()[1])
    assert row.get("closure") == "open", row
    bits = ["80000000", "7fc01234", "7f800000", "1"]
    steps = [dict(method=1, args=[value], boundaryOutcomes={
        "Libm_modff_M1": [{"return": "0", "byref": {"1": value}}]}) for value in bits]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
    out = tmp_path / "diff"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    traces = [json.loads(line) for line in (out / "arm64.jsonl").read_text().splitlines()]
    assert [item["result"] for item in traces] == bits
