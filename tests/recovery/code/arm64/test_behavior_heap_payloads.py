"""Synthetic ABI fixtures must expose wrong writes, dispatches and literal identities."""

import json
import os
import struct
import subprocess
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior import _compare_traces, _prepare_build
from grea.recovery.code.arm64.behavior_cases import Cases, SCALARS
from grea.recovery.code.arm64.behavior_dispatch import dispatch_witnesses
from grea.recovery.code.arm64.behavior_payloads import literal_cache, payload
from grea.recovery.code.arm64.layout import Gap
from .test_aggregate_abi import RegisteredLayout
from .test_global_memory import FLAG, SLOT, Fixture


def test_payload_requires_registered_paths_and_never_treats_missing_fields_as_padding():
    layout = RegisteredLayout()
    cases = Cases.__new__(Cases)
    cases.layout, cases.inflated_bases, cases.receiver_bases = layout, set(), {}
    cases.field_owners = {f.index: owner for owner, fields in layout.members.items() for f in fields}
    cases.projected_fields = set(cases.field_owners)
    first, second = layout.members[9]
    spec = payload(cases, 9, {str(first.index): "3"}, SCALARS, 4096)
    assert spec["padding"] == [1, 2, 3]
    assert spec["fields"][str(second.index)]["value"] == "0"
    cases.projected_fields.remove(second.index)
    assert not payload(cases, 9, {}, SCALARS, 4096)["padding"]
    with pytest.raises(Gap, match="projected"):
        payload(cases, 9, {str(second.index): "1"}, SCALARS, 4096)
    with pytest.raises(Gap, match="member"):
        payload(cases, 9, {"999": "1"}, SCALARS, 4096)


def test_literal_publication_follows_closure_and_validates_the_guard():
    cases = Cases.__new__(Cases)
    cases.layout = Fixture()
    row = dict(features=["metadata-string"], metadataGuards={str(FLAG): [SLOT]})
    cases.rows = {0: dict(callees=[1]), 1: row}
    assert literal_cache(cases, cases.reachable(0)) == dict(
        flags=[FLAG], strings={str(SLOT): "é\0λ".encode("utf-16-le").hex()})
    row["metadataGuards"] = {str(SLOT): [SLOT]}
    with pytest.raises(ValueError):
        literal_cache(cases, cases.reachable(0))


def test_open_exception_factory_provides_fresh_nonzero_trace_storage():
    from grea.recovery.code.arm64.behavior_payloads import seed_factories
    from .test_raise_boundary import fixture

    lower, _ = fixture()
    layout = lower.layout
    layout.method_address = lambda _: 0x1100
    layout.signature_kind = lambda _: 0
    layout.methods[0]["returnTypeIndex"] = 0
    cases = SimpleNamespace(layout=layout, receiver_owners=lambda owner: {owner})
    factory = dict(pc=0x1000, method=0, target=0x1100, openBoundary="MethodDef_0")
    call = dict(factoryPc=0x1000, factoryMethod=0, factoryAllocations=[0x1120], raiseType=0)
    row = dict(callBindings=[factory, call])
    sequence = dict(objects={}, steps=[{}, {}, {}])
    seed_factories(cases, row, sequence)
    outcomes = [step["boundaryOutcomes"]["MethodDef_0"][0] for step in sequence["steps"]]
    assert len({item["return"] for item in outcomes}) == 3
    for item in outcomes:
        assert item["writes"] == [dict(object=item["return"], field=i, value="traceText") for i in ("0", "1")]
    factory["target"] += 4
    with pytest.raises(Gap, match="factory"):
        seed_factories(cases, row, sequence)


