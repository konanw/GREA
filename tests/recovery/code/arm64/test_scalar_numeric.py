"""Synthetic scalar instruction sequences and raw register differential checks."""

import os
import shutil
import struct
import subprocess

import capstone
import pytest

from grea.recovery.code.arm64.corpus import render
from grea.recovery.code.arm64.layout import Gap
from .test_methods import Layout, definition, lower


def test_modified_comparison_and_missing_proofs():
    lift, body = lower(["cmp x0, w1, sxtw", "cset w0, lt", "ret"],
                       method=definition(inputs=("long", "int")))
    assert "modified-comparison" in lift.features and "(long)(int)" in body[-1]
    with pytest.raises(Gap, match="unspecified argument extension"):
        lower(["cmp w0, w1, uxth", "cset w0, eq", "ret"], method=definition(inputs=("int", "byte")))
    with pytest.raises(Gap, match="unbound conditional select"):
        lower(["cset w0, eq", "ret"])
    with pytest.raises(Gap, match="unbound conditional comparison"):
        lower(["ccmp w0, #1, #0, ne", "ret"])
    with pytest.raises(Gap, match="shifted arithmetic immediate"):
        lower(["add w0, w0, #2, lsl #3", "ret"])


def test_select_null_does_not_prove_a_receiver():
    ops = ["cmp w1, #0", "csel x0, x0, xzr, ne"]
    method = definition(static=False, inputs=("int",), result=0)
    _, body = lower([*ops, "ret"], method=method)
    assert "? this : null" in body[-1]
    with pytest.raises(Gap, match="receiver"):
        lower([*ops, "b #0x2000"], method=method, targets={0x2000: definition(2, static=False, inputs=(), result=0)})


def test_conversion_requires_exact_source_width_and_bank():
    with pytest.raises(Gap, match="argument extension"):
        lower(["ucvtf s0, w0", "ret"], method=definition(inputs=("byte",), result="float"))
    with pytest.raises(Gap, match="high bits"):
        lower(["scvtf d0, x0", "ret"], method=definition(inputs=("int",), result="double"))
    with pytest.raises(Gap, match="floating register width"):
        lower(["fcvt s0, d0", "ret"], method=definition(inputs=("float",), result="float"))
    with pytest.raises(Gap, match="instruction fmin"):
        lower(["fmin v0.2s, v0.2s, v1.2s", "ret"])


def test_wide_product_and_bitfield_inputs_must_be_defined():
    with pytest.raises(Gap, match="high bits"):
        lower(["umulh x0, x0, x1", "ret"], method=definition(inputs=("int", "long")))
    with pytest.raises(Gap, match="integer operation"):
        lower(["smaddl x0, w1, w2, x0", "ret"], method=definition(inputs=(0, "int", "int")))
    with pytest.raises(Gap, match="argument extension"):
        lower(["sbfiz x0, x0, #2, #16", "ret"], method=definition(inputs=("byte",)))
    with pytest.raises(Gap, match="overlapping stack slot"):
        lower(["sub sp, sp, #16", "sturh w0, [sp, #1]", "ldurh w0, [sp, #2]", "ret"])


def test_narrow_select_only_proves_the_common_low_bits():
    ops = ["and w8, w0, #255", "cmp w8, w1, uxtb", "csel w0, w1, w0, lo", "ret"]
    method = definition(inputs=("byte", "byte"), result="byte")
    assert "?" in lower(ops, method=method)[1][-1]
    with pytest.raises(Gap, match="argument extension"):
        lower(ops, method=method | {"returnTypeIndex": "int"})


def test_only_an_unshifted_unsigned_vector_length_bounds_the_full_counter():
    from .test_array_elements import DATA, lift

    code = [line.replace("cmp w8, w9", "cmp x8, w9, uxtw") for line in DATA]
    assert "array-element-read" in lift(code)[0].features
    for bad in ("cmp x8, w9, uxtw #1", "cmp x8, w9, sxtw", "cmp x8, w8, uxtw"):
        with pytest.raises(Gap, match="unproven array element index"):
            lift([bad if line == "cmp x8, w9, uxtw" else line for line in code])


