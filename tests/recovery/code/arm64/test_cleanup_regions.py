"""Check scheduled landing-pad loads and jumps to the common rethrow."""
import json
import os
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64 import scalar_eh
from grea.recovery.code.arm64.frame import Frame
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Value
from grea.recovery.code.arm64.scalar_cleanup import check_spills


def scheduled(monkeypatch, change=None):
    ops = [
        ("adrp", "x22, #0x3000"), ("ldr", "x22, [x22, #8]"),
        ("str", "x0, [sp, #0x18]"), ("cmp", "w1, #1"), ("b.ne", "#0x1100"),
        ("ldr", "x0, [sp, #0x18]"), ("bl", "#0x4000"), ("ldr", "x19, [x0]"), ("bl", "#0x4010"),
        ("ldr", "x1, [x22]"), ("add", "x0, sp, #8"), ("bl", "#0x2000"),
        ("mov", "x21, x22"), ("ldr", "x20, [sp, #8]"), ("cbz", "x19, #0x1100"), ("b", "#0x1044"),
        ("ret", ""), ("mov", "x0, x19"), ("bl", "#0x4020")]
    if change:
        ops[change[0]] = change[1]
    method = dict(flags=0, parameterCount=0, returnTypeIndex="void")
    elf = SimpleNamespace(extents={0x2000: (0, 4)}, exception_tables={}, data=bytes.fromhex("c0035fd6"))
    index = SimpleNamespace(relocated_slot=lambda got: (0x3100, 6, 4) if got == 0x3008 else (0, 1, 0))
    registration = SimpleNamespace(generic_call=lambda spec, target: (method, (), ()))
    code = [(0x1000+i*4, op, text) for i, (op, text) in enumerate(ops)]
    lower = SimpleNamespace(code=code, pc={t[0]: i for i, t in enumerate(code)},
                            layout=SimpleNamespace(elf=elf, globals=index, kind=lambda i: i,
                                                   signature_registration=registration))
    monkeypatch.setattr(scalar_eh, "unprotected", lambda *args: args[-1] == 0x1048)
    monkeypatch.setattr(scalar_eh, "plt_name", lambda _, d, addr: {0x4000: "__cxa_begin_catch",
                                                                  0x4010: "__cxa_end_catch"}.get(addr))
    monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda _, addr, *args, **kw: addr == 0x4020)
    return scalar_eh.transparent_cleanup(lower, (0, 4, 0x1000, 3), 0x5000, {})


def test_cleanup_scheduled_loads_and_rethrow_jump(monkeypatch):
    evidence = scheduled(monkeypatch)
    assert (evidence["cleanupSpec"], evidence["beginOffset"], evidence["rethrowPc"]) == (4, 24, 0x1048)
    frame = Frame()
    frame.adjust(-48)
    frame.store_slot(-8, 8, Value("link", "", 64))
    check_spills(evidence, frame)
    frame.store_slot(-24, 8, None)
    with pytest.raises(Gap, match="overlaps"):
        check_spills(evidence, frame)


@pytest.mark.parametrize("change", [(1, ("ldr", "x22, [x22, #0x10]")), (12, ("mov", "x19, x22")),
                                    (13, ("ldr", "x19, [sp, #8]")), (15, ("b", "#0x1048"))])
def test_cleanup_rejects_corrupt_schedule(monkeypatch, change):
    assert scheduled(monkeypatch, change) is None