def test_concrete_witness_cannot_mix_overrides_from_different_descendants():
    methods = [dict(index=i, declaringType=i // 2, slot=i % 2, flags=0x440 if i < 2 else 0x40,
                    returnTypeIndex="int", genericContainerIndex=-1, address=0 if i < 2 else 0x1000 + i * 4)
               for i in range(6)]
    layout = SimpleNamespace(methods=methods, types=[dict(flags=128 if not i else 0, genericContainerIndex=-1,
                                                         parentTypeIndex=0 if i else -1) for i in range(3)],
                             kind=lambda i: i, is_ref=lambda i: True, signature_kind=lambda i: i,
                             parameters=lambda m, resolve: (), method_address=lambda m: m["address"],
                             signature_registration=SimpleNamespace(virtual_method=lambda i, slot: methods[i*2+slot]),
                             elf=SimpleNamespace(extents={m["address"] for m in methods[2:]}))
    row = dict(callBindings=[dict(dispatch="open-vtable", receiverType=0, method=i, slot=i) for i in range(2)])
    cases = SimpleNamespace(layout=layout, rows={0: row}, receiver_owners=lambda i: {i, 0})
    methods[3]["returnTypeIndex"] = "float"
    methods[4]["returnTypeIndex"] = "float"
    with pytest.raises(Gap, match="every fixture slot"):
        dispatch_witnesses(cases, [0], [0])
    methods[4]["returnTypeIndex"] = "int"
    assert dispatch_witnesses(cases, [0], [0]) == {0: 2}
    row["features"] = ["exact-class-test"]
    with pytest.raises(Gap, match="observable"):
        dispatch_witnesses(cases, [0], [0])


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_mutated_csharp_fails_for_each_heap_and_boundary_fixture(tmp_path):
    from grea.recovery.code.arm64.unicorn_trace import NativeTrace

    # Each pair shares one native body. The managed mutant changes only a
    # write or the boundary argument; returning the right scalar cannot hide it.
    image = bytearray(4096)
    methods, sequences, targets, sites = {}, [], {}, {}
    source = ["public interface IMarker {} public class Marker : IMarker {}",
              "public struct Word { public int N; }",
              "public struct Cell { public Word Value;",
              "public void Set(int n) { Value.N = n; }",
              "public void SetBad(int n) { Value.N = n + 1; } }",
              "public class Parent<T> { public T Value; }",
              "public class Fault { public object Trace; public string Text;",
              "public void Reset() { Trace = null; Text = null; }",
              "public void ResetBad() { Trace = null; } }",
              "public class Root : Parent<Word> {",
              "public void Assign(Root[] a) { a[0] = this; }",
              "public void AssignBad(Root[] a) { a[0] = null; }",
              "public void Store(int n) { Value.N = n; }",
              "public void StoreBad(int n) { Value.N = n + 1; }",
              "public static void Fill(Word[] a, int n) { a[0].N = n; }",
              "public static void FillBad(Word[] a, int n) { a[0].N = n + 1; }",
              "public static void Copy(ref Cell c, int n) { c.Value.N = n; }",
              "public static void CopyBad(ref Cell c, int n) { c.Value.N = n + 1; }"]

    def pair(at, words, name, args, values, objects, receiver=None, owner="Root", key=None, **options):
        struct.pack_into(f"<{len(words)}I", image, at - 0x1000, *words)
        for suffix in ("", "Bad"):
            mid = len(methods)
            methods[str(mid)] = dict(type=owner, rva=at, args=args, result="void", instance=bool(receiver),
                                     nativeNoop=False, name=name + suffix)
            boundaries = {key: [dict(exception=None, result=None, byref={}, writes=[])]} if key else {}
            step = dict(method=mid, args=values, receiver=receiver, boundaries=boundaries)
            sequences.append(dict(objects=objects, steps=[step], **options))

    heap = dict(flags=[], slots={}, statics={}, types={}, helpers={})
    field = dict(name="N", path=["Value", "N"], kind="int", offset=0, value="0")
    cell = dict(type="Cell", payloadSize=4, fields={"0.1": field})
    store = [0xb9000001, 0xd65f03c0]  # str w1, [x0]; ret
    pair(0x1000, store, "Set", ["int"], ["7"], {"r": cell}, "r", "Cell", heap=heap)
    pair(0x1010, store, "Copy", [dict(abi="byref", type="Cell"), "int"], [dict(object="r"), "7"],
         {"r": cell}, heap=heap)
    record = dict(size=4, leaves=[dict(key="1", path=["N"], width=4, offset=0, kind="int")])
    parent = dict(name="Value", declaringType="Parent<Word>", kind="record", offset=16, width=4, record=record)
    root = dict(type="Root", fields={})
    pair(0x1020, [0xb9001001, 0xd65f03c0], "Store", ["int"], ["7"], {"r": root}, "r",
         heap=dict(heap, types={"Root": dict(size=20, fields={"0": parent})}))
    vector = dict(type="Word[]", kind="vector", length=2, fields={}, recordElement=1)
    pair(0x1030, [0xb9002001, 0xd65f03c0], "Fill", ["ref:Word[]", "int"], ["r", "7"], {"r": vector},
         heap=dict(heap, types={"Word[]": dict(size=32, element="Word", width=4, record=record)}))

    pair(0x1030, [0xb9002001, 0xd65f03c0], "Fill", ["ref:Word[]", "int"], ["r", "7"],
         {"r": dict(vector, recordItems=record)})
    references = dict(type="Root[]", kind="vector", length=2, fields={}, referenceItems=True)
    pair(0x1070, [0xf9001020, 0xd65f03c0], "Assign", ["ref:Root[]"], ["a"], {"r": root, "a": references}, "r")
    fields = {"1": dict(name="Trace", kind="ref:System.Object", offset=56, value="s"),
              "2": dict(name="Text", kind="ref:System.String", offset=64, value="s")}
    storage = {key: dict(field, width=8, kind="reference") for key, field in fields.items()}
    error = dict(type="Fault", fields=fields)
    text = dict(type="System.String", kind="string", fields={}, utf16="7800")
    pair(0x1080, [0xa903fc1f, 0xd65f03c0], "Reset", [], [], {"r": error, "s": text}, "r", "Fault",
         heap=dict(heap, types={"Fault": dict(size=72, fields=storage)}))

    def boundary(name, kind, parameter, good, bad):
        arg = dict(kind="ref:" + kind, registers=["x0"], stack=None, direction=None)
        targets[name] = dict(args=[arg], contextRegister="x1", result=dict(kind="void"), observe=False)
        for suffix, expression in (("", good), ("Bad", bad)):
            source.append(f'public void {name}{suffix}({parameter}) => Trace.EndBoundary('
                          f'Trace.BeginBoundary("{name}", new object[] {{ {expression} }}));')

    boundary("Literal", "System.String", "", '"x"', '"y"')
    sites["4168"] = dict(key="Literal", mode="direct", target=0x1800)
    # mov x0, #0x3000; ldr x0,[x0]; b 0x1800
    pair(0x1040, [0xd2860000, 0xf9400000, 0x140001ee], "Literal", [], [], {"r": root}, "r",
         key="Literal", cachedStrings=dict(flags=[0x3020], strings={"12288": "7800"}))
    boundary("Pass", "IMarker", "IMarker marker", "marker", "null")
    sites[str(0x1054)] = dict(key="Pass", mode="direct", target=0x1800)
    pair(0x1050, [0xaa0103e0, 0x140001eb], "Pass", ["ref:IMarker"], ["m"],
         {"r": root, "m": dict(type="Marker", fields={})}, "r", key="Pass")

    # Combined class table. The interface table must leave both virtual slots intact.
    boundary("Virtual", "Root", "", "this", "null")
    sites[str(0x1068)] = dict(key="Virtual", mode="vtable", entries={"Root": 0x1800}, vtableOffset=0x148)
    tables = {"r": {"312": 0x1810, "328": 0x1800}}
    pair(0x1060, [0xf9400008, 0xa9548502, 0xd61f0040], "Virtual", [], [], {"r": root}, "r",
         key="Virtual", vtables=tables)
    boundary("Dispatch", "Root", "", "this", "null")
    # ldr klass; ldrh count; cbz fallback; use the first real offset after the decoy.
    # On the slow path the helper returns the address of the very same entry.
    words = [0xf9400008, 0x79425509, 0x340000c9, 0xf940590a, 0xb9401949, 0x8b091108,
             0xa9538502, 0xd61f0040, 0xaa0003f3, 0xaa1e03f4, 0xd2860001, 0xf9400021,
             0xd2800002, 0x940001cb, 0xa9400402, 0xaa1303e0, 0xaa1403fe, 0xd61f0040]
    for pc in (0x111c, 0x1144):
        sites[str(pc)] = dict(key="Dispatch", mode="interface", interface=1, slot=0, lookupPc=0x1134,
                              lookupHelper=0x1860, flags=[0x3020], metadataSlot=0x3000)
    for route in ("hit", "fallback"):
        obj = dict(root, interfaceLookup=route, interfaceTargets=[1])
        pair(0x1100, words, "Dispatch", [], [], {"r": obj}, "r", key="Dispatch", vtables=tables)
    source.append("}")
    plan = dict(methods=methods, sequences=sequences, widths={"int": 4}, relocations=[],
                segments=[(0x1000, 0x2000, 0, 5)], boundary=dict(sites=sites, targets=targets))
    host = _prepare_build(tmp_path / "build", {"Example.cs": "\n".join(source).encode()})
    subprocess.run(host.compiler(), cwd=host.build, env=host.env, check=True, timeout=90)
    manifest, output = tmp_path / "plan.json", tmp_path / "managed.jsonl"
    manifest.write_text(json.dumps(plan))
    subprocess.run([host.dotnet["dotnet"], host.dll, manifest, output], env=host.env, check=True, timeout=30)
    managed = output.read_text().splitlines()
    trace = NativeTrace(image, plan)
    for i, sequence in enumerate(sequences):
        trace.start(sequence["objects"], sequence.get("cachedStrings"), heap=sequence.get("heap"),
                    vtables=sequence.get("vtables"))
        trace.boundary.seed_interfaces(sequence["steps"])
        row = trace.step(sequence["steps"][0])
        left, right = tmp_path / "left", tmp_path / "right"
        left.write_text(json.dumps(row))
        right.write_text(managed[i])
        mismatch = _compare_traces(left, right, 1)
        assert bool(mismatch) == bool(i % 2), (i, row, managed[i])
    assert sum(counter[0x1134] for counter in trace.boundary.hits.values()) == 2
