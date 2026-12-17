"""Acceptance fixtures for explicit ARM64 open call bindings."""

import json
import os
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.open_closure import Boundary, link, shared_source
from grea.recovery.code.arm64.player_calls import ScalarCallBindings
from grea.recovery.code.arm64.report import report
from grea.recovery.io import sha

from .test_android_pipeline import elf_fixture, make_run, metadata_fixture
from .test_methods import Layout, definition
from .test_scalar_calls import shared_fixture


def request_with_call(tmp_path, *, closed=False, indirect=False):
    binary = bytearray(elf_fixture())
    # Store the incoming int, pass it as the first static argument, then tail-call.
    struct.pack_into("<5I", binary, 0x1100, 0xB9001001, 0x2A0103E0, 0x14000006, 0xD503201F, 0xD503201F)
    if indirect:
        # ADR X9, 0x4120; BR X9.
        struct.pack_into("<2I", binary, 0x1108, 0x100000C9, 0xD61F0120)
    if not closed:
        struct.pack_into("<I", binary, 0x1120, 0xD4000001)
    request, _ = make_run(tmp_path, binary)
    raw = bytearray(metadata_fixture())
    start, _ = struct.unpack_from("<II", raw, 8 + 5 * 8)
    struct.pack_into("<i", raw, start + 32 + 8, 0)
    start, _ = struct.unpack_from("<II", raw, 8 + 10 * 8)
    struct.pack_into("<i", raw, start + 12 + 8, 0)
    metadata = tmp_path / "metadata.dat"
    metadata.write_bytes(raw)
    spec = json.loads(request.read_text())
    spec["metadata"]["sha256"] = sha(raw)
    request.write_text(json.dumps(spec))
    return request, sha(request.read_bytes())


def ledger(run):
    return [json.loads(line) for line in (run / "methods.jsonl").read_text().splitlines()]


def test_open_closure_publishes_a_stub_and_counts_only_the_caller(tmp_path):
    request, pin = request_with_call(tmp_path)
    strict, opened = tmp_path / "strict", tmp_path / "open"
    recover(request, pin, strict)
    recovery = recover(request, pin, opened, closure="open")
    assert recovery["generatedByClosure"] == {"closed": 0, "open": 1}
    assert recovery["coverage"] == {"directMethods": 2, "total": 0.5, "closed": 0}
    caller, callee = ledger(opened)
    assert caller["openCallees"] == [{"methodIndex": 1}]
    assert caller["callBindings"] == [{
        "pc": 0x4108, "target": 0x4120, "method": 1, "openBoundary": "MethodDef_1"
    }]
    assert caller["callees"] == []
    assert callee["status"] == "unsupported"
    assert "throw new global::System.NotImplementedException" in (opened / caller["source"]).read_text()
    out = tmp_path / "compare"
    report(opened, out, strict)
    comparison = json.loads((out / "diagnostics.json").read_text())["comparison"]
    assert comparison["newlyGeneratedMethods"] == 1
    assert comparison["methodsNoLongerClosed"] == 0


def test_shared_unrecovered_body_emits_distinct_typed_methodspec_stubs():
    layout = shared_fixture()
    struct.pack_into("<2I", layout.elf.data, 0x1100, 0xF9400020, 0xD65F03C0)
    layout.elf.extents[0x1100] = (0x1100, 8)
    bindings = ScalarCallBindings(layout, open_closure=True)
    specs = {}
    for spec, address, kind in [(0, 0x1000, "int"), (1, 0x1040, "long")]:
        code = [(address + i * 4, op, args) for i, (op, args) in enumerate(bindings.runtime.instructions(address))]
        lower = Lowerer(layout, 0, definition(inputs=(kind,), result=kind), code, {}, (), bindings)
        assert lower.lower() == [f"var v1 = global::GreaRecovered.Arm64.OpenCalls.MethodSpec_{spec}(@p0);", "return v1;"]
        assert list(lower.open_specs) == [Boundary(0, spec)]
        assert lower.call_bindings[0]["contextRegister"] == "x1"
        specs.update(lower.open_specs)
    source, _ = shared_source(layout, specs)
    assert b"static int MethodSpec_0(int @arg0)" in source
    assert b"static long MethodSpec_1(long @arg0)" in source
    with pytest.raises(Gap, match="requires RGCTX"):
        ScalarCallBindings(layout).shared.leaf(0x1100)