def loop_fixture(tmp_path, monkeypatch, change=None):
    from grea.recovery.code.arm64.global_lowering import RuntimeMetadata
    from grea.recovery.code.arm64.global_memory import GlobalIndex
    from grea.recovery.code.arm64.image import Image
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    from grea.recovery.code.arm64.shared_calls import SharedCalls, SharedSignature
    from grea.recovery.io import sha

    from .test_runtime_boxing import box_request
    from .test_scalar_eh import table

    request, _ = box_request(tmp_path, monkeypatch, "struct")
    spec = json.loads(request.read_text())
    raw = bytearray((tmp_path / "metadata").read_bytes())
    methods, params, types = (struct.unpack_from("<I", raw, 8 + 8 * i)[0] for i in (5, 10, 19))
    for method in (methods, methods + 32):
        struct.pack_into("<i", raw, method + 8, 2)
    struct.pack_into("<i", raw, params + 20, 2)
    struct.pack_into("<I", raw, types + 28, 8)
    struct.pack_into("<I", raw, types + 80, 0x401)
    data = bytearray((tmp_path / "binary").read_bytes())
    struct.pack_into("<QI", data, 0x2420, 0, 1 << 16)
    struct.pack_into("<Q", data, 0x2380, 0x4300)
    struct.pack_into("<2Q", data, 0x2500, 0xc0000001, 0xc0000003)
    struct.pack_into("<I", data, 0x1180, 0xd4000001)

    def bl(index, target):
        return 0x94000000 | (((target-0x4300)//4-index) & 0x3ffffff)

    # Store the input in a private struct. Publish two MethodSpec slots,
    # then loop until exhaustion or an early exit from the body.
    words = [
        0xd100c3ff, 0xa90153f5, 0xa9027bf3, 0xb9000be0,
        0xd0000015, 0x395482a8, 0x37000128,
        0xd0000000, 0x91140000, bl(9, 0x4200),
        0xd0000000, 0x91142000, bl(12, 0x4200), 0x52800028, 0x391482a8,
        0xd0000013, 0x91140273, 0xd0000014, 0x91142294,
        0xf9400261, 0x910023e0, bl(21, 0x4400), 0x360000c0,
        0xb9400be0, bl(24, 0x4180), 0x3607ff40,
        0x528000f5, 0x14000002, 0x2a1f03f5,
        0xf9400281, 0x910023e0, bl(31, 0x4410), 0x2a1503e0,
        0xa9427bf3, 0xa94153f5, 0x9100c3ff, 0xd65f03c0,
        0x7100043f, 0x54000161, bl(39, 0x4420), 0xf9400013, bl(41, 0x4430),
        0xf9400281, 0x910023e0, bl(44, 0x4410), 0xb4000073,
        0xaa1303e0, bl(47, 0x4440), 0xd65f03c0,
    ]
    if change:
        words[change[0]] = change[1]
    struct.pack_into(f"<{len(words)}I", data, 0x1300, *words)
    lsda = bytearray(table([0, 84, 0, 0, 84, 16, 0x94, 1, 3, 100, 96, 0, 0]))
    lsda[-17:-13] = bytes.fromhex("0000017d")
    struct.pack_into("<q", lsda, len(lsda)-9, 0x6530 - (0x4500 + len(lsda)-9))
    data[0x1500:0x1500+len(lsda)] = lsda
    struct.pack_into("<Q", data, 0x2530, 0x6580)
    struct.pack_into("<Q", data, 0x2588, 0x65a0)
    data[0x25a0:0x25b9] = b"22Il2CppExceptionWrapper\0"
    for key, content in (("binary", data), ("metadata", raw)):
        (tmp_path / key).write_bytes(content)
        spec[key]["sha256"] = sha(content)
    request.write_text(json.dumps(spec))
    original = Image.__init__

    def bind(self, data):
        original(self, data)
        self.exception_tables[0x4300] = 0x4500
        self.extents.update({0x4300: (0x1300, len(words)*4), 0x4400: (0x1400, 8), 0x4410: (0x1410, 8)})

    def generic(self, index, target):
        assert target == 0x4400 + index*16
        return dict(index=1, flags=0, parameterCount=0, returnTypeIndex=1), (), ()

    monkeypatch.setattr(Image, "__init__", bind)
    monkeypatch.setattr(GlobalIndex, "method_specs", (2, 0))
    monkeypatch.setattr(RuntimeMetadata, "entry", lambda self, addr: {6} if addr == 0x4200 else set())
    monkeypatch.setattr(PlayerRegistration, "generic_call", generic)
    monkeypatch.setattr(SharedCalls, "signature", lambda self, target, index:
                        SharedSignature(0, (), "bool" if index == 0 else "void"))
    monkeypatch.setattr(scalar_eh, "plt_name", lambda _, d, addr: {0x4420: "__cxa_begin_catch",
                                                                  0x4430: "__cxa_end_catch"}.get(addr))
    monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda _, addr, *args, **kw: addr == 0x4440)
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("change", [None, (30, 0x910033e0), (43, 0x910033e0), (46, 0xaa1403e0)])
def test_only_same_record_and_payload_can_share_finally(tmp_path, monkeypatch, change):
    from grea.recovery.code.arm64.corpus import recover
    from .test_open_boundary import ledger

    request, pin = loop_fixture(tmp_path, monkeypatch, change)
    recover(request, pin, tmp_path / "run", closure="open")
    row = ledger(tmp_path / "run")[0]
    if change:
        assert row["status"] == "unsupported"
    else:
        assert row["status"] == "generated", str(row)
        body = (tmp_path / "run" / row["source"]).read_text()
        assert "while (true)" in body and body.count("finally") == 1


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_loop_finally_observes_last_write_and_replaces_exception(tmp_path, monkeypatch):
    from grea.recovery.code.arm64.behavior import verify
    from grea.recovery.code.arm64.corpus import recover
    from grea.recovery.io import sha
    from .test_open_boundary import ledger_like

    request, pin = loop_fixture(tmp_path, monkeypatch)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    move, body, cleanup = "MethodSpec_0", "MethodDef_1", "MethodSpec_1"
    more = {"return": "1", "byref": {"0": {"0": "2"}}}
    done = {"return": "0", "byref": {"0": {"0": "3"}}}
    fail = {"exception": "IOException"}
    replace = {"exception": "SecurityException"}
    steps = []
    for advances, calls, release in (([done], [], {}), ([more], [{"return": "1"}], {}),
                                     ([more, done], [{"return": "0"}], {}), ([more | fail], [], {}),
                                     ([more], [fail], {}), ([done], [], replace), ([more], [fail], replace)):
        outcomes = {move: advances, cleanup: [release]}
        if calls:
            outcomes[body] = calls
        steps.append(dict(method=0, args=["1"], boundaryOutcomes=outcomes))
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, addressFixtures=True, sequences=[dict(objects={}, steps=steps)])))
    result = verify(request, pin, run, tmp_path / "out", suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    rows = ledger_like(tmp_path / "out" / "arm64.jsonl")
    assert [r.get("exception") for r in rows] == [None, None, None, "IOException", "IOException",
                                                  "SecurityException", "SecurityException"]
    assert [r["result"] for r in rows[:3]] == ["0", "7", "0"]
    for row, last in zip(rows, "3232232", strict=True):
        assert [e["callee"] for e in row["boundary"]][-2:] == ["Finally", cleanup]
        assert row["boundary"][-1]["args"] == [{"0": last}]


def test_protected_indirect_site_must_rejoin_the_same_handler():
    from grea.recovery.code.arm64.scalar_regions import _sites

    code = [
        (0x1000, "bl", "#0x2000"), (0x1004, "tbz", "w0, #0, #0x1010"),
        (0x1008, "blr", "x9"), (0x100c, "b", "#0x1000"),
        (0x1010, "bl", "#0x2020"), (0x1014, "ret", ""),
        (0x1018, "b", "#0x101c"), (0x101c, "cmp", "w1, #1"),
    ]
    lower = SimpleNamespace(code=code, targets={0x2000: {}}, pc={pc: i for i, (pc, _, _) in enumerate(code)})
    direct = (0x1000, 0x1004, 0x101c, 3)
    indirect = (0x1008, 0x100c, 0x1018, 3)
    assert _sites(lower, 0, 4, [direct, indirect], 0x101c) == {0x1000: direct, 0x1008: indirect}
    assert _sites(lower, 0, 4, [direct], 0x101c) is None
    code[6] = (0x1018, "b", "#0x1014")
    assert _sites(lower, 0, 4, [direct, indirect], 0x101c) is None