def test_extended_compare_rechecks_the_loop_length_on_the_backedge():
    from .test_array_elements import lift

    code = ["cbz x0, #0x1030", "ldr x9, [x0, #0x18]", "and x9, x9, #0xffffffff",
            "mov x8, xzr", "add x10, x0, #0x20", "cmp x8, w9, uxtw", "b.hs #0x1030",
            "ldr w11, [x10, x8, lsl #2]", "ldr w9, [x0, #0x18]", "add x8, x8, #1",
            "cmp x8, w9, sxtw", "b.lt #0x1014", "ret"]
    assert "array-element-read" in lift(code)[0].features
    with pytest.raises(Gap, match="unstable loop array length"):
        lift([*code[:8], "mov w9, w11", *code[9:]])


def test_simd_words_need_a_proven_write_and_complete_sources():
    with pytest.raises(Gap, match="floating register width"):
        lower(["ucvtf d0, d0", "ret"], method=definition(inputs=("float",), result="double"))
    with pytest.raises(Gap, match="unproven SIMD source"):
        lower(["ext v0.16b, v0.16b, v0.16b, #8", "ret"], method=definition(inputs=("double",)))
    with pytest.raises(Gap, match="high bits"):
        lower(["dup v0.2d, x0", "ret"])
    _, body = lower(["ldpsw x0, x1, [x0, #16]", "ret"],
                    method=definition(static=False, inputs=(), result="long"))
    assert body[:2] == ["var v1 = this.@first;", "var v2 = this.@second;"]


def test_simd_integer_rejects_partial_or_mismatched_sources():
    # The float-lane copy rule sees this first. Either lane rule must reject it.
    with pytest.raises(Gap, match="(incomplete|unproven single-precision) SIMD lane"):
        lower(["mov s0, v0.s[1]", "ret"], method=definition(inputs=("float",), result="float"))
    with pytest.raises(Gap, match="argument extension"):
        lower(["dup v0.4s, w0", "ret"], method=definition(inputs=("byte",), result="float"))
    with pytest.raises(Gap, match="arrangement"):
        lower(["ushll v0.2d, v0.4h, #0", "ret"], method=definition(inputs=("double",), result="double"))
    with pytest.raises(Gap, match="shift"):
        lower(["ushll v0.2d, v0.2s, #32", "ret"], method=definition(inputs=("double",), result="double"))


def test_simd_float_requires_initialized_lanes_and_matching_shapes():
    with pytest.raises(Gap, match="incomplete SIMD lane"):
        lower(["faddp s0, v0.2s", "ret"], method=definition(inputs=("float",), result="float"))
    with pytest.raises(Gap, match="incomplete SIMD lane"):
        lower(["fcvtn v0.2s, v0.2d", "ret"], method=definition(inputs=("double",), result="double"))
    with pytest.raises(Gap, match="arrangement"):
        lower(["fcvtl v0.2d, v0.4s", "ret"], method=definition(inputs=("double",), result="double"))
    with pytest.raises(Gap, match="scale"):
        lower(["scvtf s0, w0, #33", "ret"], method=definition(result="float"))
    with pytest.raises(Gap, match="high bits"):
        lower(["ucvtf d0, x0, #32", "ret"], method=definition(result="double"))


