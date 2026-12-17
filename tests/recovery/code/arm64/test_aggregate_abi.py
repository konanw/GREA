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
    def __init__(self, *, with_holder=False):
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
        if with_holder:
            rows.extend([
                ("Holder", 0, 24, (("Data", 5, 16),)),
                ("NativePair", 8, 16, (("Handle", "nint", 0), ("Count", "uint", 8))),
                ("Mode", 8, 4, (("value__", "uint", 0),)),
                ("Links", 0, 24, (("A", "object", 16), ("B", "object", 24), ("C", "object", 32))),
                ("Options", 0, 8, (("Mode", 13, 16), ("Number", "uint", 20))),
            ])
        self.bits = [0 if not flags else 0xc01 for _, flags, _, _ in rows]
        if with_holder:
            self.bits[13] = 3
        self.types = [dict(name=name, flags=flags, genericContainerIndex=0 if name == "Container" else -1)
                      for name, flags, _, _ in rows]
        self.names = {i: ("", name) for i, (name, _, _, _) in enumerate(rows)}
        self.assembly = dict.fromkeys(self.names, "Example")
        self.size_ptrs = 0x100
        self.elf = SimpleNamespace(
            scalar_data=lambda addr, width: dict(zip((0x1100, 0x1108), LITERAL)).get(addr) if width == 8 else None,
            data=b"".join(struct.pack("<I", size + 16) for _, _, size, _ in rows),
            pointer=lambda slot: 0x200 + (slot - self.size_ptrs) // 2,
            offset=lambda address, _: address - 0x200,
        )
        self.members = {}
        index = 0
        for i, (_, _, _, members) in enumerate(rows):
            self.members[i] = tuple(Field(index+j, i, name, kind, at) for j, (name, kind, at) in enumerate(members))
            index += len(members)
        self.signature_registration = SimpleNamespace(layout=self, elf=self.elf, generic_parameters=lambda _: (0, ("T",)))
        if with_holder:
            self.types.append(dict(name="Duo", flags=8, genericContainerIndex=1))
            self.names[16] = ("", "Duo")
            self.assembly[16] = "Example"
            self.bits.append(0xc01)
            self.elf.data += bytes(4)
            self.members[16] = (Field(90, 16, "First", None, -16), Field(91, 16, "Last", None, -16))
            self.fields = {90: dict(typeIndex=100), 91: dict(typeIndex=100)}
            self.descriptor = lambda index: (0, 0x130006)

    def instance_fields(self, owner):
        return self.members[owner]

    def signature_kind(self, index):
        return index

    def parameters(self, method, resolve=None):
        return [(kind, f"p{i}") for i, kind in enumerate(method["inputs"])]


LITERAL = (0x800000007F812345, 0xFFA123453F800000)


