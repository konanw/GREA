"""Open allocation requires a confirmed constructor or a proven box initializer."""

import json
import os
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64 import box_initialization
from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.host_allocation import host_constructor, host_constructors_bound
from grea.recovery.code.arm64.lowering import Value
from grea.recovery.io import sha
from .test_methods import definition
from .test_open_boundary import ledger, ledger_like
from .test_runtime_allocations import AllocationFixture, SLOT
from .test_runtime_boxing import box_request


@pytest.mark.parametrize("case", ["ok", "finalizer", "abstract", "root", "other", "context", "publish", "clobber",
                                  "closed", "not constructor", "class initializer", "enum", "record", "overwrite context"])
def test_host_requires_bound_unpublished_instance(case):
    layout = AllocationFixture(1)
    layout.types[0].update(byvalTypeIndex=0, flags=0x80 if case == "abstract" else 0x100)
    layout.types[1] = dict(flags=0, genericContainerIndex=-1, methodStart=0, methodCount=0)
    layout.assembly[1] = "UnityEngine.CoreModule" if case != "root" else "Example"
    layout.names[1] = ("UnityEngine", "Object")
    layout.signature_registration = SimpleNamespace(parent=lambda i: 1 if i == 0 else "object")
    if case == "finalizer":
        layout.bits[1] |= 4
    if case == "class initializer":
        layout.bits[0] |= 8
    ctor = definition(0, ".ctor", result="void", inputs=())
    ctor.update(flags=0x1806, declaringType=int(case == "other"))
    if case == "not constructor":
        ctor["name"] = "Invoke"
    prep = {"context": ("mov", "x1, x2"), "publish": ("str", "x0, [x19]"),
            "clobber": ("mov", "w0, #1")}.get(case, ("mov", "x19, x0"))
    code = [(0, "bl", "#0x1100"), (4, "cbz", "x0, #0x20"), (8, "mov", "x1, xzr"),
            (12, *prep), (16, "bl", "#0x1200")]
    if case in ("enum", "record", "overwrite context"):
        layout.bits[2] = 1 if case == "record" else 3
        layout.signature_kind = lambda index: index
        layout.scalar = lambda k: "int" if k == 2 else k
        ctor["inputs"] = (2,)
        code[2] = (8, "mov", "x2, xzr")
        code[3] = ((12, "ldp", "w1, w2, [sp]") if case == "overwrite context"
                   else (12, "and", "w1, w20, #1"))
    lower = SimpleNamespace(layout=layout, bindings=SimpleNamespace(open_closure=case != "closed"),
                            code=code, pc={0: 0}, noops=set(), targets={0x1200: ctor})
    proof = host_constructor(lower, 0, Value("metadata-class", "", 64, address=0, literal_slot=SLOT))
    if case not in ("ok", "enum"):
        assert proof is None
        return
    allocation = dict(proof, pc=0)
    item = SimpleNamespace(calls={0}, call_bindings=[allocation])
    assert not host_constructors_bound(item, {})
    item.call_bindings.append(dict(pc=16, method=0, constructor=0, allocationPc=0))
    assert host_constructors_bound(item, {})
    assert not host_constructors_bound(item, {0: object()})
    item.call_bindings[1]["allocationPc"] = 4
    assert not host_constructors_bound(item, {})


def initialized_box(tmp_path, monkeypatch):
    request, _ = box_request(tmp_path, monkeypatch, "initializer")
    spec = json.loads(request.read_text())
    binary = bytearray((tmp_path / "binary").read_bytes())
    raw = bytearray((tmp_path / "metadata").read_bytes())
    struct.pack_into("<Q", binary, 0x2230, 3)
    struct.pack_into("<Q", binary, 0x2350, 0x6470)
    struct.pack_into("<Q", binary, 0x2258, 0x6490)
    struct.pack_into("<Q", binary, 0x2490, 0x6370)
    struct.pack_into("<QI", binary, 0x2470, 0, 0x10000)
    methods, types = (struct.unpack_from("<I", raw, 8 + i * 8)[0] for i in (5, 19))
    struct.pack_into("<i", raw, methods + 40, 2)
    struct.pack_into("<4H", raw, methods + 56, 0x1811, 0, 0, 0)
    struct.pack_into("<I", raw, types + 80, 9)
    for key, data in (("binary", binary), ("metadata", raw)):
        (tmp_path / key).write_bytes(data)
        spec[key]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("site", [None, 0x4500])
