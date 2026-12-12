"""Exercise complete aggregate and byref bodies from AArch64 instruction bytes."""
from collections import defaultdict
import os
import shutil
import struct
import subprocess
from types import SimpleNamespace

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
import pytest

from grea.recovery.code.arm64.corpus import render
from grea.recovery.code.arm64.layout import ByReference, ClosedReference, Field, Gap, Layout, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.player_aggregates import registered_value_record
from grea.recovery.code.arm64.player_specializations import projected_signature_kind

from .test_methods import definition


class RegisteredLayout(Layout):
    def __init__(self):
        rows = [
            ("Api", 0, 0, ()),
            ("Pair", 8, 8, (("A", "float", 0), ("B", "float", 4))),
            ("Nested", 8, 16, (("First", 1, 0), ("Second", 1, 8))),
            ("Triple", 8, 24, (("A", "double", 0), ("B", "double", 8), ("C", "double", 16))),
            ("Mixed", 8, 16, (("A", "int", 0), ("B", "float", 4), ("C", "ulong", 8))),
            ("Large", 8, 24, tuple((name, "uint", 4*i) for i, name in enumerate("ABCDEF"))),
            ("Explicit", 16, 8, (("A", "int", 0), ("B", "uint", 4))),
            ("Aliased", 16, 8, (("A", "long", 0), ("B", "int", 4))),
            ("Tiny", 8, 2, (("A", "byte", 0), ("B", "byte", 1))),
            ("Padded", 8, 8, (("A", "byte", 0), ("B", "uint", 4))),
            ("Container", 0, 0, ()),
        ]
        self.bits = [0 if not flags else 0xc01 for _, flags, _, _ in rows]
        self.types = [dict(name=name, flags=flags, genericContainerIndex=0 if name == "Container" else -1)
                      for name, flags, _, _ in rows]
        self.names = {i: ("", name) for i, (name, _, _, _) in enumerate(rows)}
        self.assembly = dict.fromkeys(self.names, "Example")
        self.size_ptrs = 0x100
        self.elf = SimpleNamespace(
            data=b"".join(struct.pack("<I", size + 16) for _, _, size, _ in rows),
            pointer=lambda slot: 0x200 + (slot - self.size_ptrs) // 2,
            offset=lambda address, _: address - 0x200,
        )
        self.members = {}
        index = 0
        for i, (_, _, _, members) in enumerate(rows):
            self.members[i] = tuple(Field(index+j, i, name, kind, at) for j, (name, kind, at) in enumerate(members))
            index += len(members)
        self.signature_registration = SimpleNamespace(generic_parameters=lambda _: (0, ("T",)))

    def instance_fields(self, owner):
        return self.members[owner]

    def signature_kind(self, index):
        return index

    def parameters(self, method, resolve=None):
        return [(kind, f"p{i}") for i, kind in enumerate(method["inputs"])]


# Exact little-endian AArch64 words. No pack file, runtime, or game metadata is required.
REF = ByReference("uint", "ref")
OUT = ByReference("uint", "out")
CLOSED_ARRAY = ReferenceVector(ClosedReference(10, (2,)))
BODIES = {
    "Nested": (0, 2, (2,), "1e204004 1e204060 1e204083 d65f03c0"),
    "Triple": (0, 3, (3,), "1e604003 1e604040 1e604062 d65f03c0"),
    "Mixed": (0, 4, (4,), "ca000021 d65f03c0"),
    "Large": (0, 5, (5,), "3dc00000 f9400809 3d800100 f9000909 d65f03c0"),
    "Byref": (0, "void", (REF, OUT), "b9400003 11000463 b9000023 b9400004 11000884 b9000004 d65f03c0"),
    "OutRecord": (0, "void", (ByReference(5, "out"), ByReference(5, "ref")), "a9402829 f940082b a9002809 f900080b d65f03c0"),
    "Explicit": (6, "uint", (), "b9400400 d65f03c0"),
    "Bitwise": (1, "uint", (), "b9400000 d65f03c0"),
    "Identity": (0, "bool", (CLOSED_ARRAY, CLOSED_ARRAY), "eb01001f 1a9f17e0 d65f03c0"),
}


