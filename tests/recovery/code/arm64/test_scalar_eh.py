"""Standalone exception-table proofs and scripted boundary outcomes."""

import json
import os
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.image import Image
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.player_calls import ScalarCallBindings
from grea.recovery.code.arm64.scalar_eh import check_escape, unresolved_handlers
from grea.recovery.io import sha

from .test_open_boundary import ledger, ledger_like, request_with_call


def table(rows):
    return bytes([0xff, 0x9c, 2 + len(rows) + 16, 1, len(rows), *rows, *bytes(17)])


def test_explicit_zero_row_covers_only_the_complete_call_instruction():
    data = table([0, 4, 12, 1, 4, 4, 0, 0, 8, 2, 0, 0])
    elf = SimpleNamespace(exception_tables={0x1000: 1}, data=data, offset=lambda *_: 0)
    lower = SimpleNamespace(layout=SimpleNamespace(elf=elf), code=[(0x1000,)] * 5,
                            features=set(), call_bindings=[], exception_sites={})
    lines = []
    assert ScalarCallBindings.emit_runtime(None, lower, 0x1004, 0x2000, "NullReferenceException", {}, lines)
    assert lines == ["throw new global::System.NullReferenceException();"]
    for pc in (0x1000, 0x1008, 0x100c):
        with pytest.raises(Gap, match="guarded direct call"):
            check_escape(lower, pc, "guarded direct call")
        with pytest.raises(Gap, match="runtime throw"):
            ScalarCallBindings.emit_runtime(None, lower, pc, 0x2000, "IndexOutOfRangeException", {}, [])
    rows = [dict(rva=0x1000, methodIndex=1, byteLength=20)]
    item = SimpleNamespace(calls={2}, call_bindings=[dict(method=2, pc=0x1004)])
    assert not unresolved_handlers(elf, rows, {1: item})
    item.call_bindings.append(dict(method=2, pc=0x1000))
    assert unresolved_handlers(elf, rows, {1: item}) == {1}


@pytest.mark.parametrize("runtime", ["classInit", "objectNew"])
def test_initializer_dependency_uses_the_complete_runtime_trigger_interval(runtime):
    data = table([0, 4, 12, 1, 4, 4, 0, 0, 8, 2, 0, 0])
    elf = SimpleNamespace(exception_tables={0x1000: 1}, data=data, offset=lambda *_: 0)
    rows = [dict(rva=0x1000, methodIndex=1, byteLength=20)]
    trigger = dict(runtime=runtime, initializer=2, typeIndex=3, pc=0x1004)
    item = SimpleNamespace(calls={2}, class_inits={3}, call_bindings=[trigger])
    assert not unresolved_handlers(elf, rows, {1: item})
    for change in (dict(runtime="other"), dict(initializer=4), dict(typeIndex=4)):
        item.call_bindings = [trigger | change]
        assert unresolved_handlers(elf, rows, {1: item}) == {1}
    for pc in (0x1000, 0x1008, 0x100c):
        item.call_bindings = [trigger, trigger | dict(pc=pc)]
        assert unresolved_handlers(elf, rows, {1: item}) == {1}


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_unprotected_tail_call_propagates_scripted_exception(tmp_path, monkeypatch):
    request, pin = request_with_call(tmp_path)
    original = Image.__init__

    def with_table(self, data):
        original(self, data)
        self.exception_tables[0x4100] = 0x4500
        lsda = table([8, 4, 0, 0, 12, 4, 16, 1])
        self.data = data[:0x1500] + lsda + data[0x1500 + len(lsda):]

    monkeypatch.setattr(Image, "__init__", with_table)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    assert ledger(run)[0]["closure"] == "open"
    suite = tmp_path / "suite.json"
    steps = [dict(method=0, receiver="obj", args=[str(i)],
                  boundaryOutcomes={"MethodDef_1": [{"exception": "InvalidOperationException"}]}) for i in range(3)]
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={"obj": dict(typeIndex=0, fields={"0": "0"})}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    assert [r["exception"] for r in ledger_like(out / "arm64.jsonl")] == ["InvalidOperationException"] * 3


