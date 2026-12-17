"""Entry ABI, identity and alias checks against a deliberately corrupted CLR copy."""

import json
import os
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64 import behavior
from grea.recovery.code.arm64.address_fixtures import abi_kind, register_counts
from grea.recovery.code.arm64.behavior_allocations import HeapCases
from grea.recovery.code.arm64.behavior_cases import Cases, SCALARS
from grea.recovery.code.arm64.behavior_records import record_description
from grea.recovery.code.arm64.behavior_roots import inline_record, root_arguments
from grea.recovery.code.arm64.layout import ByReference, ClosedReference, Field, Gap, ReferenceVector
from grea.recovery.io import sha

from .test_aggregate_abi import BODIES, RegisteredLayout, code, lower
from .test_inflated_bases import Chain, lift
from .test_record_lanes import registered_layout


def roots(layout):
    cases = Cases.__new__(Cases)
    cases.layout = layout
    cases.namespace = "Fixture"
    cases.address_fixtures = cases.boundary_mode = True
    cases.projected_fields = {f.index for group in layout.members.values() for f in group}
    return cases


def test_alias_requires_the_same_storage_type_and_initial_bits():
    cases = roots(RegisteredLayout(with_holder=True))
    arg = abi_kind(cases, ByReference("uint", "ref"))
    other = abi_kind(cases, ByReference(13, "out"))
    assert arg["kind"] == other["kind"] == "uint" and arg["type"] != other["type"]
    initial = dict(slot="cell", value="7")
    binding = dict(args=[arg, arg])
    same = root_arguments(cases, binding, [initial, initial], {})
    assert same == [dict(slot=0, value="7")] * 2
    with pytest.raises(ValueError, match="Aliased"):
        root_arguments(cases, binding, [initial, dict(slot="cell", value="8")], {})
    with pytest.raises(ValueError, match="Aliased"):
        root_arguments(cases, dict(args=[arg, other]), [initial, initial], {})


def test_inline_shapes_require_full_projection_and_registered_nonoverlap():
    cases = roots(registered_layout())
    shape = inline_record(cases, 13)
    assert register_counts(["record", "float"], {"0": shape}) == (2, 1)
    cases.projected_fields.remove(107)
    with pytest.raises(Gap, match="projection"):
        inline_record(cases, 13)
    with pytest.raises(Gap, match="alias"):
        inline_record(cases, 7)
    # A projected reference to an array is not evidence of packed array storage.
    heap = HeapCases(cases, ())
    assert heap.name(ReferenceVector(9)) == "Fixture.Padded_T9[]"
    with pytest.raises(Gap, match="packed"):
        heap.type(ReferenceVector(9))


