"""A shared trace executable must still expose wrong code in an isolated chunk."""

import json
import os

import pytest

from grea.recovery.code.arm64 import behavior_batch
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.io import sha
from .test_android_pipeline import make_run


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_batch_compiles_once_and_detects_wrong_return_in_second_chunk(tmp_path, monkeypatch):
    request, pin = make_run(tmp_path)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    path = run / "Sources/Example/Counter_T0.cs"
    original = path.read_text()
    changed = original.replace("return @delta;", "return 0f;")
    assert changed != original
    path.write_text(changed)
    with pytest.raises(ValueError, match="Source tree"):
        behavior_batch.VerificationBatch(request, pin, run, [0, 1], tmp_path / "rejected")

    # Re-pin the mutant to exercise the oracle, independently of source integrity.
    report_file = run / "recovery.json"
    report = json.loads(report_file.read_bytes())
    report["sourceTreeSha256"] = sha(f"Sources/Example/Counter_T0.cs\0{sha(path.read_bytes())}\n".encode())
    report_file.write_text(json.dumps(report))
    builds = []
    original_process = behavior_batch._process

    def count(command, *args, **kwargs):
        builds.append(command[1])
        return original_process(command, *args, **kwargs)

    monkeypatch.setattr(behavior_batch, "_process", count)
    batch = behavior_batch.VerificationBatch(request, pin, run, [0, 1], tmp_path / "build")
    first = dict(objects={"r": dict(typeIndex=0, fields={"0": "2"})},
                 steps=[dict(method=0, receiver="r", args=["3"])])
    second = dict(objects={}, steps=[dict(method=1, args=["80000000"])])
    for i, sequence in enumerate((first, second)):
        suite = tmp_path / f"suite{i}.json"
        suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[sequence])))
        expected = sha(suite.read_bytes())
        result = batch.verify(suite, expected, tmp_path / f"chunk{i}")
        assert result["status"] == ("matched", "mismatch")[i], result
        assert result["suiteSha256"] == expected
        assert result["managedAssemblySha256"] == batch.assembly_hash
        assert result["sourceTreeSha256"] == report["sourceTreeSha256"]
        assert set(result["nativeMethods"]) == {str(i)}
    assert builds == ["build"]
    assert result["firstMismatch"]["methodIndex"] == 1
    assert result["firstMismatch"]["native"]["result"] == "80000000"
    assert result["firstMismatch"]["managed"]["result"] == "0"
    with pytest.raises(ValueError, match="SHA-256"):
        batch.verify(suite, "0" * 64, tmp_path / "wrong-suite")
    batch.relocations.write_bytes(b"{}")
    failed = batch.verify(suite, expected, tmp_path / "wrong-relocations")
    assert failed["failedStage"] == "unicorn"
    assert "relocations" in (tmp_path / "wrong-relocations/unicorn.log").read_text()


def test_large_shared_inventory_still_rebinds_each_context_and_guard():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.behavior_cases import Cases

    cases = Cases.__new__(Cases)
    cases.boundary_mode = True
    slots = {0x4000 + i * 8: i for i in range(257)}
    cases.layout = SimpleNamespace(
        globals=SimpleNamespace(direct_slot=lambda slot: (slot, 6, slots[slot])),
        elf=SimpleNamespace(zero_byte=lambda flag: flag >= 0x8000, relro=[]))
    calls = [dict(methodSpec=i, metadataSlot=slot, openBoundary=f"MethodSpec_{i}", metadataGuardFlags=[0x8000 + i])
             for slot, i in slots.items()]
    cases.rows = {0: dict(callBindings=calls[:256])}
    steps = [dict(method=0)]
    plan = cases.cached_method_specs(steps)
    assert plan["slots"] == sorted(slots)[:256]
    assert len(plan["flags"]) == 256
    cases.rows[0]["callBindings"] = calls
    with pytest.raises(ValueError, match="bounded inventory"):
        cases.cached_method_specs(steps)
    calls.pop()
    calls[-1]["methodSpec"] = 0
    with pytest.raises(ValueError, match="differs from the native slot"):
        cases.cached_method_specs(steps)
    calls[-1]["methodSpec"] = 255
    calls[-1]["metadataGuardFlags"] = [0x4000]
    with pytest.raises(ValueError, match="isolated writable"):
        cases.cached_method_specs(steps)


