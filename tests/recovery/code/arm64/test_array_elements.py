"""SZARRAY element access needs a bounds proof and a register that is its own low word."""

import os
import struct
import subprocess

import pytest

from grea.recovery.code.arm64.layout import Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer, Value
from grea.recovery.code.arm64.scalar_addressing import refine_array_bound

from .test_methods import definition
from .test_nonnull import evidence


def lift(code, element="uint"):
    layout, proof = evidence({}, {})
    layout.scalar = lambda kind: kind
    method = definition(result="void", inputs=(ReferenceVector(element),))
    operations = [(0x1000 + 4 * i, *text.partition(" ")[::2]) for i, text in enumerate(code)]
    lower = Lowerer(layout, 0, method, operations, {}, (), receivers=proof)
    return lower, lower.lower()


CLEAR = [
    "cbz x0, #0x1030",              # null array: return
    "ldr w9, [x0, #0x18]",          # Length
    "mov x10, xzr",
    "cmp w10, w9",                  # loop head: bounds check
    "b.hs #0x1030",
    "add x11, x0, x10, lsl #2",
    "str wzr, [x11, #0x20]",
    "add w10, w10, #1",
    "sxtw x10, w10",
    "cmp x10, #8",
    "b.lt #0x100c",
    "ret",
    "ret",
]


def test_bounds_checked_store_in_a_counted_loop():
    lower, body = lift(CLEAR)
    text = "\n".join(body)
    assert "while (true)" in text
    assert "@p0[(int)((uint)(v2))] = 0u;" in text
    assert {"structured-loop", "array-element-address", "array-element-write"} <= lower.features


def test_element_address_without_bounds_check_is_rejected():
    code = [line for line in CLEAR if line not in ("cmp w10, w9", "b.hs #0x1030")]
    code = [line.replace("#0x1030", "#0x1028").replace("#0x100c", "#0x100c") for line in code]
    with pytest.raises(Gap, match="integer operation on non-integer ABI value"):
        lift(code)


def test_array_tail_requires_matching_distance_scale_and_length_snapshot():
    ops = ["cbz x0, #0x101c", "ldr x9, [x0, #0x18]", "cbz w9, #0x101c",
           "mov x10, #-0x100000000", "add x9, x10, x9, lsl #32",
           "add x10, x0, x9, asr #30", "str wzr, [x10, #0x20]", "ret"]
    lower, body = lift(ops)
    assert "checked-array-tail" in lower.features
    assert "(@p0).Length - 1" in "\n".join(body)
    for at, mutation in [(2, "cbnz w9, #0x101c"), (3, "mov x10, #-0x200000000"),
                         (3, "mov x10, #-1"), (4, "add x9, x10, x9, lsl #31"),
                         (5, "add x10, x0, x9, asr #29")]:
        with pytest.raises(Gap):
            lift([*ops[:at], mutation, *ops[at+1:]])


def test_multiple_array_checks_preserve_only_the_checked_word():
    layout, proof = evidence({}, {})
    layout.scalar = lambda kind: kind
    method = definition(result="uint", inputs=(ReferenceVector("uint"), ReferenceVector("uint"), "uint"))

    def project(move, check):
        ops = ["cbz x0, #0x1030", "cbz x1, #0x1030", "ldr w8, [x0, #0x18]",
               "ldr w9, [x1, #0x18]", check, "b.hs #0x1030", "cmp w2, w9", "b.hs #0x1030",
               move, "add x10, x0, x2, lsl #2", "ldr w0, [x10, #0x20]", "ret", "mov w0, wzr", "ret"]
        code = [(0x1000 + 4*i, *text.partition(" ")[::2]) for i, text in enumerate(ops)]
        return Lowerer(layout, 0, method, code, {}, (), receivers=proof).lower()

    assert "@p0[" in "\n".join(project("mov w2, w2", "cmp w2, w8"))
    for move, check in [("nop", "cmp w2, w8"), ("add w2, w2, #1", "cmp w2, w8"),
                        ("mov w2, w2", "cmp w2, w9")]:
        with pytest.raises(Gap):
            project(move, check)