@pytest.mark.parametrize("with_flag", [False, True])
def test_empty_cleanup_requires_wrapper_action_noop_and_same_exception(monkeypatch, with_flag):
    from grea.recovery.code.arm64 import scalar_eh

    pad = 0x1010
    code = ["bl #0x2000", "ret", "nop", "nop", "cmp w1, #1", "mov x21, x0", "b.ne #0x1048",
            "mov x0, x21", "bl #0x3000", "ldr x20, [x0]", "bl #0x3010", "mov x0, x19", "mov x1, xzr",
            "bl #0x2100", "cbnz x20, #0x1050", "nop", "nop", "ret", "nop", "nop", "mov x0, x20", "bl #0x3100"]
    if with_flag:
        code[6] = "b.ne #0x104c"
        code[11:15] = ["mov w1, #1", "mov x0, x19", "mov x2, xzr", "bl #0x2100", "cbnz x20, #0x1054"]
    ops = [(0x1000 + 4*i, *text.split(" ", 1)) if " " in text else (0x1000 + 4*i, text, "")
           for i, text in enumerate(code)]
    data = bytearray(table([0, 4, 16, 3, 4, 4*len(code)-4, 0, 0]))
    data[13:17] = bytes.fromhex("0000017d")
    data[-9] = 8
    elf = SimpleNamespace(exception_tables={0x1000: 1}, data=data, offset=lambda *_: 0,
                          pointer=lambda _: 0x4008, name=lambda _: "22Il2CppExceptionWrapper")
    lower = SimpleNamespace(layout=SimpleNamespace(elf=elf), code=ops, noops={0x2100},
                            features=set(), pc={pc: i for i, (pc, _, _) in enumerate(ops)}, exception_sites={})
    if with_flag:
        lower.targets = {0x2100: dict(flags=0)}
        lower.layout.signature_kind = lambda t: t
        lower.layout.parameters = lambda *_: [("bool", "flag")]
    imports = {0x3000: "__cxa_begin_catch", 0x3010: "__cxa_end_catch"}
    monkeypatch.setattr(scalar_eh, "plt_name", lambda _, decoder, addr: imports.get(addr))
    monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda _, addr, page, add, **kw:
                        (addr, page, add) == (0x3100, "x1, #0x4000", "x1, x1, #8"))
    assert scalar_eh.call_supported(lower, 0)
    assert lower.exception_sites[0x1000]["landingPad"] == pad
    for i, replacement in [(5, ("str", "x20, [x0]")), (6, ("bl", "#0x3000")), (9, ("bl", "#0x2200")),
                           (16, ("mov", "x0, x21")), (17, ("bl", "#0x3200"))]:
        if with_flag and i >= 9:
            i += 1
        old = ops[4+i]
        ops[4+i] = (old[0], *replacement)
        assert not scalar_eh.call_supported(lower, 0)
        ops[4+i] = old
    if with_flag:
        lower.layout.parameters = lambda *_: [("int", "flag")]
        assert not scalar_eh.call_supported(lower, 0)
        lower.layout.parameters = lambda *_: [("bool", "flag")]
    data[16] = 0
    assert not scalar_eh.call_supported(lower, 0)


