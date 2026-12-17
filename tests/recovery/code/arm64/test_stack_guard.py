"""Only a proven TLS guard with private storage and an imported failure edge can fold."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64 import runtime_math
from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.io import sha

from .test_android_pipeline import elf_fixture, make_run
from .test_methods import definition, Layout
from .test_runtime_math import imported


@pytest.mark.parametrize("index, bad", [
    (None, None), (1, "mrs x21, cntvct_el0"), (2, "ldr x8, [x21, #0x20]"),
    (3, "mov x8, x0"), (3, "mov x0, x8"), (4, "str x8, [sp, #8]"),
    (5, "str w0, [sp, #0x1c]"), (5, "stp x0, x1, [sp, #0x10]"),
    (5, "ldr x0, [sp, #0x18]"), (5, "add x9, sp, #0x10"),
    (5, "mov x0, x21"), (5, "mov w21, w0"), (5, "cbz x0, #0x1020"),
    (5, "cbz x0, #0x102c"), (7, "ldr x8, [x20, #0x28]"),
    (9, "cmp w8, w9"), (10, "b.eq #0x1034"), (13, "bl #0x1610"),
])
def test_guard_slot_and_control_flow(index, bad):
    layout = Layout()
    layout.elf = imported("__stack_chk_fail").layout.elf
    ops = ["sub sp, sp, #0x20", "mrs x21, tpidr_el0", "ldr x8, [x21, #0x28]",
           "mov w10, w0", "str x8, [sp, #0x18]", "add x9, sp, #0", "str x0, [x9, #8]",
           "ldr x8, [x21, #0x28]", "ldr x9, [sp, #0x18]", "cmp x8, x9", "b.ne #0x1034",
           "add sp, sp, #0x20", "ret", "bl #0x1600"]
    if index is not None:
        ops[index] = bad
    code = [(0x1000 + 4 * i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
    lower = Lowerer(layout, 0, definition(inputs=("long",), result="long"), code, {}, ())
    if bad:
        with pytest.raises(Gap):
            lower.lower()
    else:
        assert lower.lower() == ["return @p0;"]
        assert "tls-stack-guard" in lower.features


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn and .NET")
def test_native_tls_guard_runs_before_return(tmp_path, monkeypatch):
    raw = bytearray(elf_fixture())
    # Save x21, read TPIDR_EL0+40 twice, compare the private copy, fail on NE.
    code = [0xd10083ff, 0xa9017bf5, 0xd53bd055, 0xf94016a8, 0xf90007e8,
            0xf94016a8, 0xf94007e9, 0xeb09011f, 0x54000081,
            0xa9417bf5, 0x910083ff, 0xd65f03c0, 0x9400006c]
    struct.pack_into(f"<{len(code)}I", raw, 0x1120, *code)
    struct.pack_into("<I", raw, 0x2731, len(code) * 4)
    request, pin = make_run(tmp_path, raw)
    monkeypatch.setattr(runtime_math, "imported_symbol", lambda elf, addr: "__stack_chk_fail" if addr == 0x4300 else None)
    run, suite = tmp_path / "run", tmp_path / "suite.json"
    recover(request, pin, run, closure="open")
    row = json.loads((run / "methods.jsonl").read_text().splitlines()[1])
    assert "tls-stack-guard" in row.get("features", ()), row
    steps = [dict(method=1, args=[v]) for v in ("80000000", "7fc01234", "1")]
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
    result = verify(request, pin, run, tmp_path / "diff", suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result


@pytest.mark.parametrize("gap", [False, True])
def test_unaligned_zero_spills_need_all_bytes(gap):
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import integer
    from grea.recovery.code.arm64.scalar_stack import vector_stack_access

    frame = Frame()
    frame.adjust(-32)
    frame.store_slot(-32, 8, integer(1, 64))
    frame.store_slot(-23 if gap else -26, 8, integer(2, 64))
    frame.store_slot(-18, 8, integer(3, 64))
    regs = {}
    if gap:
        with pytest.raises(Gap):
            vector_stack_access(frame, "ldur", -32, regs, "v0")
    else:
        vector_stack_access(frame, "ldur", -32, regs, "v0")
        assert [part.immediate for part in regs["v0"].parts] == [1 + (2 << 48), 3 << 48]


@pytest.mark.parametrize("index,bad", [
    (None, None), (2, "str x8, [sp, #0x18]"), (5, "str w0, [sp, #0xc]"),
    (5, "ldr x1, [sp, #8]"), (5, "cbz x0, #0x101c"), (6, "ldr x8, [sp, #0x10]"),
    (7, "ldr x10, [x8, #0x28]"),
])
def test_spilled_tls_needs_two_exclusive_slots(index, bad):
    layout = Layout()
    layout.elf = imported("__stack_chk_fail").layout.elf
    ops = ["sub sp, sp, #0x20", "mrs x8, tpidr_el0", "str x8, [sp, #8]",
           "ldr x8, [x8, #0x28]", "str x8, [sp, #0x18]", "mov x8, x0",
           "ldr x8, [sp, #8]", "ldr x8, [x8, #0x28]", "ldr x9, [sp, #0x18]",
           "cmp x8, x9", "b.ne #0x1034", "add sp, sp, #0x20", "ret", "bl #0x1600"]
    if bad:
        ops[index] = bad
    code = [(0x1000 + 4 * i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
    lower = Lowerer(layout, 0, definition(inputs=("long",), result="long"), code, {}, ())
    if bad:
        with pytest.raises(Gap):
            lower.lower()
    else:
        assert lower.lower() == ["return @p0;"]
