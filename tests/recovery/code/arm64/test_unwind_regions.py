"""Synthetic registered loop with two consecutive selector-1 cleanup regions."""

import json
import os
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.frame import Frame
from grea.recovery.code.arm64.image import Image
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Value
from grea.recovery.code.arm64.scalar_control_flow import suggest_loop_slots
from grea.recovery.code.arm64.unwind_regions import covering_site
from grea.recovery.io import sha

from .test_cleanup_regions import loop_fixture
from .test_open_boundary import ledger, ledger_like
from .test_scalar_eh import table


def test_distinct_reference_lanes_require_a_fresh_definition():
    lower = SimpleNamespace(loop_register_candidates=set(), loop_slot_candidates={},
                            layout=SimpleNamespace(is_ref=lambda k: isinstance(k, int)))
    frame = Frame()
    frame.adjust(-16)
    frame.store_slot(-16, 8, Value(1, "first", 64, reference_lane=True))
    suggest_loop_slots(lower, 2, frame, {(-16, 8): Value(2, "second", 64, reference_lane=True)})
    assert lower.loop_register_candidates == {(2, (-16, 8), "forget")}
    assert not lower.loop_slot_candidates
    del frame.slots[-16, 8]
    with pytest.raises(Gap, match="uninitialized"):
        frame.load_slot(-16, 8)


def test_only_complete_rows_cover_a_call():
    rows = [(0, 6, 20, 3), (8, 12, 21, 3), (16, 20, 0, 0)]
    assert not any(covering_site(rows, pc) for pc in (4, 8, 12))
    assert covering_site(rows, 16) == rows[-1]