def test_transitive_open_frontiers_cut_rejected_bodies_and_preserve_closed_cycles():
    layout = Layout()
    layout.elf = SimpleNamespace(offset=lambda address, size, **profile: address)
    layout.methods = [definition(mid) for mid in range(8)]
    layout.method_address = lambda method: 0x1000 + 4 * method["index"]
    graph = {0: {1}, 1: {0, 2}, 2: {4}, 3: {3}, 5: {2}, 6: {5}, 7: {4}}
    candidates = {mid: SimpleNamespace(calls=calls, open_specs={}, managed_result=None, call_bindings=[])
                  for mid, calls in graph.items()}
    candidates[7].call_bindings = [{"via": layout.method_address(layout.methods[4])}]
    forbidden, caught, frontiers, _, stubs = link(layout, candidates, dict.fromkeys(graph.keys() - {3}), {5})
    assert forbidden == {5, 7}
    assert caught == {5}
    assert frontiers == {0: {Boundary(4)}, 1: {Boundary(4)}, 2: {Boundary(4)}, 6: {Boundary(5)}}
    assert set(stubs) == {4, 5}

    # The immediate callee can have its own open edges, but the receiver
    # cannot cross a stub if the callee itself disappears during linking.
    candidates[1].call_bindings = [{"target": layout.method_address(layout.methods[2]), "requiresReceiverBody": True}]
    candidates[6].call_bindings = [{"target": layout.method_address(layout.methods[5]), "requiresReceiverBody": True}]
    forbidden, _, frontiers, _, _ = link(layout, candidates, dict.fromkeys(graph.keys() - {3}), {5})
    assert 6 in forbidden and frontiers[1] == {Boundary(4)}


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("closed, indirect", [(False, False), (True, False), (False, True)])
def test_call_boundary_records_arguments_field_effects_and_thrown_outcome(tmp_path, closed, indirect):
    request, pin = request_with_call(tmp_path, closed=closed, indirect=indirect)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    sequences = []
    for i, bits in enumerate(("0", "80000000", "ffffffff")):
        step = dict(method=0, receiver="counter", args=[bits])
        if not closed:
            step["boundaryOutcomes"] = {"MethodDef_1": [
                {"return": "76543210",
                 "writes": [{"object": "counter", "field": "0", "value": f"{i+1:x}"}],
                 **({"exception": "InvalidOperationException"} if i == 2 else {})}]}
        sequences.append(dict(objects={"counter": dict(typeIndex=0, fields={"0": "9"})}, steps=[step]))
    suite = dict(schemaVersion=1, sequences=sequences)
    if closed:
        suite["observeCallees"] = [1]
    selection = tmp_path / "suite.json"
    selection.write_text(json.dumps(suite))
    out = tmp_path / "boundary"
    result = verify(request, pin, run, out, suite=selection, expected_suite=sha(selection.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [row["boundary"] for row in trace] == [
        [{"callee": "MethodDef_1", "args": [bits]}] for bits in ("0", "80000000", "ffffffff")]
    if closed:
        del suite["observeCallees"]
        selection.write_text(json.dumps(suite))
        plain = tmp_path / "plain"
        result = verify(request, pin, run, plain, suite=selection, expected_suite=sha(selection.read_bytes()))
        assert result["status"] == "matched", result
        for row in trace:
            del row["boundary"]
        assert trace == ledger_like(plain / "arm64.jsonl")
    else:
        assert [row["objects"]["counter"]["0"] for row in trace] == ["1", "2", "3"]
        assert [row["result"] for row in trace] == ["76543210", "76543210", None]
        assert trace[-1]["exception"] == "InvalidOperationException"


def ledger_like(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_scripted_outcomes_extend_the_default_call_budget():
    from grea.recovery.code.arm64.behavior_boundary import MAX_OUTCOMES, OUTCOMES, BoundaryCases

    cases = object.__new__(BoundaryCases)
    cases.targets = {"MethodDef_1": dict(observe=False)}
    cases.sites, cases.observe = {}, set()
    cases.closure = lambda mid: {"MethodDef_1"}
    cases.outcome = lambda target, item, objects, rng, heap=None: item

    def plan(*scripted):
        steps = [dict(method=0, **({"boundaryOutcomes": {"MethodDef_1": list(scripted)}} if scripted else {}))
                 for _ in range(3)]
        cases.apply([dict(objects={}, steps=steps)], 0)
        return [len(step["boundaries"]["MethodDef_1"]) for step in steps]

    assert plan() == [OUTCOMES] * 3
    assert plan(*[{}] * 100) == [100] * 3
    with pytest.raises(ValueError, match="bounded sequence"):
        plan(*[{}] * (MAX_OUTCOMES + 1))
