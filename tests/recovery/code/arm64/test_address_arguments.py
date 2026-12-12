"""Address arguments must preserve the referent, writes and native lifetime."""

from collections import defaultdict
import os
import shutil
import struct
import subprocess

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
import pytest

from grea.recovery.code.arm64.corpus import render
from grea.recovery.code.arm64.layout import ByReference, Field, Gap, method_name
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.player_specializations import projected_signature_kind

from .test_aggregate_abi import RegisteredLayout, code
from .test_methods import definition

REF, OUT, IN = (ByReference("uint", mode) for mode in ("ref", "out", "in"))
RET = "d65f03c0"
# Isolated AArch64 methods at their linked addresses.
BODIES = [
    ("FieldRef", 0x1000, 0, False, "void", (), "91004000 14000021"),
    ("FieldOut", 0x1008, 0, False, "void", (), "91004000 14000023"),
    ("ForwardOut", 0x1010, 0, True, "void", (OUT,), "14000022"),
    ("StackRef", 0x1014, 0, True, "uint", ("uint",),
     "d10083ff a9017bf3 b9000fe0 910033e0 94000019 b9400fe0 a9417bf3 910083ff " + RET),
    ("StackOut", 0x1038, 0, True, "uint", (),
     "d10083ff a9017bf3 910033e0 94000015 b9400fe0 a9417bf3 910083ff " + RET),
    ("FieldIn", 0x1058, 0, False, "uint", (), "91004000 14000012"),
    ("RecordRef", 0x1060, 0, False, "void", (), "91006000 14000012"),
    ("ForwardValue", 0x1068, 0, True, "uint", (5,), "14000015"),
    ("ScalarReceiver", 0x106c, 0, False, "uint", (), "91004000 14000015"),
    ("RecordReceiver", 0x1074, 0, False, "uint", (), "91006000 14000015"),
    ("NestedField", 0x107c, 0, False, "uint", (), "91007000 b9400000 " + RET),
    ("Ref", 0x1088, 0, True, "void", (REF,), "b9400008 11000508 b9000008 " + RET),
    ("Out", 0x1098, 0, True, "void", (OUT,), "528000e8 b9000008 " + RET),
    ("In", 0x10a4, 0, True, "uint", (IN,), "b9400000 " + RET),
    ("Record", 0x10ac, 0, True, "void", (ByReference(5, "ref"),), "b9400408 11000508 b9000408 " + RET),
    ("Value", 0x10bc, 0, True, "uint", (5,), "b9401400 " + RET),
    ("Wrapper", 0x10c4, 8, False, "uint", (), "b9400000 " + RET),
    ("Getter", 0x10cc, 5, False, "uint", (), "b9400400 " + RET),
]


def fixture():
    layout = RegisteredLayout()
    layout.members[0] = (Field(98, 0, "Slot", "uint", 16), Field(99, 0, "Data", 5, 24))
    layout.members[8] = (Field(97, 8, "Value", "uint", 0),)
    raw = bytearray(layout.elf.data)
    struct.pack_into("<I", raw, 8 * 4, 20)
    layout.elf.extents = {}
    targets, entries = {}, {}
    for index, (name, address, owner, static, kind, params, words) in enumerate(BODIES):
        method = dict(definition(index, name, static, kind, params), declaringType=owner)
        body = code(words)
        layout.elf.extents[address] = (len(raw), len(body))
        targets[address] = method
        entries[name] = address, method, body
        raw.extend(body)
    layout.elf.data = bytes(raw)
    return layout, targets, entries


def project(layout, targets, entry):
    address, method, body = entry
    decoded = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(body, address)
    ops = [(pc, op, args) for pc, _, op, args in decoded]
    lower = Lowerer(layout, method["declaringType"], method, ops, targets, ())
    return lower, lower.lower()


@pytest.mark.parametrize(("name", "needle"), [
    ("FieldRef", "ref this.@Slot"), ("FieldOut", "out this.@Slot"), ("ForwardOut", "out @p0"),
    ("StackRef", "ref v1"), ("StackOut", "out v1"), ("FieldIn", "in this.@Slot"),
    ("RecordRef", "ref this.@Data"), ("ForwardValue", "Value_M15(@p0)"),
    ("ScalarReceiver", "new Tiny_T8 { @Value = this.@Slot }"),
    ("RecordReceiver", "this.@Data.Getter_M17()"), ("NestedField", "this.@Data.@B"),
])
def test_call_uses_the_proven_storage(name, needle):
    layout, targets, entries = fixture()
    _, body = project(layout, targets, entries[name])
    assert needle in "\n".join(body)


