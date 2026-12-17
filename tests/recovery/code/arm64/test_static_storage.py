"""Check static storage identity through registration, lowering and both heaps."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.behavior_cases import Cases
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.global_lowering import RuntimeMetadata
from grea.recovery.code.arm64.image import Image
from grea.recovery.code.arm64.layout import Gap, Layout
from grea.recovery.io import sha

from .test_android_pipeline import elf_fixture, make_run, metadata_fixture


def install_body(raw, code):
    # Move the second method and its unwind entry past the new first body.
    struct.pack_into(f"<{len(code)}I", raw, 0x1100, *code)
    struct.pack_into("<I", raw, 0x2720, len(code) * 4)
    struct.pack_into("<Q", raw, 0x2388, 0x4180)
    struct.pack_into("<i", raw, 0x272d, 0x4180 - 0x672d)
    struct.pack_into("<i", raw, 0x2814, 0x4180 - 0x6800)
    struct.pack_into("<I", raw, 0x1180, 0xd65f03c0)


def closed_pair():
    raw = bytearray(elf_fixture())
    meta = bytearray(metadata_fixture())

    def table(index, data):
        struct.pack_into("<II", meta, 8 + 8 * index, len(meta), len(data))
        meta.extend(data)

    def start(index):
        return struct.unpack_from("<I", meta, 8 + 8 * index)[0]

    # Counter.Add() stores this in Cell<Counter>, clears Cell<object>,
    # and reads the first cell again. Both use the same open FieldDef.
    strings = meta[start(2):start(5)]
    table(2, strings + b"Cell`1\0T\0")
    table(12, struct.pack("<IIHHHH", 0, len(strings) + 7, 0, 0, 0, 0))
    table(14, struct.pack("<4i", 1, 1, 0, 0))
    struct.pack_into("<i", meta, start(5) + 8, 2)
    struct.pack_into("<H", meta, start(5) + 30, 0)
    struct.pack_into("<i", meta, start(11) + 4, 4)
    struct.pack_into("<i", meta, start(19) + 8, 2)
    struct.pack_into("<H", meta, start(19) + 68, 0)
    table(19, meta[start(19):start(19)+88] + struct.pack(
        "<IIiiiiiIiiiiiiiiHHHHHHHHII", len(strings), 0, 3, -1, -1, -1, 0, 0,
        0, 2, -1, -1, -1, -1, -1, -1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0x02000002))
    struct.pack_into("<I", meta, start(20) + 12, 2)
    struct.pack_into("<QQ", raw, 0x2230, 8, 0x6460)
    struct.pack_into("<8Q", raw, 0x2460, 0x6410, 0x6420, 0x64a0, 0x64b0, 0x64c0, 0x64d0, 0x64e0, 0x64f0)
    for i, (datum, flags) in enumerate(((0, 0x120000), (1, 0x120000), (0, 0x130010),
                                        (0, 0x1c0000), (0x6540, 0x150000), (0x6580, 0x150000))):
        struct.pack_into("<QI", raw, 0x24a0 + 16 * i, datum, flags)
    for offset, arg in ((0x2540, 0x64a0), (0x2580, 0x64d0)):
        struct.pack_into("<6Q", raw, offset, 0x64b0, offset + 0x4018, 0, 1, offset + 0x4028, arg)
    struct.pack_into("<4Q", raw, 0x2250, 2, 0x6350, 2, 0x6360)
    struct.pack_into("<4Q", raw, 0x2350, 0, 0x65c0, 0x6430, 0x65d0)
    struct.pack_into("<3Q", raw, 0x2500, 0x2000000d, 0, 0x2000000f)
    code = (0xa9bf7bf3, 0xa9bf57f4, 0xaa0003f4, 0xd0000013, 0x39542268, 0x37000128,
            0xd0000000, 0x91140000, 0x94000038, 0xd0000000, 0x91144000, 0x94000035,
            0x52800028, 0x39142268, 0xf9428268, 0xf9428a69, 0xf9405d08, 0xf9405d29,
            0xf9000114, 0xf900013f, 0xf9400100, 0xa8c157f4, 0xa8c17bf3, 0xd65f03c0)
    install_body(raw, code)
    return raw, meta


def run_pair(tmp_path, monkeypatch, change=None):
    raw, meta = closed_pair()
    if change:
        change(raw)
    return recover_fixture(tmp_path, monkeypatch, raw, meta)


def recover_fixture(tmp_path, monkeypatch, raw, meta):
    request, _ = make_run(tmp_path)
    spec = json.loads(request.read_text())
    for key, data in (("binary", raw), ("metadata", meta)):
        (request.parent / spec[key]["path"]).write_bytes(data)
        spec[key]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    pin = sha(request.read_bytes())
    monkeypatch.setattr(RuntimeMetadata, "entry", lambda self, target: {1} if target == 0x4200 else set())
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    return request, pin, run, json.loads((run / "methods.jsonl").read_text().splitlines()[0])


@pytest.mark.parametrize("offset,value", [
    (0x25c0, 0xffffffff), (0x25c0, 8), (0x24c0, 1), (0x24c8, 0x130030),
    (0x24c8, 0x130110), (0x1148, 0xb9000114), (0x1148, 0xf9000514),
])
def test_closed_static_rejects_bad_layout_or_write(tmp_path, monkeypatch, offset, value):
    _, _, _, row = run_pair(tmp_path, monkeypatch, lambda raw: struct.pack_into("<I", raw, offset, value))
    assert row["status"] == "unsupported"


def test_closed_storage_never_infers_class_initialization_from_slot_publication(tmp_path, monkeypatch):
    raw, meta = closed_pair()
    types, = struct.unpack_from("<I", meta, 8 + 19 * 8)
    struct.pack_into("<I", meta, types + 88 + 80, 8)
    _, _, _, row = recover_fixture(tmp_path, monkeypatch, raw, meta)
    assert row["reason"] == "static field requires managed class initialization"


def sequence():
    return dict(schemaVersion=1, sequences=[dict(typedHeap=True, objects={
        name: dict(typeIndex=0, fields={}) for name in ("a", "b")},
        steps=[dict(method=0, args=[], receiver=name) for name in ("a", "b")])])


def test_closed_storage_rebinds_each_slot_and_rejects_a_swapped_argument(tmp_path, monkeypatch):
    _, _, run, row = run_pair(tmp_path, monkeypatch)
    assert row["status"] == "generated", row
    assert [item["signatureTypeIndex"] for item in row["staticFields"]] == [6, 7]
    source = (run / row["source"]).read_text()
    assert "Cell_1_T1<Counter_T0>.@__GreaStatic_0" in source
    assert "Cell_1_T1<object>.@__GreaStatic_0" in source
    raw, meta = closed_pair()
    layout = Layout(bytes(meta), Image(bytes(raw)), 0x6100, 0x6200)
    cases = Cases(layout, run / "methods.jsonl", "GreaRecovered.Arm64")
    cases.explicit(sequence())
    cases.rows[0]["staticFields"][0]["signatureTypeIndex"] = 7
    with pytest.raises(Gap, match="different closed class"):
        cases.explicit(sequence())


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_closed_storage_compares_independent_reference_snapshots(tmp_path, monkeypatch):
    request, pin, run, _ = run_pair(tmp_path, monkeypatch)
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(sequence()))
    result = verify(request, pin, run, tmp_path / "diff", suite=suite,
                    expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_signed_static_prefix_compares_the_full_slot_and_extended_result(tmp_path, monkeypatch):
    raw = bytearray(elf_fixture())
    meta = bytearray(metadata_fixture())
    # A single Int64 static. Store 0x1234fffffffffffe then LDRSW its low word.
    struct.pack_into("<QQ", raw, 0x2230, 4, 0x6460)
    struct.pack_into("<4Q", raw, 0x2460, 0x6410, 0x6420, 0x6440, 0x6450)
    struct.pack_into("<QI", raw, 0x2410, 0, 0x0a0010)
    struct.pack_into("<QI", raw, 0x2440, 0, 0x120000)
    struct.pack_into("<QI", raw, 0x2450, 0, 0x0a0000)
    struct.pack_into("<I", raw, 0x2438, 8)
    struct.pack_into("<I", raw, 0x2370, 0)
    struct.pack_into("<Q", raw, 0x2500, 0x20000005)
    code = (0xa9bf7bf3, 0xd0000013, 0x39542268, 0x370000c8, 0xd0000000, 0x91140000,
            0x9400003a, 0x52800028, 0x39142268, 0xf9428260, 0xf9405c08, 0x92800029,
            0xf2e24689, 0xf9000109, 0xb9800100, 0xa8c17bf3, 0xd65f03c0)
    install_body(raw, code)
    methods, = struct.unpack_from("<I", meta, 8 + 5 * 8)
    types, = struct.unpack_from("<I", meta, 8 + 19 * 8)
    struct.pack_into("<i", meta, types + 8, 2)
    struct.pack_into("<i", meta, methods + 8, 3)
    struct.pack_into("<4H", meta, methods + 24, 16, 0, 0, 0)
    request, pin, run, row = recover_fixture(tmp_path, monkeypatch, raw, meta)
    assert "static-integer-prefix" in row["features"]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={}, typedHeap=True, steps=[dict(method=0, args=[])])])))
    result = verify(request, pin, run, tmp_path / "diff", suite=suite,
                    expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = json.loads((tmp_path / "diff/arm64.jsonl").read_text())
    assert trace["result"] == "fffffffffffffffe"
    assert trace["statics"]["GreaRecovered.Arm64.Counter_T0"]["0"] == "1234fffffffffffe"


def guarded_pair(tmp_path, monkeypatch, change=None):
    from grea.recovery.code.arm64 import runtime_class_init

    raw, meta = closed_pair()
    meta = meta.replace(b"Identity", b".cctor\0\0")
    types, = struct.unpack_from("<I", meta, 8 + 19 * 8)
    methods, = struct.unpack_from("<I", meta, 8 + 5 * 8)
    struct.pack_into("<H", meta, types + 64, 1)
    struct.pack_into("<i", meta, types + 88 + 36, 1)
    struct.pack_into("<H", meta, types + 88 + 64, 1)
    struct.pack_into("<I", meta, types + 88 + 80, 8)
    struct.pack_into("<ii", meta, methods + 36, 1, 1)
    struct.pack_into("<4H", meta, methods + 56, 0x1811, 0, 0, 0)
    struct.pack_into("<I", raw, 0x2428, 0x10000)
    # MethodSpec 0 binds the shared .cctor to Cell<object>. Both concrete
    # class slots have the same body but distinct readiness and storage.
    struct.pack_into("<2Q", raw, 0x2110, 1, 0x6600)
    struct.pack_into("<4Q", raw, 0x2210, 1, 0x6610, 1, 0x6620)
    struct.pack_into("<2Q", raw, 0x2240, 1, 0x6630)
    struct.pack_into("<Q", raw, 0x2600, 0x4180)
    struct.pack_into("<Q", raw, 0x2610, 0x6598)
    struct.pack_into("<3i", raw, 0x2630, 1, 0, -1)
    code = (*struct.unpack_from("<14I", raw, 0x1100),
            0xf9428260, 0xb940e008, 0x35000048, 0x9400006f,
            0xf9428a60, 0xb940e008, 0x35000048, 0x9400006b,
            0xf9428a69, 0xf9405d29, 0xf9400129, 0xf9428268, 0xf9405d08,
            0xf9400100, 0xa8c157f4, 0xa8c17bf3, 0xd65f03c0)
    install_body(raw, code)
    struct.pack_into("<Q", raw, 0x2388, 0)
    if change == "missing":
        struct.pack_into("<Q", raw, 0x2220, 0)
    elif change == "other":
        struct.pack_into("<I", raw, 0x114c, 0xd503201f)
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == 0x4300)
    return recover_fixture(tmp_path, monkeypatch, raw, meta)


@pytest.mark.parametrize("change", [None, "missing", "other"])
def test_closed_guard_needs_registered_body_and_own_slot(tmp_path, monkeypatch, change):
    _, _, _, row = guarded_pair(tmp_path, monkeypatch, change)
    if change:
        assert row["status"] == "unsupported", row
        return
    assert row["status"] == "generated", row
    assert [b["initializerBody"]["shared"] for b in row["callBindings"]] == [True, False]
    assert [b["classInitBoundary"] for b in row["callBindings"]] == ["ClassInit_T6", "ClassInit_T7"]


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_closed_guard_compares_initial_writes_and_caches_failure(tmp_path, monkeypatch):
    request, pin, run, row = guarded_pair(tmp_path, monkeypatch)
    assert row["status"] == "generated", row
    suite = tmp_path / "suite.json"
    plan = sequence()
    first, second = plan["sequences"][0]["steps"]
    first["boundaryOutcomes"] = {
        f"ClassInit_T{i}": [dict(writes=[dict(staticField="0", value=name)])]
        for i, name in ((6, "a"), (7, "b"))}
    failure = dict(first, boundaryOutcomes={"ClassInit_T6": [
        dict(writes=[dict(staticField="0", value="b")], exception="InvalidOperationException")]})
    plan["sequences"].append(dict(plan["sequences"][0], steps=[failure, second]))
    suite.write_text(json.dumps(plan))
    result = verify(request, pin, run, tmp_path / "diff", suite=suite,
                    expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    traces = list(map(json.loads, (tmp_path / "diff/arm64.jsonl").read_text().splitlines()))
    assert [len(t["boundary"]) for t in traces] == [2, 0, 1, 0]
    assert [t["exception"] for t in traces[2:]] == ["InvalidOperationException"] * 2
    assert traces[0]["statics"] == traces[1]["statics"]
    assert traces[2]["statics"] == traces[3]["statics"]
