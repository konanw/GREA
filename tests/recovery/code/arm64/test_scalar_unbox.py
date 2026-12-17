"""A scalar unbox needs the same live object, class, exception and payload."""

import os
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64 import scalar_unbox as unbox
from grea.recovery.code.arm64.indirect_dispatch import ObjectClass
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Value
from grea.recovery.code.arm64.open_closure import Boundary

from .test_receiver_classes import fixture


def sample(monkeypatch):
    lower, frame, regs = fixture()
    ops = [("ldr", "x8, [x9, #0x40]"), ("ldr", "x9, [x1, #0x40]"), ("cmp", "x8, x9"),
           ("b.ne", "#0x1020"), ("bl", "#0x2000"), ("ldr", "w0, [x0]"),
           ("ret", ""), ("nop", ""), ("bl", "#0x2100")]
    lower.code = [(0x1000 + i * 4, *op) for i, op in enumerate(ops)]
    lower.pc = {pc: i for i, (pc, _, _) in enumerate(lower.code)}
    regs.update(g0=Value("object", "obj", 64, nonnull=True),
                g9=Value(ObjectClass("object", "obj"), "", 64),
                g1=Value("scalar-class", "", 64, address="int", literal_slot=0x4000))
    lower.layout.globals = SimpleNamespace(direct_slot=lambda slot: (slot, 1, 3))
    lower.global_memory = SimpleNamespace(slot_value=lambda slot: regs["g1"])
    lower.method["index"] = 0
    lower.layout.elf.exception_tables = {}
    lower.layout.elf.unread_relocations = False
    lower.layout.elf.relocations = {}
    bodies = {0x2000: (("b", "#0x2200"),), 0x2200: (("add", "x0, x0, #0x10"), ("ret", "")),
              0x2300: (("ldr", "x0, [x0, #0x40]"), ("ret", "")),
              0x2400: (("ldr", "x8, [x0, #0x40]"), ("add", "x9, x8, #0x20"), ("cmp", "x8, x0"),
                       ("csel", "x0, xzr, x9, eq"), ("ret", ""))}
    runtime = SimpleNamespace(image=lower.layout.elf, instructions=bodies.get, role=lambda pc: "unbox",
                              api={"object_unbox": 0x2200, "class_get_element_class": 0x2300,
                                   "class_enum_basetype": 0x2400}.get)
    lower.bindings = SimpleNamespace(open_closure=True, runtime=runtime)
    monkeypatch.setattr(unbox, "box_payload", lambda *a, **kw: ("int", "int"))
    monkeypatch.setattr(unbox, "throw_kind", lambda rt, pc: "InvalidCastException" if pc == 0x2100 else None)
    return lower, frame, regs, bodies


def test_guard_and_interior_lifetime(monkeypatch):
    lower, frame, regs, _ = sample(monkeypatch)
    lines = []
    assert unbox.inline_unbox(lower, 0, regs, frame, lines, 4, None) is None
    assert unbox.inline_unbox(lower, 0, regs, frame, lines, 5, None) == 5
    assert "InvalidCast" in lines[0] and "UnboxArray" in lines[1]
    assert not {"g1", "g8", "g9", "g30"}.intersection(regs)
    for boundary in lower.open_specs:
        assert Boundary.from_evidence(boundary.evidence()) == boundary
    for op, text in (("str", "w2, [x0]"), ("ldrb", "w2, [x0]"), ("ldr", "w2, [x0, #4]")):
        with pytest.raises(Gap, match="payload access"):
            lower.memory(op, text, regs, lines, frame=frame)
    lower.memory("ldr", "w2, [x0]", regs, lines, frame=frame)
    assert "(int)(obj)" in lines[-1] and regs["g2"].kind == "int"