@pytest.mark.parametrize(("kind", "ops", "reason"), [
    ((), ["add x0, x0, #0x11", "b #0x1088"], "field layout"),
    ((0,), ["add x0, x0, #0x10", "b #0x1088"], "non-null field address"),
    ((IN,), ["b #0x1088"], "unproven address argument"),
    ((IN,), ["str wzr, [x0]", "ret"], "read-only managed address"),
    ((OUT,), ["b #0x1088"], "unassigned out parameter"),
    ((), ["sub sp, sp, #16", "mov x0, sp", "add sp, sp, #16", "b #0x1098"], "private stack argument"),
    ((), ["sub sp, sp, #16", "mov x0, sp", "b #0x1088"], "unassigned private stack argument"),
    ((), ["sub sp, sp, #16", "str xzr, [sp]", "add x0, sp, #4", "b #0x1098"], "overlapping private stack argument"),
])
def test_rejects_unproven_call_or_storage(kind, ops, reason):
    layout, targets, _ = fixture()
    method = definition(static=bool(kind) or ops[0].startswith("sub"), result="void", inputs=kind)
    instructions = [(0x2000 + 4 * i, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
    with pytest.raises(Gap, match=reason):
        Lowerer(layout, 0, method, instructions, targets, ()).lower()


def test_signed_in_descriptor_needs_readonly_storage():
    layout, _, _ = fixture()
    layout.descriptor = lambda _: (0, 0x20080001)
    assert projected_signature_kind(layout.signature_registration.__class__(layout=layout, elf=layout.elf), 0) == ByReference("int", "in")


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and the .NET 8 SDK")
def test_address_patterns_match_unicorn(tmp_path):
    unicorn = pytest.importorskip("unicorn")
    from unicorn import arm64_const as abi

    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip(".NET SDK unavailable")
    layout, targets, entries = fixture()
    methods, fields, types = defaultdict(list), set(), set()
    for name, entry in entries.items():
        lift, body = project(layout, targets, entry)
        method = entry[1]
        params = ", ".join(f"{layout.type_name(kind)} @{label}" for kind, label in lift.params)
        signature = (f"public {'static ' if lift.static else ''}{layout.type_name(lift.result)} "
                     f"{method_name(method)}({params})")
        methods[lift.owner].append((signature, body, "synthetic AArch64 body"))
        fields.update(lift.fields)
        types.update(lift.types)
    render(layout, methods, fields, types, set(), tmp_path)

    calls = [
        ("FieldRef", "obj.{call}(); Emit(obj.Slot);", False, 0x3010),
        ("FieldOut", "obj.{call}(); Emit(obj.Slot);", False, 0x3010),
        ("ForwardOut", "Api_T0.{call}(out var result); Emit(result);", False, 0x3000),
        ("StackRef", "Emit(Api_T0.{call}(input));", True, None),
        ("StackOut", "Emit(Api_T0.{call}());", False, None),
        ("FieldIn", "Emit(obj.{call}());", False, None),
        ("RecordRef", "obj.{call}(); Emit(obj.Data.B);", False, 0x301c),
        ("ForwardValue", "Emit(Api_T0.{call}(obj.Data));", False, None),
        ("ScalarReceiver", "Emit(obj.{call}());", False, None),
        ("RecordReceiver", "Emit(obj.{call}());", False, None),
        ("NestedField", "Emit(obj.{call}());", False, None),
    ]
    vectors = (0, 1, 0x7fffffff, 0x80000000, 0xffffffff)
    lines = ["using System;", "using GreaRecovered.Arm64;", "static class Harness {",
             'static void Emit(uint bits) => Console.WriteLine(bits.ToString("x"));', "static void Main() {"]
    for value in vectors:
        for name, expression, _, _ in calls:
            lines.extend(["{", f"uint input = {value}u;",
                          "var obj = new Api_T0 { Slot = input, Data = new Large_T5 { B = input, F = input } };",
                          expression.format(call=method_name(entries[name][1])), "}"])
    (tmp_path / "Harness.cs").write_text("\n".join([*lines, "}}"]))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    result = subprocess.run([dotnet, "build", "--nologo", "-v:q"], cwd=tmp_path, text=True,
                            capture_output=True, timeout=90, env={**os.environ,
                            "DOTNET_CLI_HOME": str(tmp_path / "dotnet-home"), "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
    assert result.returncode == 0, result.stdout + result.stderr
    managed = subprocess.check_output([dotnet, "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True)
    expected = []
    for value in vectors:
        for name, _, scalar_arg, memory_result in calls:
            cpu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
            cpu.mem_map(0x1000, 0x5000)
            for address, _, body in entries.values():
                cpu.mem_write(address, body)
            at = 0x3018 if name == "ForwardValue" else 0x3000
            for offset in (0x10, 0x1c, 0x2c):
                cpu.mem_write(0x3000 + offset, struct.pack("<I", value))
            cpu.reg_write(abi.UC_ARM64_REG_X0, value if scalar_arg else at)
            cpu.reg_write(abi.UC_ARM64_REG_SP, 0x5000)
            cpu.reg_write(abi.UC_ARM64_REG_LR, 0x2000)
            cpu.emu_start(entries[name][0], 0x2000, count=64)
            assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x2000
            expected.append(int.from_bytes(cpu.mem_read(memory_result, 4), "little") if memory_result else
                            cpu.reg_read(abi.UC_ARM64_REG_W0))
    assert [int(line, 16) for line in managed.splitlines()] == expected