def catch_fixture(tmp_path, monkeypatch, *, corrupt=False, shared=False, pair=None, retry=None, reset=False, multi=False):
    """Synthetic int forwarder with either a filtered -1 fallback or shared cleanup."""
    import struct

    from grea.recovery.code.arm64 import scalar_eh
    from grea.recovery.code.arm64.global_lowering import RuntimeMetadata

    request, _ = request_with_call(tmp_path)
    spec = json.loads(request.read_text())
    metadata = tmp_path / "metadata.dat"
    raw = bytearray(metadata.read_bytes())
    start, _ = struct.unpack_from("<II", raw, 8 + 5 * 8)
    if reset:
        fields, _ = struct.unpack_from("<II", raw, 8 + 11 * 8)
        struct.pack_into("<i", raw, fields + 4, 1)  # byte instance field
    else:
        struct.pack_into("<H", raw, start + 24, 16)  # static forwarder
    if retry == "payload":
        params, _ = struct.unpack_from("<II", raw, 8 + 10 * 8)
        struct.pack_into("<i", raw, params + 20, 1)
    metadata.write_bytes(raw)
    spec["metadata"]["sha256"] = sha(raw)
    binary = tmp_path / "libil2cpp.so"
    data = bytearray(binary.read_bytes())
    # Save LR, BL the original int callee, then restore and return.
    # The selector-1 landing resolves the filter and tests assignability.
    # On success MOV W0, #-1 rejoins the normal epilogue. On mismatch the
    # same managed pointer is rewrapped for __cxa_throw and cleanup.
    words = [
        0xa9bf7bf3, 0xaa1f03e1, 0x97ffff86, 0xa8c17bf3, 0xd65f03c0,
        0x7100043f, 0xaa0003f3, 0x54000301, 0xaa1303e0, 0x94000019,
        0xaa0003f3, 0xd0000000, 0xf9428000, 0x94000016, 0xf9400268,
        0xf9400101, 0x94000014, 0x36000080, 0x94000013, 0x12800000,
        0x17ffffef, 0x52800100, 0x94000010, 0xf9400268, 0xf9000008,
        0xd0000001, 0x91160021, 0xaa1f03e2, 0x9400000b, 0xaa0003f3,
        0x94000007, 0xaa1303e0, 0x94000008, 0x94000008,
    ]
    if multi:
        # TBNZ jumps over the second test to the *same* end_catch.
        # Shift the cleanup and its branches by seven instructions.
        words[7] = 0x540003e1
        words[17:18] = [0x37000100, 0xd0000000, 0xf9428400, 0x9400000f,
                        0xf9400268, 0xf9400101, 0x9400000d, 0x36000080]
        words[27] -= 7
        for at in (25, 29, 35, 37, 39):
            words[at] -= 7
        if multi in ("rethrow", "lost"):
            # First match reloads and rethrows the payload after end_catch.
            words[7] += 4 * 32
            words[17], words[24] = 0x37000160, 0x36000100
            for at in (29, 35, 37, 39):
                words[at] = 0x94000000 | ((words[at] - 4) & 0x3ffffff)
            words[28:28] = [0xf9400273, 0x94000008, 0xaa1303e0, 0x94000011]
            if multi == "lost":
                words[30] = 0xaa1f03e0
            monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda _, addr, page, add, **kw:
                                (addr, page, add) == (0x43c0, "x1, #0x6000", "x1, x1, #0x580"))
        if multi == "split":
            words[17] += 32
        struct.pack_into("<Q", data, 0x2518, 0x20000001)
    if reset:
        # Instance forwarder. Both edges clear the same byte at x19+16.
        # On the exceptional edge X20 retains the original payload.
        struct.pack_into("<QI", data, 0x2420, 0, 5 << 16)
        words = [
            0xf81e0ff4, 0xa9017bf3, 0xaa0003f3, 0x2a0103e0, 0x97ffff84,
            0x3900427f, 0xa9417bf3, 0xf84207f4, 0xd65f03c0, 0x7100043f,
            0x54000101, 0x94000017, 0xf9400014, 0x94000018, 0x3900427f,
            0xb4fffef4, 0xaa1403e0, 0x9400001f,
        ] + [0xd503201f] * 16
        if reset == "different":
            words[14] = 0x3900467f
        monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda _, addr, page, add, **kw:
                            (addr, page, add) == (0x43c0, "x1, #0x6000", "x1, x1, #0x580"))
    if retry:
        # After extracting the payload and ending the catch, branch past
        # the imports to another call of the int callee and rethrow.
        words[18:21] = [0xf9400273, 0x94000012, 0x14000018]
        words += [0xd503201f] * 10 + [0x528000e0, 0x97ffff5b, 0xaa1303e0, 0x94000001]
        if retry == "payload":
            struct.pack_into("<QI", data, 0x2420, 0, 0x1c0000)
            words[1] = 0xaa1f03e0  # Pass null on the normal path.
            words[44] = 0xaa1303e0  # Pass the caught object only on a match.
        if retry == "corrupt":
            words[44] = 0xaa1f03f3  # MOV X19, XZR
        if retry == "volatile":
            words[44] = 0x2a0203e0  # MOV W0, W2
        monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda _, addr, page, add, **kw:
                            (addr, page, add) == (0x43c0, "x1, #0x6000", "x1, x1, #0x580"))
    if pair:
        words[1] = 0x97ffff87  # BL the same int callee before the second BL.
    if pair == "terminal":
        from grea.recovery.code.arm64.image import RuntimeFunctions

        words[2] = 0x9400002f  # Nonreturning runtime throw at 0x43c4.
        role = RuntimeFunctions.role
        monkeypatch.setattr(RuntimeFunctions, "role", lambda self, addr:
                            "NullReferenceException" if addr == 0x43c4 else role(self, addr))
    if corrupt:
        words[24] = 0xf900001f  # STR XZR destroys the original exception.
    if shared:
        # Selector 1 calls the registered empty MethodSpec with SP and the
        # context from the relocated slot, then rethrows the managed object.
        words = words[:5] + [
            0xaa0003f4, 0x7100043f, 0x540001a1, 0xaa1403e0, 0x94000019, 0xf9400013,
            0x9400001a, 0xd0000008, 0xf9428108, 0x910003e0, 0xf9400101, 0x94000014,
            0xb4000073, 0xaa1303e0, 0x94000010, 0xaa1403e0, 0x94000011,
        ] + [0xd503201f] * 12 + [0xd65f03c0] * 5
        if shared in ("spill", "alias", "wrong-reload"):
            # SP+0 holds the wrapper until begin_catch. SP+8 carries
            # the payload through end_catch and the empty MethodSpec.
            words[:24] = [
                0xd10083ff, 0xa9017bf3, 0x97ffff86, 0xa9417bf3, 0x910083ff, 0xd65f03c0,
                0x7100043f, 0xf90003e0, 0x540001e1, 0xf94003e0, 0x94000018, 0xf9400008,
                0xf90007e8, 0x94000018, 0xd0000008, 0xf9428108, 0x910003e0, 0xf9400101,
                0x94000012, 0xf94007e8, 0xb4000068, 0xf94007e0, 0x9400000d, 0xd65f03c0,
            ]
            if shared == "alias":
                words[0:2] = [0xa9bf7bf3, 0xaa1f03e1]
                words[3:5] = [0xa8c17bf3, 0xd65f03c0]
            if shared == "wrong-reload":
                words[21] = 0xf94003e0
        if shared == "short":
            # Landing branches to CMP; X0 still holds the wrapper at begin_catch.
            words[5:9] = [0x14000002, 0xd503201f, 0x7100043f, 0x54000181]
        struct.pack_into("<QI", data, 0x2420, 0, 1 << 16)
    struct.pack_into(f"<{len(words)}I", data, 0x1300, *words)
    struct.pack_into("<Q", data, 0x2380, 0x4300)
    struct.pack_into("<Q", data, 0x2510, 0xc0000001 if shared else 0x20000003)
    struct.pack_into("<Q", data, 0x2530, 0x6580)
    struct.pack_into("<Q", data, 0x2588, 0x65a0)
    data[0x25a0:0x25b9] = b"22Il2CppExceptionWrapper\0"
    lsda = bytearray(table([4, 8, 20, 3, 12, 32, 0, 0, 44, 24, 116, 0, 68, 32, 0, 0, 100, 16, 116, 0]))
    if multi:
        lsda = bytearray(table([4, 8, 20, 3, 12, 32, 0, 0, 44, 52, 0x90, 1, 0,
                                96, 32, 0, 0, 0x80, 1, 16, 0x90, 1, 0]))
    if multi in ("rethrow", "lost"):
        lsda = bytearray(table([4, 8, 20, 3, 12, 32, 0, 0, 44, 52, 0xa0, 1, 0,
                                96, 48, 0, 0, 0x90, 1, 16, 0xa0, 1, 0]))
    if reset:
        lsda = bytearray(table([16, 4, 36, 3, 20, 116, 0, 0]))
    if retry:
        lsda = bytearray(table([4, 8, 20, 3, 12, 32, 0, 0, 44, 24, 116, 0, 68, 32, 0, 0,
                                100, 16, 116, 0, 0xb0, 1, 16, 0, 0]))
    if pair == "second":
        lsda = bytearray(table([4, 4, 0, 0, 8, 4, 20, 3, 12, 32, 0, 0, 44, 24, 116, 0,
                                68, 32, 0, 0, 100, 16, 116, 0]))
    if shared in ("spill", "alias", "wrong-reload"):
        lsda = bytearray(table([4, 8, 24, 3, 12, 124, 0, 0]))
    lsda[-17:-13] = bytes.fromhex("0000017d")
    struct.pack_into("<q", lsda, len(lsda)-9, 0x6530 - (0x4500 + len(lsda)-9))
    data[0x1500:0x1500 + len(lsda)] = lsda
    binary.write_bytes(data)
    spec["binary"]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    original = Image.__init__

    def bind_image(self, data):
        original(self, data)
        self.exception_tables[0x4300] = 0x4500
        self.extents[0x4300] = (0x1300, len(words)*4 if retry or multi else 136)
        self.relocations[0x6500] = 0x6510
        self.relro.append((0x6500, 0x6508))
        if multi:
            self.relocations[0x6508] = 0x6518
            self.relro.append((0x6508, 0x6510))
        if shared:
            self.extents[0x4390] = (0x1390, 4)
        else:
            self.function_exports["il2cpp_class_is_assignable_from"] = {0x4390}

    if shared:
        from grea.recovery.code.arm64.global_memory import GlobalIndex
        from grea.recovery.code.arm64.player_registration import PlayerRegistration

        def generic_call(self, spec, target):
            assert (spec, target) == (0, 0x4390)
            return dict(flags=0, parameterCount=0, returnTypeIndex=1), (), ()

        monkeypatch.setattr(GlobalIndex, "method_specs", (1, 0))
        monkeypatch.setattr(PlayerRegistration, "generic_call", generic_call)
        monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda _, addr, page, add, **kw:
                            (addr, page, add) == (0x438c, "x1, #0x6000", "x1, x1, #0x580"))

    imports = {0x4388: "__cxa_begin_catch", 0x4394: "__cxa_end_catch", 0x4398: "__cxa_allocate_exception",
               0x439c: "__cxa_throw", 0x43a0: "_Unwind_Resume"}
    monkeypatch.setattr(Image, "__init__", bind_image)
    monkeypatch.setattr(scalar_eh, "plt_name", lambda elf, decoder, addr: imports.get(addr))
    types = {1: "System.IO.IOException", 0: "System.UnauthorizedAccessException"}
    if pair == "terminal":
        types[0] = "System.NullReferenceException"
    monkeypatch.setattr(scalar_eh, "catch_type", lambda layout, idx: types.get(idx))
    monkeypatch.setattr(RuntimeMetadata, "entry", lambda self, addr: {1} if addr == 0x438c else set())
    return request, sha(request.read_bytes())