# Each entry is the machine code before RET, incoming types and result type.
CASES = [
    ("ff4300d1e00300b9e00340bd00d8215eff430091", ("int",), "float"),  # str W / ldr S / scvtf
    ("ff4300d1e00300f9e00340fd00d8617eff430091", ("ulong",), "double"),  # str X / ldr D / ucvtf
    ("20040c6e", ("float", "float"), "double"),  # insert S1, retain S0
    ("000c044e003c1c0e", ("uint",), "uint"),     # dup 4s / read lane 3
    ("0000261e", ("double",), "uint"),            # read low S of D
    ("007c4092", ("int",), "ulong"),             # AND X, low word
    ("007c60b2", ("int",), "ulong"),             # ORR X, force upper word
    ("002cc19a", ("ulong", "int"), "ulong"),    # RORV consumes six bits
    ("0024c19a", ("ulong", "byte"), "ulong"),   # LSRV ignores all other bits
    ("0090810f", ("double", "float"), "double"),   # fmul 2s, indexed S0
    ("0090a10f", ("double", "double"), "double"),  # fmul 2s, indexed S1
    ("00d4a10e00dc212e", ("double", "double"), "double"),  # fsub / fmul 2s
    ("00d4210e00040c5e", ("double", "double"), "float"),   # fadd / high lane
    ("00f6030f", (), "double"),                    # fmov 2s
    ("00f4074f00041c5e", (), "float"),             # fmov 4s / lane 3
    ("0808c05a007d1053", ("short",), "uint"),  # rev / lsr keeps only the original low halfword
    ("e80300aae003082a", ("int",), "int"),     # mov x8,x0 / mov w0,w8
    ("1f000071400000540004001124a8407ae0179f1a", ("int", "int"), "int"),  # branch / ccmp / cset
    ("0104044e2040006e00d8707e", ("double",), "double"),  # dup low S / ext consumes low D
    ("e0d7036f0040006e", (), "double"),  # mvni 4s / ext
    ("e035002f", ("double",), "double"),  # bic 2s
    ("e1c5002fe0b7072f001ca10e", ("double",), "double"),  # mvni / bic 4h / orr
    ("00f8a02e00f8a00e00f8a12e", ("double",), "double"),  # fneg / fabs / fsqrt
    ("00d4a12e", ("double", "double"), "double"),  # fabd
    ("000c044e00d8214e00041c5e", ("int",), "float"),  # dup / scvtf 4s / mov lane 3
    ("000c044e0105004f008ca14e2104004f001c214e00b8b14e0000261e", ("int",), "int"),  # cmtst / and / addv
    ("00a4202f00d8616e0068610e", ("double",), "double"),  # ushll / ucvtf / fcvtn
    ("00c0a12e00d8614e0068610e", ("double", "double"), "double"),  # umull / scvtf / fcvtn
    ("00a4172f0028610e", ("double",), "double"),  # ushll / xtn 4h
    ("00a43f2f0028a10e", ("double",), "double"),  # ushll / xtn 2s
    ("00b8a02e2044a02e", ("double", "double"), "double"),  # neg / ushl 2s
    ("00a4202f00b8e06e0044e06e00d8707e", ("double",), "double"),  # neg / ushl 2d
    ("0105060f009ca10e", ("double",), "double"),  # mul 2s
    ("201c622e", ("double", "double", "double"), "double"),  # bsl
    ("0038810e", ("double", "double"), "double"),  # zip1
    ("00e4a12e", ("double", "double"), "double"),  # fcmgt
    ("00040c5e", ("double",), "float"),  # mov lane 1
    ("00d8307e", ("double",), "float"),  # faddp 2s
    ("0078610e00dc606e00d8707e", ("double",), "double"),  # fcvtl / fmul / faddp 2d
    ("00d4a10e00dc202e00d8307e", ("double", "double"), "float"),  # fsub / fmul / faddp
    ("00fc212e", ("double", "double"), "double"),  # fdiv 2s
    ("0090810f00d4200e", ("double", "float"), "double"),  # indexed fmul / fadd
    ("0078610e0068610e", ("double",), "double"),  # fcvtl / fcvtn
    ("00d8210e", ("double",), "double"),  # scvtf 2s
    ("00e4302f", ("double",), "double"),  # ucvtf 2s #16
    ("0000029e", ("long",), "float"),  # scvtf #64
    ("00fc439e", ("ulong",), "double"),  # ucvtf #1
    ("00e4395f", ("float",), "float"),  # scvtf S #7
    ("00e4417f", ("double",), "double"),  # ucvtf D #63
    ("000c084e00d8616e0068610e", ("ulong",), "double"),  # dup / ucvtf 2d / fcvtn
    ("00b8a10e", ("double",), "double"),  # fcvtzs 2s
    ("00fc382f", ("double",), "double"),  # fcvtzu 2s #8
    ("1fc021ebe0a79f1a", ("long", "int"), "int"),       # cmp sxtw / cset lt
    ("1f4021eb008480da", ("ulong", "int"), "long"),     # cmp uxtw / csneg hi
    ("1f20216b2000801a", ("int", "int"), "int"),        # cmp uxth / csel eq
    ("1f0400710054805a", ("int",), "int"),              # cmp / cneg mi
    ("1f00016be0779f1a", ("int", "int"), "int"),        # cmp / cset vs
    ("1f04007124a8407a0014811a", ("int", "int"), "int"),  # ccmp / csinc
    ("0820201e0494211ee0c79f1a", ("float", "float"), "int"),  # fccmp / cset
    ("1f00216ae0179f1a", ("int", "int"), "int"),        # bics / cset
    ("0008416a0024801a", ("int", "int"), "int"),        # ands / cinc
    ("00a86a11", ("int",), "int"),                      # add shifted immediate
    ("0020611e007c611e", ("double", "double"), "double"),  # fcmp / fcsel vc
    ("1f044071e0379f1a", ("int",), "int"),              # cmp shifted immediate
    ("0000221e", ("int",), "float"),             # scvtf
    ("0000229e", ("long",), "float"),
    ("0000239e", ("ulong",), "float"),           # ucvtf
    ("0000639e", ("ulong",), "double"),
    ("00d8215e", ("float",), "float"),           # scvtf S lane
    ("00d8617e", ("double",), "double"),         # ucvtf D lane
    ("0040621e", ("double",), "float"),          # fcvt
    ("00c0221e", ("float",), "double"),
    ("0000381e", ("float",), "int"),             # fcvtzs
    ("0000799e", ("double",), "ulong"),          # fcvtzu
    ("0000789e", ("double",), "long"),
    ("0000701e", ("double",), "int"),            # fcvtms
    ("0000281e", ("float",), "int"),             # fcvtps
    ("0000391e", ("float",), "uint"),
    ("00c0189e", ("float",), "long"),            # fcvtzs #16
    ("00b8a15e", ("float",), "float"),           # fcvtzs S lane
    ("0040251e", ("float",), "float"),           # frintm
    ("00c0641e", ("double",), "double"),         # frintp
    ("00c0201e", ("float",), "float"),           # fabs
    ("0040611e", ("double",), "double"),         # fneg
    ("00c0211e", ("float",), "float"),           # fsqrt
    ("00c0611e", ("double",), "double"),
    ("0058211e", ("float", "float"), "float"),   # fmin
    ("0048211e", ("float", "float"), "float"),   # fmax
    ("0078611e", ("double", "double"), "double"),  # fminnm
    ("0068211e", ("float", "float"), "float"),   # fmaxnm
    ("0088211e", ("float", "float"), "float"),   # fnmul
    ("00d4e17e", ("double", "double"), "double"),  # fabd
    ("007c219b", ("int", "int"), "long"),        # smull
    ("007ca19b", ("uint", "uint"), "ulong"),     # umull
    ("0008219b", ("int", "int", "long"), "long"),  # smaddl
    ("0008a19b", ("uint", "uint", "ulong"), "ulong"),  # umaddl
    ("007c419b", ("long", "long"), "long"),      # smulh
    ("007cc19b", ("ulong", "ulong"), "ulong"),   # umulh
    ("007c7f93", ("int",), "long"),              # sbfiz
    ("002c1d53", ("uint",), "uint"),             # ubfiz
    ("00240213", ("int",), "int"),               # sbfx
    ("0020a14a", ("int", "int"), "int"),         # eon asr
    ("0084c193", ("long", "long"), "long"),      # extr
    ("ff4300d1e0130078e0134078ff430091", ("int",), "int"),  # sturh / ldurh
    ("ff4300d1e0130038e0134038ff430091", ("int",), "int"),  # sturb / ldurb
    ("ff4300d1e00700b9e04380b8ff430091", ("int",), "long"),  # ldursw
    ("e003006b0074801a", ("int",), "int"),         # negs / cinc vs
    ("1f000071e2179f1a3f000071e1079f1a4000010a", ("int", "int"), "bool"),  # cset / and
    ("1f000071e2179f1a3f000071e1079f1a4000012a", ("int", "int"), "bool"),  # cset / orr
    ("0000271e00d8617e", ("int",), "double"),  # fmov s / ucvtf d
    ("000c040e", ("int",), "double"),          # dup 2s
    ("0004040e", ("float",), "double"),
    ("0008a00e", ("double",), "double"),       # rev64 2s
    ("000c084e210c084e0060016e0000669e", ("ulong", "ulong"), "ulong"),  # dup 2d / ext
    ("000c084e210c084e0018814e0000669e", ("ulong", "ulong"), "ulong"),  # uzp1
    ("000c084e210c084e0058814e0040006e0000669e", ("ulong", "ulong"), "ulong"),  # uzp2 / ext
    ("ff4300d1e0070029e8030091000540690000018bff430091", ("int", "int"), "long"),  # ldpsw
    ("1f4021ebe0279f1a", ("ulong", "int"), "int"),  # cmp uxtw / cset lo
]