@pytest.mark.parametrize("change", ["alias", "object", "width", "guard", "offset", "throw", "enum", "relocation"])
def test_reject_ambiguous_unbox(monkeypatch, change):
    lower, frame, regs, bodies = sample(monkeypatch)
    if change == "alias":
        lower.code[1] = (0x1004, "ldr", "x8, [x1, #0x40]")
    if change == "object":
        regs["g0"] = Value("object", "other", 64, nonnull=True)
    if change == "width":
        regs["g0"] = Value("object", "obj", 64, nonnull=True, defined_low=32)
    if change == "guard":
        frame.initialized = set()
    if change == "offset":
        bodies[0x2200] = (("add", "x0, x0, #8"), ("ret", ""))
    if change == "throw":
        lower.code[8] = (0x1020, "bl", "#0x2000")
    if change == "enum":
        bodies[0x2400] = bodies[0x2400][1:]
    if change == "relocation":
        lower.layout.elf.relocations[0x2200] = 0
    if change in ("offset", "throw", "enum", "relocation"):
        with pytest.raises(Gap, match="helper or failure"):
            unbox.inline_unbox(lower, 0, regs, frame, [], None, None)
    else:
        assert unbox.inline_unbox(lower, 0, regs, frame, [], None, None) is None


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_native_element_comparison_and_payload(monkeypatch, tmp_path):
    import struct
    import subprocess
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE, arm64_const as abi
    from .test_nonnull import evidence

    lower, frame, regs, _ = sample(monkeypatch)
    # CBZ precedes both header reads. The two terminal helper sites are distinct.
    words = (0xb4000160, 0xf9400009, 0xf9402128, 0xf9402029, 0xeb09011f,
             0x540000a1, 0x940003fc, 0xb9400000, 0xd65f03c0, 0xd503201f, 0x94000438)
    _, proof = evidence({0x1000: words[2:]}, {})
    assert list(proof.runtime.instructions(0x1000)) == [row[1:] for row in lower.code]
    body = []
    assert unbox.inline_unbox(lower, 0, regs, frame, body, None, None) == 5
    lower.memory("ldr", "w0, [x0]", regs, body, frame=frame)
    program = [
        "using System;", "namespace GreaRecovered.Arm64 { static class OpenCalls {",
        "public static Exception InvalidCast_T3_M0(object o) => new InvalidCastException();",
        "public static int UnboxArray_T3_M0(object o) => o is int[] ? 0 : throw new Exception(); }}",
        "enum Signed : int { Item = -3 } enum Other : uint { Item = 1 }",
        "class Check { static int Test(object obj) {",
        "if (obj == null) throw new NullReferenceException();", *body, f"return {regs['g0'].text};", "}",
        "static void Main() { foreach (object o in new object[] {null, 42, Signed.Item, Other.Item,",
        "1u, new object(), new int[1], new Signed[1]}) {",
        "try { Console.WriteLine(Test(o)); } catch (Exception e) { Console.WriteLine(e.GetType().Name); } } } }"]
    (tmp_path / "Check.cs").write_text("\n".join(program))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1")
    subprocess.run(["dotnet", "build", "--nologo", "-v:q"], cwd=tmp_path, env=env, timeout=90, check=True)
    actual = subprocess.check_output(["dotnet", "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True, env=env)
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(0, 0x6000)
    cpu.mem_write(0xff8, struct.pack("<11I", *words))
    cpu.mem_write(0x2000, struct.pack("<II", 0x91004000, 0xd65f03c0))
    cpu.mem_write(0x3040, struct.pack("<Q", 0x3000))
    stops = {0x1020: "InvalidCastException", 0x1024: "NullReferenceException"}
    for pc in stops:
        cpu.hook_add(UC_HOOK_CODE, lambda uc, *args: uc.emu_stop(), begin=pc, end=pc)
    expected = []
    for klass, element, value in ((0, 0, 0), (0x3000, 0x3000, 42), (0x3100, 0x3000, -3),
                                  (0x3200, 0x3300, 1), (0x3300, 0x3300, 1), (0x3400, 0x3400, 0),
                                  (0x3500, 0x3000, 0), (0x3600, 0x3100, 0)):
        cpu.mem_write(0x4000, struct.pack("<QQq", klass, 0, value))
        cpu.mem_write(klass + 0x40, struct.pack("<Q", element))
        cpu.reg_write(abi.UC_ARM64_REG_X0, 0x4000 if klass else 0)
        cpu.reg_write(abi.UC_ARM64_REG_X1, 0x3000)
        cpu.emu_start(0xff8, 0x1018, count=16)
        pc = cpu.reg_read(abi.UC_ARM64_REG_PC)
        assert pc == 0x1018 or pc in stops
        result, = struct.unpack("<i", struct.pack("<I", cpu.reg_read(abi.UC_ARM64_REG_W0)))
        expected.append(stops.get(pc, str(result)))
    assert actual.splitlines() == expected


@pytest.mark.parametrize("source", ["x20", "x21", "x9"])
def test_saved_object_is_reloaded_on_both_edges(monkeypatch, source):
    lower, frame, regs, _ = sample(monkeypatch)
    lower.code[4:8] = [(0x1010, "mov", f"x0, {source}"), (0x1014, "bl", "#0x2000"),
                       (0x1018, "ldr", "w0, [x0]"), (0x101c, "ret", "")]
    lower.code[-1:] = [(0x1020, "mov", "x0, x20"), (0x1024, "bl", "#0x2100")]
    lower.pc = {pc: i for i, (pc, _, _) in enumerate(lower.code)}
    regs["g20"] = regs.pop("g0")
    lines = []
    after = unbox.inline_unbox(lower, 0, regs, frame, lines, None, None)
    if source == "x20":
        assert after == 6 and "InvalidCast_T3_M0(obj)" in lines[0]
        assert regs["g0"].kind.source == "obj"
    else:
        assert after is None


def test_scalar_fixture_identity_bits_and_scripted_result(monkeypatch):
    from grea.recovery.code.arm64.behavior_boundary import BoundaryCases
    from grea.recovery.code.arm64.behavior_cases import _bits

    lower, frame, regs, _ = sample(monkeypatch)
    lower.layout.type_count = 4
    spec = unbox.scalar_fixture(lower.layout, dict(boxedScalar=3, bits="ffffffff"), _bits)
    assert spec["type"] == "System.Int32" and spec["heapType"] == "int"
    with pytest.raises(ValueError, match="does not fit"):
        unbox.scalar_fixture(lower.layout, dict(boxedScalar=3, bits="100000000"), _bits)
    with pytest.raises(ValueError, match="descriptor"):
        unbox.scalar_fixture(lower.layout, dict(boxedScalar=True, bits="0"), _bits)
    with pytest.raises(ValueError, match="scripted"):
        BoundaryCases.outcome(None, dict(arrayPayload=True), {"return": "1"}, {}, None)


def test_heap_rebinds_one_concrete_parameter_in_this_body(tmp_path):
    import json
    from grea.recovery.code.arm64.behavior_allocations import HeapCases
    from grea.recovery.code.arm64.behavior_cases import Cases
    from .test_inflated_bases import Chain, lift

    layout = Chain()
    first, _ = lift(layout)
    second, _ = lift(layout, 4, offset=24, register="x")
    edges = first.receiver_bases | second.receiver_bases
    row = dict(methodIndex=0, typeIndex=0, status="generated", fields=[1],
               features=["inherited-through-generic-base", "inflated-base-field"],
               closedReceiverBases=[[k, layout.type_name(v)] for k, v in edges.items()])
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps(row))
    cases = Cases(layout, ledger, "Fixture")
    layout.methods = [dict(inputs=(3,))]
    heap = HeapCases(cases, [0])
    heap.add(0)
    assert heap.type(3)["fields"]["1"]["offset"] == 20
    layout.methods[0]["inputs"] = (3, 4)
    with pytest.raises(Gap, match="concrete receiver"):
        HeapCases(cases, [0]).add(0)
    layout.methods[0]["inputs"] = (3,)
    cases.rows[0]["closedReceiverBases"] = []
    with pytest.raises(Gap, match="concrete receiver"):
        HeapCases(cases, [0]).add(0)