def test_catch_rejects_mismatched_throw_payload(tmp_path, monkeypatch):
    request, pin = catch_fixture(tmp_path, monkeypatch, corrupt=True)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    assert ledger(run)[0]["reason"] == "direct call covered by native exception handler"


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("shared", [False, True, "short", "spill"])
def test_filtered_return_or_shared_cleanup(tmp_path, monkeypatch, shared):
    request, pin = catch_fixture(tmp_path, monkeypatch, shared=shared)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = ledger(run)[0]
    assert row["status"] == "generated", row
    if shared:
        assert row["callBindings"][0]["exceptionHandler"]["cleanupSpec"] == 0
    else:
        assert "catch (global::System.IO.IOException)" in (run / row["source"]).read_text()
    suite = tmp_path / "suite.json"
    steps = [dict(method=0, args=["1"], boundaryOutcomes={"MethodDef_1": [outcome]}) for outcome in (
        {"return": "1234"}, {"exception": "IOException"}, {"exception": "InvalidOperationException"})]
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [r["result"] for r in trace] == ["1234", None if shared else "ffffffff", None]
    assert trace[1].get("exception") == ("IOException" if shared else None)
    assert trace[2]["exception"] == "InvalidOperationException"


def test_catch_filter_is_limited_to_known_framework_types():
    from grea.recovery.code.arm64.scalar_eh import catch_type

    layout = SimpleNamespace(kind=lambda idx: "object" if idx == 3 else idx, is_ref=lambda _: True,
                             types=[dict(parentTypeIndex=3, flags=0) for _ in range(3)], assembly={0: "mscorlib", 1: "Other", 2: "mscorlib"},
                             names={0: ("System", "Exception"), 1: ("System.IO", "IOException"),
                                    2: ("System", "ApplicationException")})
    assert catch_type(layout, "object") == catch_type(layout, 0) == "System.Exception"
    assert catch_type(layout, 1) is None
    assert catch_type(layout, 2) is None


