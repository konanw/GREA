"""Only proven startup constructors can supply unguarded static reads."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64 import eager_statics
from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.behavior_cases import Cases
from grea.recovery.code.arm64.image import Image
from grea.recovery.code.arm64.layout import Gap, Layout
from grea.recovery.io import sha

from .test_android_pipeline import elf_fixture, metadata_fixture
from .test_static_storage import install_body, recover_fixture


def fixture(monkeypatch, change=None):
    raw = bytearray(elf_fixture())
    meta = bytearray(metadata_fixture().replace(b"Identity", b".cctor\0\0"))
    methods, = struct.unpack_from("<I", meta, 8 + 5 * 8)
    types, = struct.unpack_from("<I", meta, 8 + 19 * 8)
    struct.pack_into("<i", meta, types + 8, 2)
    struct.pack_into("<I", meta, types + 80, 9)
    struct.pack_into("<4H", meta, methods + 24, 16, 0, 0, 0)
    struct.pack_into("<4H", meta, methods + 56, 0x1811, 0, 0, 0)
    struct.pack_into("<QQ", raw, 0x2230, 3, 0x6460)
    struct.pack_into("<3Q", raw, 0x2460, 0x6410, 0x6420, 0x6440)
    struct.pack_into("<QI", raw, 0x2410, 0, 0x80030)
    struct.pack_into("<QI", raw, 0x2420, 0, 0x10000)
    struct.pack_into("<QI", raw, 0x2440, 0, 0x80110000)
    struct.pack_into("<I", raw, 0x2370, 0)
    struct.pack_into("<I", raw, 0x2438, 4)
    struct.pack_into("<Q", raw, 0x2500, 0x20000005)
    # One class slot. The consumer and the .cctor publish it via distinct guards.
    head = (0xa9bf7bf3, 0xd0000013, 0x39542268, 0x370000c8, 0xd0000000, 0x91140000,
            0x9400003a, 0x52800028, 0x39142268, 0xf9428260, 0xf9405c08)
    tail = (0xa8c17bf3, 0xd65f03c0)
    install_body(raw, (*head, 0xb9400100, *tail))
    ctor = (*head[:2], 0x39542668, *head[3:6], 0x9400001a, head[7], 0x39142668,
            *head[9:], 0x52800549, 0xb9000109, *tail)
    struct.pack_into(f"<{len(ctor)}I", raw, 0x1180, *ctor)
    struct.pack_into("<I", raw, 0x2731, 4*len(ctor))
    if change == "mutable":
        struct.pack_into("<I", raw, 0x2418, 0x80010)
    if change == "callback":
        struct.pack_into("<I", raw, 0x11ac, 0x94000015)
    if change == "partial":
        struct.pack_into("<I", raw, 0x11b0, 0x39000109)
    # The one-type ELF has no exported runtime or external registration tree.
    monkeypatch.setattr(eager_statics, "startup", lambda runtime: None if change == "missing" else 0x4300)
    monkeypatch.setattr(eager_statics, "registrations", lambda layout: (0x6600, [0]))
    return raw, meta


@pytest.mark.parametrize("change", ["missing", "mutable", "callback", "partial"])
def test_eager_requires_walk_and_isolated_complete_writes(tmp_path, monkeypatch, change):
    _, _, _, row = recover_fixture(tmp_path, monkeypatch, *fixture(monkeypatch, change))
    assert row["reason"] == "static field requires managed class initialization"


def test_eager_rebinds_the_registered_body(tmp_path, monkeypatch):
    raw, meta = fixture(monkeypatch)
    _, _, run, row = recover_fixture(tmp_path, monkeypatch, raw, meta)
    assert row["status"] == "generated", row
    assert row["eagerInitializers"][0]["methodIndex"] == 1
    assert "ModuleInitializer" in (run / row["source"]).read_text()
    cases = Cases(Layout(bytes(meta), Image(bytes(raw)), 0x6100, 0x6200), run / "methods.jsonl",
                  "GreaRecovered.Arm64")
    cases.rows[0]["eagerInitializers"][0]["rva"] += 4
    with pytest.raises(Gap, match="registered startup walk"):
        cases.explicit(dict(schemaVersion=1, sequences=[dict(objects={}, typedHeap=True,
                                                            steps=[dict(method=0, args=[])])]))


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_eager_stores_precede_each_sequence(tmp_path, monkeypatch):
    request, pin, run, row = recover_fixture(tmp_path, monkeypatch, *fixture(monkeypatch))
    assert row["status"] == "generated", row
    suite = tmp_path / "suite.json"
    seq = dict(objects={}, typedHeap=True, steps=[dict(method=0, args=[])] * 2)
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[seq, seq])))
    result = verify(request, pin, run, tmp_path / "diff", suite=suite,
                    expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = list(map(json.loads, (tmp_path / "diff/arm64.jsonl").read_text().splitlines()))
    assert [step["result"] for step in trace] == ["2a"] * 4
    assert all(step["statics"]["GreaRecovered.Arm64.Counter_T0"]["0"] == "2a" for step in trace)


def test_startup_requires_walk_on_every_cold_success(monkeypatch):
    from types import SimpleNamespace
    from grea.recovery.code.arm64.image import RuntimeFunctions

    api = (("stp", "x19, x30, [sp, #-0x10]!"), ("adrp", "x1, #0x5000"), ("mov", "x19, x0"),
           ("add", "x1, x1, #8"), ("mov", "w0, #6"), ("bl", "#0x9000"), ("mov", "x0, x19"),
           ("bl", "#0x1000"), ("and", "w0, w0, #1"), ("ldp", "x19, x30, [sp], #0x10"), ("ret", ""))
    code = [("nop", "")] * 80
    code[43:50] = [("ldr", "w9, [x20, #4]"), ("str", "w8, [x22, #8]"), ("add", "w8, w9, #1"),
                   ("cmp", "w9, #0"), ("str", "w8, [x20, #4]"), ("b.le", "#0x10e8"), ("mov", "w19, #1")]
    code[52], code[57] = ("mov", "w0, w19"), ("ret", "")
    code[58:66] = [("cbz", "x0, #0x10ec"), ("bl", "#0x2000"), ("bl", "#0x3000"), ("ldrb", "w8, [sp]"),
                   ("tbz", "w8, #0, #0x10c4"), ("ldr", "x0, [sp, #8]"), ("bl", "#0x4000"), ("b", "#0x10c4")]
    runtime = SimpleNamespace(api=lambda name: 0x800, destination=RuntimeFunctions.destination,
                              instructions=lambda addr, *args: api if addr == 0x800 else tuple(code))
    monkeypatch.setattr(eager_statics, "startup_walk", lambda _, target: target == 0x2000)
    assert eager_statics.startup(runtime) == 0x2000
    code[58] = ("cbz", "x0, #0x10f0")
    assert eager_statics.startup(runtime) is None


def test_module_list_is_unique_terminated_and_bound_to_its_image(monkeypatch):
    from types import SimpleNamespace

    data = bytearray(64)
    struct.pack_into("<3I", data, 16, 1, 2, 0)
    elf = SimpleNamespace(data=data, relocations={}, pointer=lambda addr: 16, readonly_pointer=lambda addr: True,
                          offset=lambda addr, count: addr)
    layout = SimpleNamespace(elf=elf, module_addresses={"A": 0x100}, module={1: "A", 2: "A"}, bits=[0, 8, 8],
                             types=[dict(genericContainerIndex=-1)] * 3)
    monkeypatch.setattr(eager_statics, "class_initializer", lambda layout, owner: True)
    assert eager_statics.registrations(layout) == (16, [1, 2])
    layout.module[2] = "B"
    assert not eager_statics.registrations(layout)
    layout.module[2] = "A"
    elf.relocations[24] = None
    assert not eager_statics.registrations(layout)
    elf.relocations.clear()
    struct.pack_into("<I", data, 24, 1)
    assert not eager_statics.registrations(layout)


def test_ordered_startup_emits_one_dispatcher_and_rejects_missing_dependencies():
    from collections import defaultdict
    from types import SimpleNamespace
    from grea.recovery.code.arm64.behavior_allocations import HeapCases
    from grea.recovery.code.arm64.startup_storage import emit_startup

    first = dict(typeIndex=7, ordinal=0, methodIndex=2, dependencyOnly=True)
    last = dict(typeIndex=1, ordinal=3, methodIndex=5, predecessors=[7])
    entries = {e["typeIndex"]: eager_statics.Initializer(e, ["return;"], set(), set()) for e in [first, last]}
    layout = SimpleNamespace(globals=SimpleNamespace(eager_initializers=entries), type_name=lambda t: f"T{t}")
    methods = defaultdict(list)
    emit_startup(layout, {1, 7}, methods, set(), set(), set())
    assert sum("ModuleInitializer" in sig for group in methods.values() for sig, _, _ in group) == 1
    assert methods[7][-1][1] == ["T7.GreaEagerInit();", "T1.GreaEagerInit();"]
    for partial in ([first], [last]):
        heap = HeapCases(SimpleNamespace(layout=layout, rows={0: dict(typeIndex=1, eagerInitializers=partial)}), [])
        with pytest.raises(Gap, match="dependency evidence"):
            heap.add(0)


def test_startup_conditional_location_is_read_only_and_same_class():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.lowering import ManagedAddress, Value
    from grea.recovery.code.arm64.scalar_addressing import RebasedAddress
    from grea.recovery.code.arm64.startup_storage import StartupLowerer

    lower = object.__new__(StartupLowerer)
    lower.layout = SimpleNamespace(type_name=lambda t: "T")
    lower.predecessors = {3}
    lower.locals, lower.local_prefix, lower.features = 0, "v", set()
    lower.global_memory = SimpleNamespace(
        checked_field=lambda s, i, init, read: (SimpleNamespace(owner=3, name=f"f{i}", kind="float", offset=i), None, False),
        record_static_field=lambda *args: None)
    base = Value("static-storage", "", 64, address=3, literal_slot=8)
    other = Value("static-storage", "", 64, address=3, literal_slot=16)
    yes = Value(RebasedAddress(base, 4), "", 64)
    lines = []
    frame = SimpleNamespace(initialized=set())
    assert lower.select_static(yes, other, "test", frame, lines) is None
    assert lower.select_static(yes, base, "test", frame, lines).kind == ManagedAddress("float", "in")
    assert lines == ["ref readonly float v1 = ref (test ? ref T.@f4 : ref T.@f0);"]
    with pytest.raises(Gap, match="conditional field"):
        lower.select_static(Value(RebasedAddress(base, 2), "", 64), base, "test", frame, lines)


def atomic_fixture(monkeypatch, change=None):
    raw, meta = fixture(monkeypatch)
    struct.pack_into("<I", raw, 0x2418, 0xc0030)
    struct.pack_into("<I", raw, 0x112c, 0xbd400100)  # LDR S0,[X8]
    # CompareExchange(ref field, 1.0f, 0.0f) against zero-initialized storage.
    tail = (0xaa0803e0, 0x1e2e1000, 0x1e2703e1, 0x94000092, 0xa8c17bf3, 0xd65f03c0)
    struct.pack_into("<6I", raw, 0x11ac, *tail)
    struct.pack_into("<I", raw, 0x2731, 17 * 4)
    leaf = (0x1e260029, 0x1e26000a, 0x885ffc08, 0x6b09011f, 0x54000081, 0x880bfc0a,
            0x35ffff8b, 0x14000002, 0xd5033f5f, 0xd5033bbf, 0x1e270100, 0xd65f03c0)
    struct.pack_into("<12I", raw, 0x1400, *leaf)
    original = Image.__init__

    def with_leaf(self, data):
        original(self, data)
        self.extents[0x4400] = (0x1400, 48)

    monkeypatch.setattr(Image, "__init__", with_leaf)
    if change == "retry":
        struct.pack_into("<I", raw, 0x1418, 0x35ffffab)
    if change == "barrier":
        struct.pack_into("<I", raw, 0x1424, 0xd503201f)
    if change == "kind":
        struct.pack_into("<I", raw, 0x2418, 0x80030)
    return raw, meta


@pytest.mark.parametrize("change", [None, "retry", "barrier", "kind"])
def test_startup_atomic_requires_a_complete_leaf_and_float_field(tmp_path, monkeypatch, change):
    _, _, run, row = recover_fixture(tmp_path, monkeypatch, *atomic_fixture(monkeypatch, change))
    if change:
        assert row["reason"] == "static field requires managed class initialization"
    else:
        assert row["status"] == "generated", row
        assert "Interlocked.CompareExchange(ref " in (run / row["source"]).read_text()


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_atomic_startup_matches_native_float_bits(tmp_path, monkeypatch):
    request, pin, run, row = recover_fixture(tmp_path, monkeypatch, *atomic_fixture(monkeypatch))
    assert row["status"] == "generated", row
    suite = tmp_path / "suite.json"
    seq = dict(objects={}, typedHeap=True, steps=[dict(method=0, args=[])])
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[seq, seq])))
    result = verify(request, pin, run, tmp_path / "diff", suite=suite,
                    expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = list(map(json.loads, (tmp_path / "diff/arm64.jsonl").read_text().splitlines()))
    assert [step["result"] for step in trace] == ["3f800000"] * 2