DATA = [
    "cbz x0, #0x102c",
    "ldr w9, [x0, #0x18]",
    "mov x8, xzr",
    "add x10, x0, #0x20",           # first element
    "cmp w8, w9",                   # loop head
    "b.hs #0x102c",
    "ldr w11, [x10, x8, lsl #2]",
    "add x8, x8, #1",               # 64-bit counter, bounded by the check above
    "cmp w8, #3",
    "b.ne #0x1010",
    "ret",
    "ret",
]


def test_data_pointer_load_with_a_bounded_64_bit_counter():
    lower, body = lift(DATA)
    text = "\n".join(body)
    assert "= @p0[(int)((uint)(v2))];" in text
    assert "array-element-read" in lower.features


def test_x_comparison_uses_zero_extended_length_load():
    lower, _ = lift([op.replace("cmp w8, w9", "cmp x8, x9") for op in DATA])
    assert "array-element-read" in lower.features


@pytest.mark.parametrize("bank", ["w", "x"])
def test_equality_exit_requires_a_unit_step_from_zero(bank):
    code = [*DATA[:4], f"cmp {bank}9, {bank}8", "b.eq #0x102c", *DATA[6:]]
    lower, _ = lift(code)
    assert "array-element-read" in lower.features
    for index, replacement in ((2, "mov x8, #1"), (7, "add x8, x8, #2")):
        with pytest.raises(Gap):
            lift([*code[:index], replacement, *code[index+1:]])


def test_wide_byte_access_requires_the_last_byte_even_after_a_nonzero_test():
    code = ["cbz x0, #0x1018", "ldr w9, [x0, #0x18]", "cmp w9, #1", "b.eq #0x1018",
            "cbz w9, #0x1018", "ldrh w8, [x0, #0x20]", "ret"]
    lower, body = lift(code, "byte")
    assert "packed-array-elements" in lower.features
    assert "@p0[1]" in "\n".join(body)
    for replacement in ("ldr w8, [x0, #0x20]", "strh wzr, [x0, #0x21]"):
        with pytest.raises(Gap, match="constant array element index"):
            lift([*code[:5], replacement, "ret"], "byte")


BIASED = [
    "cbz x0, #0x1028", "ldr w9, [x0, #0x18]", "mov w8, #8",
    "sub x10, x8, #8", "cmp w10, w9", "b.hs #0x1028",
    "str wzr, [x0, x8, lsl #2]", "add x8, x8, #1", "cmp w8, #0xb", "b.ne #0x100c", "ret",
]


def test_header_bias_requires_the_checked_difference_and_the_original_counter():
    lower, body = lift(BIASED)
    assert {"structured-loop", "checked-array-header-bias", "array-element-write"} <= lower.features
    assert "@p0[(int)((uint)((v2 - 8UL)))] = 0u;" in "\n".join(body)


@pytest.mark.parametrize("index, replacement", [
    (3, "sub x10, x8, #4"), (4, "cmp w8, w9"), (5, "b.hi #0x1028"),
    (6, "str xzr, [x0, x8, lsl #3]"), (7, "add x8, x8, #2"), (7, "add x8, x8, #0x10"),
])
def test_header_bias_rejects_scale_check_and_counter_mismatches(index, replacement):
    code = BIASED.copy()
    code[index] = replacement
    with pytest.raises(Gap):
        lift(code)


def test_signed_counter_cannot_use_the_low_word_of_a_biased_difference():
    # A negative X value with low word 0x80000000 passes for large Length.
    code = ["cbz x0, #0x1020", "ldr w9, [x0, #0x18]", "add w8, w9, #1", "sxtw x8, w8",
            "sub x10, x8, #8", "cmp w10, w9", "b.hs #0x1020", "str wzr, [x0, x8, lsl #2]", "ret"]
    with pytest.raises(Gap, match="unsupported memory addressing"):
        lift(code)