def nested_loop(tmp_path, monkeypatch, corrupt=None):
    request, _ = loop_fixture(tmp_path, monkeypatch)
    spec = json.loads(request.read_text())
    binary = tmp_path / "binary"
    data = bytearray(binary.read_bytes())

    def bl(index, target):
        return 0x94000000 | (((target - 0x4300) // 4 - index) & 0x3ffffff)

    # MoveNext and the body have separate intervals. The first landing
    # clears a reason register, then jumps to a RET-only shared cleanup.
    words = list(struct.unpack_from("<37I", data, 0x1300))
    words += [
        0x7100043f, 0x54000161, bl(39, 0x4420), 0xf9400013, bl(41, 0x4430),
        0x2a1f03f5, 0x14000001,
        0xf9400281, 0x910023e0, bl(46, 0x4410), 0xb4000073, 0xaa1303e0, bl(49, 0x4440),
        0x7100043f, 0x54000161, bl(52, 0x4420), 0xf9400013, bl(54, 0x4430),
        0xf9400281, 0x910023e0, bl(57, 0x4410), 0xb4000073, 0xaa1303e0, bl(60, 0x4440),
        0xd65f03c0, 0x17ffffe7,
    ]
    if corrupt:
        words[corrupt[0]] = corrupt[1]
    struct.pack_into(f"<{len(words)}I", data, 0x1300, *words)
    struct.pack_into("<I", data, 0x1410, 0xd65f03c0)
    lsda = bytearray(table([0, 84, 0, 0, 84, 4, 0x94, 1, 3, 96, 4, 0xf8, 1, 3,
                            100, 96, 0, 0, 0xc4, 1, 4, 0xc8, 1, 3, 0xc8, 1, 52, 0, 0]))
    lsda[-17:-13] = bytes.fromhex("0000017d")
    struct.pack_into("<q", lsda, len(lsda)-9, 0x6530 - (0x4500 + len(lsda)-9))
    data[0x1500:0x1500+len(lsda)] = lsda
    binary.write_bytes(data)
    spec["binary"]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    original = Image.__init__

    def bind(self, data):
        original(self, data)
        self.extents.update({0x4300: (0x1300, len(words)*4), 0x4410: (0x1410, 4)})

    monkeypatch.setattr(Image, "__init__", bind)
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("corrupt", [None, (42, 0x2a1f03f3), (42, 0x2a1f03f4), (43, 0x14000000),
                                     (59, 0xaa1403e0), (55, 0xf9400261)])
def test_shared_landing_requires_both_contexts_and_original_payload(tmp_path, monkeypatch, corrupt):
    request, pin = nested_loop(tmp_path, monkeypatch, corrupt)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = ledger(run)[0]
    if corrupt:
        assert row["status"] == "unsupported"
        return
    assert row["status"] == "generated", row
    handlers = [call["exceptionHandler"] for call in row["callBindings"] if "exceptionHandler" in call]
    assert {h["landingPad"] for h in handlers} == {0x4394, 0x43f8}
    assert all(h["outerCleanups"][0]["rethrowPc"] == 0x43f0 for h in handlers)


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_native_rethrow_enters_outer_cleanup(tmp_path, monkeypatch):
    from grea.recovery.code.arm64.behavior import verify

    request, pin = nested_loop(tmp_path, monkeypatch)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    steps = []
    for status, body in (({"return": "0"}, None), ({"return": "1"}, {"return": "1"}),
                         ({"exception": "IOException"}, None), ({"return": "1"}, {"exception": "SecurityException"})):
        outcomes = {"MethodSpec_0": [dict(status, byref={"0": {"0": "2"}})]}
        if body:
            outcomes["MethodDef_1"] = [body]
        steps.append(dict(method=0, args=["1"], boundaryOutcomes=outcomes))
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, addressFixtures=True, sequences=[dict(objects={}, steps=steps)])))
    result = verify(request, pin, run, tmp_path / "out", suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(tmp_path / "out" / "arm64.jsonl")
    assert [row["result"] for row in trace] == ["0", "7", None, None]
    assert [row.get("exception") for row in trace] == [None, None, "IOException", "SecurityException"]


@pytest.mark.parametrize("op,number,taken", [("cbnz", 3, True), ("cbz", 0, True),
                                              ("tbz", 3, False), ("tbnz", 2, False)])
def test_exit_selector_requires_complete_integer(op, number, taken):
    from grea.recovery.code.arm64.lowering import integer
    from grea.recovery.code.arm64.unwind_regions import selector_taken

    args = ["w21", "#0", "#0x1000"]
    assert selector_taken({"g21": integer(number, 32)}, None, op, args) is taken
    assert selector_taken({}, None, op, args) is None
    assert selector_taken({"g21": Value("uint", "tmp", 32, number, defined_low=8)}, None, op, args) is None
    flags = integer(number, 32), integer(3, 32), 32
    assert selector_taken({}, flags, "b.eq", ()) == (number == 3)
    assert selector_taken({}, (*flags, "tst"), "b.eq", ()) is None


@pytest.mark.parametrize("type_test", [True, False])
def test_null_cleanup_requires_saved_null_and_nonclobbered_payload(monkeypatch, type_test):
    from grea.recovery.code.arm64 import runtime_type_test, scalar_eh, unwind_regions

    monkeypatch.setattr(scalar_eh, "plt_name", lambda elf, decoder, target:
                        {0x3000: "__cxa_begin_catch", 0x3004: "__cxa_end_catch"}.get(target))
    monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda lower, target, *a, **kw: target == 0x3010)
    monkeypatch.setattr(runtime_type_test, "type_test_entry", lambda runtime, target: target == 0x3008)
    monkeypatch.setattr(unwind_regions, "protected_sites", lambda *a, **kw: [(0x1000, 0x1100, 0, 0)])
    ops = [("cmp", "w1, #1"), ("b.ne", "#0x1080"), ("bl", "#0x3000"),
           ("ldr", "x21, [x0]"), ("bl", "#0x3004"), ("b", "#0x101c"), ("mov", "x21, xzr")]
    if type_test:
        ops += [("ldr", "x1, [x24]"), ("mov", "x0, x20"), ("bl", "#0x3008")]
    test = len(ops)
    reg = "x0" if type_test else "x20"
    ops += [("cbz", f"{reg}, #{0x1000 + 4*(test+2):#x}"), ("blr", "x8"),
            ("cbnz", "x21, #0x1040"), ("ret", "")]
    ops += [("nop", "")] * (16 - len(ops)) + [("mov", "x0, x21"), ("bl", "#0x3010")]
    code = [(0x1000 + i*4, op, text) for i, (op, text) in enumerate(ops)]
    layout = SimpleNamespace(elf=SimpleNamespace(), globals=SimpleNamespace(direct_slot=lambda slot: (slot, 1, 5)))
    lower = SimpleNamespace(layout=layout, code=code, pc={pc: i for i, (pc, _, _) in enumerate(code)})

    def prove(value):
        return unwind_regions.shared_unwind(lower, (0, 4, 0x1000, 3), 0x3100,
                                             {"g20": value, "g24": Value("literal-address", "", 64, address=0x2000)})

    null = Value("object", "item", 64, known_null=True)
    assert prove(null)["nullReceiver"] == 20
    assert not prove(Value("object", "item", 64))
    assert not prove(Value("uint", "item", 32, known_null=True))
    if type_test:
        code[9] = (code[9][0], "bl", "#0x300c")
        assert not prove(null)
        code[9] = (code[9][0], "bl", "#0x3008")
    code[5] = (code[5][0], "mov", "w20, wzr")
    assert not prove(null)


