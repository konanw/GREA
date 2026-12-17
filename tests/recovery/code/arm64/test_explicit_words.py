"""A whole integral payload and its explicit byte aliases share one snapshot."""

from dataclasses import replace
import os
import struct
import subprocess

import pytest

from grea.recovery.code.arm64.behavior_records import record_description
from grea.recovery.code.arm64.corpus import render
from grea.recovery.code.arm64.layout import ByReference, Field, Gap

from .test_aggregate_abi import RegisteredLayout, code, lower


def union():
    layout = RegisteredLayout()
    layout.types[7].update(fieldCount=5)
    layout.members[7] = (Field(50, 7, "word", "uint", 0), *(
        Field(51 + i, 7, f"part{i}", "byte", i) for i in range(4)))
    data = bytearray(layout.elf.data)
    struct.pack_into("<I", data, 28, 20)
    layout.elf.data = bytes(data)
    return layout


def test_explicit_word_keeps_aliases_and_a_single_snapshot(tmp_path):
    layout = union()
    lift, body = lower(layout, 7, "uint", (), "b9400000 d65f03c0")
    assert "explicit-word" in lift.features and body[0] == "var v1 = this.@word;"
    assert record_description(layout, 7)["fieldIndices"] == [50]
    _, out = lower(layout, 0, "void", (ByReference(7, "out"),), "b900001f d65f03c0")
    assert out == ["@p0 = new Aliased_T7 { @word = 0u };", "return;"]
    render(layout, {}, lift.fields, {7}, set(), tmp_path)
    source = (tmp_path / "Sources/Example/Aliased_T7.cs").read_text()
    assert "LayoutKind.Explicit" in source
    assert source.count("FieldOffset(0)") == 2 and source.count("FieldOffset(") == 5
    assert "public byte @part3;" in source


@pytest.mark.parametrize("change", ("reference", "duplicate", "missing", "padding", "packing", "bool"))
def test_explicit_word_requires_exact_integer_and_byte_views(change):
    layout = union()
    word, first, *rest = layout.members[7]
    if change == "reference":
        first = replace(first, kind="object")
    elif change == "bool":
        first = replace(first, kind="bool")
    elif change == "duplicate":
        first = replace(first, offset=1)
    elif change == "missing":
        rest.pop()
    elif change == "packing":
        layout.bits[7] &= ~0x400
    else:
        layout.elf.data = layout.elf.data[:28] + struct.pack("<I", 24) + layout.elf.data[32:]
    layout.members[7] = (word, first, *rest)
    with pytest.raises(Gap):
        layout.payload(7)
    with pytest.raises(Gap):
        layout.value_record(7)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_explicit_word_aliases_match_native(tmp_path):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, arm64_const as abi

    layout = union()
    ops = "b9000001 b9400000 d65f03c0"
    lift, body = lower(layout, 7, "uint", ("uint",), ops)
    render(layout, {7: [("public uint Run(uint p0)", body, "word")]}, lift.fields, {7}, set(), tmp_path)
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(0x1000, 0x3000)
    cpu.mem_write(0x1000, code(ops))
    expected = []
    source = ["using GreaRecovered.Arm64;", "var v = new Aliased_T7();"]
    for value in (0, 0xba987654, 0x12345678, 0xffffffff):
        cpu.reg_write(abi.UC_ARM64_REG_X0, 0x3000)
        cpu.reg_write(abi.UC_ARM64_REG_X1, value)
        cpu.reg_write(abi.UC_ARM64_REG_LR, 0x2000)
        cpu.emu_start(0x1000, 0x2000, count=4)
        assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x2000
        expected.append(" ".join(map(str, [cpu.reg_read(abi.UC_ARM64_REG_W0), *cpu.mem_read(0x3000, 4)])))
        source.append('System.Console.WriteLine($"{v.Run(' + str(value) + 'u)} {v.part0} {v.part1} {v.part2} {v.part3}");')
    (tmp_path / "Program.cs").write_text("\n".join(source))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1")
    actual = subprocess.check_output(["dotnet", "run", "--verbosity", "quiet"], cwd=tmp_path,
                                     text=True, timeout=90, env=env)
    assert actual.splitlines()[-len(expected):] == expected