def test_unchecked_64_bit_counter_cannot_index():
    code = [line for line in DATA if line not in ("cmp w8, w9", "b.hs #0x102c")]
    code = [line.replace("#0x102c", "#0x1024").replace("#0x1010", "#0x1010") for line in code]
    with pytest.raises(Gap, match="unproven array element index"):
        lift(code)


def test_bound_applies_to_the_register_behind_a_w_view():
    counter = Value("ulong", "v4", 64, ext32=True)
    length = Value("int", "v3", 32, length_of="v2")
    view = Value("uint", "(uint)((uint)(v4))", 32)
    taken, fall = {"g10": counter, "g9": length}, {"g10": counter, "g9": length}
    refine_array_bound("b.hs", (view, length, 32), taken, fall)
    assert fall["g10"].below == "v2" and taken["g10"].below is None
    refine_array_bound("b.hs", (view, Value("int", "v5", 32), 32), taken, taken)
    assert taken["g10"].below is None


def test_unconditional_branch_out_of_a_loop_body_stays_rejected():
    code = ["mov x10, xzr", "add x10, x10, #1", "b #0x2000", "cmp x10, #3", "b.lt #0x1004", "ret"]
    with pytest.raises(Gap):
        lift(code)


def vector_cases():
    from types import SimpleNamespace

    def scalar(kind):
        if kind not in ("uint", "bool"):
            raise Gap("Differential execution requires primitive scalars or scalar enums")
        return kind

    layout = SimpleNamespace(is_ref=lambda kind: kind == "string", types=[])
    return SimpleNamespace(layout=layout, namespace="N", scalar=scalar)


def test_scalar_vector_fixture_carries_compared_element_data():
    from grea.recovery.code.arm64.behavior_references import reference_object

    spec = reference_object(vector_cases(), {"element": "uint", "length": 2, "data": ["11", "ffffffff"]})
    assert spec["type"] == "System.UInt32[]"
    assert spec["elements"] == {"kind": "uint", "data": ["11", "ffffffff"]}
    zeros = reference_object(vector_cases(), {"element": "uint", "length": 3})
    assert zeros["elements"]["data"] == ["0", "0", "0"]


@pytest.mark.parametrize("entry", (
    {"element": "uint", "length": 2, "data": ["1"]},
    {"element": "uint", "length": 1, "data": ["XYZ"]},
    {"element": "string", "length": 1, "data": ["0"]},
))
def test_vector_fixture_data_must_match_scalar_elements(entry):
    from grea.recovery.code.arm64.behavior_references import reference_object

    with pytest.raises(ValueError):
        reference_object(vector_cases(), entry)


def test_reference_element_vector_has_no_element_snapshot():
    from grea.recovery.code.arm64.behavior_references import reference_object

    assert "elements" not in reference_object(vector_cases(), {"element": "string", "length": 2})


COUNTED = [
    "cbz x0, #0x1028",
    "ldr w9, [x0, #0x18]",
    "cmp w9, #1",
    "b.lt #0x1028",
    "mov x8, xzr",
    "add x10, x0, #0x20",
    "ldr w11, [x10, x8, lsl #2]",
    "add x8, x8, #1",
    "cmp w8, w9",
    "b.lt #0x1018",
    "ret",
]


def test_positive_length_and_unit_stride_prove_the_index_at_both_edges():
    lower, body = lift(COUNTED)
    assert {"structured-loop", "array-element-read"} <= lower.features
    assert "@p0[(int)((uint)(v2))]" in "\n".join(body)


