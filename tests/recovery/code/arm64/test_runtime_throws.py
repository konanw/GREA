"""Open native diagnostic exceptions retain their typed operands and terminal edge."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64 import runtime_throws, runtime_type_test
from grea.recovery.code.arm64.behavior_boundary import BoundaryCases, instrument
from grea.recovery.code.arm64.frame import Frame
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer, Value
from grea.recovery.code.arm64.open_closure import Boundary, shared_source

from .test_global_memory import SLOT
from .test_raise_boundary import fixture
from .test_shared_calls import arm64_words, branch


def wrapper(cast):
    lower, _ = fixture()
    runtime = lower.bindings.runtime
    elf = lower.layout.elf
    # Synthetic diagnostic factory with separate exported API thunks.
    elf.constants = (0x2000, 0x2300)
    elf.data[0x2000:0x2007] = b"System\0"
    name = b"InvalidCastException" if cast else b"NotSupportedException"
    elf.data[0x2010:0x2011 + len(name)] = name + b"\0"
    elf.function_exports.update(il2cpp_get_corlib={0x1500}, il2cpp_exception_from_name_msg={0x1510})
    for address in (0x1500, 0x1510, 0x1520):
        arm64_words(elf, address, 0xd65f03c0)
    arm64_words(elf, 0x1400, 0xa9bf7bf3, 0xaa0003f3, 0x9400003e, 0xb0000001, 0xb0000002,
                0x91000021, 0x91004042, 0xaa1303e3, 0xa8c17bf3, branch(0x1424, 0x1510))
    elf.plt = {0x3010: "_ZdlPv", 0x3018: "_Unwind_Resume"}
    for i in range(2):
        arm64_words(elf, 0x1600 + 16 * i, 0xd0000010, 0xf9400a11 + (i << 10), 0x91004210 + (i << 13), 0xd61f0220)
    words = [0xd100c3ff, 0xa9027bf3]
    words.extend([0xf9400008, 0x910023f3, 0xf9402100, 0x910023e8] if cast else [0x910023e8, 0x910023f3])

    def call(addr):
        words.append(0x80000000 | branch(0x1700 + len(words) * 4, addr))

    call(0x1520)
    words.extend([0x394023e8, 0xf9400fe9, 0xb240026a, 0x7200011f, 0x9a890140])
    call(0x1400)
    words.append(0xaa1f03e1)
    call(0x1100)
    words.extend([0x394023e8, 0xaa0003f3, 0x36000068, 0xf9400fe0])
    call(0x1600)
    words.append(0xaa1303e0)
    call(0x1610)
    arm64_words(elf, 0x1700, *words)
    elf.exception_tables[0x1700] = 0x2100
    elf.data[0x2100:0x2110] = bytes.fromhex("ffff010c00300000300c3c003c1c0000" if cast else
                                         "ffff010c00280000280c3400341c0000")
    return lower, runtime


@pytest.mark.parametrize("cast", [False, True])
@pytest.mark.parametrize("fault", [None, "factory", "cleanup", "raise", "resume", "builder", "export", "relocated"])
def test_complete_helper_requires_factory_exports_raise_and_unwind(monkeypatch, cast, fault):
    lower, runtime = wrapper(cast)
    elf = lower.layout.elf
    monkeypatch.setattr(runtime_throws, "diagnostic_builder", lambda rt, addr, *args: addr == 0x1520 and fault != "builder")
    if fault == "relocated":
        elf.relocations[0x20fc] = 1  # overlaps the first bytes of the LSDA
    if fault == "factory":
        elf.data[0x2010] = 0
    if fault == "cleanup":
        elf.data[0x210a] += 4
    if fault == "raise":
        struct.pack_into("<I", elf.data, 0x1104, 0xd503201f)
    if fault == "resume":
        elf.plt[0x3018] = "free"
    if fault == "export":
        elf.function_exports["il2cpp_get_corlib"].add(0x1520)
    expected = "InvalidCastException" if cast else "NotSupportedException"
    assert runtime_throws.throw_kind(runtime, 0x1700) == (None if fault else expected)


@pytest.mark.parametrize("cast", [False, True])
def test_context_and_source_rechecked_at_boundary(monkeypatch, cast):
    lower, runtime = wrapper(cast)
    monkeypatch.setattr(runtime_throws, "diagnostic_builder", lambda *args: True)
    elf = lower.layout.elf
    arm64_words(elf, 0x1000, 0x940001c0)
    frame = Frame()
    frame.initialized = {SLOT}
    struct.pack_into("<Q", elf.data, SLOT, ((1 if cast else 3) << 29) | 1)
    lower.layout.globals.direct_slot.cache_clear()
    context = lower.global_memory.slot_value(SLOT)
    regs = {"g0": Value("object", "v", 64, nonnull=True), "g1": context} if cast else {"g0": context}
    lines = []
    with pytest.raises(Gap, match="metadata argument"):
        lower.direct_call(0x1000, 0x1700, regs, lines, Frame())
    with pytest.raises(Gap):
        lower.direct_call(0x1000, 0x1700, regs | {"g0": Value("object", "v", 64)}, lines, frame)
    assert lower.direct_call(0x1000, 0x1700, regs, lines, frame)
    boundary, = lower.open_specs
    assert Boundary.from_evidence(boundary.evidence()) == boundary
    assert lines == [f"throw global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({'v' if cast else ''});"]
    verifier = BoundaryCases(lower)
    row = dict(methodIndex=0, assembly="Example", rva=0x1000, byteLength=4, metadataGuards={"20512": [SLOT]})
    call, = lower.call_bindings
    assert verifier.add_site(row, call) == boundary.key
    target = verifier.targets[boundary.key]
    assert verifier.outcome(target, {}, {}, None)["exception"] == call["runtime"]
    with pytest.raises(ValueError, match="scripted"):
        verifier.outcome(target, {"return": None}, {}, None)
    with pytest.raises(ValueError, match="Unverified diagnostic"):
        verifier.add_site(row, call | {"contextRegister": "x3"})
    source, _ = shared_source(lower.layout, lower.open_specs)
    assert b"BeginBoundary" in instrument({"test": source}, verifier.targets)["test"]


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("mode", ["cast", "unsupported", "direct", "test", "vector", "sealed"])
def test_runtime_boundary_compares_native_arguments_and_outcomes(tmp_path, monkeypatch, mode):
    from grea.recovery.code.arm64.behavior import verify
    from grea.recovery.code.arm64.corpus import recover
    from grea.recovery.code.arm64.global_lowering import RuntimeMetadata
    from grea.recovery.io import sha

    from .test_android_pipeline import elf_fixture, make_run

    testing = mode in ("test", "vector", "sealed")
    cast = mode == "cast" or testing
    raw = bytearray(elf_fixture())
    # Keep this in X20 across a lazy metadata guard. Pass this and the
    # destination class, or the current MethodInfo alone, to the helper.
    code = [0xa9be53f3, 0xf9000bfe, 0xaa0003f4, 0xd0000013, 0x39542268, 0x370000c8,
            0xd0000000, 0x91140000, 0x94000038, 0x52800028, 0x39142268]
    code.extend([0xaa1403e0, 0xf9428261, 0x94000073] if cast else [0xf9428260, 0x94000074])
    if mode == "test":
        # CMP X0, #0; CSET W0, NE; restore frame and return.
        code.extend([0xf100001f, 0x1a9f07e0, 0xf9400bfe, 0xa8c253f3, 0xd65f03c0])
    if mode in ("vector", "sealed"):
        # Return the tested reference directly.
        code.extend([0xf9400bfe, 0xa8c253f3, 0xd65f03c0])
    if mode == "direct":
        code = [0xa9bf7bf3, 0xd0000000, 0x91140000, 0x9400003d, 0x9400007c]
    struct.pack_into(f"<{len(code)}I", raw, 0x1100, *code)
    struct.pack_into("<I", raw, 0x2720, len(code) * 4)
    struct.pack_into("<Q", raw, 0x2388, 0x4180)
    struct.pack_into("<i", raw, 0x272d, 0x4180 - 0x672d)
    struct.pack_into("<i", raw, 0x2814, 0x4180 - 0x6800)
    struct.pack_into("<I", raw, 0x1180, 0xd65f03c0)
    struct.pack_into("<QQ", raw, 0x2230, 3, 0x6460)
    struct.pack_into("<3Q", raw, 0x2460, 0x6410, 0x6420, 0x6440)
    struct.pack_into("<QI", raw, 0x2440, 0, 0x12 << 16)
    struct.pack_into("<Q", raw, 0x2500, 0x20000005 if cast else 0x60000001)
    request, pin = make_run(tmp_path, raw)
    if mode == "vector":
        from .test_android_pipeline import metadata_fixture

        # The heap fixture can name a vector of references.
        struct.pack_into("<Q", raw, 0x2230, 4)
        struct.pack_into("<Q", raw, 0x2478, 0x6450)
        struct.pack_into("<QI", raw, 0x2450, 0, 0x0e << 16)
        struct.pack_into("<QI", raw, 0x2440, 0x6450, 0x1d << 16)
        metadata = bytearray(metadata_fixture())
        methods, = struct.unpack_from("<I", metadata, 8 + 5 * 8)
        params, = struct.unpack_from("<I", metadata, 8 + 10 * 8)
        struct.pack_into("<i", metadata, methods + 8, 2)
        struct.pack_into("<H", metadata, methods + 24, 16)
        struct.pack_into("<i", metadata, params + 8, 2)
        spec = json.loads(request.read_text())
        for key, data in (("binary", raw), ("metadata", metadata)):
            (request.parent / spec[key]["path"]).write_bytes(data)
            spec[key]["sha256"] = sha(data)
        request.write_text(json.dumps(spec))
        pin = sha(request.read_bytes())
    if mode == "sealed":
        from .test_android_pipeline import metadata_fixture

        metadata = bytearray(metadata_fixture())
        methods, = struct.unpack_from("<I", metadata, 8 + 5 * 8)
        types, = struct.unpack_from("<I", metadata, 8 + 19 * 8)
        struct.pack_into("<i", metadata, methods + 8, 2)
        struct.pack_into("<I", metadata, types + 28, 0x100)
        spec = json.loads(request.read_text())
        (request.parent / spec["metadata"]["path"]).write_bytes(metadata)
        spec["metadata"]["sha256"] = sha(metadata)
        request.write_text(json.dumps(spec))
        pin = sha(request.read_bytes())
    name = "InvalidCastException" if cast else "NotSupportedException"
    monkeypatch.setattr(RuntimeMetadata, "entry", lambda self, addr: {1, 3} if addr == 0x4200 else set())
    if testing:
        monkeypatch.setattr(runtime_type_test, "type_test_entry", lambda rt, addr: 0x4400 if addr == 0x4300 else None)
    else:
        monkeypatch.setattr(runtime_throws, "throw_kind", lambda runtime, addr: name if addr == 0x4300 else None)
    run = tmp_path / "open"
    recover(request, pin, run, closure="open")
    row = json.loads((run / "methods.jsonl").read_text().splitlines()[0])
    assert row.get("closure") == "open", row
    steps = [dict(method=0, receiver="r", args=[i]) for i in ("0", "1", "ffffffff")]
    objects = {"r": dict(typeIndex=0, fields={})}
    if mode == "vector":
        assert "tested-vector-conversion" in row["features"]
        objects = {"a": dict(element="string", length=2)}
        steps = [dict(method=0, args=[{"object": "a"}]) for _ in range(3)]
    if mode == "sealed":
        assert "tested-class-conversion" in row["features"]
    if testing:
        for step, outcome in zip(steps, [{"return": "0"}, {"return": "1"}, {"exception": "IOException"}]):
            step["boundaryOutcomes"] = {"IsInstance_T2_M0": [outcome]}
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, addressFixtures=mode in ("vector", "sealed"), sequences=[
        dict(objects=objects, typedHeap=True, steps=steps)])))
    out = tmp_path / "diff"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    traces = [json.loads(line) for line in (out / "arm64.jsonl").read_text().splitlines()]
    if testing:
        assert [item.get("exception") for item in traces] == [None, None, "IOException"]
        assert traces[0]["result"] != traces[1]["result"]
    else:
        assert [item["exception"] for item in traces] == [name] * 3


def test_diagnostic_heap_tracks_complete_record_fields_on_both_branches():
    from types import SimpleNamespace

    from grea.recovery.code.arm64.behavior_allocations import HeapCases
    from .test_aggregate_abi import RegisteredLayout

    layout = RegisteredLayout(with_holder=True)
    root, = layout.members[11]
    members = [f.index for f in layout.members[5]]
    row = dict(typeIndex=11, fields=[root.index, *members])
    cases = SimpleNamespace(layout=layout, rows={0: row}, bindings={}, boundary_mode=True,
                            field_owners={root.index: 11, **dict.fromkeys(members, 5)}, type_name=layout.type_name)
    heap = HeapCases(cases, [])
    heap.add(0)
    field = heap.type(11)["fields"][str(root.index)]
    assert (field["width"], field["offset"], field["record"]["fieldIndices"]) == (24, 16, members)
    row["fields"].pop()
    with pytest.raises(Gap, match="missing members"):
        HeapCases(cases, []).add(0)
    row["fields"] = members
    with pytest.raises(Gap, match="no nominal reference owner"):
        HeapCases(cases, []).add(0)


def test_scalar_destination_and_literal_source_require_distinct_guarded_slots():
    from dataclasses import replace
    from .test_runtime_boxing import NativeZero

    layout = NativeZero()
    layout.elf.exception_tables = {}
    lower = Lowerer(layout, 0, layout.methods[0], [(0x1000, "bl", "#0x1700")], {}, ())
    literal = SLOT + 8
    struct.pack_into("<Q", layout.elf.data, literal, 5 << 29 | 1)
    source, dest = map(lower.global_memory.slot_value, (literal, SLOT))
    frame = Frame()
    frame.initialized = {literal, SLOT}

    def emit(src, dst):
        return runtime_throws.emit_throw(lower, 0x1000, 0x1700, "InvalidCastException",
                                         {"g0": src, "g1": dst}, [], frame)

    for invalid in (source, replace(dest, address="float"), replace(dest, width=32)):
        with pytest.raises(Gap, match="metadata argument"):
            emit(source, invalid)
    with pytest.raises(Gap, match="invalid cast source"):
        emit(replace(source, text="other"), dest)
    frame.initialized = {SLOT}
    with pytest.raises(Gap, match="invalid cast source"):
        emit(source, dest)
    frame.initialized.add(literal)
    assert emit(source, dest)
    assert lower.call_bindings[-1]["invalidCast"] == 0


def type_test_fixture():
    lower, _ = fixture()
    elf = lower.layout.elf
    # Synthetic helper at 0x1800. Two exported predicates followed by
    # separate cache lookup/publish callees and a RELRO fallback.
    elf.function_exports.update(il2cpp_class_is_assignable_from={0x1900}, il2cpp_class_is_interface={0x1904})
    for routine in range(0x1900, 0x1910, 4):
        arm64_words(elf, routine, 0xd65f03c0)
    arm64_words(elf, 0x1700, branch(0x1700, 0x1800))
    arm64_words(elf, 0x1800,
        0xd100c3ff, 0xa90153f5, 0xa9027bf3, 0xaa0003f3, 0xb4000640, 0xf9400275, 0xaa0103f4,
        0xaa0103e0, 0xaa1503e1, 0x94000037, 0x37000580, 0x3944cea8, 0x37200068, 0xaa1f03f3,
        0x14000028, 0xaa1403e0, 0x94000031, 0x36000400, 0xf9403a88, 0xb40003c8, 0xf9401515,
        0xb4000395, 0xaa1303e0, 0xaa1503e1, 0x9400002a, 0xf90007e0, 0xb5000380, 0xf9400a60,
        0x910023e2, 0xaa1503e1, 0xf9400008, 0xf9400108, 0xd63f0100, 0x37f80200, 0xf94007e2,
        0xaa1303e0, 0xaa1503e1, 0x9400001e, 0xf94007e8, 0x37000120, 0xf9400109, 0xaa0803e0,
        0xf9400929, 0xd63f0120, 0xaa1303e0, 0xaa1503e1, 0x94000014, 0xaa0003e8, 0xb50000c8,
        0xd0000008, 0xf9400108, 0xf9400908, 0xeb14011f, 0x9a9f0273, 0xaa1303e0, 0xa9427bf3,
        0xa94153f5, 0x9100c3ff, 0xd65f03c0,
    )
    return lower


@pytest.mark.parametrize("fault", ["lookup", "release", "return", "export", "relocated", "mutable"])
def test_type_test_rejects_different_fallback_or_exit(fault):
    lower = type_test_fixture()
    elf = lower.layout.elf
    if fault == "mutable":
        elf.relro = []
    elif fault == "relocated":
        elf.relocations[0x17fc] = 1
    elif fault == "export":
        elf.function_exports["il2cpp_class_is_interface"].add(0x1908)
    else:
        index = {"lookup": 46, "release": 43, "return": 54}[fault]
        struct.pack_into("<I", elf.data, 0x1800 + 4 * index, 0xd503201f)
    assert runtime_type_test.type_test_entry(lower.bindings.runtime, 0x1700) is None


def test_type_test_requires_reference_guard_and_rebound_implementation():
    lower = type_test_fixture()
    elf = lower.layout.elf
    arm64_words(elf, 0x1000, 0x940001c0)
    struct.pack_into("<Q", elf.data, SLOT, 0x20000001)
    lower.layout.globals.direct_slot.cache_clear()
    context = lower.global_memory.slot_value(SLOT)
    frame = Frame()
    frame.initialized = {SLOT}
    lines = []
    regs = {"g0": Value("object", "input", 64), "g1": context}
    assert runtime_type_test.type_test_entry(lower.bindings.runtime, 0x1700) == 0x1800
    with pytest.raises(Gap, match="guarded class"):
        lower.direct_call(0x1000, 0x1700, regs, lines, Frame())
    with pytest.raises(Gap, match="reference"):
        lower.direct_call(0x1000, 0x1700, regs | {"g0": Value("ulong", "n", 64)}, lines, frame)
    assert lower.direct_call(0x1000, 0x1700, regs, lines, frame) is False
    boundary, = lower.open_specs
    assert boundary == Boundary.from_evidence(boundary.evidence())
    assert regs["g0"].kind == "object" and not regs["g0"].nonnull
    row = dict(methodIndex=0, assembly="Example", rva=0x1000, byteLength=4, metadataGuards={"20512": [SLOT]})
    call, = lower.call_bindings
    verifier = BoundaryCases(lower)
    assert verifier.add_site(row, call) == boundary.key
    for field, value in (("implementation", 0x1900), ("contextRegister", "x2")):
        with pytest.raises(ValueError, match="Unverified native"):
            verifier.add_site(row, call | {field: value})


def test_tested_class_requires_exact_closed_identity_and_no_reference_variance():
    from grea.recovery.code.arm64.layout import ClosedReference
    from .test_registered_fields import Hierarchy, lower_static

    layout = Hierarchy()
    lift, _ = lower_static(layout, "object", ("object",))
    kind = ClosedReference(3, (2,))
    selected = Value("object", "result", 64, tested_class=kind)
    layout.types[3]["flags"] = 0x100
    layout.tables = {12: (0, 16)}
    layout.raw = bytes(16)
    layout.signature_registration.generic_parameters = lambda _: (0, ("T",))
    assert runtime_type_test.exact_test_class(layout, kind)
    assert "Generic_T3<Leaf_T2>" in lift.convert(selected, kind)
    for value, dest in [(Value("object", "source", 64), kind), (selected, ClosedReference(3, (1,)))]:
        with pytest.raises(Gap, match="unproven managed reference"):
            lift.convert(value, dest)
    layout.raw = bytes(14) + b"\x02\x00"
    assert not runtime_type_test.exact_test_class(layout, kind)
    assert runtime_type_test.exact_test_class(layout, ClosedReference(3, ("int",)))
    layout.types[3]["flags"] = 0
    assert not runtime_type_test.exact_test_class(layout, kind)