def test_inflated_slot_requires_a_unique_concrete_edge_in_this_body(tmp_path):
    layout = Chain()
    first, _ = lift(layout)
    edges = [[k, layout.type_name(v)] for k, v in first.receiver_bases.items()]
    row = dict(methodIndex=0, typeIndex=0, status="generated", fields=[1], closedReceiverBases=edges,
               features=["inherited-through-generic-base", "inflated-base-field"])
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps(row))
    cases = Cases(layout, ledger, "Fixture")
    cases.boundary_mode = True
    layout.methods = [dict(inputs=())]
    heap = HeapCases(cases, [0])
    heap.add(0)
    assert heap.type(3)["fields"]["1"]["offset"] == 20
    cases.rows[0]["closedReceiverBases"] = []
    with pytest.raises(Gap, match="concrete receiver"):
        HeapCases(cases, [0]).add(0)


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_mutated_root_results_and_exceptional_writebacks_are_observable(tmp_path):
    # Each good/bad pair uses identical native code, layout, inputs and fresh objects.
    methods, sequences, throws, source = {}, [], {}, []
    image = bytearray()
    layout = registered_layout()
    cases = roots(layout)
    ref = "ref:System.Object"
    text = "ref:System.String"
    objects = {key: dict(kind="string", type="System.String", utf16="6100", fields={}) for key in ("a", "b")}
    objects["o"] = dict(kind="object", type="System.Object", heapType="object", fields={})
    heap = dict(types={"object": dict(size=16, fields={})}, flags=[], slots={}, helpers={}, statics={})

    def pair(name, signature, good, bad, words, args, inputs, result, *, typed=False, record=None, throws_at=None):
        address = 4096 + len(image)
        image.extend(code(words))
        if throws_at is not None:
            throws[str(address + throws_at)] = "NullReferenceException"
        for suffix, body in (("", good), ("Wrong", bad)):
            mid = len(methods)
            spec = dict(name=name + suffix, rva=address, type="Fixture.Api", nativeNoop=False,
                        instance=False, args=args, result=result)
            if record:
                spec.update(argumentRecords={"0": record}, resultRecord=record)
            methods[str(mid)] = spec
            seq = dict(objects=objects.copy(), steps=[dict(method=mid, args=inputs)])
            if typed:
                seq["heap"] = heap
            sequences.append(seq)
            source.append("public static " + signature.replace("NAME", name + suffix) + " { " + body + " }")

    pair("Text", "string NAME(string a, string b)", "return a;", "return b;",
         "d65f03c0", [text, text], ["a", "b"], text, typed=True)
    pair("Identity", "object NAME(object o)", "return o;", "return null;", "d65f03c0", [ref], ["o"], ref)
    pointer = abi_kind(cases, ByReference("object", "out"))
    pair("Write", "void NAME(out object a, object b)", "a = b;", "a = null;",
         "f9000001 d65f03c0", [pointer, ref], [dict(slot=0, value=None), "o"], "void", typed=True)
    scalar = abi_kind(cases, ByReference("uint", "ref"))
    cell = dict(slot=0, value="1")
    pair("Alias", "uint NAME(ref uint a, ref uint b, uint v)", "a = v; return b;", "a = v; return 1;",
         "b9000002 b9400020 d65f03c0", [scalar, scalar, "uint"], [cell, cell, "5"], "uint")
    pair("Spill", "uint NAME(int a,int b,int c,int d,int e,int f,int g,int h,ref uint v)", "return v;", "return 0;",
         "f94003e8 b9400100 d65f03c0", ["int"] * 8 + [scalar], ["0"] * 8 + [dict(slot=8, value="5")], "uint")
    pair("Throw", "void NAME(ref uint a, uint v)", "a = v; throw new System.NullReferenceException();",
         "throw new System.NullReferenceException();", "b9000001 d65f03c0", [scalar, "uint"], [cell, "7"],
         "void", throws_at=4)
    pair("Links", "Links NAME(Links a)", "return a;", "a.Value = null; return a;",
         "d65f03c0", ["record"], [{"106": "o", "107": "12"}], "record",
         record=inline_record(cases, 12), typed=True)
    layout.members[4] = (Field(200, 4, "Tag", "byte", 0), Field(201, 4, "Wide", "ulong", 1))
    pair("Packed", "Packed NAME(Packed a)", "return a;", "a.Wide ^= 1UL << 63; return a;",
         "d65f03c0", ["record"], [{"200": "17", "201": "af0123456789abcd"}], "record",
         record=record_description(layout, 4))
    generic = RegisteredLayout(with_holder=True)
    # Mutate the actual lowered assignment, preserving the registered enum signature.
    _, body = lower(generic, *BODIES["EnumOut"])
    enum = abi_kind(roots(generic), ByReference(13, "out"))
    pair("Enum", "void NAME(out Mode_T13 p0, Mode_T13 p1)", " ".join(body), "p0 = 0;",
         BODIES["EnumOut"][-1], [enum, "uint"], [dict(slot=0, value="0"), "39"], "void")
    for kind, cs, bits in (("float", "float", "3f800000"), ("uint", "uint", "89abcdef")):
        duo = ClosedReference(16, (kind,))
        pair("Duo" + kind, f"Duo<{cs}> NAME(Duo<{cs}> a)", "return a;", "a.First = 0; return a;",
             "d65f03c0", ["record"], [{"90": bits, "91": "1"}], "record", record=inline_record(roots(generic), duo))
    large = inline_record(cases, 5, heap=True)
    _, body = lower(generic, *BODIES["Large"])
    pair("Copy", "Large_T5 NAME(Large_T5 p0)", " ".join(body), "p0.F = 0; return p0;", BODIES["Large"][-1],
         ["record"], [{leaf["key"]: "12" for leaf in large["leaves"]}], "record", record=large)

    # Recheck both the inherited scalar storage and a named but unallocated
    # vector of non-packed records. Every heap field stays in the snapshot.
    owner = "Fixture.Leaf"
    heap["types"][owner] = dict(size=32, fields={
        "1": dict(name="Value", kind="uint", width=4, offset=20, declaringType="Fixture.Base<uint>"),
        "2": dict(name="Items", kind="reference", width=8, offset=24)})
    objects["leaf"] = dict(type=owner, fields={})
    pair("Inherited", "void NAME(Leaf obj, uint v)", "obj.Value = v;", "obj.Value = 0;",
         "b9001401 d65f03c0", ["ref:" + owner, "uint"], ["leaf", "7"], "void", typed=True)
    pair("Vector", "object NAME(Leaf obj)", "return obj.Items;", "return obj;",
         "f9400c00 d65f03c0", ["ref:" + owner], ["leaf"], ref, typed=True)
    # A registered pointer buffer targets the pinned element, never the header.
    pair("Buffer", "unsafe uint NAME(uint[] a)", "fixed (uint* p = a) { return p[1]; }", "return a[0];",
         "b9400400 d65f03c0", ["ref:System.UInt32[]"], ["data"], "uint")
    for i in range(len(methods) - 2, len(methods)):
        methods[str(i)]["pointerBuffers"] = {"0": dict(element="uint", length=2)}
        vector = dict(kind="vector", type="System.UInt32[]", fields={}, length=2,
                      elements=dict(kind="uint", data=["1", "2"]))
        sequences[i]["objects"] = {"data": vector}

    declarations = """
namespace Fixture {
    public struct Links { public object Value; public int Mode; }
    public struct Packed { public byte Tag; public ulong Wide; }
    public struct Duo<T> { public T First, Last; }
    public enum Mode_T13 : uint { Zero }
    public struct Large_T5 { public uint A, B, C, D, E, F; }
    public class Base<T> { public T Value; }
    public class Leaf : Base<uint> { public Packed[] Items; }
    public static class Api {
"""
    host = behavior._prepare_build(tmp_path / "host", {"Api.cs": (declarations + "\n".join(source) + "}}").encode()})
    binary = tmp_path / "native"
    binary.write_bytes(image)
    plan = dict(binarySha256=sha(bytes(image)), segments=[[4096, 4096 + len(image), 0, 5]], relocations=[],
                methods=methods, sequences=sequences, widths=SCALARS, throws=throws)
    result = behavior._execute(SimpleNamespace(paths=[None, binary]), (plan, {}, list(range(len(methods)))), host, tmp_path)
    assert result["status"] == "mismatch", result
    native = (tmp_path / "arm64.jsonl").read_text().splitlines()
    managed = (tmp_path / "dotnet.jsonl").read_text().splitlines()
    assert len(native) == len(managed) == len(methods)
    for i, (left, right) in enumerate(zip(native, managed, strict=True)):
        assert (json.loads(left) != json.loads(right)) == bool(i % 2), methods[str(i)]["name"]
