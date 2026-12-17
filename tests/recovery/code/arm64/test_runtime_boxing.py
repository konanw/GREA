"""Typed scalar copies preserve the boxed type, not the address of the spill."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.global_lowering import RuntimeMetadata
from grea.recovery.code.arm64.image import RuntimeFunctions
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.io import sha

from .test_android_pipeline import elf_fixture, metadata_fixture
from .test_global_memory import EPILOGUE, LOAD_SLOT, PROLOGUE, Fixture, lift
from .test_open_boundary import ledger, ledger_like


class NativeZero(Fixture):
    def __init__(self):
        super().__init__(1)
        self.types[0]["byvalTypeIndex"] = 0
        self.bits[0], self.assembly[0], self.names[0] = 1, "mscorlib", ("System", "IntPtr")
        self.fields[0]["name"] = "Zero"
        self.attrs = 0x80180036
        struct.pack_into("<I", self.elf.data, 0x3328, 8)

    def kind(self, index):
        return "nint" if index in (0, 1) else index

    def descriptor(self, index):
        return 0, self.attrs if index else 0x80180000


@pytest.mark.parametrize("change", [None, "mutable", "name", "store", "width"])
def test_native_zero_requires_exact_readonly_slot(change):
    layout = NativeZero()
    if change == "mutable":
        layout.attrs ^= 0x20
    if change == "name":
        layout.fields[0]["name"] = "Other"
    load = {"store": "str xzr, [x8]", "width": "ldr w0, [x8]"}.get(change, "ldr x0, [x8]")
    code = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", load, *EPILOGUE]
    if change:
        with pytest.raises(Gap, match="native integer"):
            lift(layout, code, "nint")
    else:
        _, body = lift(layout, code, "nint")
        assert body == ["return global::System.IntPtr.Zero;"]


def box_request(tmp_path, monkeypatch, change=None):
    binary = bytearray(elf_fixture())
    # Spill the input, resolve the canonical class, box, overwrite the
    # spill, then return the same heap reference.
    code = [0xa9be7bf3, 0xb9001fe0, 0xd0000000, 0x91140000, 0x9400003c,
            0x910073e1, 0x9400007a, 0xb9001fff, 0xa8c27bf3, 0xd65f03c0]
    if change == "partial":
        code[1] = 0x79003be0
    if change == "stale":
        code[6:7] = [0xd10043ff, 0x910043ff, 0x94000078]
    if change == "joined":
        # Odd and even inputs reach the same box call from different slots.
        code = [0xa9be7bf3, 0x2a0003f3, 0xd0000000, 0x91140000, 0x9400003c, 0x36000093,
                0xb9001ff3, 0x910073e1, 0x14000003, 0xb9001bf3, 0x910063e1, 0x94000075,
                0xa8c27bf3, 0xd65f03c0]
    struct.pack_into(f"<{len(code)}I", binary, 0x1100, *code)
    struct.pack_into("<I", binary, 0x2720, len(code) * 4)
    struct.pack_into("<i", binary, 0x272d, 0x4180 - 0x672d)
    struct.pack_into("<i", binary, 0x2814, 0x4180 - 0x6800)
    struct.pack_into("<Q", binary, 0x2388, 0x4180)
    struct.pack_into("<I", binary, 0x1180, 0xd65f03c0)
    struct.pack_into("<QI", binary, 0x2410, 0, 0x80080000)
    struct.pack_into("<QI", binary, 0x2420, 0, 0x1c0000)
    struct.pack_into("<I", binary, 0x2430, 24 if change == "padding" else 20)
    struct.pack_into("<Q", binary, 0x2500, 0x20000001)
    binary[0x2400:0x240d] = b"mscorlib.dll\0"
    request = tmp_path / "request.json"
    raw = bytearray(metadata_fixture())
    start, size = struct.unpack_from("<II", raw, 8 + 2 * 8)
    extra = b"Int32\0System\0mscorlib.dll\0mscorlib\0.cctor\0"
    struct.pack_into("<II", raw, 8 + 2 * 8, len(raw), size + len(extra))
    raw.extend(raw[start:start + size] + extra)
    methods, types, images, assemblies = (struct.unpack_from("<I", raw, 8 + i * 8)[0] for i in (5, 19, 20, 21))
    struct.pack_into("<i", raw, methods + 8, 1)
    struct.pack_into("<H", raw, methods + 24, 16)
    if change in ("struct", "struct-padding", "struct-ref"):
        # Separate the nominal value descriptor from the primitive input.
        raw[-len(extra):] = extra.replace(b"Int32", b"Meter")
        struct.pack_into("<Q", binary, 0x2230, 3)
        struct.pack_into("<Q", binary, 0x2350, 0x6470)
        struct.pack_into("<Q", binary, 0x2258, 0x6490)
        struct.pack_into("<Q", binary, 0x2490, 0x6370)
        struct.pack_into("<QI", binary, 0x2410, 0, 0x80110000)
        struct.pack_into("<QI", binary, 0x2470, 0, 0x80080000)
        struct.pack_into("<I", binary, 0x2430, 20 if change == "struct" else 24)
        params, fields = (struct.unpack_from("<I", raw, 8 + i * 8)[0] for i in (10, 11))
        struct.pack_into("<i", raw, params + 8, 2)
        struct.pack_into("<i", raw, fields + 4, 1 if change == "struct-ref" else 2)
    if change == "initializer":
        struct.pack_into("<I", raw, methods + 32, size + extra.index(b".cctor"))
    struct.pack_into("<II", raw, types, size, size + 6)
    struct.pack_into("<I", raw, types + 80, 1)
    struct.pack_into("<I", raw, images, size + 13)
    struct.pack_into("<I", raw, assemblies + 16, size + 26)
    spec = dict(schemaVersion=1, codeRegistration=0x6100, metadataRegistration=0x6200, methodIndices=[0])
    for key, data in (("binary", binary), ("metadata", raw)):
        (tmp_path / key).write_bytes(data)
        spec[key] = dict(path=key, sha256=sha(data))
    request.write_text(json.dumps(spec))
    monkeypatch.setattr(RuntimeMetadata, "entry", lambda self, address: {1} if address == 0x4200 else set())
    monkeypatch.setattr(RuntimeFunctions, "role", lambda self, address: "box" if address == 0x4300 else None)
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("change", [None, "partial", "stale", "padding", "initializer", "struct-padding", "struct-ref"])
def test_box_requires_exact_payload_and_live_private_slot(tmp_path, monkeypatch, change):
    request, pin = box_request(tmp_path, monkeypatch, change)
    run = tmp_path / "run"
    recover(request, pin, run)
    row, = ledger(run)
    if change:
        assert row["status"] == "unsupported"
        assert any(k in row["reason"] for k in ("box", "padded", "initialization")), row
    else:
        assert "scalar-box" in row.get("features", ()), row
        assert row["callBindings"][-1]["payload"] == "int"
        assert "object v1 = (object)(@delta);" in (run / row["source"]).read_text()


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("change", [None, "struct", "joined"])
def test_returned_box_outlives_overwritten_spill(tmp_path, monkeypatch, change):
    request, pin = box_request(tmp_path, monkeypatch, change)
    run, out, suite = tmp_path / "run", tmp_path / "diff", tmp_path / "suite.json"
    recover(request, pin, run)
    row, = ledger(run)
    if change == "joined":
        assert {call["stackOffset"] for call in row["callBindings"] if call.get("runtime") == "box"} == {24, 28}, row
    elif change:
        assert row.get("callBindings", [{}])[-1].get("boxField") == 0, row
    values = ["0", "80000000", "ffffffff"]
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={}, typedHeap=True, steps=[dict(method=0, args=[bits]) for bits in values])])))
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    assert [row["result"] for row in ledger_like(out / "arm64.jsonl")] == [
        dict(id=0, type="GreaRecovered.Arm64.Meter_T0" if change == "struct" else "int", payload=bits) for bits in values]


def test_primitive_class_guard_keeps_registered_initializer(monkeypatch):
    from grea.recovery.code.arm64 import runtime_class_init
    from grea.recovery.code.arm64.runtime_boxing import initialization_kind, scalar_class
    from .test_runtime_allocations import initializer_fixture, lift
    from .test_methods import definition

    layout, ctor = initializer_fixture()
    layout.types[0]["byvalTypeIndex"] = 0
    layout.bits[0], layout.names[0], layout.assembly[0] = 1, ("System", "Char"), "mscorlib"
    layout.kind = layout.signature_kind = lambda i: "char" if i == 0 else i
    layout.descriptor = lambda i: (0, 0x80030000)
    layout.method_address = lambda method: 0x1500
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, address: address == 0x1400)
    code = [*PROLOGUE, *LOAD_SLOT, "ldr w8, [x0, #0xe0]", "cbnz w8, #0x103c",
            "bl #0x1400", "mov w0, #1", *EPILOGUE]
    lower, lines = lift(layout, code, definition(inputs=()))
    assert lines[0] == "Example_T0.GreaClassInit.Run();"
    assert lower.class_inits == {0} and lower.call_bindings[-1]["initializer"] == ctor["index"]
    assert initialization_kind(layout, 0) == 0
    with pytest.raises(Gap, match="initialization"):
        scalar_class(layout, 0)
    with pytest.raises(Gap, match="initialization"):
        lift(layout, [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", *EPILOGUE], definition(inputs=()))
    layout.names[0] = ("System", "Boolean")
    with pytest.raises(Gap, match="primitive class"):
        initialization_kind(layout, 0)