def test_closed_heap_receiver_uses_registered_signature_and_rejects_wrong_offset():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.behavior_allocations import HeapCases
    from grea.recovery.code.arm64.layout import ClosedReference, Gap
    from .test_receiver_fields import ContainerLayout

    kind = ClosedReference(1, ("int",))
    layout = ContainerLayout()
    layout.type_name = lambda typ: "Container<int>" if typ == kind else str(typ)
    layout.methods = [dict(inputs=[kind])]
    row = dict(typeIndex=0, features=["closed-receiver-field"], fields=[0, 1, 2])
    cases = SimpleNamespace(layout=layout, rows={0: row}, bindings={}, boundary_mode=True,
                            field_owners=dict.fromkeys(row["fields"], 1), namespace="Example",
                            scalar=layout.scalar, type_name=layout.type_name)
    heap = HeapCases(cases, [0])
    heap.add(0)
    fields = heap.type(kind)["fields"]
    assert [fields[str(i)]["offset"] for i in range(3)] == [16, 24, 28]
    assert fields["0"]["kind"] == "reference"
    layout.offset = 32
    with pytest.raises(Gap, match="conflicting closed"):
        HeapCases(cases, [0]).add(0)


def test_private_record_members_require_exact_call_and_complete_projection():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.behavior_allocations import HeapCases
    from grea.recovery.code.arm64.layout import Gap
    from .test_aggregate_abi import RegisteredLayout

    layout = RegisteredLayout()
    layout.methods = [dict(declaringType=0, flags=16, address=0x1100),
                      dict(declaringType=5, flags=0, address=0x1200)]
    layout.method_address = lambda m: m["address"]
    members = [f.index for f in layout.members[5]]
    call = dict(method=1, stackReceiver=True, target=0x1200)
    row = dict(methodIndex=0, rva=0x1100, typeIndex=0, fields=members, callBindings=[call])
    cases = SimpleNamespace(layout=layout, rows={0: row}, bindings={}, boundary_mode=True,
                            field_owners=dict.fromkeys(members, 5), projected_fields=set(members))
    heap = HeapCases(cases, [0])
    assert heap.value_members(0, row) == set(members)
    cases.projected_fields.remove(members[0])
    assert not heap.value_members(0, row)
    call["target"] += 4
    with pytest.raises(Gap, match="private value receiver"):
        heap.value_members(0, row)


def test_padding_requires_all_leaf_paths_at_their_registered_offsets():
    from grea.recovery.code.arm64.address_fixtures import record_padding
    from .test_aggregate_abi import RegisteredLayout

    layout = RegisteredLayout()
    first, second = layout.members[9]
    fields = {str(f.index): {"offset": f.offset} for f in (first, second)}
    assert record_padding(layout, 9, fields) == [1, 2, 3]
    fields[str(second.index)]["offset"] = 2
    assert not record_padding(layout, 9, fields)
    del fields[str(second.index)]
    assert not record_padding(layout, 9, fields)