@pytest.mark.parametrize("index, replacement", [
    (2, "cmp w9, #0"), (4, "mov x8, #1"), (6, "ldr w9, [x10, x8, lsl #2]"),
    (7, "add x8, x8, #2"), (8, "cmp w8, w11"), (9, "b.le #0x1018"),
])
def test_counted_index_rejects_an_unproven_edge(index, replacement):
    code = COUNTED.copy()
    code[index] = replacement
    with pytest.raises(Gap):
        lift(code)


def test_preindexed_array_load_keeps_only_the_checked_element_address():
    code = [
        "cbz x0, #0x1024", "ldr w9, [x0, #0x18]", "ldr w8, [x0, #0x18]",
        "sub w8, w8, #1", "cmp w8, w9", "b.hs #0x1024", "add x10, x0, w8, sxtw #2",
        "ldr w11, [x10, #0x20]!", "str wzr, [x10]", "ret",
    ]
    lower, body = lift(code)
    assert {"typed-memory-writeback", "array-element-read", "array-element-write"} <= lower.features
    assert "\n".join(body).count("@p0[") == 2
    code[8] = "str wzr, [x10, #4]"
    with pytest.raises(Gap, match="outside its element"):
        lift(code)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
@pytest.mark.parametrize("element, fmt", [("uint", "<4I"), ("byte", "<4B")])
def test_counted_and_preindexed_array_stores_match_unicorn(tmp_path, element, fmt):
    from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

    from .test_aggregate_abi import code

    unicorn = pytest.importorskip("unicorn")
    a64 = pytest.importorskip("unicorn.arm64_const")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    bodies = [
        # Pre-indexed load writes back the checked address, then clear that element.
        "b4000180 b9401809 aa1f03e8 6b09011f 54000102 8b08080a b8420d4b b900015f "
        "91000508 f100111f 54ffff2b d65f03c0 d65f03c0",
        # The checked final element via a packed high word and via SUB W.
        "b40000e0 f9400c09 340000a9 b2607fea 8b098149 8b89780a b900215f d65f03c0",
        "b40000c0 b9401809 34000089 51000529 8b29c80a b900215f d65f03c0",
        # Checked W successor minus one, W inequality latch and constant displacement.
        "b40001a0 b9401809 aa1f03e8 5280002c 5100058b 6b09017f 540000e2 8b08080a b900215f 93407d88 1100058c 7100119f 54ffff01 d65f03c0",
        "b4000140 f9400c09 7100053f 540000eb 2a1f03e8 8b28c80a b900215f 11000508 6b08013f 54ffff81 d65f03c0",
        "b40000c0 b9401809 7100053f 54000069 91009008 b900011f d65f03c0",
        # SXTW - 1, then a split high-word tail and arithmetic shift.
        "b4000100 b9401809 93407d28 d1000508 6b09011f 54000062 8b08080b b900217f d65f03c0",
        "b4000120 f9400c09 340000e9 d3607d28 b2607fea 8b0a0108 935efd08 9100800b b828697f d65f03c0",
        # Unbiased byte offset, with the header supplied by STR.
        "b4000180 aa1f03e8 aa1f03ea b9401809 eb09011f 540000e2 8b0a000b b900217f 91000508 9100114a f1000d1f 54ffff01 d65f03c0",
        # Two X counters, and a W equality exit before SXTW respectively.
        "b4000180 aa1f03e8 5280040a b9401809 eb09011f 540000e2 8b0a000b b900017f 91000508 9100114a f1000d1f 54ffff01 d65f03c0",
        "b4000140 b9401809 2a1f03e8 6b08013f 540000c0 8b28c80a b900215f 11000508 71000d1f 54ffff41 d65f03c0",


        # Reload LongLength on only one arm before the shared latch.
        "b4000180 f9400c09 aa1f03e8 9100800a 6b09011f 540000e2 b828795f 34000048 "
        "f9400c09 91000508 6b09011f 54ffff2b d65f03c0",
        # CMP X8,X9 after LDR W9, then add the header separately.
        "b4000100 b9401809 d2800028 eb09011f 54000082 8b08080a 9100814a b900015f d65f03c0",
        "b4000140 b9401809 aa1f03e8 9100800a eb08013f 540000a0 b828795f 91000508 f1000d1f 54ffff61 d65f03c0",
        "b4000140 b9401809 52800108 d100210a 6b09015f 540000a2 b828781f 91000508 71002d1f 54ffff41 d65f03c0",
        "b4000140 b9401809 7100053f 540000eb aa1f03e8 9100800a b828795f 91000508 6b09011f 54ffffab d65f03c0",
        "b4000120 b9401809 b9401808 51000508 6b09011f 54000082 8b28c80a b8420d4b b900015f d65f03c0",
    ]
    if element == "byte":
        bodies = ["b40000e0 b9401809 71000d3f 54000089 b9402008 5ac00908 b9002008 d65f03c0",
                  "b4000160 b9401809 52800408 d100810a eb09015f 540000c2 8b08000b 3900017f "
                  "91000508 71008d1f 54ffff21 d65f03c0"]
    methods, calls, expected = [], [], []
    for i, words in enumerate(bodies):
        binary = code(words)
        ops = [f"{op} {args}".strip() for _, _, op, args in decoder.disasm_lite(binary, 0x1000)]
        _, body = lift(ops, element)
        methods.extend([f"static void Clear{i}({element}[] @p0) {{ unchecked {{", *body, "} }"])
        for length in (0, 1, 4):
            cpu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
            cpu.mem_map(0x1000, 0x3000)
            cpu.mem_write(0x1000, binary)
            cpu.mem_write(0x3018, struct.pack("<Q", length) + struct.pack(fmt, 1, 2, 3, 4))
            cpu.reg_write(a64.UC_ARM64_REG_LR, 0x2000)
            cpu.reg_write(a64.UC_ARM64_REG_X0, 0x3000)
            cpu.emu_start(0x1000, 0x2000, count=64)
            assert cpu.reg_read(a64.UC_ARM64_REG_PC) == 0x2000
            data = struct.unpack(fmt, cpu.mem_read(0x3020, struct.calcsize(fmt)))
            assert data[length:] == tuple(range(length + 1, 5))
            expected.append(",".join(map(str, data[:length])))
            calls.append(f"Run(Clear{i}, {length});")

    harness = [
        "using System;", "class Program {", *methods,
        f"static void Run(Action<{element}[]> action, int length) {{",
        f"var data = new {element}[] {{1,2,3,4}}[..length]; action(data);",
        'Console.WriteLine(string.Join(",", data)); }',
        "static void Main() {", *calls, "} }",
    ]
    (tmp_path / "Program.cs").write_text("\n".join(harness))
    (tmp_path / "ArrayTest.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1")
    subprocess.run(["dotnet", "build", "-v:q"], cwd=tmp_path, env=env, check=True, timeout=90)
    result = subprocess.check_output(["dotnet", "bin/Debug/net8.0/ArrayTest.dll"], cwd=tmp_path, env=env, text=True)
    assert result.splitlines() == expected


