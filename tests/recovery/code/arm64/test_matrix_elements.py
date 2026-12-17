"""Both axes, the row stride and the array identity must agree."""

import os
import struct
import subprocess

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
import pytest

from grea.recovery.code.arm64.layout import Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer
from .test_aggregate_abi import code
from .test_methods import definition
from .test_nonnull import evidence


INCREMENT = ("b40001e0 f9400809 b940012a 6b01015f 54000169 f9400929 6b02013f 54000109 "
             "93407c2a 93407c4b 9b0a2d29 8b090808 b9402109 11000529 b9002109 d65f03c0")


def project(at=None, change=None, rank=2):
    layout, proof = evidence({}, {})
    matrix = ReferenceVector("int", rank)
    method = definition(result="void", inputs=(matrix, "int", "int", matrix))
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    ops = [(pc, op, args) for pc, _, op, args in decoder.disasm_lite(code(INCREMENT), 0x1000)]
    if at is not None:
        ops[at] = (ops[at][0], *change.partition(" ")[::2])
    lower = Lowerer(layout, 0, method, ops, {}, (), receivers=proof)
    return "\n".join(lower.lower())


def test_both_ordinal_checks_and_full_width_extension_are_required():
    body = project()
    assert "GetLength(0)" in body and "GetLength(1)" in body
    assert body.count("GetLowerBound(0)") == 2
    assert "(long)(int)" in project(12, "ldrsw x9, [x8, #0x20]")
    for i, change in [(1, "ldr x9, [x0, #0x18]"), (2, "ldr w10, [x9, #8]"),
                      (4, "b.lt #0x103c"), (5, "ldr x9, [x9]"), (7, "b.lo #0x103c"),
                      (8, "mov x10, x1"), (9, "sxtw x11, w1"), (10, "madd x9, x9, x11, x10"),
                      (11, "add x8, x3, x9, lsl #2"), (11, "add x8, x0, x9, lsl #3"),
                      (12, "ldr w9, [x8, #0x24]"), (14, "str x9, [x8, #0x20]")]:
        with pytest.raises(Gap):
            project(i, change)
    with pytest.raises(Gap):
        project(rank=3)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_two_dimensional_increment_matches_unicorn(tmp_path):
    uc = pytest.importorskip("unicorn")
    arm = pytest.importorskip("unicorn.arm64_const")
    calls, expected = [], []
    for i, j in ((-1, 0), (0, -1), (0, 0), (0, 2), (1, 1), (1, 2), (2, 0), (0, 3)):
        cpu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x3000)
        cpu.mem_write(0x1000, code(INCREMENT))
        cpu.mem_write(0x3010, struct.pack("<QQ6i", 0x3100, 6, 0, 1, 2, 3, 4, 5))
        cpu.mem_write(0x3100, struct.pack("<4Q", 2, 0, 3, 0))
        cpu.reg_write(arm.UC_ARM64_REG_X0, 0x3000)
        cpu.reg_write(arm.UC_ARM64_REG_X1, 0xaaaaaaaa00000000 | (i & 0xffffffff))
        cpu.reg_write(arm.UC_ARM64_REG_X2, 0x5555555500000000 | (j & 0xffffffff))
        cpu.reg_write(arm.UC_ARM64_REG_LR, 0x2000)
        cpu.emu_start(0x1000, 0x2000, count=32)
        assert cpu.reg_read(arm.UC_ARM64_REG_PC) == 0x2000
        expected.extend(map(str, struct.unpack("<6i", cpu.mem_read(0x3020, 24))))
        calls.append(f"Run({i}, {j});")
    (tmp_path / "Program.cs").write_text("""
using System;
class Program {
    static void Increment(int[,] p0, int p1, int p2, int[,] p3) { unchecked {
""" + project() + """
    } }
    static void Run(int i, int j) {
        int[,] data = {{0,1,2},{3,4,5}};
        Increment(data,i,j,null);
        foreach(int n in data) Console.WriteLine(n);
    }
    static void Main() { """ + " ".join(calls) + """ }
}""")
    (tmp_path / "Test.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1")
    subprocess.run(["dotnet", "build", "-v:q"], cwd=tmp_path, env=env, check=True, timeout=90)
    output = subprocess.check_output(["dotnet", "bin/Debug/net8.0/Test.dll"], cwd=tmp_path, env=env, text=True)
    assert output.splitlines() == expected