# Exact little-endian AArch64 words. No pack file, runtime, or game metadata is required.
REF = ByReference("uint", "ref")
OUT = ByReference("uint", "out")
CLOSED_ARRAY = ReferenceVector(ClosedReference(10, (2,)))
BODIES = {
    "StackPair": (0, "float", ("float",)*7 + (1,), "bd4007e0 d65f03c0"),
    "PaddedRead": (9, 9, (), "f9400000 d65f03c0"),
    "PaddedWrite": (9, "void", (9,), "f9000001 d65f03c0"),
    "PaddedCopy": (0, 9, (9,), "d65f03c0"),
    "PaddedHigh": (0, "uint", (9,), "d360fc00 d65f03c0"),
    "LowSpill": (0, "float", ("float",), "d10083ff fd000be0 3dc007e0 910083ff d65f03c0"),
    "LowLane": (0, "float", ("float",), "d10043ff 3d8003e0 3dc003e1 910043ff 4ea11c20 d65f03c0"),
    "DuoFloat": (0, ClosedReference(16, ("float",)), (ClosedReference(16, ("float",)),),
                 "1e204002 1e204020 1e204041 d65f03c0"),
    "DuoInt": (0, ClosedReference(16, ("uint",)), (ClosedReference(16, ("uint",)),),
               "d360fc01 aa008020 d65f03c0"),
    "Native": (0, "nuint", ("nint", "nuint"), "ca010000 d65f03c0"),
    "Nested": (0, 2, (2,), "1e204004 1e204060 1e204083 d65f03c0"),
    "Triple": (0, 3, (3,), "1e604003 1e604040 1e604062 d65f03c0"),
    "Mixed": (0, 4, (4,), "ca000021 d65f03c0"),
    "Large": (0, 5, (5,), "3dc00000 f9400809 3d800100 f9000909 d65f03c0"),
    "EnumOut": (0, "void", (ByReference(13, "out"), 13), "b9000001 d65f03c0"),
    "NativePair": (0, 12, (12,), "11000421 d65f03c0"),
    "ClearResult": (11, 5, (), "a9007d1f f900091f d65f03c0"),
    "AdjacentSnapshot": (5, 5, (), "3dc00000 f9400809 3d800100 f9000909 d65f03c0"),
    "OrderedJump": (11, 5, (), "b9401009 11000529 a9007d1f 14000002 b9401009 f900091f b9000109 d65f03c0"),
    "Snapshot": (11, 5, (), "3dc00400 f9401009 3d800100 f9000909 d65f03c0"),
    "Ordered": (11, 5, (), "b9401009 11000529 a9007d1f f900091f b9000109 d65f03c0"),
    "Spill": (0, 5, (5,), "3dc00000 f9400809 adbf03e0 acc10be1 3d800102 f9000909 d65f03c0"),
    "Byref": (0, "void", (REF, OUT), "b9400003 11000463 b9000023 b9400004 11000884 b9000004 d65f03c0"),
    "OutRecord": (0, "void", (ByReference(5, "out"), ByReference(5, "ref")), "a9402829 f940082b a9002809 f900080b d65f03c0"),
    "Explicit": (6, "uint", (), "b9400400 d65f03c0"),
    "Vector": (2, "void", (), "90000008 3dc04100 3d800000 d65f03c0"),
    "Packed": (1, "ulong", ("double",), "fd000000 f9400000 d65f03c0"),
    "Bitwise": (1, "uint", (), "b9400000 d65f03c0"),
    "Identity": (0, "bool", (CLOSED_ARRAY, CLOSED_ARRAY), "eb01001f 1a9f17e0 d65f03c0"),
    "Slide": (14, "void", (), "3dc00400 3c818000 d65f03c0"),
    "ClearAdjacent": (14, "void", (), "91004008 a9007d1f d65f03c0"),
    "ClearPair": (14, "void", (), "6f00e400 3d800400 d65f03c0"),
    "Slice": (15, "uint", (), "39404400 d65f03c0"),
    "SetPair": (15, "void", ("double",), "91004008 fd000100 d65f03c0"),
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
    # A four-lane HFA cannot straddle registers and memory. All of it
    # goes to the stack and the next floating argument follows it there.
    lift, body = lower(layout, 0, "float", ("float",)*5 + (2, "float"), "bd4013e0 d65f03c0")
    assert "incoming-stack-argument" in lift.features and body[-1] == "return @p6;"
    for words in ("d65f03c0", "d35ffc00 d65f03c0", "d3483c00 d65f03c0"):
        # Full scalar return, LSR #31 and UBFX #8,#8 all observe padding.
        with pytest.raises(Gap, match="unspecified argument extension"):
            lower(layout, 0, "ulong", (9,), words)
    with pytest.raises(Gap, match="unproven aggregate result bits"):
        lower(layout, 0, 9, (9,), "91000400 d65f03c0")  # Carry into the upper field depends on padding.
    for param in (REF, 5):
        lift, body = lower(layout, 0, "uint", ("uint",)*8 + (param,), "f94003e8 b9400100 d65f03c0")
        assert "incoming-stack-argument" in lift.features and "@p8" in body[0]
        with pytest.raises(Gap, match="outside private frame"):
            lower(layout, 0, "void", ("uint",)*8 + (param,), "f94007e8 d65f03c0")
    with pytest.raises(Gap, match="unspecified argument extension"):
        lower(layout, 0, "uint", (8,), "d65f03c0")
    with pytest.raises(Gap, match="unassigned out"):
        lower(layout, 0, "void", (OUT,), "d65f03c0")
    with pytest.raises(Gap, match="unassigned out"):
        lower(layout, 0, "void", (OUT, "uint"), "34000061 b900001f d65f03c0 d65f03c0")
    with pytest.raises(Gap, match="indirect result has unassigned"):
        lower(layout, 0, 5, (), "d65f03c0")
    with pytest.raises(Gap, match="unbound register"):
        lower(layout, 0, 5, (5,), "f9000009 d65f03c0")
    with pytest.raises(Gap, match="read-only managed address"):
        lower(layout, 0, "void", (ByReference(5, "in"),), "f900001f d65f03c0")


@pytest.mark.parametrize("name", BODIES)
def test_full_body_uses_proven_aggregate_representation(name):
    lift, body = lower(RegisteredLayout(with_holder=True), *BODIES[name])
    feature = {
        "StackPair": "incoming-stack-argument",
        "PaddedRead": "masked-value-word", "PaddedWrite": "masked-value-word",
        "PaddedCopy": "integer-register-aggregate", "PaddedHigh": "integer-register-aggregate",
        "LowSpill": "scalar-lane-spill",
        "LowLane": "simd-copy", "DuoFloat": "closed-generic-value-abi", "DuoInt": "integer-register-aggregate",
        "Nested": "homogeneous-float-aggregate", "Triple": "homogeneous-float-aggregate",
        "Mixed": "integer-register-aggregate", "Large": "indirect-value-result",
        "EnumOut": "managed-byref",
        "Native": "native-integer-signature", "NativePair": "integer-register-aggregate",
        "ClearResult": "indirect-value-result",
        "Ordered": "ordered-indirect-result", "OrderedJump": "ordered-indirect-result",
        "AdjacentSnapshot": "indirect-member-snapshot",
        "Snapshot": "indirect-field-snapshot", "Spill": "packed-value-memory-transfer",
        "Byref": "managed-byref", "OutRecord": "packed-value-memory-transfer",
        "Vector": "read-only-vector-literal", "Packed": "packed-instance-fields",
        "Explicit": "disjoint-explicit-layout", "Bitwise": "bitwise-field-transfer",
        "Identity": "registered-reference-signature",
        "ClearAdjacent": "adjacent-field-address",
        "Slide": "managed-vector-snapshot", "ClearPair": "managed-vector-snapshot",
        "Slice": "integer-field-slice", "SetPair": "packed-instance-fields",
    }
    assert feature[name] in lift.features and body[-1].startswith("return")
    if feature[name] == "packed-value-memory-transfer":
        # Every containing member of a lane is named in the C# access path.
        record = lift.layout.value_record(5)
        assert {field for leaf in record.leaves for field in leaf.path} <= lift.fields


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
    descriptors.update({9: (0, 0x80180000), 10: (0, 0x80190000), 11: (0, 0x0f0000)})
    assert projected_signature_kind(registration, 9) == "nint"
    assert projected_signature_kind(registration, 10) == "nuint"
    with pytest.raises(Gap, match="unsupported registered signature"):
        projected_signature_kind(registration, 11)
    descriptors.update({0: (0, 0x201d0002), 7: (0, 0x20120000), 8: (0, 0x200e0002)})
    assert projected_signature_kind(registration, 0) == ByReference(ReferenceVector(ClosedReference(10, ("int",))), "out")
    assert projected_signature_kind(registration, 7) == ByReference(0, "ref")
    assert projected_signature_kind(registration, 8) == ByReference("string", "out")
    descriptors[0] = (0, 0x1d0000)
    pointers[0x5000] = 0x2010
    with pytest.raises(Gap, match="recursive"):
        projected_signature_kind(registration, 0)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and the .NET 8 SDK")
@pytest.mark.parametrize("stack_only", [False, True])
def test_generated_csharp_matches_unicorn(tmp_path, stack_only):
    unicorn = pytest.importorskip("unicorn")
    a64 = pytest.importorskip("unicorn.arm64_const")
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip(".NET SDK unavailable")
    versions = subprocess.check_output([dotnet, "--list-sdks"], text=True)
    if not any(line.startswith("8.") for line in versions.splitlines()):
        pytest.skip(".NET 8 SDK unavailable")

    layout = RegisteredLayout(with_holder=True)
    if stack_only:
        layout.types[16]["flags"] |= 0x100
        layout.bits[16] |= 0x10000
    methods, fields, types = defaultdict(list), set(), set()
    fp_ops = set()
    for name, (owner, result, params, words) in BODIES.items():
        lift, body = lower(layout, owner, result, params, words)
        signature = ("public " + ("static " if lift.static else "") + layout.type_name(result) + " " + name
                     + "(" + ", ".join(f"{layout.type_name(kind)} @{label}" for kind, label in lift.params) + ")")
        methods[owner].append((signature, body, "synthetic AArch64 body"))
        fields.update(lift.fields)
        types.update(lift.types)
        fp_ops.update(lift.fp_ops)
    render(layout, methods, fields, types, fp_ops, tmp_path)
    source = (tmp_path / "Sources/Example/Duo_T16.cs").read_text()
    assert ("public ref struct Duo_T16<T0>" in source) == stack_only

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
      Emit(B(Api_T0.StackPair(0,0,0,0,0,0,0,new Pair_T1 { A=F(a), B=F(b) })));
      var padded = new Padded_T9 { A=(byte)a, B=b };
      var copy = Api_T0.PaddedCopy(padded);
      Emit(copy.A, copy.B, Api_T0.PaddedHigh(padded));
      Emit(B(Api_T0.LowSpill(F(a))));
      Emit(B(Api_T0.LowLane(F(a))));
      var pad = new Padded_T9 { A=(byte)a, B=b };
      var read = pad.PaddedRead();
      Emit(read.A, read.B);
      pad.PaddedWrite(new Padded_T9 { A=(byte)c, B=d });
      Emit(pad.A, pad.B);
      var df = Api_T0.DuoFloat(new Duo_T16<float> { First=F(a), Last=F(b) });
      Emit(B(df.First), B(df.Last));
      var di = Api_T0.DuoInt(new Duo_T16<uint> { First=a, Last=b });
      Emit(di.First, di.Last);
      Emit(Api_T0.Native((nint)wide[i], (nuint)wide[(i+1)%3]));
      Api_T0.EnumOut(out var mode, (Mode_T13)a);
      Emit((uint)mode);
      var pair = Api_T0.NativePair(new NativePair_T12 { Handle=(nint)wide[i], Count=b });
      Emit((ulong)pair.Handle, pair.Count);
      var v = Api_T0.Nested(new Nested_T2 { First=new Pair_T1 { A=F(a), B=F(b) }, Second=new Pair_T1 { A=F(c), B=F(d) } });
      Emit(B(v.First.A),B(v.First.B),B(v.Second.A),B(v.Second.B));
      var t = Api_T0.Triple(new Triple_T3 { A=D(wide[i]), B=D(wide[(i+1)%3]), C=D(wide[(i+2)%3]) });
      Emit(B64(t.A), B64(t.B), B64(t.C));
      var m = Api_T0.Mixed(new Mixed_T4 { A=(int)a, B=F(b), C=wide[i] });
      Emit((uint)m.A, B(m.B), m.C);
      var source = new Large_T5 { A=a,B=b,C=c,D=d,E=inputs[(i+4)%6],F=inputs[(i+5)%6] };
      Large(Api_T0.Large(source));
      Large(new Holder_T11 { Data=source }.ClearResult());
      Large(new Holder_T11 { Data=source }.Snapshot());
      Large(new Holder_T11 { Data=source }.Ordered());
      Large(source.AdjacentSnapshot());
      Large(new Holder_T11 { Data=source }.OrderedJump());
      Large(Api_T0.Spill(source));
      Api_T0.OutRecord(out var destination, ref source);
      Large(destination);
      var x=a; Api_T0.Byref(ref x, out var y); Emit(x,y);
      x=a; Api_T0.Byref(ref x, out x); Emit(x);
      Emit(new Explicit_T6 { B=b }.Explicit());
      Emit(new Pair_T1 { A=F(a), B=F(b) }.Bitwise());
      var literal = new Nested_T2();
      literal.Vector();
      Emit(B(literal.First.A), B(literal.First.B), B(literal.Second.A), B(literal.Second.B));
      Emit(new Pair_T1().Packed(D(wide[i])));
      var same = new Container_T10<Nested_T2>[0];
      Emit(Api_T0.Identity(same,same) ? 1u : 0u, Api_T0.Identity(same,null) ? 1u : 0u);
      object first = new object(), second = new object(), third = new object();
      ulong Id(object o) => o == null ? 0UL : ReferenceEquals(o, first) ? 1UL :
                            ReferenceEquals(o, second) ? 2UL : ReferenceEquals(o, third) ? 3UL : 4UL;
      var links = new Links_T14 { A=first, B=i == 0 ? null : i == 1 ? first : second, C=third };
      links.Slide();
      Emit(Id(links.A), Id(links.B), Id(links.C));
      links.ClearAdjacent();
      Emit(Id(links.A), Id(links.B), Id(links.C));
      links.A = links.B = first;
      links.ClearPair();
      Emit(Id(links.A), Id(links.B), Id(links.C));
      var options = new Options_T15();
      options.SetPair(D(wide[i]));
      Emit((uint)options.Mode, options.Number, options.Slice());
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
        cpu.mem_map(0x1000, 0x5000)
        cpu.mem_write(0x1000, code(BODIES[name][3]))
        cpu.reg_write(a64.UC_ARM64_REG_SP, 0x5000)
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
        expected.append(execute("StackPair", memory=[(0x5000, "<2I", (a,b))], outputs=("S0",)))
        padded = (a & 255) | ((0x5aa5ff ^ i) << 8) | (b << 32)
        word, = execute("PaddedCopy", [("X0", padded)], outputs=("X0",))
        high, = execute("PaddedHigh", [("X0", padded)], outputs=("W0",))
        expected.append([word & 255, word >> 32, high])
        expected.append(execute("LowSpill", [("Q0", a | b << 32)], outputs=("S0",)))
        expected.append(execute("LowLane", [("Q0", a | b << 32 | c << 64 | d << 96)], outputs=("S0",)))
        word, = execute("PaddedRead", [("X0", 0x3000)], [(0x3000, "<Q", (padded,))], outputs=("X0",))
        expected.append([word & 255, word >> 32])
        word, = execute("PaddedWrite", [("X0", 0x3000), ("X1", (d << 32) | c)], words=[(0x3000, "<Q")])
        expected.append([word & 255, word >> 32])
        expected.append(execute("DuoFloat", [("S0", a), ("S1", b)], outputs=("S0","S1")))
        word, = execute("DuoInt", [("X0", a | b << 32)], outputs=("X0",))
        expected.append([word & 0xffffffff, word >> 32])
        expected.append(execute("Native", [("X0", wide[i]), ("X1", wide[(i+1)%3])], outputs=("X0",)))
        expected.append(execute("EnumOut", [("X0", 0x3000), ("W1", a)], words=[(0x3000, "<I")]))
        expected.append(execute("NativePair", [("X0", wide[i]), ("X1", b | (a << 32))], outputs=("X0", "W1")))
        expected.append(execute("Nested", zip(s, (a, b, c, d)), outputs=s))
        expected.append(execute("Triple", zip(f, wide[i:] + wide[:i]), outputs=f))
        word, tail = execute("Mixed", [("X0", a | b << 32), ("X1", wide[i])], outputs=("X0", "X1"))
        expected.append([word & 0xffffffff, word >> 32, tail])
        payload = (a, b, c, d, inputs[(i+4)%6], inputs[(i+5)%6])
        expected.append(execute("Large", [("X0", 0x3000), ("X8", 0x4000)], [(0x3000, "<6I", payload)], words=[(0x4000, "<6I")]))
        expected.append(execute("ClearResult", [("X0", 0x3000), ("X8", 0x3010)], [(0x3010, "<6I", payload)], words=[(0x3010, "<6I")]))
        expected.append(execute("Snapshot", [("X0", 0x3000), ("X8", 0x4000)], [(0x3010, "<6I", payload)], words=[(0x4000, "<6I")]))
        expected.append(execute("Ordered", [("X0", 0x3000), ("X8", 0x3010)], [(0x3010, "<6I", payload)], words=[(0x3010, "<6I")]))
        # A shifted result overlaps the still-live tail of the input.
        expected.append(execute("AdjacentSnapshot", [("X0", 0x3000), ("X8", 0x3008)],
                                [(0x3000, "<6I", payload)], words=[(0x3008, "<6I")]))
        expected.append(execute("OrderedJump", [("X0", 0x3000), ("X8", 0x3010)],
                                [(0x3010, "<6I", payload)], words=[(0x3010, "<6I")]))
        expected.append(execute("Spill", [("X0", 0x3000), ("X8", 0x4000)], [(0x3000, "<6I", payload)], words=[(0x4000, "<6I")]))
        expected.append(execute("OutRecord", [("X0", 0x4000), ("X1", 0x3000)], [(0x3000, "<6I", payload)], words=[(0x4000, "<6I")]))
        expected.append(execute("Byref", [("X0", 0x3000), ("X1", 0x4000)], [(0x3000, "<I", (a,))], words=[(0x3000, "<I"), (0x4000, "<I")]))
        expected.append(execute("Byref", [("X0", 0x3000), ("X1", 0x3000)], [(0x3000, "<I", (a,))], words=[(0x3000, "<I")]))
        expected.append(execute("Explicit", [("X0", 0x3000)], [(0x3000, "<2I", (a, b))], outputs=("W0",)))
        expected.append(execute("Bitwise", [("X0", 0x3000)], [(0x3000, "<2I", (a, b))], outputs=("W0",)))
        expected.append(execute("Vector", [("X0", 0x3000)], [(0x1100, "<2Q", LITERAL)], words=[(0x3000, "<4I")]))
        expected.append(execute("Packed", [("X0", 0x3000), ("D0", wide[i])], outputs=("X0",)))
        expected.append(execute("Identity", [("X0", 0x3000), ("X1", 0x3000)], outputs=("W0",))
                        + execute("Identity", [("X0", 0x3000), ("X1", 0)], outputs=("W0",)))
        for name, initial in (("Slide", (1, i, 3)), ("ClearAdjacent", (1, 1, i)), ("ClearPair", (1, 1, i))):
            expected.append(execute(name, [("X0", 0x3000)], [(0x3010, "<3Q", initial)], words=[(0x3010, "<3Q")]))
        expected.append(execute("SetPair", [("X0", 0x3000), ("D0", wide[i])], words=[(0x3010, "<2I")])
                        + execute("Slice", [("X0", 0x3000)], [(0x3010, "<Q", (wide[i],))], outputs=("W0",)))
    assert [[int(x, 16) for x in line.split(",")] for line in managed.splitlines()] == expected


@pytest.mark.parametrize("words", [
    "3dc00400 3d800100 f9401009 f9000909",  # load after the first possibly aliasing write
    "3dc00400 f9401009 3d800100 f9000509",  # shifted tail
    "3dc00400 f9401009 3d800100",           # missing tail
    "3dc00400 f9401013 3d800100 f9000913",  # clobbered callee-saved x19
    "3dc00400 f9401008 3d800100 f9000908",  # clobbered x8
    "3dc00400 f9401009 3d800100 f9000909 f9000009",  # additional side effect
])
def test_indirect_snapshot_rejects_incomplete_or_aliased_transfers(words):
    with pytest.raises(Gap, match="indirect result aliasing"):
        lower(RegisteredLayout(with_holder=True), 11, 5, (), words + " d65f03c0")


def test_ordered_result_rejects_read_after_first_store_and_missing_field():
    layout = RegisteredLayout(with_holder=True)
    with pytest.raises(Gap, match="indirect result aliasing"):
        lower(layout, 11, 5, (), "a9007d1f b9401009 11000529 f9000909 d65f03c0")
    with pytest.raises(Gap, match="unassigned fields"):
        lower(layout, 11, 5, (), "b9401009 11000529 a9007d1f d65f03c0")


def test_whole_padded_field_copy_requires_matching_byte_offsets():
    layout = RegisteredLayout(with_holder=True)
    layout.members[5] = (Field(110, 5, "A", "byte", 0), Field(111, 5, "B", "long", 8),
                         Field(112, 5, "C", "long", 16))
    _, body = lower(layout, 11, 5, (), "9100400a 3dc00140 f9400949 3d800100 f9000909 d65f03c0")
    assert body == ["return this.@Data;"]
    with pytest.raises(Gap):
        lower(layout, 11, 5, (), "9100400a 3dc00140 f9400549 3d800100 f9000909 d65f03c0")


def test_native_integer_tail_padding_never_supplies_high_bits():
    with pytest.raises(Gap, match="unspecified argument extension"):
        lower(RegisteredLayout(with_holder=True), 0, "ulong", (12,), "aa0103e0 d65f03c0")


def test_packed_lane_transfer_declares_every_containing_member():
    from grea.recovery.code.arm64.lowering import ManagedAddress, Value
    from grea.recovery.code.arm64.player_aggregates import record_storage

    layout = RegisteredLayout(with_holder=True)
    lifter = Lowerer(layout, 0, definition(static=True, result="void", inputs=()), [], {}, ())
    # A value field reached through its owner: no whole-record use precedes it.
    receiver = Value(ManagedAddress(2, "field"), "this.@Holder", 64)
    regs = {}
    record_storage(lifter, "ldr", "x0", receiver, 8, regs, [], set())
    assert "packed-value-memory-transfer" in lifter.features
    assert {"Second", "A", "B"} <= {field.name for field in lifter.fields}


def test_closed_value_checks_registration_and_uses_the_instantiated_abi():
    from grea.recovery.code.arm64.behavior_records import record_description

    layout = RegisteredLayout(with_holder=True)
    closed = ClosedReference(16, ("double",))
    record = layout.value_record(closed)
    assert (record.size, record.alignment, record.hfa) == (16, 8, "double")
    assert record_description(layout, closed)["abi"] == "hfa"
    assert record_description(layout, ClosedReference(16, (5,)))["abi"] == "indirect"
    assert record_description(layout, ClosedReference(16, ("string",)))["abi"] == "words"
    with pytest.raises(Gap, match="arity"):
        layout.value_record(ClosedReference(16, ()))
    layout.bits[16] |= 0x10000
    with pytest.raises(Gap, match="generic value ABI"):
        layout.value_record(closed)
    layout.bits[16] = 0xc01
    layout.bits[5] |= 0x10000
    with pytest.raises(Gap, match="generic value ABI"):
        layout.value_record(ClosedReference(16, (5,)))
    layout.elf.data = layout.elf.data[:-4] + struct.pack("<I", 40)
    with pytest.raises(Gap, match="generic value ABI"):
        layout.value_record(closed)
    layout.elf.data = layout.elf.data[:-4] + bytes(4)
    layout.members[16] = (layout.members[16][0], Field(91, 16, "Last", None, 4))
    with pytest.raises(Gap, match="generic value ABI"):
        layout.value_record(closed)
    layout.descriptor = lambda _: (1, 0x130006)
    with pytest.raises(Gap, match="unbound generic"):
        layout.value_record(closed)


def test_whole_field_snapshot_never_splits_a_reference():
    layout = RegisteredLayout(with_holder=True)
    layout.members[5] = tuple(Field(110+i, 5, label, "object", 8*i) for i, label in enumerate("ABC"))
    _, body = lower(layout, *BODIES["Snapshot"])
    assert body == ["return this.@Data;"]
    # The same bytes using two W loads would split the last reference.
    with pytest.raises(Gap, match="indirect result aliasing"):
        lower(layout, 11, 5, (), "3dc00400 29442c09 3d800100 29022d09 d65f03c0")


def test_padded_word_requires_registered_extent_and_ignores_no_source_field():
    layout = RegisteredLayout(with_holder=True)
    with pytest.raises(Gap, match="unspecified argument extension"):
        lower(layout, 9, "ulong", (), "f9400000 d65f03c0")
    with pytest.raises(Gap, match="padding"):
        lower(layout, 9, "void", ("ulong",), "f9000001 d65f03c0")
    layout.types[9]["flags"] = 0
    with pytest.raises(Gap, match="padding"):
        lower(layout, *BODIES["PaddedRead"])


def test_concrete_closed_instance_member_uses_its_own_stride_and_bounds():
    layout = RegisteredLayout(with_holder=True)
    layout.members[11] = (Field(94, 11, "Data", None, 16),)
    layout.fields[94] = dict(typeIndex=101)
    for kind, op in (("float", "bd401400"), ("double", "fd400c00")):
        layout.signature_kind = lambda index: ClosedReference(16, (kind,)) if index == 101 else index
        lift, body = lower(layout, 11, kind, (), op + " d65f03c0")
        assert "closed-generic-value-abi" in lift.features and "this.@Data.@Last" in body[0]
    layout.members[11] += (Field(95, 11, "Overlap", "int", 28),)
    with pytest.raises(Gap, match="overlapping packed value"):
        lower(layout, 11, "double", (), "fd400c00 d65f03c0")


def test_indirect_snapshot_checks_source_types_and_reachable_reads():
    layout = RegisteredLayout(with_holder=True)
    with pytest.raises(Gap, match="indirect result aliasing"):
        lower(layout, 11, 5, (), "b9401009 11000529 a9007d1f 14000001 b9401009 f900091f b9000109 d65f03c0")
    with pytest.raises(Gap, match="indirect result aliasing"):
        lower(layout, 11, 5, (), "b9401009 11000529 a9007d1f 14000030 d65f03c0")
    layout.members[11] = tuple(Field(110+i, 11, label, "int" if i == 5 else "uint", 16 + 4*i)
                               for i, label in enumerate("ABCDEF"))
    with pytest.raises(Gap, match="indirect result aliasing"):
        lower(layout, *BODIES["Snapshot"])


def test_stack_only_fixture_copies_values_at_entry_and_boundary_without_boxing():
    from grea.recovery.code.arm64.behavior_boundary import stub_body
    from grea.recovery.code.arm64.behavior_records import record_description
    from grea.recovery.code.arm64.stack_fixtures import reflection_adapters

    layout = RegisteredLayout(with_holder=True)
    layout.bits[16] |= 0x10000
    layout.types[16]["flags"] |= 0x100
    closed = ClosedReference(16, ("uint",))
    layout.methods = [definition(0, "Echo", result=closed, inputs=(closed,))]
    record = record_description(layout, closed)
    with pytest.raises(Gap, match="by-value signature"):
        record_description(layout, closed, in_memory=True)
    with pytest.raises(Gap, match="generic value ABI"):
        layout.value_record(ClosedReference(16, (closed,)))
    mirror = record["snapshot"]
    binding = dict(nativeNoop=False, instance=False, argumentRecords={"0": record}, resultRecord=record)
    bundles = {"api.cs": b"        // MethodDef 0, 0x06000001\n"}
    reflection_adapters(layout, bundles, {"methods": {0: binding}})
    assert f"{mirror}.Capture(Echo_M0({mirror}.Restore(a0)))" in bundles["api.cs"].decode()
    assert b"@First = value.@First" in bundles["GreaStackSnapshots.cs"]
    shape = dict(kind="record", record=record, direction=None, name="@arg0")
    body = stub_body("MethodDef_0", dict(args=[shape], result=shape, csResult=layout.type_name(closed)))
    assert f"{mirror}.Capture(@arg0)" in body[0]
    assert f"{mirror}.Restore(global::Trace.EndBoundary<{mirror}>" in body[-1]