def code(words):
    return b"".join(int(word, 16).to_bytes(4, "little") for word in words.split())


def lower(layout, owner, result, params, words):
    method = definition(static=not owner, result=result, inputs=params)
    ops = [(address, op, args) for address, _, op, args in
           Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(code(words), 0x1000)]
    lifter = Lowerer(layout, owner, method, ops, {}, ())
    return lifter, lifter.lower()


def test_registered_record_requires_complete_nonoverlapping_intervals():
    layout = RegisteredLayout()
    nested = registered_value_record(layout, 2)
    assert (nested.size, nested.alignment, nested.hfa) == (16, 4, "float")
    assert [leaf.access("v") for leaf in nested.leaves] == ["v.@First.@A", "v.@First.@B", "v.@Second.@A", "v.@Second.@B"]
    triple = registered_value_record(layout, 3)
    assert (triple.size, triple.alignment, triple.hfa) == (24, 8, "double")
    assert not registered_value_record(layout, 6).register_layout
    with pytest.raises(Gap, match="explicit layout may alias"):
        lower(layout, 7, "uint", (), BODIES["Explicit"][3])
    with pytest.raises(Gap, match="padding"):
        lower(layout, 0, 9, (9,), "d65f03c0")
    with pytest.raises(Gap, match="stack argument"):
        lower(layout, 0, 2, ("float",)*5 + (2,), "d65f03c0")
    with pytest.raises(Gap, match="unspecified argument extension"):
        lower(layout, 0, "uint", (8,), "d65f03c0")
    with pytest.raises(Gap, match="unassigned out"):
        lower(layout, 0, "void", (OUT,), "d65f03c0")
    with pytest.raises(Gap, match="unassigned out"):
        lower(layout, 0, "void", (OUT, "uint"), "34000061 b900001f d65f03c0 d65f03c0")
    with pytest.raises(Gap, match="indirect result has unassigned"):
        lower(layout, 0, 5, (), "d65f03c0")
    with pytest.raises(Gap, match="write to indirect by-value"):
        lower(layout, 0, 5, (5,), "f9000009 d65f03c0")


@pytest.mark.parametrize("name", BODIES)
def test_full_body_uses_proven_aggregate_representation(name):
    lift, body = lower(RegisteredLayout(), *BODIES[name])
    feature = {
        "Nested": "homogeneous-float-aggregate", "Triple": "homogeneous-float-aggregate",
        "Mixed": "integer-register-aggregate", "Large": "indirect-value-result",
        "Byref": "managed-byref", "OutRecord": "packed-value-memory-transfer",
        "Explicit": "disjoint-explicit-layout", "Bitwise": "bitwise-field-transfer",
        "Identity": "registered-reference-signature",
    }
    assert feature[name] in lift.features and body[-1].startswith("return")


def test_registered_signature_resolves_closed_reference_and_array_from_pointers():
    layout = RegisteredLayout()
    descriptors = {0: (0, 0x1d0000), 1: (0, 0x150000), 2: (10, 0x120000), 3: (0, 0x080000),
                   4: (0, 0x20080002), 5: (0, 0x40080000), 6: (4, 0x20110000)}
    pointers = {0x1000: 0x2000, 0x1008: 0x2010, 0x2000: 0x2010, 0x2010: 0x3000,
                0x3000: 0x2020, 0x3008: 0x4000, 0x3010: 0, 0x5000: 0x2030}
    layout.type_ptrs = 0x1000
    layout.descriptor = descriptors.__getitem__
    layout.elf = SimpleNamespace(pointer=pointers.__getitem__, table=lambda ptr, _: (1, 0x5000))
    registration = SimpleNamespace(layout=layout, elf=layout.elf,
                                   type_pointers={0x2010: 1, 0x2020: 2, 0x2030: 3},
                                   generic_parameters=lambda _: (0, ("T",)))
    assert projected_signature_kind(registration, 0) == ReferenceVector(ClosedReference(10, ("int",)))
    assert projected_signature_kind(registration, 4) == ByReference("int", "out")
    assert projected_signature_kind(registration, 6) == ByReference(4, "ref")
    with pytest.raises(Gap, match="pinned"):
        projected_signature_kind(registration, 5)
    pointers[0x5000] = 0x2010
    with pytest.raises(Gap, match="recursive"):
        projected_signature_kind(registration, 0)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and the .NET 8 SDK")