def bits(kind, expression):
    if kind == "bool":
        return f"({expression} ? 1 : 0)"
    if kind == "float":
        return f"BitConverter.SingleToInt32Bits({expression})"
    if kind == "double":
        return f"BitConverter.DoubleToInt64Bits({expression})"
    return expression


def argument(kind, value):
    if kind == "float":
        return f"BitConverter.Int32BitsToSingle((int){value}UL)"
    if kind == "double":
        return f"BitConverter.Int64BitsToDouble((long){value}UL)"
    return f"({kind}){value}UL"


def single_bits(value):
    """IEEE single bits of a non-negative integer, rounded once to nearest even."""
    shift = max(value.bit_length() - 24, 0)
    kept, dropped = divmod(value, 1 << shift)
    half = (1 << shift) >> 1
    if shift and (dropped > half or dropped == half and kept & 1):
        kept += 1
    return struct.unpack("<I", struct.pack("<f", float(kept << shift)))[0]


# Above 2**53, converting through double first rounds twice; x64 .NET 8 does that.
ULONG_TO_SINGLE = [0, 1, (1 << 24) + 1, (1 << 53) - 1, (1 << 53) + (1 << 29) + 1, 0x8000008000000001,
                   0x8000008000000000, 0x8000018000000000, 0x80000080000007ff, 0xfffffe0000000001,
                   0xffffff7fffffffff, 0xffffff8000000000, 0xffffffffffffffff, 0xfedcba9876543210]


