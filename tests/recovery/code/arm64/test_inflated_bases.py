"""Synthetic v29 registrations for shared generic base declarations."""

import json
import os
import struct
import subprocess
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.address_fixtures import fixture_fields
from grea.recovery.code.arm64.behavior_cases import Cases, SCALARS
from grea.recovery.code.arm64.corpus import render
from grea.recovery.code.arm64.layout import ClosedReference, Field, Gap, Layout
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.player_specializations import projected_signature_kind

from .test_methods import definition


class Chain(Layout):
    """Leaf -> Link<uint> -> Base<uint> -> Root. Other uses Root instead of uint."""

    def __init__(self):
        names = ["Root", "Base", "Link", "Leaf", "Other"]
        self.names = [("", name) for name in names]
        self.assembly = ["Fixture"] * 5
        self.types = [dict(name=name, flags=0, parentTypeIndex=parent, genericContainerIndex=container,
                           fieldStart=start, fieldCount=count)
                      for name, (parent, container, start, count) in zip(names, (
                          (0, -1, 0, 1), (1, 0, 1, 1), (7, 1, 2, 0), (8, -1, 2, 1), (9, -1, 3, 1)
                      ), strict=True)]
        self.bits = [0xc00] * 5
        self.fields = [dict(index=i, typeIndex=index) for i, index in enumerate([2, 3, 2, 2])]
        self.members = [(Field(0, 0, "tag", "uint", 16),), (Field(1, 1, "value", None, 0),), (),
                        (Field(2, 3, "value", "uint", 24),), (Field(3, 4, "value", "uint", 32),)]
        self.size_ptrs, self.type_ptrs = 0x100, 0x200
        self.descriptors = [(0, 28), (0, 18), (0, 9), (0, 19), (1, 19), (1, 18), (2, 18),
                            (0, 21), (0, 21), (0, 21)]
        pointers = {self.size_ptrs + i * 8: 0x300 + 4 * i for i in range(5)}
        pointers.update({self.type_ptrs + i * 8: 0x400 + 16 * i for i in range(10)})
        for i, (tid, arg) in enumerate(((5, 4), (6, 2), (6, 1))):
            klass = 0x500 + i * 32
            pointers[0x400 + (7 + i) * 16] = klass
            pointers[klass] = 0x400 + tid * 16
            pointers[klass + 8] = 0x600 + i * 16
            pointers[klass + 16] = 0
            pointers[0x600 + i * 16] = 0x400 + arg * 16
        self.elf = SimpleNamespace(data=struct.pack("<5I", 24, 0, 0, 32, 40), pointer=pointers.__getitem__,
                                   offset=lambda addr, _: addr - 0x300, table=lambda addr, _: (1, addr))
        self.signature_registration = SimpleNamespace(
            layout=self, elf=self.elf, type_pointers={0x400 + i * 16: i for i in range(10)},
            generic_parameters=lambda tid: (tid - 1, ("U",)),
            parent=lambda tid: self.signature_kind(self.types[tid]["parentTypeIndex"]),
            generic_type=lambda index, context: projected_signature_kind(
                self.signature_registration, index, context=context))

    def descriptor(self, index):
        datum, code = self.descriptors[index]
        return datum, code << 16

    def instance_fields(self, owner):
        return self.members[owner]

    def parameters(self, method, resolve=None):
        return [(kind, "arg") for kind in method["inputs"]]

    def signature_kind(self, index):
        if index == "uint":
            return index
        return super().signature_kind(index)


def lift(layout, owner=3, *, offset=20, register="w"):
    kind = "uint" if owner == 3 else 0
    ops = [(0x1000, "str", f"{register}1, [x0, #{offset}]"),
           (0x1004, "ldr", f"{register}0, [x0, #{offset}]"), (0x1008, "ret", "")]
    lower = Lowerer(layout, owner, definition(static=False, result=kind, inputs=(kind,)), ops, {}, ())
    return lower, lower.lower()