@pytest.mark.parametrize("fault", [None, "wrong-guard", "clobber", "missing-protection", "different-payload"])
def test_interface_loop_joins_only_same_finally(monkeypatch, fault):
    from grea.recovery.code.arm64 import interface_regions, scalar_eh
    from grea.recovery.code.arm64.lowering import Lowerer
    from grea.recovery.code.arm64.player_blocks import scalar_loops
    from grea.recovery.code.arm64.player_calls import ScalarCallBindings

    from .test_context_dispatch import interface_call
    from .test_methods import definition

    layout = interface_call(monkeypatch, slot_register=23, loop=True)[0].layout
    layout.kind = lambda index: index
    layout.signature_registration = SimpleNamespace(bodies=())
    layout.types[0]["methodCount"] = 2
    layout.methods.append(definition(1, static=False, inputs=(), result="void") | dict(flags=0x5c6, slot=0))

    def search(start, slot):
        def label(offset):
            return f"#{0x1000 + 4*(start+offset):#x}"

        return [
            "ldr x8, [x20]", "ldr x1, [x23]", "ldrh w9, [x8, #0x12a]", f"cbz x9, {label(12)}",
            "ldr x10, [x8, #0xb0]", "add x10, x10, #8", "ldur x11, [x10, #-8]", "cmp x11, x1",
            f"b.eq {label(16)}", "subs x9, x9, #1", "add x10, x10, #0x10", f"b.ne {label(6)}",
            "mov w2, #1" if slot else "mov w2, wzr", "mov x0, x20", "bl #0x1100",
            f"b {label(19+slot)}",
            *(["ldr w9, [x10]", "add w9, w9, #1", "add x8, x8, w9, sxtw #4"] if slot else
              ["ldrsw x9, [x10]", "add x8, x8, x9, lsl #4"]),
            "add x0, x8, #0x138", "ldp x8, x1, [x0]", "mov x0, x20", "blr x8",
        ]

    ops = search(0, 1) + ["subs w22, w22, #1", "b.ne #0x1000", "mov x21, xzr", "cbz x20, #0x10c4"]
    ops += search(27, 0) + [
        "cbnz x21, #0x10d0", "ldp x19, x30, [sp], #0x10", "ret ", "mov x0, x21", "bl #0x3010",
        "mov x19, x0", "cmp w1, #1", "b.ne #0x1100", "mov x0, x19", "bl #0x3000",
        "ldr x21, [x0]", "bl #0x3004", "b #0x1068",
    ]
    if fault == "wrong-guard":
        ops[26] = "cbz x20, #0x10c8"
    if fault == "clobber":
        ops[23] = "subs w23, w22, #1"
    if fault == "different-payload":
        ops[52] = "mov x0, x20"
    code = [(0x1000 + 4*i, *op.split(" ", 1)) for i, op in enumerate(ops)]
    layout.elf.exception_tables[0x1000] = 0x2800
    length = 32 if fault == "missing-protection" else 36
    data = table([0, 56, 0, 0, 56, length, 0xd8, 1, 3, 92, 0x9c, 1, 0, 0])
    layout.elf.data[0x2800:0x2800+len(data)] = data
    for module in (scalar_eh, interface_regions):
        monkeypatch.setattr(module, "wrapper_type", lambda *args: 0x3100)
    monkeypatch.setattr(scalar_eh, "plt_name", lambda elf, decoder, target:
                        {0x3000: "__cxa_begin_catch", 0x3004: "__cxa_end_catch"}.get(target))
    monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda lower, target, *a, **kw: target == 0x3010)
    lower = Lowerer(layout, 0, definition(inputs=(), result="void"), code, {}, (),
                    ScalarCallBindings(layout, open_closure=True))
    lower.loops = scalar_loops(lower)
    lower.metadata_result = False
    lower.result_record = lower.result_gap = None
    frame = Frame()
    frame.adjust(-16)
    frame.store_slot(-16, 8, None)
    frame.store_slot(-8, 8, Value("link", "", 64))
    frame.initialized = {0x3000}
    regs = dict(g20=Value(0, "subject", 64, nonnull=True), g22=Value("uint", "count", 32),
                g23=Value("literal-address", "", 64, address=0x3000))
    if fault:
        with pytest.raises(Gap):
            lower.path(0, regs, None, 0, frame)
        return
    lines = lower.path(0, regs, None, 0, frame)
    assert "interface-finally" in lower.features and lines.count("finally") == 1
    assert sum("InterfaceMethodDef_1(" in line for line in lines) == 1
    assert lower.exception_sites[0x1058]["cleanups"] == [0x10c0]