def test_value_receiver_catch_retains_the_gap(monkeypatch):
    from grea.recovery.code.arm64 import scalar_eh

    elf = SimpleNamespace(exception_tables={0x1000: 1})
    lower = SimpleNamespace(layout=SimpleNamespace(elf=elf, is_ref=lambda _: False), static=False, owner=1,
                            code=[(0x1000, "bl", "#0x2000"), (0x1004, "cmp", "w1, #1")],
                            pc={0x1000: 0, 0x1004: 1}, _protected_sites=[(0x1000, 0x1004, 0x1004, 3)])
    monkeypatch.setattr(scalar_eh, "wrapper_type", lambda *_: 0x3000)
    monkeypatch.setattr(scalar_eh, "catch_return", lambda *_: {"kind": "catch-return"})
    with pytest.raises(Gap, match="reference or static receiver"):
        scalar_eh.call_supported(lower, 0)


@pytest.mark.parametrize("saved", [False, True])
def test_shared_cleanup_needs_bound_context_and_exact_void_ret(saved):
    from grea.recovery.code.arm64.scalar_cleanup import shared_cleanup

    method = dict(flags=0, parameterCount=0, returnTypeIndex="void")
    elf = SimpleNamespace(extents={0x2000: (0, 4)}, exception_tables={}, data=bytes.fromhex("c0035fd6"))
    index = SimpleNamespace(relocated_slot=lambda got: (0x3100, 6, 4) if got == 0x3010 else None,
                            direct_slot=lambda address: (address, 6, 4))
    registration = SimpleNamespace(generic_call=lambda spec, target: (method, (), ()))
    lower = SimpleNamespace(layout=SimpleNamespace(elf=elf, globals=index, kind=lambda i: i,
                                                  signature_registration=registration))
    prefix = [("mov", "x20, x0"), ("cmp", "w1, #1"), ("b.ne", "#0x1100"), ("mov", "x0, x20"),
              ("bl", "#0x4000"), ("ldr", "x19, [x0]"), ("bl", "#0x4010")]
    args = ([("ldr", "x1, [x21]"), ("add", "x0, sp, #8")] if saved else
            [("adrp", "x8, #0x3000"), ("ldr", "x8, [x8, #0x10]"), ("mov", "x0, sp"), ("ldr", "x1, [x8]")])
    ops = prefix + args + [("bl", "#0x2000"), ("cbz", "x19, #0x1000")]
    regs = {"g21": SimpleNamespace(kind="method-spec", method_spec=(4, 0x3100), address=0x3100)}
    _, register, proof = shared_cleanup(lower, ops, regs)
    assert register == "x19" and proof["cleanupSpec"] == 4 and proof["cleanupTarget"] == 0x2000
    if saved:
        via_fp = [*prefix, ("ldr", "x1, [x29]"), *ops[len(prefix)+1:]]
        selected = [("mov", "x8, x1"), prefix[0], ("cmp", "w8, #1"), *via_fp[2:]]
        assert shared_cleanup(lower, selected, {"g29": regs["g21"]})[2]["cleanupRegister"] == 29
        assert shared_cleanup(lower, selected, regs) is None
        selected[0], selected[2] = ("mov", "x29, x1"), ("cmp", "w29, #1")
        assert shared_cleanup(lower, selected, {"g29": regs["g21"]}) is None
        copied = [("mov", "x21, x19"), *ops]
        branch, _, evidence = shared_cleanup(lower, copied, {"g19": regs["g21"]})
        assert branch == 11 and evidence["cleanupRegister"] == 19 and evidence["beginOffset"] == 20
        assert shared_cleanup(lower, copied, regs) is None
        assert shared_cleanup(lower, [ops[1], ops[0], *ops[2:]], regs)
        assert shared_cleanup(lower, ops, {}) is None
        regs["g21"].address = None
        assert shared_cleanup(lower, ops, regs) is None
        regs["g21"].address = 0x3100
    else:
        assert shared_cleanup(lower, prefix + [*args[:3], ("ldr", "x1, [x9]")] + ops[-2:], regs) is None
    method["returnTypeIndex"] = "int"
    assert shared_cleanup(lower, ops, regs) is None
    method["returnTypeIndex"] = "void"
    elf.data = bytes.fromhex("1f2003d5")
    assert shared_cleanup(lower, ops, regs) is None