def test_abstract_slot_requires_registered_concrete_override_and_exact_abi():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.behavior_dispatch import concrete_entry
    from grea.recovery.code.arm64.layout import Gap

    declaration = dict(index=0, declaringType=0, flags=0x440, slot=1, genericContainerIndex=-1,
                       returnTypeIndex="int", address=0)
    implementation = dict(declaration, index=1, declaringType=1, flags=0x40, address=0x1200)
    methods = [declaration, implementation]
    layout = SimpleNamespace(methods=methods, signature_registration=SimpleNamespace(
        virtual_method=lambda owner, slot: methods[owner]), method_address=lambda m: m["address"],
        signature_kind=lambda k: k, parameters=lambda m, resolve: (), elf=SimpleNamespace(extents={0x1200: (0, 4)}))
    cases = SimpleNamespace(layout=layout, receiver_owners=lambda actual: {0, actual})
    entry = dict(receiverType=0, method=0, slot=1)
    assert concrete_entry(cases, entry, 1) == (0x148, 0x1200)
    implementation["returnTypeIndex"] = "float"
    with pytest.raises(Gap, match="slot ABI"):
        concrete_entry(cases, entry, 1)
    with pytest.raises(Gap, match="registered slot occupant"):
        concrete_entry(cases, dict(entry, target=0x1200), 1)


def test_guard_replay_checks_the_pinned_body(monkeypatch):
    from types import SimpleNamespace
    from grea.recovery.code.arm64 import corpus
    from grea.recovery.code.arm64.behavior_evidence import metadata_guards
    from grea.recovery.code.arm64.layout import Gap

    row = dict(methodIndex=1, typeIndex=0, rva=0x1000, byteLength=4, token=2,
               assembly="Example", bodySha256="a", features=["metadata-init-guard"])
    guards = {0x4000: {0x5000}}
    actual = dict(row)
    monkeypatch.setattr(corpus, "scan", lambda *args, **kwargs: (
        [actual], {1: SimpleNamespace(metadata_guards=guards)}, {}))
    cases = SimpleNamespace(rows={1: row}, layout=SimpleNamespace(elf=None))
    assert metadata_guards(cases, row) == guards
    actual["bodySha256"] = "b"
    cases._replayed_guards.clear()
    with pytest.raises(Gap, match="publication guard"):
        metadata_guards(cases, row)


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_batch_observes_corrupted_heap_field_in_isolated_sequence(tmp_path):
    request, pin = make_run(tmp_path)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    path = run / "Sources/Example/Counter_T0.cs"
    original = path.read_text()
    start = original.index("return ", original.index("// MethodDef 0,"))
    changed = original[:start] + "if (@delta == 7) this.@value = 0;\n                " + original[start:]
    path.write_text(changed)
    report = run / "recovery.json"
    data = json.loads(report.read_bytes())
    data["sourceTreeSha256"] = sha(f"Sources/Example/Counter_T0.cs\0{sha(path.read_bytes())}\n".encode())
    report.write_text(json.dumps(data))
    batch = behavior_batch.VerificationBatch(request, pin, run, [0], tmp_path / "build", address_fixtures=True)
    batch.owners[0] = {0}  # Exercise the fresh CLR context on the second sequence.
    suite = tmp_path / "suite.json"
    sequences = [dict(typedHeap=True, objects={"r": dict(typeIndex=0, fields={"0": "2"})},
                      steps=[dict(method=0, receiver="r", args=[delta])]) for delta in ("3", "7")]
    suite.write_text(json.dumps(dict(schemaVersion=1, addressFixtures=True, sequences=sequences)))
    result = batch.verify(suite, sha(suite.read_bytes()), tmp_path / "comparison")
    assert result["status"] == "mismatch", result
    mismatch = result["firstMismatch"]
    assert mismatch["call"] == 1
    assert mismatch["native"]["objects"]["r"]["fields"]["0"] == "9"
    assert mismatch["managed"]["objects"]["r"]["fields"]["0"] == "0"