def test_checked_constant_indices_are_path_local_and_require_the_same_array():
    code = ["cbz x0, #0x101c", "mov x1, x0", "ldr w8, [x0, #0x18]", "cbz w8, #0x101c",
            "cmp w8, #1", "b.eq #0x101c", "ldr w0, [x1, #0x24]", "ret"]
    lower, body = lift(code)
    assert "checked-constant-array-index" in lower.features
    assert "var v2 = @p0[(int)(1u)];" in body
    with pytest.raises(Gap, match="constant array element index"):
        lift([*code[:4], "cmp w8, #2", *code[5:]])
    with pytest.raises(Gap, match="constant array element index"):
        lift([*code[:5], "b.ne #0x101c", *code[6:]])
    with pytest.raises(Gap, match="unproven field receiver"):
        lift([*code[:3], "cbnz w8, #0x101c", "nop", "nop", *code[6:]])
    layout, proof = evidence({}, {})
    method = definition(result="void", inputs=(ReferenceVector("uint"),) * 2)
    other = [code[0], "cbz x1, #0x101c", *code[2:]]
    operations = [(0x1000 + 4 * i, *text.partition(" ")[::2]) for i, text in enumerate(other)]
    with pytest.raises(Gap, match="unproven field receiver"):
        Lowerer(layout, 0, method, operations, {}, (), receivers=proof).lower()


