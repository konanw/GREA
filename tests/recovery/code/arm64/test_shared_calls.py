"""Verify shared MethodSpec binding, tail proofs and typed leaf ABI."""

from collections import defaultdict
import json
import os
import shutil
import struct
import subprocess
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior_cases import Cases
from grea.recovery.code.arm64.corpus import render
from grea.recovery.code.arm64.global_lowering import GlobalLowering
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer, Value
from grea.recovery.code.arm64.player_calls import ScalarCallBindings

from .test_aggregate_abi import RegisteredLayout as AggregateLayout
from .test_methods import definition
from .test_scalar_calls import shared_fixture


def arm64_words(elf, rva, *words):
    elf.extents[rva] = (rva, 4 * len(words))
    struct.pack_into("<" + "I" * len(words), elf.data, rva, *words)


def shared_caller(elf, context):
    same_register_load = 0xf9400000 | context << 5 | context
    # ADRP to the GOT, two LDRs, and B to the shared body.
    arm64_words(elf, 0x1000, 0xb0000000 | context, same_register_load, same_register_load, 0x1400003d)


def branch(source, destination):
    return 0x14000000 | ((destination - source) // 4 & 0x3ffffff)


def lift(layout, binding, method):
    instructions = [(0x1000 + i * 4, op, args)
                    for i, (op, args) in enumerate(binding.runtime.instructions(0x1000))]
    lower = Lowerer(layout, 0, method, instructions, {}, (), binding)
    return lower, lower.lower()


def void_fixture():
    layout = shared_fixture()
    callee = layout.methods[0]
    callee.update(flags=0, inputs=(), returnTypeIndex=3)
    descriptor = layout.descriptor
    kind = layout.kind
    layout.descriptor = lambda index: (0, 0x10000) if index == 3 else descriptor(index)
    layout.kind = lambda index: "void" if index == 3 else kind(index)
    arm64_words(layout.elf, 0x1100, 0xaa1f03e1, branch(0x1104, 0x1120))  # MOV X1,XZR; B
    arm64_words(layout.elf, 0x1120, branch(0x1120, 0x1140))
    arm64_words(layout.elf, 0x1140, 0xd65f03c0)
    return layout


def test_instance_void_tail_chain_binds_and_records_every_exact_native_body():
    layout = void_fixture()
    caller = definition(static=False, inputs=(), result="void")
    lower, body = lift(layout, ScalarCallBindings(layout), caller)
    assert "shared-void-tail-chain" in lower.features
    assert lower.call_bindings == [dict(pc=0x100c, target=0x1100, methodSpec=0, metadataSlot=0x3000,
                                        contextRegister="x1", tailChain=[0x1100, 0x1120, 0x1140])]
    assert body == ["void GreaShared_1_Invoke()", "{", "    return;", "}", "GreaShared_1_Invoke();", "return;"]

    for words in ((branch(0x1120, 0x1100),), (0xf9000001, 0xd65f03c0), (0xd61f0020,)):
        arm64_words(layout.elf, 0x1120, *words)
        with pytest.raises(Gap, match="requires RGCTX"):
            lift(layout, ScalarCallBindings(layout), caller)
    shared_caller(layout.elf, 2)
    with pytest.raises(Gap, match="unique MethodSpec"):
        lift(layout, ScalarCallBindings(layout), caller)


def reference_fixture():
    layout = shared_fixture()
    layout.types = [*layout.types, {"genericContainerIndex": -1}]
    layout.bits = [0, 0]
    layout.is_ref = lambda kind: kind in (0, 1, "object", "string")
    layout.type_name = lambda kind: {0: "Api_T0", 1: "Item_T1"}.get(kind, kind)
    layout.names = {0: ("", "Api"), 1: ("", "Item")}
    layout.assembly = {0: "Example", 1: "Example"}
    # Use registered TypeDef 1 as both generic instantiations' concrete argument.
    descriptor = layout.descriptor
    kind = layout.kind
    layout.descriptor = lambda index: (1, 0x120000) if index in (0, 1) else descriptor(index)
    layout.kind = lambda index: 1 if index in (0, 1) else kind(index)
    layout.signature_kind = lambda index: index
    layout.methods[0]["inputs"] = (2, 2)
    shared_caller(layout.elf, 2)
    # CBNZ X0, +8; MOV X0, X1; RET.
    arm64_words(layout.elf, 0x1100, 0xb5000040, 0xaa0103e0, 0xd65f03c0)
    return layout, definition(name="Reference", inputs=(1, 1), result=1)


def aggregate_fixture(kind, gp, words, name):
    layout = AggregateLayout()
    record = layout.value_record(kind)
    layout.value_record = lambda index: record if index == kind else None
    registered = shared_fixture()
    layout.elf = registered.elf
    layout.globals = registered.globals
    callee = registered.methods[0]
    callee["inputs"] = (2,)
    layout.methods = [callee]
    layout.tables = registered.tables
    layout.raw = registered.raw
    layout.descriptor = registered.descriptor
    shared_caller(layout.elf, gp)
    arm64_words(layout.elf, 0x1100, *words)
    bindings = ScalarCallBindings(layout)
    bindings.registration.generic_call = lambda spec, rva: (callee, (), (kind,))
    layout.parameters = lambda method, resolve=None: [
        ((resolve or (lambda index: index))(index), f"p{i}") for i, index in enumerate(method["inputs"])]
    return layout, bindings, definition(name=name, inputs=(kind,), result=kind)


def test_reference_leaf_uses_the_registered_instantiation():
    layout, caller = reference_fixture()
    lower, body = lift(layout, ScalarCallBindings(layout), caller)
    assert "shared-typed-leaf" in lower.features
    assert body[0] == "Item_T1 GreaShared_1_Invoke(Item_T1 @GreaShared_1_arg0, Item_T1 @GreaShared_1_arg1)"
    assert lower.call_bindings[0]["contextRegister"] == "x2"
    arm64_words(layout.elf, 0x1100, 0xaa0203e0, 0xd65f03c0)  # MOV X0,X2 (MethodInfo)
    with pytest.raises(Gap, match="unbound register"):
        lift(layout, ScalarCallBindings(layout), caller)


def test_shared_aggregate_context_register_tracks_gp_and_fp_banks():
    for kind, gp, words, name in [
        (2, 0, (0x1e204004, 0x1e204060, 0x1e204083, 0xd65f03c0), "Hfa"),
        (4, 2, (0xca000021, 0xd65f03c0), "IntegerPair"),
    ]:
        layout, binding, caller = aggregate_fixture(kind, gp, words, name)
        lower, body = lift(layout, binding, caller)
        assert "shared-typed-leaf" in lower.features
        assert lower.call_bindings[0]["contextRegister"] == f"x{gp}"
        assert body[0].startswith(layout.type_name(kind) + " GreaShared_1_Invoke(")


def test_initialized_direct_slot_preserves_method_spec_identity():
    layout = void_fixture()
    lower = SimpleNamespace(layout=layout, code=(), features=set())
    global_lower = GlobalLowering(lower, layout.globals)
    regs = {}
    assert global_lower.memory("ldr", "x1", Value("literal-address", "", address=0x3000), 0, regs, [], {0x3000})
    assert regs["g1"].method_spec == (0, 0x3000)
    assert regs["g1"].address is None


def test_behavior_fixture_uses_only_ledger_bound_void_slots():
    layout = void_fixture()
    cases = Cases.__new__(Cases)
    cases.layout = layout
    cases.rows = {1: {"callees": [], "callBindings": [
        {"tailChain": [0x1100, 0x1120], "methodSpec": 0, "metadataSlot": 0x3000},
    ]}}
    assert cases.cached_method_specs([{"method": 1}]) == {"flags": [], "slots": [0x3000]}
    cases.rows[1]["callBindings"][0]["methodSpec"] = 1
    with pytest.raises(ValueError, match="differs from the native slot"):
        cases.cached_method_specs([{"method": 1}])


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and the .NET 8 SDK")
@pytest.mark.parametrize("profile", ("Reference", "Hfa", "IntegerPair"))
def test_typed_shared_leaves_match_unicorn(tmp_path, profile):
    unicorn = pytest.importorskip("unicorn")
    a64 = pytest.importorskip("unicorn.arm64_const")
    dotnet = shutil.which("dotnet")
    if not dotnet or not any(line.startswith("8.") for line in
                             subprocess.check_output([dotnet, "--list-sdks"], text=True).splitlines()):
        pytest.skip(".NET 8 SDK unavailable")

    if profile == "Reference":
        layout, caller = reference_fixture()
        bindings = ScalarCallBindings(layout)
        vectors = [(0, 0), (0, 2), (1, 0), (1, 2), (2, 1), (2, 2)]
        runner = """
var refs = new Item_T1[] { null, new Item_T1(), new Item_T1() };
foreach (var v in vectors) {
    var result = Api_T0.Reference(refs[v[0]], refs[v[1]]);
    Emit((ulong)Array.FindIndex(refs, item => Object.ReferenceEquals(result, item)));
}"""
    elif profile == "Hfa":
        layout, bindings, caller = aggregate_fixture(
            2, 0, (0x1e204004, 0x1e204060, 0x1e204083, 0xd65f03c0), profile)
        inputs = [0x80000000, 0x3fa00000, 0x7fc12345, 1, 0x7f800000, 0xffffffff, 0x7f812345]
        vectors = [tuple(inputs[(i + j) % len(inputs)] for j in range(4)) for i in range(len(inputs))]
        runner = """
float F(ulong x) => BitConverter.Int32BitsToSingle((int)x);
ulong B(float x) => (uint)BitConverter.SingleToInt32Bits(x);
foreach (var v in vectors) {
    var result = Api_T0.Hfa(new Nested_T2 {
        First = new Pair_T1 { A = F(v[0]), B = F(v[1]) },
        Second = new Pair_T1 { A = F(v[2]), B = F(v[3]) } });
    Emit(B(result.First.A), B(result.First.B), B(result.Second.A), B(result.Second.B));
}"""
    else:
        layout, bindings, caller = aggregate_fixture(4, 2, (0xca000021, 0xd65f03c0), profile)
        vectors = [(0, 0), (1, 2), (0xffffffff80000000, 0x55555555aaaaaaaa),
                   (0x7fc1234580000000, 0xfedcba9876543210), (0xffffffffffffffff, 0)]
        runner = """
foreach (var v in vectors) {
    var result = Api_T0.IntegerPair(new Mixed_T4 { A = (int)v[0],
        B = BitConverter.Int32BitsToSingle((int)(v[0] >> 32)), C = v[1] });
    Emit((uint)result.A | ((ulong)(uint)BitConverter.SingleToInt32Bits(result.B) << 32), result.C);
}"""
    lower, body = lift(layout, bindings, caller)
    methods = defaultdict(list)
    parameters = ", ".join(f"{layout.type_name(kind)} @{name}" for kind, name in lower.params)
    signature = f"public static {layout.type_name(lower.result)} {profile}({parameters})"
    methods[0].append((signature, body, "synthetic ARM64 shared call"))
    render(layout, methods, lower.fields, lower.types, lower.fp_ops, tmp_path)
    (tmp_path / "Program.cs").write_text(
        "using System;\nusing System.Text.Json;\nusing GreaRecovered.Arm64;\n"
        "static void Emit(params ulong[] x) => Console.WriteLine(JsonSerializer.Serialize(x));\n"
        'var vectors = JsonSerializer.Deserialize<ulong[][]>(System.IO.File.ReadAllText("inputs.json"));\n'
        + runner
    )
    (tmp_path / "inputs.json").write_text(json.dumps(vectors))
    (tmp_path / "Trace.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit>'
        '<CheckForOverflowUnderflow>false</CheckForOverflowUnderflow>'
        '</PropertyGroup></Project>'
    )
    (tmp_path / "NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources></configuration>")
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path / "dotnet-home"),
               DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1")
    built = subprocess.run([dotnet, "build", "-c", "Release", "--nologo", "--disable-build-servers"],
                           cwd=tmp_path, text=True, capture_output=True, timeout=90, env=env)
    assert built.returncode == 0, built.stdout + built.stderr
    managed = subprocess.check_output([dotnet, "bin/Release/net8.0/Trace.dll"], cwd=tmp_path, env=env, text=True)

    expected = []
    for values in vectors:
        cpu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x3000)
        cpu.mem_write(0x1000, bytes(layout.elf.data[0x1000:0x4000]))
        cpu.mem_write(0x2000, struct.pack("<Q", 0x3000))
        cpu.mem_write(0x3000, struct.pack("<Q", 0x8000))  # Unmapped opaque MethodInfo.
        cpu.reg_write(a64.UC_ARM64_REG_LR, 0x1800)
        regs = ([getattr(a64, "UC_ARM64_REG_S" + str(i)) for i in range(4)] if profile == "Hfa" else
                [a64.UC_ARM64_REG_X0, a64.UC_ARM64_REG_X1])
        for register, value in zip(regs, values, strict=True):
            cpu.reg_write(register, value)
        cpu.emu_start(0x1000, 0x1800, count=32)
        assert cpu.reg_read(a64.UC_ARM64_REG_PC) == 0x1800
        expected.append([cpu.reg_read(register) for register in (regs[:1] if profile == "Reference" else regs)])
    assert list(map(json.loads, managed.splitlines())) == expected
