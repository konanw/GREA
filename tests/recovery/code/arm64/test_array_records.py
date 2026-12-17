"""Checked record element addresses, including non-power-of-two strides."""

import os
import struct
import subprocess

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
import pytest

from grea.recovery.code.arm64.layout import Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer
from .test_aggregate_abi import RegisteredLayout, code
from .test_methods import definition
from .test_nonnull import evidence


def project(ops, element=3, index="int"):
    _, proof = evidence({}, {})
    method = definition(result="void", inputs=(ReferenceVector(element), index))
    ins = [(0x1000 + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
    lower = Lowerer(RegisteredLayout(), 0, method, ins, {}, (), receivers=proof)
    return lower, "\n".join(lower.lower())


# Swap two double fields of a checked 24-byte record.
SWAP = ("b4000140 b9401809 6b09003f 540000e2 93407c21 5280030a "
        "9b0a0028 6d420500 6d020101 fd001900 d65f03c0")


CURSOR = ("b4000180 aa1f03e8 b9401809 9100c00a eb09011f 540000e2 6d7f0540 "
          "91000508 6d3f0141 fc018540 f1000d1f 54ffff21 d65f03c0")


def decoded(words=SWAP):
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    return [f"{op} {text}".strip() for _, _, op, text in decoder.disasm_lite(code(words), 0x1000)]


def test_madd_array_address_checks_full_register_stride_and_access_span():
    ops = decoded()
    lower, body = project(ops)
    assert {"array-record-element", "array-record-madd", "array-element-write"} <= lower.features
    assert "ref var" in body and ".@A" in body and ".@C" in body
    for i, replacement in [(2, "cmp w2, w9"), (3, "b.hi #0x1028"), (4, "nop"),
                           (5, "mov w10, #0x10"), (9, "str xzr, [x8, #0x38]"),
                           (9, "str wzr, [x8, #0x30]")]:
        with pytest.raises(Gap):
            project([*ops[:i], replacement, *ops[i+1:]])


def test_nested_record_vector_and_signed_minimum_length():
    ops = ["cbz x0, #0x1020", "ldr w9, [x0, #0x18]", "cmp w9, #2", "b.lt #0x1020",
           "ldr q0, [x0, #0x30]", "str q0, [x0, #0x20]", "ldr s1, [x0, #0x3c]",
           "str s1, [x0, #0x24]", "ret"]
    _, body = project(ops, 2)
    assert ".@Second.@B" in body and ".@First.@B" in body
    for change in ("b.gt #0x1020", "b.ge #0x1020"):
        with pytest.raises(Gap):
            project([*ops[:3], change, *ops[4:]], 2)


def test_shifted_record_index_and_exact_stride():
    ops = [*decoded()[:4], "add x8, x0, w1, sxtw #3", "stp wzr, wzr, [x8, #0x20]", "ret"]
    ops = [op.replace("1028", "1018") for op in ops]
    assert "array-record-element" in project(ops, 1)[0].features
    for element in (2, 6, 7):
        with pytest.raises(Gap):
            project(ops, element)


def test_record_cursor_requires_checked_index_and_synchronized_post_increment():
    ops = decoded(CURSOR)
    assert "array-record-cursor" in project(ops)[0].features
    for i, change in [(1, "mov x8, #1"), (4, "cmp x1, x9"), (5, "b.hi #0x1030"),
                      (6, "ldp d0, d1, [x10, #-24]"), (7, "add x8, x8, #2"),
                      (9, "str d0, [x10], #8"), (9, "str d0, [x10]")]:
        with pytest.raises(Gap):
            project([*ops[:i], change, *ops[i+1:]])


@pytest.mark.parametrize("words", [SWAP, CURSOR])
@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_record_element_alias_matches_unicorn(tmp_path, words):
    uc = pytest.importorskip("unicorn")
    arm = pytest.importorskip("unicorn.arm64_const")
    _, body = project(decoded(words))
    calls, expected = [], []
    for index in (-1, 0, 1, 2):
        cpu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x3000)
        cpu.mem_write(0x1000, code(words))
        cpu.mem_write(0x3018, struct.pack("<Q6d", 2, 1, 2, 3, 4, 5, 6))
        cpu.reg_write(arm.UC_ARM64_REG_X0, 0x3000)
        cpu.reg_write(arm.UC_ARM64_REG_X1, 0xaaaaaaaa00000000 | (index & 0xffffffff))
        cpu.reg_write(arm.UC_ARM64_REG_LR, 0x2000)
        cpu.emu_start(0x1000, 0x2000, count=32)
        assert cpu.reg_read(arm.UC_ARM64_REG_PC) == 0x2000
        expected.extend(str(x) for x in struct.unpack("<6Q", cpu.mem_read(0x3020, 48)))
        calls.append(f"Run({index});")
    (tmp_path / "Program.cs").write_text("""
using System;
struct Triple { public double A, B, C; }
class Program {
    static void Swap(Triple[] p0, int p1) { unchecked {
""" + body + """
    } }
    static void Run(int i) {
        var data = new Triple[] { new Triple{A=1,B=2,C=3}, new Triple{A=4,B=5,C=6} };
        Swap(data,i);
        foreach(var r in data) foreach(double x in new[]{r.A,r.B,r.C})
            Console.WriteLine(BitConverter.DoubleToUInt64Bits(x));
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