def test_checked_constant_store_needs_full_element_inside_unsigned_bound():
    code = ["cbz x0, #0x1014", "ldr w8, [x0, #0x18]", "cmp w8, #2", "b.ls #0x1014",
            "str wzr, [x0, #0x28]", "ret"]
    _, body = lift(code)
    assert "@p0[(int)(2u)] = 0u;" in body
    with pytest.raises(Gap, match="constant array element index"):
        lift([*code[:4], "str wzr, [x0, #0x2c]", "ret"])
    with pytest.raises(Gap, match="unproven field receiver"):
        lift([*code[:4], "str wzr, [x0, #0x26]", "ret"])


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn")
def test_allocated_byte_vector_compares_only_its_writable_payload():
    from types import SimpleNamespace

    uc = pytest.importorskip("unicorn")
    from grea.recovery.code.arm64.unicorn_trace import NativeHeap, NativeTrace, X

    cpu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    trace = SimpleNamespace(cpu=cpu, base=0x100000, heap_mapped=False, stack=0, objects={}, record_result=None, record_spans={})
    spec = dict(size=32, element="byte", width=1)
    plan = dict(types={"byte[]": spec}, flags=[], slots={}, statics={},
                helpers={"1": dict(role="arrayNew", types={"byte[]": [4]})})
    trace.heap = NativeHeap(trace, plan)
    cpu.reg_write(X[0], trace.heap.classes["byte[]"])
    cpu.reg_write(X[1], 4)
    trace.heap.call(1)
    address = cpu.reg_read(X[0])
    NativeTrace._checked_write(trace, cpu, None, address + 32, 4, 0, None)
    cpu.mem_write(address + 32, bytes.fromhex("11223344"))
    assert trace.heap.snapshot(address, True)["result"]["data"] == "11223344"
    for offset in (31, 33):
        with pytest.raises(ValueError, match="outside test stack"):
            NativeTrace._checked_write(trace, cpu, None, address + offset, 4, 0, None)


def test_paired_offset_needs_the_checked_counter_and_exact_stride():
    code = [
        "cbz x0, #0x1030", "mov x8, xzr", "mov w10, #0x20",
        "ldr w9, [x0, #0x18]", "cmp x8, x9", "b.hs #0x1030",
        "add x11, x0, x10", "str wzr, [x11]", "add x8, x8, #1",
        "add x10, x10, #4", "cmp x8, #3", "b.ne #0x100c", "ret",
    ]
    lower, body = lift(code)
    assert "array-offset-induction" in lower.features
    assert "@p0[(int)(" in "\n".join(body)
    for at, op in ((1, "mov x8, #1"), (2, "mov w10, #0x24"), (4, "cmp xzr, x9"),
                   (8, "add x8, x8, #2"), (9, "add x10, x10, #8"), (9, "add w10, w10, #4"),
                   (10, "mov x10, xzr")):
        with pytest.raises(Gap):
            lift([*code[:at], op, *code[at+1:]])