def test_catch_filter_requires_the_registered_base_chain():
    from grea.recovery.code.arm64.scalar_eh import catch_type

    layout = SimpleNamespace(kind=lambda i: "object" if i == 3 else i, is_ref=lambda _: True, assembly=["mscorlib"] * 3,
                             types=[dict(flags=0, parentTypeIndex=p) for p in (1, 2, 3)],
                             names=[("System.IO", "IOException"), ("System", "SystemException"), ("System", "Exception")])
    assert catch_type(layout, 0) == "System.IO.IOException"
    layout.assembly[1] = "Other"
    assert catch_type(layout, 0) is None
    layout.types[0]["parentTypeIndex"] = 2
    assert catch_type(layout, 0) is None


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("pair", ["both", "second"])
def test_catch_scope_matches_only_the_protected_calls(tmp_path, monkeypatch, pair):
    request, pin = catch_fixture(tmp_path, monkeypatch, pair=pair)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = ledger(run)[0]
    first, second = row["callBindings"]
    assert ("exceptionHandler" in first) == (pair == "both")
    assert ("shared-catch-region" in row["features"]) == (pair == "both")
    assert (run / row["source"]).read_text().count("catch (global::System.IO.IOException)") == 1
    assert second["exceptionHandler"]["statement"] == "return -1;"
    ok = {"return": "789"}
    caught = {"exception": "IOException"}
    miss = {"exception": "InvalidOperationException"}
    steps = [dict(method=0, args=["1"], boundaryOutcomes={"MethodDef_1": outcomes})
             for outcomes in ([ok, ok], [caught], [ok, caught], [ok, miss])]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [row["result"] for row in trace] == ["789", "ffffffff" if pair == "both" else None, "ffffffff", None]
    assert trace[1].get("exception") == (None if pair == "both" else "IOException")
    assert trace[3]["exception"] == "InvalidOperationException"
    assert [len(row["boundary"]) for row in trace] == [2, 1, 2, 2]


