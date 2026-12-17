"""Exercise PTR registration and ordered accesses to a pinned scalar buffer."""

import os
import struct
import subprocess

import pytest

from grea.recovery.code.arm64.layout import Field, Gap, Layout, Pointer
from grea.recovery.code.arm64.lowering import ManagedAddress, Value
from grea.recovery.code.arm64.player_specializations import projected_signature_kind
from grea.recovery.code.arm64.registered_pointers import pointer_expression

from .test_aggregate_abi import RegisteredLayout, code, lower


def pointer_layout(element=9):
    layout = RegisteredLayout(with_holder=True)
    layout.type_ptrs = 0x1000
    layout.descriptor = lambda index: (0, (15 if index == 0 else element) << 16)
    layout.signature_registration.type_pointers = {layout.elf.pointer(layout.elf.pointer(layout.type_ptrs)): 1}
    layout.signature_kind = lambda index: projected_signature_kind(layout.signature_registration, index) if index == 0 else index
    layout.members[11] = (Field(101, 11, "Buffer", None, 16),)
    layout.fields[101] = dict(typeIndex=0)
    return layout


def test_registered_pointer_field_requires_a_unique_complete_word():
    layout = pointer_layout()
    assert layout.signature_kind(0) == Pointer("uint")
    assert Layout.type_name(layout, layout.signature_kind(0)) == "uint*"
    lift, body = lower(layout, 11, Pointer("uint"), (), "f9400800 d65f03c0")
    assert "registered-pointer" in lift.features and body == ["var v1 = this.@Buffer;", "return v1;"]
    _, body = lower(layout, 11, "void", (Pointer("uint"),), "f9000801 d65f03c0")
    assert body[0] == "this.@Buffer = @p0;"
    layout.members[11] += (Field(102, 11, "Overlap", "int", 20),)
    with pytest.raises(Gap, match="overlapping"):
        lower(layout, 11, Pointer("uint"), (), "f9400800 d65f03c0")
    layout.signature_registration.type_pointers.clear()
    with pytest.raises(Gap, match="unbound"):
        layout.signature_kind(0)


@pytest.mark.parametrize("element", [2, 14, 28, 0x2008])
def test_non_scalar_or_modified_pointer_target_stays_blocked(element):
    with pytest.raises(Gap):
        pointer_layout(element).signature_kind(0)


def test_pointer_does_not_convert_managed_addresses_or_read_partial_elements():
    for kind in ("nint", "ulong", Pointer("byte"), ManagedAddress("uint", "ref")):
        with pytest.raises(Gap, match="pointer conversion"):
            pointer_expression(Value(kind, "p", 64), Pointer("uint"))
    for element in ("void", "uint"):
        with pytest.raises(Gap, match="pointer access"):
            lower(pointer_layout(), 0, "byte", (Pointer(element),), "39400000 d65f03c0")
    with pytest.raises(Gap):
        lower(pointer_layout(), 0, "nint", (Pointer("byte"),), "d65f03c0")


@pytest.mark.skipif(os.getenv("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET")
def test_pinned_pointer_reads_and_writes_match_unicorn(tmp_path):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, arm64_const as abi

    # LDR W8,[X0,#4]; STR W1,[X0,#4]; LDR W9,[X0,#4]; EOR W0,W9,W8; RET
    words = "b9400408 b9000401 b9400409 4a080120 d65f03c0"
    layout = pointer_layout()
    lift, body = lower(layout, 0, "uint", (layout.signature_kind(0), "uint"), words)
    assert "registered-pointer-access" in lift.features
    source = ["using System; unsafe class Run { static uint Call(uint* p0, uint p1) { unchecked {",
              *body, "}} static void Main() {"]
    expected = []
    for n in (0, 1, 0x80000000, 0xffffffff):
        source.extend(["{ uint[] data = {7, 0xdeadbeef, 9}; fixed (uint* p = data) {",
                       f"var r = Call(p, {n}u);", 'Console.WriteLine($"{r} {p[0]} {p[1]} {p[2]}"); }}'])
        cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x3000)
        cpu.mem_write(0x1000, code(words))
        cpu.mem_write(0x3000, struct.pack("<3I", 7, 0xdeadbeef, 9))
        cpu.reg_write(abi.UC_ARM64_REG_X0, 0x3000)
        cpu.reg_write(abi.UC_ARM64_REG_W1, n)
        cpu.reg_write(abi.UC_ARM64_REG_LR, 0x2000)
        cpu.emu_start(0x1000, 0x2000, count=5)
        expected.append((cpu.reg_read(abi.UC_ARM64_REG_W0), *struct.unpack("<3I", cpu.mem_read(0x3000, 12))))
    (tmp_path / "Run.cs").write_text("\n".join([*source, "}}"]))
    (tmp_path / "Run.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><AllowUnsafeBlocks>true</AllowUnsafeBlocks>'
        '<NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1")
    subprocess.run(["dotnet", "build", "--nologo", "-v:q"], cwd=tmp_path, env=env, timeout=90, check=True)
    actual = subprocess.check_output(["dotnet", "bin/Debug/net8.0/Run.dll"], cwd=tmp_path, text=True, env=env)
    assert [tuple(map(int, row.split())) for row in actual.splitlines()] == expected


def test_fixture_bounds_are_recovered_from_the_pointer_load():
    from grea.recovery.code.arm64.registered_pointers import pointer_buffers
    from grea.recovery.code.arm64.stack_fixtures import reflection_adapters
    from .test_methods import definition

    layout = pointer_layout()
    method = definition(0, "Read", result="uint", inputs=(Pointer("uint"),))
    layout.methods = [method]
    row = dict(closure="closed", byteLength=8, fileOffset=0, rva=0x1000)
    layout.elf.data = code("b9400c00 d65f03c0")  # LDR W0,[X0,#12]
    params = layout.parameters(method)
    buffers = pointer_buffers(layout, row, method, params)
    assert buffers == {"0": {"element": "uint", "length": 4}}
    binding = dict(nativeNoop=False, instance=False, pointerBuffers=buffers)
    bundles = {"api.cs": b"        // MethodDef 0, 0x06000001\n"}
    reflection_adapters(layout, bundles, {"methods": {0: binding}})
    assert b"fixed (uint* p0 = a0)" in bundles["api.cs"]
    assert b"return Read_M0(p0);" in bundles["api.cs"]
    with pytest.raises(Gap, match="closed leaf"):
        pointer_buffers(layout, dict(row, closure="open"), method, params)
    layout.elf.data = code("b85fc000 d65f03c0")  # LDUR W0,[X0,#-4]
    with pytest.raises(Gap, match="outside its pinned"):
        pointer_buffers(layout, row, method, params)
