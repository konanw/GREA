"""Closed receivers keep a single generic field declaration across instantiations."""

import os
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.address_fixtures import fixture_fields
from grea.recovery.code.arm64.layout import ClosedReference, Field, Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer

from .test_methods import Layout, definition


class ContainerLayout(Layout):
    types = [dict(genericContainerIndex=-1), dict(genericContainerIndex=0, flags=0, parentTypeIndex=0,
                                                fieldStart=0, fieldCount=3)]
    bits = [0, 0]
    type_ptrs = 0
    fields = [dict(index=i, typeIndex=i + 1) for i in range(3)]
    elf = SimpleNamespace(pointer=lambda addr: addr + 8)

    def __init__(self, offset=0, parameter=4):
        self.offset = offset
        self.parameter = parameter
        self.signature_registration = SimpleNamespace(
            layout=self, generic_parameters=lambda owner: (4, ("U",)), type_pointers={24: 4},
            generic_type=lambda index, closed: {0: "object", 1: ReferenceVector(closed.arguments[0]),
                                                 2: "int", 3: "int"}[index])

    def descriptor(self, index):
        return self.parameter, (0x1c, 0x1d, 8, 8, 0x13)[index] << 16

    def kind(self, index):
        return "object" if index == 0 else index

    def instance_fields(self, owner):
        return (Field(0, owner, "items", None, 0), Field(1, owner, "size", "int", self.offset),
                Field(2, owner, "revision", "int", 0))

    def is_ref(self, kind):
        return isinstance(kind, (ClosedReference, ReferenceVector)) or super().is_ref(kind)


def lift(layout, code, element="int"):
    method = definition(result="void", inputs=(ClosedReference(1, (element,)),))
    instructions = [(0x1000 + 4 * i, *text.partition(" ")[::2]) for i, text in enumerate(code)]
    lower = Lowerer(layout, 0, method, instructions, {}, ())
    return lower, lower.lower()


CLEAR = ["cbz x0, #0x1014", "ldp w8, w9, [x0, #0x18]", "add w9, w9, #1",
         "stp wzr, w9, [x0, #0x18]", "ldr x1, [x0, #0x10]", "ret"]


def test_paired_closed_slots_and_shared_array_declaration():
    lower, body = lift(ContainerLayout(), CLEAR)
    assert "var v1 = @p0.@size;" in body and "@p0.@size = (int)(0u);" in body
    assert "@p0.@revision = (v2 + 1);" in body
    other, _ = lift(ContainerLayout(), CLEAR, "string")
    assert lower.fields == other.fields
    assert Field(0, 1, "items", ReferenceVector("T0"), 16) in lower.fields
    assert "closed-receiver-field" in lower.features
    cases = SimpleNamespace(layout=ContainerLayout(), scalar=lambda kind: kind)
    fields = fixture_fields(cases, ClosedReference(1, ("int",)), ["1", "2"], {"int": 4}, 128)
    assert [slot["offset"] for slot in fields.values()] == [24, 28]