@pytest.mark.parametrize("retry", ["corrupt", "volatile"])
def test_catch_body_rejects_clobbered_payload_and_volatile_input(tmp_path, monkeypatch, retry):
    request, pin = catch_fixture(tmp_path, monkeypatch, retry=retry)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    assert ledger(run)[0]["status"] == "unsupported"


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("retry", [True, "payload"])
def test_matching_catch_calls_once_then_rethrows_unless_second_call_throws(tmp_path, monkeypatch, retry):
    request, pin = catch_fixture(tmp_path, monkeypatch, retry=retry)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = ledger(run)[0]
    assert row["status"] == "generated", row
    assert row["callBindings"][0]["exceptionHandler"]["rethrowPc"] == 0x43bc
    ok, caught, miss = {"return": "123"}, {"exception": "IOException"}, {"exception": "SecurityException"}
    steps = [dict(method=0, args=["1"], boundaryOutcomes={"MethodDef_1": outcomes})
             for outcomes in ([ok], [miss], [caught, ok], [caught, miss])]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [r.get("exception") for r in trace] == [None, "SecurityException", "IOException", "SecurityException"]
    assert [len(r["boundary"]) for r in trace] == [1, 1, 2, 2]
    expected = "exception:1:IOException" if retry == "payload" else "7"
    assert all(row["boundary"][1]["args"] == [expected] for row in trace[2:])


def test_finally_rejects_changes_to_the_exceptional_field_offset(tmp_path, monkeypatch):
    request, pin = catch_fixture(tmp_path, monkeypatch, reset="different")
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    assert ledger(run)[0]["status"] == "unsupported"


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_finally_resets_after_each_boundary_write_even_when_throwing(tmp_path, monkeypatch):
    request, pin = catch_fixture(tmp_path, monkeypatch, reset=True)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = ledger(run)[0]
    assert row["status"] == "generated", row
    assert "finally" in (run / row["source"]).read_text()
    write = dict(writes=[dict(object="obj", field="0", value="55")])
    steps = [dict(method=0, args=["1"], receiver="obj", boundaryOutcomes={"MethodDef_1": [write | outcome]})
             for outcome in ({"return": "123"}, {"exception": "IOException"}, {"exception": "SecurityException"})]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={"obj": dict(typeIndex=0, fields={"0": "1"})}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [r.get("exception") for r in trace] == [None, "IOException", "SecurityException"]
    for row in trace:
        assert row["objects"]["obj"]["0"] == "0"
        assert [item["callee"] for item in row["boundary"]] == ["MethodDef_1", "Finally"]


@pytest.mark.parametrize("multi", ["split", "lost"])
def test_multiple_filters_reject_unproven_exit(tmp_path, monkeypatch, multi):
    request, pin = catch_fixture(tmp_path, monkeypatch, multi=multi)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    assert ledger(run)[0]["status"] == "unsupported"


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("multi", [True, "rethrow"])
def test_multiple_filters_short_circuit_or_propagate(tmp_path, monkeypatch, multi):
    request, pin = catch_fixture(tmp_path, monkeypatch, multi=multi)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = ledger(run)[0]
    assert row["status"] == "generated", row
    filters = row["callBindings"][0]["exceptionHandler"]["filters"]
    assert [f["typeSlot"] for f in filters] == [0x6510, 0x6518]
    steps = [dict(method=0, args=["1"], boundaryOutcomes={"MethodDef_1": [{"exception": kind}]})
             for kind in ("IOException", "UnauthorizedAccessException", "SecurityException")]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [r["result"] for r in trace] == [None if multi == "rethrow" else "ffffffff", "ffffffff", None]
    if multi == "rethrow":
        assert trace[0]["exception"] == "IOException"
    assert trace[-1]["exception"] == "SecurityException"


