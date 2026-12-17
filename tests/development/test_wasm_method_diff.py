import hashlib
import json
import shutil
import subprocess
import sys

import pytest

from grea.development.wasm_diff.binary import Module
from grea.development.wasm_diff.compare import compare_methods
from grea.common import GreaError
from grea.development.wasm_diff.tools import build, discover
from grea.registry import check_host, tool
from grea.development.wasm_diff.vectors import Layouts, Method


WAT = r"""
(module
  (import "runtime" "NewObject" (func $allocate (result i32)))
  (type $indirect (func (result i32)))
  (table 1 funcref)
  (memory 1)
  (global $stack (mut i32) (i32.const 0))
  ;; Static field points to a fixture array (16 byte header, first element 7).
  (data (i32.const 128) "\a0\00\00\00")
  (data (i32.const 160) "\00\00\00\00\00\00\00\00\00\00\00\00\01\00\00\00\07\00\00\00")
  (func (export "sum") (param i32 i32) (result i32)
    local.get 0 local.get 1 i32.add
    i32.const 128 i32.load i32.load offset=16 i32.add)
  (func (export "mutate") (param i32 i32 i32) ;; receiver, ref, out
    local.get 0 local.get 0 i64.load local.get 1 i64.load i64.add i64.store
    local.get 1 i64.const -1 i64.store
    local.get 2 local.get 0 i64.load i64.store)
  (func (export "make") (param i32 i64) ;; hidden return, scalar struct
    local.get 0 local.get 1 i64.store
    local.get 0 local.get 1 i64.const 1 i64.add i64.store offset=8)
  (func (export "copy") (param i32 i32)
    global.get $stack i32.const 16 i32.sub global.set $stack
    global.get $stack local.get 1 i64.load i64.store
    local.get 0 global.get $stack i64.load i64.store
    local.get 0 local.get 1 i64.load offset=8 i64.store offset=8
    global.get $stack i32.const 16 i32.add global.set $stack)
  (func (export "different") (param i64) (result i64) local.get 0)
  (func (export "allocation") (result i32) call $allocate)
  (func (export "virtual") (result i32) i32.const 0 call_indirect (type $indirect))
  (func (export "unknownMemory") (result i32) i32.const 256 i32.load)
  (func (export "writeStatic") (result i32)
    i32.const 128 i32.const 0 i32.store i32.const 0)
  (func (export "unwritten") (param i32) local.get 0 i32.const 2 i32.store)
  (func (export "wrongSignature") (result i64) i64.const 0)
  (func (export "loopBudget") (param i32) (result i32)
    local.get 0
    if
      loop br 0 end
    end
    i32.const 4))
"""