def test_array_argument_keeps_the_actual_slot_across_calls():
    from grea.recovery.code.arm64.layout import ByReference

    code = [
        "stp x19, x30, [sp, #-0x20]!", "stp x20, x21, [sp, #0x10]", "mov x19, x0",
        "cbz x19, #0x1038", "mov x20, xzr", "mov w21, #0x20",
        "ldr w9, [x19, #0x18]", "cmp x20, x9", "b.hs #0x1038",
        "add x0, x19, x21", "bl #0x2000", "add x20, x20, #1", "add x21, x21, #4",
        "cbnz x20, #0x1018", "ldp x20, x21, [sp, #0x10]", "ldp x19, x30, [sp], #0x20", "ret",
    ]
    method = definition(result="void", inputs=(ReferenceVector("uint"),))
    ops = [(0x1000 + 4 * i, *text.partition(" ")[::2]) for i, text in enumerate(code)]
    for element in ("uint", "int"):
        targets = {0x2000: definition(2, "Update", result="void", inputs=(ByReference(element, "ref"),))}
        layout, proof = evidence({}, targets)
        lower = Lowerer(layout, 0, method, ops, targets, (), receivers=proof)
        if element == "uint":
            assert "Update_M2(ref @p0[(int)(" in "\n".join(lower.lower())
            assert "array-element-byref" in lower.features
        else:
            with pytest.raises(Gap, match="array element argument type"):
                lower.lower()


def test_word_equality_exits_before_sxtw_access():
    code = ["cbz x0, #0x1028", "ldr w9, [x0, #0x18]", "mov w8, wzr", "cmp w9, w8",
            "b.eq #0x1028", "add x10, x0, w8, sxtw #2", "str wzr, [x10, #0x20]",
            "add w8, w8, #1", "cmp w8, #3", "b.ne #0x100c", "ret"]
    assert "array-element-write" in lift(code)[0].features
    for at, op in ((2, "mov w8, #1"), (4, "b.ne #0x1028"), (7, "add w8, w8, #2")):
        with pytest.raises(Gap):
            lift([*code[:at], op, *code[at+1:]])


def test_array_data_bias_can_precede_the_null_check():
    code = [DATA[3], *DATA[:3], *DATA[4:]]
    assert "array-element-read" in lift(code)[0].features
    with pytest.raises(Gap):
        lift([code[0], "nop", *code[2:]])


RELOADED = [
    "cbz x0, #0x1030", "ldr x9, [x0, #0x18]", "mov x8, xzr", "add x10, x0, #0x20",
    "cmp w8, w9", "b.hs #0x1030", "str wzr, [x10, x8, lsl #2]", "cbz w8, #0x1024",
    "ldr x9, [x0, #0x18]", "add x8, x8, #1", "cmp w8, w9", "b.lt #0x1010", "ret",
]


def test_x_length_must_match_the_array_on_every_loop_path():
    lower, _ = lift(RELOADED)
    assert {"branched-loop", "array-element-write"} <= lower.features
    with pytest.raises(Gap, match="unstable loop array length"):
        lift([*RELOADED[:8], "mov x9, #7", *RELOADED[9:]])
    with pytest.raises(Gap, match="unproven array element index"):
        lift([*RELOADED[:6], "str xzr, [x10, x8, lsl #3]", *RELOADED[7:]], "object")


def test_checked_reference_store_requires_exact_runtime_element():
    code = ["cbz x0, #0x1010", "ldr w9, [x0, #0x18]", "cbz w9, #0x1010", "str xzr, [x0, #0x20]", "ret"]
    assert "array-element-write" in lift(code, "string")[0].features
    with pytest.raises(Gap, match="covariant"):
        lift(code, "object")
    with pytest.raises(Gap, match="covariant"):
        lift(code, 1)


def test_successor_word_and_extended_index_must_agree_on_each_backedge():
    code = [
        "cbz x0, #0x1034", "ldr w9, [x0, #0x18]", "mov x8, xzr", "mov w12, #1",
        "sub w11, w12, #1", "cmp w11, w9", "b.hs #0x1034", "add x10, x0, x8, lsl #2",
        "str wzr, [x10, #0x20]", "sxtw x8, w12", "add w12, w12, #1",
        "cmp w12, #4", "b.ne #0x1010", "ret",
    ]
    assert "array-element-write" in lift(code)[0].features
    for at, op in ((3, "mov w12, #2"), (4, "sub w11, w12, #2"), (5, "cmp w12, w9"),
                   (7, "add x10, x0, x8, lsl #3"), (9, "sxtw x8, w11"), (10, "add w12, w12, #2")):
        with pytest.raises(Gap):
            lift([*code[:at], op, *code[at+1:]])