def test_generated_csharp_matches_unicorn(tmp_path):
    unicorn = pytest.importorskip("unicorn")
    a64 = pytest.importorskip("unicorn.arm64_const")
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip(".NET SDK unavailable")
    versions = subprocess.check_output([dotnet, "--list-sdks"], text=True)
    if not any(line.startswith("8.") for line in versions.splitlines()):
        pytest.skip(".NET 8 SDK unavailable")

    layout = RegisteredLayout()
    methods, fields, types = defaultdict(list), set(), set()
    for name, (owner, result, params, words) in BODIES.items():
        lift, body = lower(layout, owner, result, params, words)
        signature = ("public " + ("static " if lift.static else "") + layout.type_name(result) + " " + name
                     + "(" + ", ".join(f"{layout.type_name(kind)} @{label}" for kind, label in lift.params) + ")")
        methods[owner].append((signature, body, "synthetic AArch64 body"))
        fields.update(lift.fields)
        types.update(lift.types)
    render(layout, methods, fields, types, set(), tmp_path)

    harness = """
using System;
using GreaRecovered.Arm64;
static class Harness {
  static float F(uint x) => BitConverter.Int32BitsToSingle((int)x);
  static double D(ulong x) => BitConverter.Int64BitsToDouble((long)x);
  static uint B(float x) => (uint)BitConverter.SingleToInt32Bits(x);
  static ulong B64(double x) => (ulong)BitConverter.DoubleToInt64Bits(x);
  static void Emit(params ulong[] x) => Console.WriteLine(string.Join(",", Array.ConvertAll(x, v => v.ToString("x"))));
  static void Large(Large_T5 v) => Emit(v.A,v.B,v.C,v.D,v.E,v.F);
  static void Main() {
    uint[] inputs = {0x80000000, 0x3fa00000, 0x7fc12345, 0x00000001, 0x7f800000, 0xffffffff};
    ulong[] wide = {0x8000000000000000, 0x4004000000000000, 0x7ff812345678abcd};
    for (int i=0; i<3; ++i) {
      uint a=inputs[i], b=inputs[i+1], c=inputs[i+2], d=inputs[i+3];
      var v = Api_T0.Nested(new Nested_T2 { First=new Pair_T1 { A=F(a), B=F(b) }, Second=new Pair_T1 { A=F(c), B=F(d) } });
      Emit(B(v.First.A),B(v.First.B),B(v.Second.A),B(v.Second.B));
      var t = Api_T0.Triple(new Triple_T3 { A=D(wide[i]), B=D(wide[(i+1)%3]), C=D(wide[(i+2)%3]) });
      Emit(B64(t.A), B64(t.B), B64(t.C));
      var m = Api_T0.Mixed(new Mixed_T4 { A=(int)a, B=F(b), C=wide[i] });
      Emit((uint)m.A, B(m.B), m.C);
      var source = new Large_T5 { A=a,B=b,C=c,D=d,E=inputs[(i+4)%6],F=inputs[(i+5)%6] };
      Large(Api_T0.Large(source));
      Api_T0.OutRecord(out var destination, ref source);
      Large(destination);
      var x=a; Api_T0.Byref(ref x, out var y); Emit(x,y);
      x=a; Api_T0.Byref(ref x, out x); Emit(x);
      Emit(new Explicit_T6 { B=b }.Explicit());
      Emit(new Pair_T1 { A=F(a), B=F(b) }.Bitwise());
      var same = new Container_T10<Nested_T2>[0];
      Emit(Api_T0.Identity(same,same) ? 1u : 0u, Api_T0.Identity(same,null) ? 1u : 0u);
    }
  }
}
"""
    (tmp_path / "Harness.cs").write_text(harness)
    (tmp_path / "Projection.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit>'
        '</PropertyGroup></Project>'
    )
    cmd = [dotnet, "build", "--nologo", "-v:q"]
    built = subprocess.run(cmd, cwd=tmp_path, text=True, capture_output=True, timeout=90,
                           env={**os.environ, "DOTNET_CLI_HOME": str(tmp_path / "dotnet-home"),
                                "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
    assert built.returncode == 0, built.stdout + built.stderr
    managed = subprocess.check_output([dotnet, "bin/Debug/net8.0/Projection.dll"], cwd=tmp_path, text=True)

    def execute(name, registers=(), memory=(), outputs=(), words=()):
        cpu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x4000)
        cpu.mem_write(0x1000, code(BODIES[name][3]))
        cpu.reg_write(a64.UC_ARM64_REG_LR, 0x2000)
        for register, value in registers:
            cpu.reg_write(getattr(a64, "UC_ARM64_REG_" + register), value)
        for address, fmt, values in memory:
            cpu.mem_write(address, struct.pack(fmt, *values))
        cpu.emu_start(0x1000, 0x2000, count=32)
        assert cpu.reg_read(a64.UC_ARM64_REG_PC) == 0x2000
        return [cpu.reg_read(getattr(a64, "UC_ARM64_REG_" + register)) for register in outputs] + [
            value for address, fmt in words for value in struct.unpack(fmt, cpu.mem_read(address, struct.calcsize(fmt)))]

    expected = []
    inputs = [0x80000000, 0x3fa00000, 0x7fc12345, 1, 0x7f800000, 0xffffffff]
    wide = [0x8000000000000000, 0x4004000000000000, 0x7ff812345678abcd]
    for i in range(3):
        a, b, c, d = inputs[i:i+4]
        s = ("S0", "S1", "S2", "S3")
        f = ("D0", "D1", "D2")
        expected.append(execute("Nested", zip(s, (a, b, c, d)), outputs=s))
        expected.append(execute("Triple", zip(f, wide[i:] + wide[:i]), outputs=f))
        word, tail = execute("Mixed", [("X0", a | b << 32), ("X1", wide[i])], outputs=("X0", "X1"))
        expected.append([word & 0xffffffff, word >> 32, tail])
        payload = (a, b, c, d, inputs[(i+4)%6], inputs[(i+5)%6])
        expected.append(execute("Large", [("X0", 0x3000), ("X8", 0x4000)], [(0x3000, "<6I", payload)], words=[(0x4000, "<6I")]))
        expected.append(execute("OutRecord", [("X0", 0x4000), ("X1", 0x3000)], [(0x3000, "<6I", payload)], words=[(0x4000, "<6I")]))
        expected.append(execute("Byref", [("X0", 0x3000), ("X1", 0x4000)], [(0x3000, "<I", (a,))], words=[(0x3000, "<I"), (0x4000, "<I")]))
        expected.append(execute("Byref", [("X0", 0x3000), ("X1", 0x3000)], [(0x3000, "<I", (a,))], words=[(0x3000, "<I")]))
        expected.append(execute("Explicit", [("X0", 0x3000)], [(0x3000, "<2I", (a, b))], outputs=("W0",)))
        expected.append(execute("Bitwise", [("X0", 0x3000)], [(0x3000, "<2I", (a, b))], outputs=("W0",)))
        expected.append(execute("Identity", [("X0", 0x3000), ("X1", 0x3000)], outputs=("W0",))
                        + execute("Identity", [("X0", 0x3000), ("X1", 0)], outputs=("W0",)))
    assert [[int(x, 16) for x in line.split(",")] for line in managed.splitlines()] == expected