def test_tail_padding_and_shared_declarations(tmp_path):
    layout = Chain()
    assert layout.instance_layouts.audit() == dict(types=3, inferred=3, explicit=0)
    scalar, body = lift(layout)
    other, _ = lift(layout, 4, offset=24, register="x")
    assert body[0] == "((Base_T1<uint>)(this)).@value = @arg;"
    assert other.receiver_bases == {4: ClosedReference(2, (0,)), 2: ClosedReference(1, ("T0",))}
    render(layout, {}, scalar.fields | other.fields | set(layout.members[3]), {3, 4}, set(), tmp_path,
           receiver_bases=scalar.receiver_bases | other.receiver_bases)
    files = tmp_path / "Sources/Fixture"
    assert (files / "Base_T1.cs").read_text().count("public T0 @value;") == 1
    assert "public new uint @value;" in (files / "Leaf_T3.cs").read_text()
    assert "Link_T2<T0> : Base_T1<T0>" in (files / "Link_T2.cs").read_text()
    row = dict(methodIndex=1, status="generated", fields=[1], features=sorted(scalar.features),
               closedReceiverBases=[[tid, layout.type_name(parent)] for tid, parent in
                                    (scalar.receiver_bases | other.receiver_bases).items()])
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps(row))
    cases = Cases(layout, ledger, "Fixture")
    assert cases.fields(3, [1])["1"]["offset"] == 20
    spec = fixture_fields(cases, 4, ["1"], SCALARS, 64)["1"]
    assert spec["offset"] == 24 and spec["declaringType"] == "Fixture.Base_T1<Fixture.Root_T0>"


@pytest.mark.parametrize("issue", ("offset", "size", "explicit", "pointer", "parameter", "width", "missing"))
def test_conflicting_instance_evidence_is_rejected(issue):
    layout = Chain()
    if issue == "offset":
        layout.members[1] = (Field(1, 1, "value", None, 24),)
    elif issue == "size":
        layout.elf.data = struct.pack("<5I", 24, 0, 0, 40, 40)
    elif issue == "explicit":
        layout.types[1]["flags"] = 16
    elif issue == "parameter":
        layout.descriptors[3] = (1, 19)
    elif issue == "pointer":
        layout.descriptors[3] = (0, 15)
    elif issue == "missing":
        layout.members[1] = ()
    with pytest.raises(Gap):
        lift(layout, register="x" if issue == "width" else "w")


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_generic_writeback_matches_native(tmp_path):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, arm64_const as abi

    _, body = lift(Chain())
    # STR W1,[X0,#20]; LDR W0,[X0,#20]; RET
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(0x1000, 0x3000)
    cpu.mem_write(0x1000, struct.pack("<3I", 0xb9001401, 0xb9401400, 0xd65f03c0))
    expected = []
    source = ["class Base_T1<T0> { public T0 value; }", "class Leaf : Base_T1<uint> {",
              "public new uint value = 9;", "uint Run(uint arg) {", *body, "}", "static void Main() {"]
    for value in (0, 1, 0x80000000, 0xffffffff):
        cpu.mem_write(0x3014, struct.pack("<II", 7, 9))
        cpu.reg_write(abi.UC_ARM64_REG_X0, 0x3000)
        cpu.reg_write(abi.UC_ARM64_REG_X1, value)
        cpu.reg_write(abi.UC_ARM64_REG_LR, 0x2000)
        cpu.emu_start(0x1000, 0x2000, count=4)
        assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x2000
        expected.append("{} {} {}".format(cpu.reg_read(abi.UC_ARM64_REG_W0),
                                          *struct.unpack("<II", cpu.mem_read(0x3014, 8))))
        source.extend(["{ var obj = new Leaf();", f"var r = obj.Run({value}u);",
                       'System.Console.WriteLine($"{r} {((Base_T1<uint>)obj).value} {obj.value}"); }'])
    (tmp_path / "Check.cs").write_text("\n".join([*source, "}}"]))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1")
    actual = subprocess.check_output(["dotnet", "run", "--verbosity", "quiet"], cwd=tmp_path,
                                     text=True, timeout=90, env=env)
    assert actual.splitlines()[-len(expected):] == expected