def test_word_latch_needs_positive_length_and_unit_increment():
    code = [
        "cbz x0, #0x1028", "ldr x9, [x0, #0x18]", "cmp w9, #1", "b.lt #0x1028", "mov w8, wzr",
        "add x10, x0, w8, sxtw #2", "str wzr, [x10, #0x20]", "add w8, w8, #1",
        "cmp w9, w8", "b.ne #0x1014", "ret",
    ]
    assert "array-element-write" in lift(code)[0].features
    for at, op in ((2, "cmp w9, #0"), (4, "mov w8, #1"), (7, "add w8, w8, #2"),
                   (8, "cmp w8, #4"), (9, "b.eq #0x1014")):
        with pytest.raises(Gap):
            lift([*code[:at], op, *code[at+1:]])


def test_displaced_constant_element_rechecks_the_final_offset():
    code = ["cbz x0, #0x1018", "ldr w9, [x0, #0x18]", "cmp w9, #1", "b.ls #0x1018",
            "add x8, x0, #0x24", "str wzr, [x8]", "ret"]
    assert "constant-array-address" in lift(code)[0].features
    for at, op in ((4, "add x8, x0, #0x28"), (4, "add x8, x0, #0x25"), (5, "str wzr, [x8, #4]")):
        with pytest.raises(Gap):
            lift([*code[:at], op, *code[at+1:]])


def test_checked_loop_does_not_prove_runtime_reference_array_type():
    layout, proof = evidence({}, {})
    layout.scalar = lambda kind: kind
    method = definition(result="void", inputs=(ReferenceVector("object"), "object"))
    code = [
        "cbz x0, #0x1028", "ldr w9, [x0, #0x18]", "cmp w9, #1", "b.lt #0x1028", "mov w8, wzr",
        "add x10, x0, w8, sxtw #3", "str x1, [x10, #0x20]", "add w8, w8, #1",
        "cmp w9, w8", "b.ne #0x1014", "ret",
    ]
    operations = [(0x1000 + 4 * i, *text.partition(" ")[::2]) for i, text in enumerate(code)]
    with pytest.raises(Gap, match="covariant"):
        Lowerer(layout, 0, method, operations, {}, (), receivers=proof).lower()


def test_two_live_bounds_belong_to_the_same_unmodified_counter():
    layout, proof = evidence({}, {})
    layout.scalar = lambda kind: kind
    method = definition(result="void", inputs=(ReferenceVector("uint"),) * 2)
    ops = ["cbz x0, #0x1040", "cbz x1, #0x1040", "ldr w9, [x0, #0x18]", "ldr w10, [x1, #0x18]",
           "add x11, x0, #0x20", "add x12, x1, #0x20", "mov x8, xzr", "cmp x8, x9", "b.hs #0x1040",
           "cmp x8, x10", "b.hs #0x1040", "ldr w13, [x11, x8, lsl #2]", "str w13, [x12, x8, lsl #2]",
           "add x8, x8, #1", "cmp x8, #4", "b.ne #0x101c", "ret"]

    def project(steps):
        code = [(0x1000 + 4*i, *text.partition(" ")[::2]) for i, text in enumerate(steps)]
        return Lowerer(layout, 0, method, code, {}, (), receivers=proof).lower()

    text = "\n".join(project(ops))
    assert "@p0[(int)" in text and "@p1[(int)" in text
    for pos, replacement in ((8, "nop"), (10, "nop"), (9, "cmp x8, x9"), (10, "add x8, x8, #1")):
        with pytest.raises(Gap, match="array element index"):
            project([*ops[:pos], replacement, *ops[pos+1:]])