def test_unsigned_long_to_single_rounds_once_on_any_host(tmp_path):
    from dotnet_sdk import require_sdk

    sdk = require_sdk()
    layout = Layout()
    layout.names, layout.assembly = [("", "Example")], ["Fixture"]
    lift, body = lower(["ucvtf s0, x0", "ret"], method=definition(inputs=("ulong",), result="float"))
    assert any("NativeFloat.UlongToSingle" in line for line in body)
    render(layout, {0: [("public static float Test0(ulong p0)", body, "ucvtf s0, x0")]}, set(), {0}, lift.fp_ops, tmp_path)
    (tmp_path / "Harness.cs").write_text(
        "using GreaRecovered.Arm64; class Check { static void Main(string[] args) { foreach (var text in args) System.Console.WriteLine("
        "(uint)System.BitConverter.SingleToInt32Bits(Example_T0.Test0(ulong.Parse(text)))); } }", encoding="utf-8")
    done = sdk.run(sdk.compile(tmp_path / "Check.exe", *sorted(tmp_path.rglob("*.cs"))),
                   arguments=[str(value) for value in ULONG_TO_SINGLE])
    assert [int(line) for line in done.stdout.split()] == [single_bits(value) for value in ULONG_TO_SINGLE]


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_numeric_bits_match_unicorn(tmp_path):
    unicorn = pytest.importorskip("unicorn")
    from unicorn import arm64_const as abi

    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip(".NET SDK unavailable")
    decoder = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_LITTLE_ENDIAN)
    layout = Layout()
    layout.names, layout.assembly = [("", "Example")], ["Fixture"]
    methods, fp_ops, expected = [], set(), []
    lines = ["using System; using GreaRecovered.Arm64; class Check { static void Main() { unchecked {"]
    vectors = [0, 1, 0xffffffff, 0x80000000, 0x7fffffff, 0xffffffffffffffff,
               0x8000000000000000, 0x7fffffffffffffff, 0x7fc00123, 0xff800123, 0x7f800000, 0,
               0x80000000, 0x3fc00000, 0xbfc00000, 0x4f000000, 0xcf000000, 0xff800000,
               0x7ff8000000000123, 0xfff0000000000123, 0x7ff0000000000000, 0x7ff0000000000000,
               0, 0x8000000000000000, 0x3ff8000000000000, 0xbff8000000000000, 0x43e0000000000000,
               0x43f0000000000000, 0xc3e0000000000000, 0xfff0000000000000, 0x8000008000000001,
               0x200000001f, 0x400000003f, 0x80000000ff, 0xc0000000e0,
               0x7fc000017f800123, 0xff8000007f800000, 0x7f800123ffc00123, 0x8000000080000000,
               0xfedcba9876543210, 0xabcdef019abcdef0, 0xffffffffffffffff, 0xffffffffffffffff]
    for index, (code, params, result) in enumerate(CASES):
        binary = bytes.fromhex(code + "c0035fd6")
        ops = [f"{i.mnemonic} {i.op_str}".strip() for i in decoder.disasm(binary, 0x1000)]
        lift, body = lower(ops, method=definition(inputs=params, result=result))
        signature = ", ".join(f"{kind} p{i}" for i, kind in enumerate(params))
        methods.append((f"public static {result} Test{index}({signature})", body, ops[0]))
        fp_ops.update(lift.fp_ops)
        cpu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x3000)
        cpu.reg_write(abi.UC_ARM64_REG_SP, 0x4000)
        cpu.mem_write(0x1000, binary)
        cpu.reg_write(abi.UC_ARM64_REG_LR, 0x2000)
        mask = 0xffffffff if result in ("int", "uint", "float") else 0xffffffffffffffff
        for j in range(len(vectors)):
            args = []
            for i, kind in enumerate(params):
                raw = vectors[(j + i) % len(vectors)]
                bank = abi.UC_ARM64_REG_Q0 if kind in ("float", "double") else abi.UC_ARM64_REG_X0
                cpu.reg_write(bank + i, raw)
                args.append(argument(kind, raw))
            cpu.emu_start(0x1000, 0x2000, count=16)
            reg = abi.UC_ARM64_REG_Q0 if result in ("float", "double") else abi.UC_ARM64_REG_X0
            expected.append(cpu.reg_read(reg) & mask)
            call = f"Example_T0.Test{index}({', '.join(args)})"
            lines.append(f"Console.WriteLine((ulong){bits(result, call)} & {mask}UL);")
    render(layout, {0: methods}, set(), {0}, fp_ops, tmp_path)
    (tmp_path / "Harness.cs").write_text("\n".join([*lines, "}}}"]))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    build = subprocess.run([dotnet, "build", "--nologo", "-v:q"], cwd=tmp_path, text=True,
                           capture_output=True, timeout=90, env={**os.environ, "DOTNET_CLI_HOME": str(tmp_path)})
    assert build.returncode == 0, build.stdout + build.stderr
    managed = subprocess.check_output([dotnet, "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True)
    assert list(map(int, managed.splitlines())) == expected