def test_private_closed_result_requires_the_registered_methodspec_and_complete_projection():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.behavior_evidence import call_kinds, record_members
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.shared_calls import SharedSignature
    from .test_aggregate_abi import RegisteredLayout

    layout = RegisteredLayout(with_holder=True)
    result = ClosedReference(16, ("int",))
    signature = SharedSignature(None, (), result)
    registration = SimpleNamespace(specification=lambda spec: (10, 0, -1))
    shared = SimpleNamespace(signature=lambda addr, spec: signature if (addr, spec) == (0x1000, 7) else None)
    cases = SimpleNamespace(layout=layout, projected_fields={90, 91},
                            _boundary_bindings=SimpleNamespace(shared=shared, registration=registration))
    call = dict(method=10, methodSpec=7, target=0x1000)
    row = dict(callBindings=[call])
    assert record_members(cases, call_kinds(cases, row)) == {90, 91}
    cases.projected_fields.remove(90)
    assert not record_members(cases, call_kinds(cases, row))
    call["method"] = 11
    assert not list(call_kinds(cases, row))
    call.update(method=10, target=0x1004)
    assert not list(call_kinds(cases, row))


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn")
def test_large_heap_receivers_and_vectors_keep_exact_bounds_and_tail_bytes():
    from grea.recovery.code.arm64.unicorn_trace import NativeTrace, X

    trace = NativeTrace(b"", dict(segments=[(0, 4096, 0, 1)], relocations=[], widths={}))
    length = 65536
    types = {"Large": dict(size=6000, fields={"1": dict(offset=5996, width=4, kind="int")}),
             "byte[]": dict(size=32, width=1, element="byte")}
    heap = dict(types=types, flags=[], slots={}, statics={},
                helpers={"4096": dict(role="arrayNew", types={"byte[]": [length]})})
    trace.start({"r": dict(type="Large", fields={})}, heap=heap)
    address = trace.object_addresses["r"]
    trace._checked_write(trace.cpu, None, address + 5996, 4, 0, None)
    with pytest.raises(ValueError, match="outside test stack"):
        trace._checked_write(trace.cpu, None, address + 5997, 4, 0, None)
    with pytest.raises(ValueError, match="outside file-backed"):
        trace._checked_read(trace.cpu, None, address + 6000, 1, 0, None)
    trace.cpu.reg_write(X[0], trace.heap.classes["byte[]"])
    trace.cpu.reg_write(X[1], length)
    trace.heap.call(4096)
    vector = trace.cpu.reg_read(X[0])
    assert trace.heap.snapshot(vector, True)["result"]["prefix"] == ""
    trace.cpu.mem_write(vector + 32 + length - 2, b"\x42")
    result = trace.heap.snapshot(vector, True)["result"]
    assert result["length"] == length
    assert bytes.fromhex(result["prefix"]) == bytes(length - 2) + b"\x42"
    trace.start({})
    assert not trace.object_spans


def test_stack_only_ref_adapter_requires_complete_fields_and_captures_on_throw():
    from grea.recovery.code.arm64.layout import ByReference, Gap
    from grea.recovery.code.arm64.stack_fixtures import reflection_adapters
    from .test_aggregate_abi import RegisteredLayout
    from .test_methods import definition

    layout = RegisteredLayout()
    layout.bits[1] |= 0x10000
    layout.methods = [definition(0, "Change", inputs=(ByReference(1, "ref"),))]
    name = "Example." + layout.type_name(1)
    members = [dict(key=str(field.index)) for field in layout.members[1]]

    def build(fields):
        shape = dict(type=name, abi="byref", members=members)
        binding = dict(nativeNoop=False, instance=False, args=[shape])
        obj = dict(type=name, fields=fields)
        step = dict(method=0, args=[dict(object="arg")])
        plan = dict(methods={0: binding}, sequences=[dict(steps=[step], objects={"arg": obj})])
        bundles = {"api.cs": b"        // MethodDef 0, 0x06000001\n"}
        adapter = reflection_adapters(layout, bundles, plan)[0].decode()
        assert shape["type"] == obj["type"] != name
        assert ".Restore(a0)" in adapter and "Change_M0(ref local0)" in adapter
        assert "finally" in adapter and ".Capture(local0)" in adapter

    build({leaf["key"]: {} for leaf in members})
    with pytest.raises(Gap, match="complete address"):
        build({})