def test_box_requires_registered_allocation_path(tmp_path, monkeypatch, site):
    request, pin = initialized_box(tmp_path, monkeypatch)
    monkeypatch.setattr(box_initialization, "allocation_call", lambda runtime: site)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row, = ledger(run)
    if site is None:
        assert row["reason"] == "unproven scalar class identity or initialization"
    else:
        assert row.get("openCallees") == [dict(methodIndex=1, classInit=0)], row
        assert row["callBindings"][-1]["boxAllocationPc"] == site


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_box_initialization_precedes_publication_and_caches_failure(tmp_path, monkeypatch):
    request, pin = initialized_box(tmp_path, monkeypatch)
    monkeypatch.setattr(box_initialization, "allocation_call", lambda runtime: 0x4500)
    run, out, suite = tmp_path / "run", tmp_path / "diff", tmp_path / "suite.json"
    recover(request, pin, run, closure="open")
    step = dict(method=0, args=["ff"])
    throwing = dict(step, boundaryOutcomes={"ClassInit_T0": [dict(exception="InvalidOperationException")]})
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={}, typedHeap=True, steps=[step, throwing]),
        dict(objects={}, typedHeap=True, steps=[throwing, step])])))
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    rows = ledger_like(out / "arm64.jsonl")
    assert [len(row["boundary"]) for row in rows] == [1, 0, 1, 0]
    assert [r["result"]["payload"] for r in rows[:2]] == ["ff", "ff"]
    assert [r["exception"] for r in rows[2:]] == ["InvalidOperationException"] * 2


@pytest.mark.parametrize("case", ["valid", "wrong allocator", "wrong class", "skip init", "wrong init",
                                  "early return", "substitute", "predicate"])
def test_box_rebinds_both_runtime_entries(case):
    from grea.recovery.code.arm64.image import RuntimeFunctions

    ops = [("nop", "")] * 39
    ops[:6] = [("stp", "x23, x22, [sp, #-0x30]!"), ("stp", "x21, x20, [sp, #0x10]"),
               ("stp", "x19, x30, [sp, #0x20]"), ("mov", "x19, x1"), ("mov", "x21, x0"), ("bl", "#0x5000")]
    ops[6:8] = [("ldr", "w8, [x21, #0x28]"), ("tbnz", "w8, #0x1f, #0x1028")]
    ops[10:14] = [("mov", "x0, x21"), ("bl", "#0x5100"), ("mov", "w22, w0"), ("tbz", "w0, #0, #0x1040")]
    ops[16:24] = [("mov", "x0, x21"), ("bl", "#0x5200"), ("sxtw", "x23, w0"), ("mov", "x0, x21"),
                  ("bl", "#0x3000"), ("mov", "x20, x0"), ("sub", "x2, x23, #0x10"), ("tbz", "w22, #0, #0x1074")]
    ops[29:33] = [("add", "x0, x20, #0x10"), ("mov", "x1, x19"), ("bl", "#0x5300"), ("b", "#0x1088")]
    ops[34:] = [("mov", "x0, x20"), ("ldp", "x19, x30, [sp, #0x20]"), ("ldp", "x21, x20, [sp, #0x10]"),
                ("ldp", "x23, x22, [sp], #0x30"), ("ret", "")]
    alloc = [("str", "x20, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]"), ("mov", "x19, x0"),
             ops[5], ("mov", "x0, x19"), ops[11], ("tbz", "w0, #0, #0x3028"), ("mov", "x0, x19"),
             ("bl", "#0x5500"), ("mov", "x19, x0"), ("bl", "#0x5400"), ("mov", "x20, x0"), ("mov", "x0, x19"), ("bl", "#0x4000"),
             ("ldp", "x19, x30, [sp, #0x10]"), ("mov", "x0, x20"), ("ldr", "x20, [sp], #0x20"), ("ret", "")]
    if case == "wrong allocator":
        ops[20] = ("bl", "#0x3100")
    if case == "wrong class":
        ops[19] = ("mov", "x0, x22")
    if case == "skip init":
        alloc[10] = ("b", "#0x3038")
    if case == "wrong init":
        alloc[-5] = ("bl", "#0x4100")
    if case == "early return":
        alloc[11] = ("ret", "")
    if case == "substitute":
        alloc[11] = ("mov", "x19, x1")
    if case == "predicate":
        alloc[5] = ("bl", "#0x5600")
    bodies = {0x1000: tuple(ops), 0x2000: (("b", "#0x3000"),), 0x3000: tuple(alloc)}
    runtime = SimpleNamespace(api={"value_box": 0x1000, "runtime_class_init": 0x4000}.get,
                              allocator=lambda: 0x2000, destination=RuntimeFunctions.destination,
                              image=SimpleNamespace(exception_tables={}), instructions=lambda a, *args: bodies[a])
    assert box_initialization.allocation_call(runtime) == (0x1050 if case == "valid" else None)