def test_monitor_requires_one_flag_one_receiver_and_registered_exit(monkeypatch):
    from grea.recovery.code.arm64 import scalar_finally, scalar_eh
    from grea.recovery.code.arm64.layout import ByReference

    instructions = [
        "sub sp, sp, #0x30", "stp x21, x20, [sp, #0x10]", "stp x19, x30, [sp, #0x20]",
        "mov x19, x0", "strb wzr, [sp, #0xc]", "add x1, sp, #0xc", "mov x2, xzr", "bl #0x2000",
        "mov x0, x19", "bl #0x2100", "mov x20, xzr", "ldrb w8, [sp, #0xc]", "cbz w8, #0x1040",
        "mov x0, x19", "mov x1, xzr", "bl #0x2200", "cbnz x20, #0x1054",
        "ldp x19, x30, [sp, #0x20]", "ldp x21, x20, [sp, #0x10]", "add sp, sp, #0x30", "ret",
        "mov x0, x20", "bl #0x2300", "cmp w1, #1", "mov x21, x0", "b.ne #0x107c", "mov x0, x21",
        "bl #0x3000", "ldr x20, [x0]", "bl #0x3010", "b #0x102c", "nop",
    ]
    code = [(0x1000 + 4*i, text.partition(" ")[0], text.partition(" ")[2]) for i, text in enumerate(instructions)]
    site = (0x101c, 0x1028, 0x105c, 3)
    params = {"Enter": ["object", ByReference("bool", "ref")], "Exit": ["object"]}
    layout = SimpleNamespace(assembly=["mscorlib"], names=[("System.Threading", "Monitor")], elf=object(),
                             signature_kind=lambda k: k, parameters=lambda m, _: [(k, "") for k in params[m["name"]]])
    targets = {address: dict(name=name, flags=16, declaringType=0, returnTypeIndex="void")
               for address, name in [(0x2000, "Enter"), (0x2200, "Exit")]}
    lower = SimpleNamespace(code=code, pc={v[0]: i for i, v in enumerate(code)}, targets=targets,
                            _protected_sites=[site], layout=layout)
    monkeypatch.setattr(scalar_eh, "unprotected", lambda *args: args[-1] in (0x103c, 0x1058))
    monkeypatch.setattr(scalar_eh, "managed_rethrow_wrapper", lambda _, addr, *args, **kw: addr == 0x2300)
    monkeypatch.setattr(scalar_eh, "plt_name", lambda _, decoder, addr: {
        0x3000: "__cxa_begin_catch", 0x3010: "__cxa_end_catch"}.get(addr))
    for pos in (7, 9):
        proof = scalar_finally.monitor_region(lower, pos, site, 0x4008)
        assert proof["cleanups"] == [0x102c] and proof["rethrowPc"] == 0x1058
    alternate = code.copy()
    for at, op, text in [(0, "str", "x22, [sp, #-0x30]!"), (19, "ldr", "x22, [sp], #0x30")]:
        alternate[at] = code[at][0], op, text
    lower.code = alternate
    assert scalar_finally.monitor_region(lower, 7, site, 0x4008)
    alternate[19] = code[19]
    assert scalar_finally.monitor_region(lower, 7, site, 0x4008) is None
    lower.code = code
    for index, operands in [(8, "x19, x0"), (11, "w8, [sp, #0xd]"), (13, "x0, x21"),
                            (16, "x19, #0x1054"), (21, "x0, x21"), (30, "#0x1030")]:
        old = code[index]
        code[index] = (*old[:2], operands)
        assert scalar_finally.monitor_region(lower, 7, site, 0x4008) is None
        code[index] = old
    params["Enter"][1] = ByReference("int", "ref")
    assert scalar_finally.monitor_region(lower, 7, site, 0x4008) is None


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_terminal_throw_uses_same_filtered_exit_as_returning_call(tmp_path, monkeypatch):
    request, pin = catch_fixture(tmp_path, monkeypatch, pair="terminal", multi=True)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = ledger(run)[0]
    assert row["status"] == "generated", row
    assert row["callBindings"][1]["exceptionHandler"]["runtimeThrow"] == "NullReferenceException"
    steps = [dict(method=0, args=["1"], boundaryOutcomes={"MethodDef_1": [outcome]}) for outcome in (
        {"return": "42"}, {"exception": "IOException"}, {"exception": "SecurityException"})]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [r["result"] for r in trace] == ["ffffffff", "ffffffff", None]
    assert trace[2]["exception"] == "SecurityException"


@pytest.mark.parametrize("shared", ["alias", "wrong-reload"])
def test_shared_cleanup_rejects_saved_slot_overlap_or_wrong_reload(tmp_path, monkeypatch, shared):
    request, pin = catch_fixture(tmp_path, monkeypatch, shared=shared)
    recover(request, pin, tmp_path / "run", closure="open")
    assert ledger(tmp_path / "run")[0]["status"] == "unsupported"