@pytest.mark.parametrize("layout, code, reason", [
    (ContainerLayout(), ["nop", *CLEAR[1:]], "non-null closed"),
    (ContainerLayout(), [CLEAR[0], "ldr x8, [x0, #0x18]", *CLEAR[2:]], "width or bank"),
    (ContainerLayout(32), CLEAR, "conflicting closed"),
    (ContainerLayout(parameter=5), CLEAR, "unbound closed receiver array"),
])
def test_closed_slot_requires_receiver_and_exact_layout(layout, code, reason):
    with pytest.raises(Gap, match=reason):
        lift(layout, code)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_receiver_writeback_matches_native(tmp_path):
    import struct
    import subprocess

    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, arm64_const as abi

    from .test_array_elements import lift as lift_array
    from .test_nonnull import evidence

    # CBZ X0, return; LDP W8,W9; ADD W9,W9,#1; STP WZR,W9; LDR X1; RET.
    words = (0xb40000a0, 0x29432408, 0x11000529, 0x2903241f, 0xf9400801, 0xd65f03c0)
    # CBZ X0, return; LDR W8, Length; CMP W8,#1; B.LS return; STR WZR, element[1]; RET.
    store = (0xb40000a0, 0xb9401808, 0x7100051f, 0x54000049, 0xb900241f, 0xd65f03c0)
    _, proof = evidence({0x1000: words}, {})
    ops = [f"{op} {args}".rstrip() for op, args in proof.runtime.instructions(0x1000)]
    assert ops == CLEAR
    _, body = lift(ContainerLayout(), ops)
    _, proof = evidence({0x1000: store}, {})
    _, array_body = lift_array([f"{op} {args}".rstrip()
                                for op, args in proof.runtime.instructions(0x1000)])
    vectors = (0, 1, 0x7fffffff, 0x80000000, 0xffffffff)
    lines = ["using System;", "class Box<T0> { public T0[] items; public int size, revision; }",
             "class Check { static void Clear(Box<int> p0) { unchecked {", *body, "} }",
             "static void Reset(uint[] p0) { unchecked {", *array_body, "} }",
             "static void Main() { Clear(null); Reset(null);"]
    expected = []
    for value in vectors:
        lines.extend(["{", f"var obj = new Box<int> {{ size=3, revision=unchecked((int){value}u) }};",
                      'Clear(obj); Console.WriteLine($"{obj.size:x} {obj.revision:x}");', "}"])
        cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x3000)
        cpu.mem_write(0x1000, struct.pack("<6I", *words))
        cpu.mem_write(0x3018, struct.pack("<II", 3, value))
        cpu.reg_write(abi.UC_ARM64_REG_X0, 0x3000)
        cpu.reg_write(abi.UC_ARM64_REG_LR, 0x2000)
        cpu.emu_start(0x1000, 0x2000, count=10)
        assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x2000
        expected.append("{:x} {:x}".format(*struct.unpack("<II", cpu.mem_read(0x3018, 8))))
    for count in range(4):
        lines.extend(["{", f"var a = new uint[{count}]; if (a.Length > 1) a[1] = 7;",
                      "Reset(a); Console.WriteLine(a.Length > 1 ? a[1] : 7u);", "}"])
        cpu.mem_write(0x1100, struct.pack("<6I", *store))
        cpu.mem_write(0x3018, struct.pack("<QII", count, 0, 7))
        cpu.reg_write(abi.UC_ARM64_REG_X0, 0x3000)
        cpu.emu_start(0x1100, 0x2000, count=10)
        assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x2000
        expected.append(str(int.from_bytes(cpu.mem_read(0x3024, 4), "little")))
    (tmp_path / "Check.cs").write_text("\n".join([*lines, "}}"]))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1")
    subprocess.run(["dotnet", "build", "--nologo", "-v:q"], cwd=tmp_path, env=env, timeout=90, check=True)
    actual = subprocess.check_output(["dotnet", "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True, env=env)
    assert actual.splitlines() == expected


def test_inlined_closed_field_hot_fixture_needs_only_registered_method_specs():
    from grea.recovery.code.arm64.behavior_cases import Cases

    elf = SimpleNamespace(zero_byte=lambda addr: addr == 128, relro=[])
    slots = {16: (16, 6, 1), 24: (24, 5, 2)}
    layout = SimpleNamespace(elf=elf, globals=SimpleNamespace(direct_slot=slots.__getitem__))
    row = dict(features=["closed-receiver-field"], metadataGuards={"128": [16]})
    cases = SimpleNamespace(layout=layout, boundary_mode=True, address_fixtures=True, rows={1: row})
    steps = [dict(method=1)]
    assert Cases.cached_method_specs(cases, steps) == dict(flags=[128], slots=[16])
    row["metadataGuards"] = {"128": [16, 24]}
    assert Cases.cached_method_specs(cases, steps, optional=True) is None
    row["metadataGuards"] = {"129": [16]}
    with pytest.raises(ValueError, match="isolated writable storage"):
        Cases.cached_method_specs(cases, steps)


class DerivedContainer(ContainerLayout):
    types = [dict(genericContainerIndex=-1, flags=0, parentTypeIndex=0),
             dict(ContainerLayout.types[1], parentTypeIndex=5)]
    size_ptrs = 0x100

    def __init__(self, *, size=40, offset=48):
        super().__init__(offset=offset)
        self.elf = SimpleNamespace(data=size.to_bytes(4, "little"), pointer=lambda p: 0x200,
                                   offset=lambda address, width: 0)
        self.signature_registration.parent = lambda owner: "object"
        self.signature_registration.generic_type = lambda index, closed: {
            5: 0, 1: ClosedReference(1, closed.arguments), 2: "int", 3: "int"}[index]

    def kind(self, index):
        return 0 if index == 5 else super().kind(index)

    def descriptor(self, index):
        return (0, 0x150000) if index == 1 else super().descriptor(index)


def test_nested_closed_reference_after_a_registered_base():
    from grea.recovery.code.arm64.receiver_fields import closed_fields

    layout = DerivedContainer()
    code = ["cbz x0, #0x100c", "ldr x8, [x0, #0x28]", "str x8, [x0, #0x28]", "ret"]
    lower, body = lift(layout, code)
    assert "@p0.@items = v1;" in body
    assert lower.fields == {Field(0, 1, "items", ClosedReference(1, ("T0",)), 40)}
    for element in ("int", "string"):
        closed = ClosedReference(1, (element,))
        slots = closed_fields(layout, closed)
        assert slots[40] == (next(iter(lower.fields)), closed)
        assert slots[48][1] == "int"
    with pytest.raises(Gap, match="unbound closed"):
        lift(layout, [code[0], "ldr x8, [x0, #0x10]", "nop", "ret"])


@pytest.mark.parametrize("size, offset", [(0, 48), (39, 48), (40, 56)])
def test_closed_prefix_rejects_unregistered_or_conflicting_base_size(size, offset):
    from grea.recovery.code.arm64.receiver_fields import closed_fields

    with pytest.raises(Gap, match="closed receiver"):
        closed_fields(DerivedContainer(size=size, offset=offset), ClosedReference(1, ("int",)))


def test_heap_fields_bind_to_exact_closed_allocations():
    from grea.recovery.code.arm64.behavior_allocations import HeapCases

    def heap(layout):
        layout.type_name = str
        cases = SimpleNamespace(layout=layout, namespace="N", type_name=str, scalar=lambda k: k, boundary_mode=False)
        return HeapCases(cases, ())

    fixture = heap(ContainerLayout())
    first = ClosedReference(1, ("int",))
    other = ClosedReference(1, ("string",))
    fixture.allocated_fields(first, {0, 1})
    fixture.allocated_fields(other, {2})
    assert fixture.type(first) == dict(size=32, fields={
        "0": dict(name="items", offset=16, kind="reference", width=8),
        "1": dict(name="size", offset=24, kind="int", width=4),
    })
    assert fixture.type(other)["fields"] == {"2": dict(name="revision", offset=28, kind="int", width=4)}
    with pytest.raises(Gap, match="lacks a closed"):
        fixture.allocated_fields(first, {3})
    with pytest.raises(Gap, match="conflicting closed"):
        heap(ContainerLayout(32)).allocated_fields(first, {1})


def test_closed_array_prefix_binds_value_elements_without_player_element_support():
    from grea.recovery.code.arm64.receiver_fields import closed_fields

    layout = ContainerLayout()
    layout.bits = [0, 0, 0xc01]
    layout.signature_registration.generic_type = lambda index, context: {0: "object", 2: "int", 3: "int"}[index]
    fields = closed_fields(layout, ClosedReference(1, (2,)))
    assert fields[16][0].kind == ReferenceVector("T0")
    assert fields[16][1] == ReferenceVector(2)
    assert fields[24][0].name == "size"


def test_complete_closed_layout_reuses_base_tail_and_inflates_var():
    from grea.recovery.code.arm64.receiver_fields import closed_fields
    from .test_inflated_bases import Chain

    layout = Chain()
    scalar, reference = ClosedReference(1, ("uint",)), ClosedReference(1, (0,))
    assert closed_fields(layout, scalar) == {20: (Field(1, 1, "value", "T0", 20), "uint")}
    assert closed_fields(layout, reference) == {24: (Field(1, 1, "value", "T0", 24), 0)}
    assert not closed_fields(layout, reference, through=20)
    layout = Chain()
    layout.members[1] = (Field(1, 1, "value", None, 24),)
    with pytest.raises(Gap, match="conflicting registered instance offset"):
        closed_fields(layout, scalar)


def test_closed_header_needs_exact_registered_interface_edge():
    from grea.recovery.code.arm64.indirect_dispatch import dispatch_load
    from grea.recovery.code.arm64.interface_dispatch import InterfaceClass, dispatch_contract
    from grea.recovery.code.arm64.lowering import Value
    from .test_inflated_bases import Chain

    layout = Chain()
    layout.types[1].update(interfacesCount=1)
    layout.types[2].update(flags=0xa0, parentTypeIndex=-1, methodCount=0, methodStart=0)
    layout.globals = SimpleNamespace(direct_slot=lambda slot: (slot, 1, 8))
    layout.signature_registration.interfaces = lambda owner: (ClosedReference(2, owner.arguments),)
    lower = SimpleNamespace(layout=layout, bindings=SimpleNamespace(open_closure=True), declared_bases=set(),
                            types=set(), features=set(), receiver_bases={})
    layout.meta_reg = 1
    regs = {}
    receiver = Value(ClosedReference(1, ("uint",)), "item", 64, nonnull=True)
    assert dispatch_load(lower, "ldr", "x8", receiver, 0, regs)
    assert regs["g8"].kind == InterfaceClass(receiver)
    assert dispatch_contract(lower, receiver.kind, 64) == ClosedReference(2, ("uint",))
    assert lower.declared_bases == {(1, ClosedReference(2, ("T0",)))}
    with pytest.raises(Gap, match="interface class differs"):
        dispatch_contract(lower, ClosedReference(1, (0,)), 64)
    assert not dispatch_load(lower, "ldr", "x8", Value(receiver.kind, "item", 64), 0, regs)


def test_closed_heap_recomputes_selected_nested_instantiations():
    from grea.recovery.code.arm64.behavior_allocations import HeapCases
    from .test_inflated_bases import Chain

    layout = Chain()
    cases = SimpleNamespace(layout=layout, namespace="N", type_name=str, scalar=lambda k: k, boundary_mode=False)
    fixture = HeapCases(cases, ())
    inner = ClosedReference(1, ("uint",))
    outer = ClosedReference(1, (inner,))
    assert fixture.allocated_fields(outer, {1}) == {inner}
    assert fixture.allocated_fields(inner, {1}) == set()
    assert fixture.type(outer)["fields"]["1"]["offset"] == 24
    assert fixture.type(inner)["fields"]["1"]["offset"] == 20
    assert fixture.type(outer)["size"] == 32 and fixture.type(inner)["size"] == 24