CS = """
namespace Example;
public struct Number {
    public long Raw;
    public void Mutate(ref Number delta, out Number result) {
        Raw = unchecked(Raw + delta.Raw);
        delta.Raw = -1;
        result = this;
    }
}
public struct Pair {
    public Number A;
    public Number B;
}
public static class Logic {
    public static int Sum(int x, int y) => unchecked(x + y + Shared.Offset);
    public static Pair Make(Number a) => new Pair { A = a, B = new Number { Raw = a.Raw + 1 } };
    public static Pair Copy(Pair a) => a;
    public static long Different(long value) => value ^ 1;
    public static int Allocation() => 0;
    public static int Virtual() => 0;
    public static int UnknownMemory() => 0;
    public static int WriteStatic() => 0;
    public static void Unwritten(out long value) => value = 2;
    public static int WrongSignature() => 0;
    public static int LoopBudget(int value) => 4;
}
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def make_inputs(tmp_path):
    # The probe compiles wasm2c output with Clang, which the registry declares
    # only for some hosts. Elsewhere the method diff is not supported at all.
    clang = tool("clang")
    try:
        check_host(clang)
    except GreaError:
        pytest.skip("The native method probe needs Clang, which GREA supports only on "
                    + ", ".join(clang["host_support"]["systems"]))
    if not shutil.which("wat2wasm"):
        pytest.skip("WABT wat2wasm is required for the native integration fixture")
    try:
        toolchain = discover(tmp_path)
    except (ValueError, GreaError) as error:
        pytest.skip(str(error))

    wat = tmp_path / "fixture.wat"
    wasm = tmp_path / "fixture.wasm"
    wat.write_text(WAT, encoding="utf-8")
    subprocess.run(["wat2wasm", wat, "-o", wasm], check=True)
    module = Module(wasm.read_bytes())
    source = tmp_path / "src"
    source.mkdir()
    (source / "Logic.cs").write_text(CS, encoding="utf-8")
    shared = tmp_path / "Shared.cs"
    shared.write_text("public static class Shared { public static readonly int Offset = 7; }", encoding="utf-8")
    reference = build(toolchain, tmp_path / "shared", [shared], name="Shared")

    def spec(params=(), ret=None, samples=None, **kwargs):
        return {"parameters": list(params), "return": ret, "samples": [[]] if samples is None else samples, **kwargs}

    number, pair = "Example.Number", "Example.Pair"
    types = {
        number: {"size": 8, "fields": [{"name": "Raw", "offset": 0, "type": "i64"}]},
        pair: {"size": 16, "fields": [
            {"name": "A", "offset": 0, "type": number}, {"name": "B", "offset": 8, "type": number}]},
    }
    value = {"Raw": 9}
    method_specs = [
        ("sum", "Sum", spec([{"type": "i32"}] * 2, {"type": "i32"}, [[-9, 2]],
                            generate={"count": 7, "rules": [{"min": -1000, "max": 1000}] * 2})),
        ("mutate", "Mutate", spec([{"type": number, "mode": "ref", "wasm": "pointer"},
                                  {"type": number, "mode": "out", "wasm": "pointer"}],
                                 samples=[[value, {"Raw": -4}, None]], receiver=number)),
        ("make", "Make", spec([{"type": number}], {"type": pair, "wasm": "sret"}, [[value]])),
        ("copy", "Copy", spec([{"type": pair, "wasm": "pointer"}], {"type": pair, "wasm": "sret"},
                             [[{"A": value, "B": {"Raw": -(1 << 63)}}]])),
        ("different", "Different", spec([{"type": "i64"}], {"type": "i64"}, [[-2], [6]])),
        ("allocation", "Allocation", spec(ret={"type": "i32"})),
        ("virtual", "Virtual", spec(ret={"type": "i32"})),
        ("unknownMemory", "UnknownMemory", spec(ret={"type": "i32"})),
        ("writeStatic", "WriteStatic", spec(ret={"type": "i32"})),
        ("unwritten", "Unwritten", spec([{"type": "i64", "mode": "out", "wasm": "pointer"}], samples=[[None]])),
        ("wrongSignature", "WrongSignature", spec(ret={"type": "i32"})),
        ("loopBudget", "LoopBudget", spec([{"type": "i32"}], {"type": "i32"}, [[0], [1], [0]])),
    ]
    catalog = tmp_path / "metadata.jsonl"
    rows = []
    for idx, (export, method, _) in enumerate(method_specs):
        func = module.exports[export][1]
        rows.append(dict(metadataMethodIndex=idx, name=method, assembly="ProbeCandidate",
                         type=number if export == "mutate" else "Example.Logic",
                         sourceBody=dict(segmentSha256=module.digest, functionIndex=func, sha256=digest(module.body(func)))))
    catalog.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    vectors = dump(tmp_path / "vectors.json", dict(
        schemaVersion=1, seed=572, types=types, hosts={module.digest: {"stackGlobal": 0}},
        methods={str(i): spec for i, (_, _, spec) in enumerate(method_specs)},
    ))
    return wasm, source, reference, catalog, vectors, rows


def test_cli_compares_full_numeric_abi_and_records_rejections(tmp_path):
    wasm, source, reference, catalog, vectors, rows = make_inputs(tmp_path)
    output = tmp_path / "evidence"
    report = subprocess.run([sys.executable, "-m", "grea.cli", "code", "wasm-method-diff",
                             "--wasm", str(wasm), "--metadata", str(catalog),
                             "--vectors", str(vectors), "--source", str(source),
                             "--assembly-name", "ProbeCandidate", "--reference", str(reference), "--output", str(output),
                             *(item for i in range(len(rows)) for item in ("--method-id", str(i)))],
                            capture_output=True, text=True)
    assert report.returncode == 1, report.stdout + report.stderr
    data = json.loads((output / "wasm-method-diff.json").read_text())
    assert data["matchedMethods"] == 4, data
    methods = data["methods"]
    assert methods[0]["sampleCount"] == methods[0]["matchingCount"] == 8
    assert methods[4]["firstDifference"] == dict(sampleIndex=0, input=[-2],
                                               wasm={"return": "feffffffffffffff"},
                                               managed={"return": "ffffffffffffffff"})
    for i, reason in enumerate(("NewObject", "Indirect/virtual", "unbound WASM memory",
                                "read-only static", "unwritten", "differs from source signature"), 5):
        assert reason in methods[i]["firstError"]["reason"]
    assert methods[11]["comparedCount"] == methods[11]["matchingCount"] == 2
    assert methods[11]["firstError"]["sampleIndex"] == 1
    assert "loop/call budget exhausted" in methods[11]["firstError"]["reason"]
    # Reach the same probe through the exported Python entry and prebuilt DLL mode.
    result = compare_methods(wasm=[wasm], bindings={0: rows[0]}, method_ids=[0], vectors=vectors,
                             output=tmp_path / "second", references=[reference], assemblies=[output / "candidate/bin/ProbeCandidate.dll"])
    assert result["status"] == "matched"


def test_vectors_reproduce_signed_bits_and_reject_bad_layouts():
    binding = dict(metadataMethodIndex=1, name="F", type="Example.Logic")
    spec = dict(parameters=[{"type": "i64"}],
                generate={"count": 4, "rules": [{"min": -(1 << 63), "max": (1 << 63) - 1}]})
    spec["return"] = {"type": "i64"}
    assert Method(spec, binding, Layouts({}), 1).samples == Method(spec, binding, Layouts({}), 1).samples
    assert Method(spec, binding, Layouts({}), 2).samples != Method(spec, binding, Layouts({}), 1).samples
    spec["samples"] = [[1 << 63]]
    with pytest.raises(ValueError, match="must be an integer"):
        Method(spec, binding, Layouts({}), 1)
    with pytest.raises(ValueError, match="overlapping"):
        Layouts({"Bad": {"size": 8, "fields": [
            {"name": "One", "offset": 0, "type": "i64"}, {"name": "Two", "offset": 4, "type": "i32"},
        ]}}).get("Bad")
