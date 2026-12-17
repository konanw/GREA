"""The runtime type check must precede the index check, including on loop trips."""

from dataclasses import replace
import os
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.array_elements import biased_element, constant_element
from grea.recovery.code.arm64.array_store_checks import checked_store, loop_checks, store_helpers
from grea.recovery.code.arm64.image import RuntimeFunctions
from grea.recovery.code.arm64.layout import Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer, Value
from grea.recovery.code.arm64.player_blocks import _loop_assignments

from .test_nonnull import ReceiverLayout


def fixture():
    image = SimpleNamespace(extents={0x2800: (0, 4)}, exception_tables={}, unread_relocations=False, relocations={})
    runtime = RuntimeFunctions(image)
    bodies = {
        0x2000: (("b", "#0x2100"),),
        0x2100: (
            ("sub", "sp, sp, #0x30"), ("stp", "x21, x20, [sp, #0x10]"), ("stp", "x19, x30, [sp, #0x20]"),
            ("mov", "x19, x0"), ("cbz", "x0, #0x21d8"), ("ldr", "x21, [x19]"), ("mov", "x20, x1"),
            ("mov", "x0, x1"), ("mov", "x1, x21"), ("bl", "#0x2900"), ("tbnz", "w0, #0, #0x21d8"),
            ("ldrb", "w8, [x21, #0x133]"), ("tbnz", "w8, #4, #0x213c"), ("mov", "x19, xzr"), ("b", "#0x21d8"),
            *([("brk", "#0")] * 39), ("mov", "x0, x19"), ("ldp", "x19, x30, [sp, #0x20]"),
            ("ldp", "x21, x20, [sp, #0x10]"), ("add", "sp, sp, #0x30"), ("ret", "")),
        0x2200: (("b", "#0x2300"),),
        0x2300: (("str", "x30, [sp, #-0x10]!"), ("bl", "#0x3000"), ("adrp", "x1, #0x4000"),
                 ("adrp", "x2, #0x4000"), ("add", "x1, x1, #0"), ("add", "x2, x2, #0x10"),
                 ("mov", "x3, xzr"), ("ldr", "x30, [sp], #0x10"), ("b", "#0x3100")),
        0x2400: (("str", "x30, [sp, #-0x10]!"), ("stp", "xzr, xzr, [x0, #0x38]"), ("bl", "#0x2800")),
        0x2500: (("str", "x30, [sp, #-0x10]!"), ("mov", "x1, xzr"), ("bl", "#0x2800")),
    }
    image.constant = lambda a, n: int.from_bytes({0x4000: b"System", 0x4010: b"ArrayTypeMismatchException"}[a], "little")
    runtime.instructions = lambda addr, limit=128: bodies.get(addr, ())
    runtime.api = {"class_is_assignable_from": 0x2900, "get_corlib": 0x3000,
                   "exception_from_name_msg": 0x3100, "raise_exception": 0x2500}.get
    layout = ReceiverLayout()
    layout.elf = image
    layout.types = [dict(row) for row in layout.types]
    ops = [("ldr", "x8, [x20]"), ("mov", "x0, x21"), ("ldr", "x1, [x8, #0x40]"),
           ("bl", "#0x2000"), ("cbz", "x0, #0x1028"), ("ldr", "w8, [x20, #0x18]"),
           ("cbz", "w8, #0x1034"), ("str", "x21, [x20, #0x20]"), ("b", "#0x1100"), ("nop", ""),
           ("bl", "#0x2200"), ("mov", "x1, xzr"), ("bl", "#0x2400"), ("bl", "#0x2600")]
    code = [(0x1000 + 4*i, *op) for i, op in enumerate(ops)]
    lower = SimpleNamespace(code=code, pc={pc: i for i, (pc, _, _) in enumerate(code)}, layout=layout,
                            bindings=SimpleNamespace(runtime=runtime), types=set(), features=set(), targets={},
                            call_bindings=[dict(pc=0x888, runtime="objectNew", typeIndex=1)])
    lower.access_storage = Lowerer.access_storage.__get__(lower)
    lower.convert = Lowerer.convert.__get__(lower)
    lower.reference_upcast = Lowerer.reference_upcast.__get__(lower)
    regs = dict(g20=Value(ReferenceVector(1), "array", 64, nonnull=True),
                g21=Value(1, "item", 64, nonnull=True, allocation=0x888),
                g30=Value("link", "", 64), g8=Value("ulong", "temp", 64))
    return lower, regs, bodies


def test_biased_store_requires_the_checked_snapshot_and_an_independent_bound():
    lower, regs, _ = fixture()
    original = regs["g20"]
    lines = []
    assert checked_store(lower, 0, regs, lines) == 5
    counter = regs["g23"] = Value("ulong", "counter", 64, counter_max=0xffffffff)
    regs["g9"] = Value("ulong", "index", 64, below="other", index_origin=(counter, 4))

    def store(array, source="x21"):
        return biased_element(lower, "str", source, array, "x23", 3, regs, lines)

    assert not store(regs["g20"])
    regs["g9"] = replace(regs["g9"], below="array")
    with pytest.raises(Gap, match="covariant"):
        store(original)
    assert store(regs["g20"])
    assert "GetType()" in lines[0] and lines[1].endswith(" = item;")
    assert store(original, "xzr") and lines[-1].endswith(" = null;")
    regs["g21"] = Value("object", "other", 64)
    with pytest.raises(Gap, match="reference conversion"):
        store(regs["g20"])


def test_check_retains_item_and_invalidates_call_clobbers():
    lower, regs, _ = fixture()
    lines = []
    assert checked_store(lower, 0, regs, lines) == 5
    assert regs["g0"] == regs["g21"] and "g30" not in regs and "g8" not in regs
    assert "typeof(Class_T1[])" in lines[0] and "ArrayTypeMismatchException" in lines[0]
    assert lower.call_bindings[-1]["mismatchPc"] == 0x1028
    regs["g20"] = replace(regs["g20"], vector_length=1)
    regs["g21"] = replace(regs["g21"], allocation=None)
    assert checked_store(lower, 0, regs, lines) == 5 and len(lines) == 1


def test_already_loaded_element_needs_live_x0():
    lower, regs, _ = fixture()
    lower.code[1] = (0x1004, *lower.code[0][1:])
    assert checked_store(lower, 1, regs, []) is None
    regs["g0"] = regs["g21"]
    assert checked_store(lower, 1, regs, []) == 5
    assert lower.call_bindings[-1]["pc"] == 0x100c


@pytest.mark.parametrize("i,operand", [(0, "x21, [x20]"), (0, "x0, [x20]"), (1, "x0, x8"),
                                      (2, "x1, [x8, #0x48]"), (4, "w0, #0x1028"),
                                      (4, "x0, #0x102c"), (11, "x1, x0")])
def test_reject_wrong_class_slot_arguments_and_throw(i, operand):
    lower, regs, _ = fixture()
    pc, op, _ = lower.code[i]
    lower.code[i] = pc, op, operand
    assert checked_store(lower, 0, regs, []) is None


@pytest.mark.parametrize("addr,i", [(0x2100, 9), (0x2100, 10), (0x2100, 13), (0x2100, 54),
                                   (0x2300, 3), (0x2300, 8), (0x2400, 1)])
def test_check_requires_export_anchored_helpers(addr, i):
    lower, regs, bodies = fixture()
    body = bodies[addr]
    bodies[addr] = (*body[:i], ("nop", ""), *body[i+1:])
    assert not store_helpers(lower.bindings.runtime, 0x2000, 0x2200, 0x2400)
    with pytest.raises(Gap, match="mismatch throw"):
        checked_store(lower, 0, regs, [])


def test_loop_requires_exact_class_on_entry_and_every_backedge():
    lower, regs, _ = fixture()
    lower.code.insert(0, (0xffc, "cbz", "x20, #0x1050"))
    assert loop_checks(lower, 0, 9, regs) == ({"g20"}, {"g21"})
    item = regs["g21"]
    local = replace(item, text="current", allocation=None, exact_loop_class=1)
    assert _loop_assignments(lower, {"g21": local}, set(), regs) == ["current = item;"]
    regs["g21"] = replace(item, allocation=None)
    with pytest.raises(Gap, match="element class"):
        _loop_assignments(lower, {"g21": local}, set(), regs)
    assert checked_store(lower, 1, regs, []) is None


@pytest.mark.parametrize("key,change", [("g20", dict(nonnull=False)), ("g21", dict(nonnull=False)),
                                        ("g21", dict(defined_low=32)), ("g21", dict(allocation=777))])
def test_check_needs_proven_live_operands(key, change):
    lower, regs, _ = fixture()
    regs[key] = replace(regs[key], **change)
    assert checked_store(lower, 0, regs, []) is None


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
@pytest.mark.parametrize("dynamic", [False, True, "derived"])
def test_mismatch_precedes_bounds_and_store_preserves_identity(tmp_path, dynamic):
    import struct
    import subprocess
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE, arm64_const as abi
    from grea.recovery.code.arm64.unicorn_trace import NativeHeap

    lower, regs, _ = fixture()
    lines = []
    if dynamic:
        lower.bindings.open_closure = True
        regs["g21"] = replace(regs["g21"], allocation=None)
    item = "Class_T1"
    if dynamic == "derived":
        item = "Class_T2"
        lower.layout.signature_registration = SimpleNamespace(parent=lambda i: lower.layout.types[i]["parentTypeIndex"])
        lower.receiver_bases, lower.declared_bases = {}, set()
        regs["g21"] = replace(regs["g21"], kind=2)
    assert checked_store(lower, 0, regs, lines) == 5
    array = replace(regs["g20"], minimum_length=1)
    assert constant_element(lower, "str", "x21", array, 32, regs, lines)
    words = (0xf9400288, 0xaa1503e0, 0xf9402101, 0x940003fd, 0xb40000c0, 0xb9401a88, 0x340000e8,
             0xf9001295, 0x14000038, 0xd503201f, 0x94000476, 0xaa1f03e1, 0x940004f4, 0x94000573)
    data = struct.pack("<14I", *words)
    decoder = lower.bindings.runtime.decoder
    assert [(pc, op, args) for pc, _, op, args in decoder.disasm_lite(data, 0x1000)] == lower.code
    program = ["using System;", "class Class_T1 {}", "class Class_T2 : Class_T1 {}", "class Child : Class_T1 {}",
               "class Check {", "static void Store(Class_T1[] array, " + item + " item) {", *lines, "}",
               "static void Main() { var item = new " + item + "();"]
    expected = []
    narrow = item if dynamic == "derived" else "Child"
    for element, count in (("Class_T1", 1), ("Class_T1", 0), (narrow, 1), (narrow, 0)):
        cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x5000)
        cpu.mem_write(0x1000, data)
        cpu.mem_write(0x4018, struct.pack("<Q", count))
        errors = []
        def fail(role):
            errors.append(role)
            cpu.emu_stop()
        trace = SimpleNamespace(cpu=cpu, base=0x100000, heap_mapped=False, raise_exception=fail,
                                objects={"a": (0x4000, {}, set()), "b": (0x5000, {}, set())},
                                object_specs={"a": dict(type=element+"[]", length=count), "b": dict(type=item)})
        types = {item: dict(size=16, fields={}, storeBases=["Class_T1"] if dynamic == "derived" else []),
                 element+"[]": dict(size=32, width=8, references=True, element=element, elementBases=["Class_T1"])}
        helpers = {str(0x2000): dict(role="arrayStoreCheck", sites={str(0x100c): "Class_T1"}),
                   str(0x2200): dict(role="arrayStoreMismatch", sites={str(0x1028): 0x2400})}
        heap = NativeHeap(trace, dict(types=types, statics={}, helpers=helpers, slots={}, flags=[]))
        for address in (0x2000, 0x2200):
            cpu.hook_add(UC_HOOK_CODE, lambda cpu, pc, size, ctx: heap.call(pc), begin=address, end=address)
        cpu.hook_add(UC_HOOK_CODE, lambda *args: fail("IndexOutOfRangeException"), begin=0x2600, end=0x2600)
        cpu.reg_write(abi.UC_ARM64_REG_X20, 0x4000)
        cpu.reg_write(abi.UC_ARM64_REG_X21, 0x5000)
        cpu.emu_start(0x1000, 0x1100, count=32)
        state = heap.snapshot(0, False)["objects"]
        if errors:
            assert not any(state["a"]["items"])
            expected.extend(errors)
        else:
            assert state["b"] == {"ref": state["a"]["items"][0]["id"]}
            expected.append("True")
        program += ["{", f"Class_T1[] a = new {element}[{count}];",
                    "try { Store(a,item); Console.WriteLine(ReferenceEquals(a[0],item)); }",
                    "catch (Exception e) { Console.WriteLine(e.GetType().Name); } }"]
    (tmp_path / "Check.cs").write_text("\n".join([*program, "}}"]))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1")
    subprocess.run(["dotnet", "build", "--nologo", "-v:q"], cwd=tmp_path, env=env, timeout=90, check=True)
    actual = subprocess.check_output(["dotnet", "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True, env=env)
    normal = ["True", "IndexOutOfRangeException"]
    assert actual.splitlines() == expected == normal + (normal if dynamic == "derived" else ["ArrayTypeMismatchException"] * 2)


def test_check_respects_join_and_loop_limits():
    lower, regs, _ = fixture()
    scope = SimpleNamespace(latch=6, early_latches={3})
    assert checked_store(lower, 0, regs, [], end=4) is None
    assert checked_store(lower, 0, regs, [], end=5, scope=scope) is None
    scope.early_latches = {5}
    assert checked_store(lower, 0, regs, [], end=5, scope=scope) == 5


def test_array_saved_after_header_load_uses_original_x0():
    lower, regs, _ = fixture()
    array = regs["g0"] = replace(regs.pop("g20"), exact_vector=ReferenceVector(1))
    regs["g21"] = replace(regs["g21"], allocation=None)
    lower.code[:1] = [(0xffc, "ldr", "x8, [x0]"), (0x1000, "mov", "x21, x0")]
    lower.pc = {pc: i for i, (pc, _, _) in enumerate(lower.code)}
    assert checked_store(lower, 0, regs, []) is None
    lower.code[1] = (0x1000, "mov", "x20, x0")
    assert checked_store(lower, 0, regs, [], end=5) is None
    lines = []
    assert checked_store(lower, 0, regs, lines, end=6) == 6
    assert regs["g20"] is array and regs["g0"] is regs["g21"] and not lines


@pytest.mark.parametrize("protected", [0x100c, 0x1028, 0x1030, None])
def test_exception_table_needs_all_three_sites_to_escape(monkeypatch, protected):
    from grea.recovery.code.arm64 import scalar_eh

    lower, regs, _ = fixture()
    lower.layout.elf.exception_tables[0x1000] = 1
    monkeypatch.setattr(scalar_eh, "unprotected", lambda elf, start, size, pc: pc != protected)
    assert checked_store(lower, 0, regs, []) == (5 if protected is None else None)


@pytest.mark.parametrize("move", ("save", "late", "normal"))
def test_dynamic_store_matches_only_the_tested_pair(move):
    lower, regs, _ = fixture()
    lower.bindings.open_closure = True
    regs["g21"] = replace(regs["g21"], allocation=None)
    if move == "save":
        lower.code[1] = (0x1004, "mov", "x21, x0")
        regs["g0"] = regs.pop("g21")
    elif move == "late":
        lower.code[1:3] = [(0x1004, *lower.code[2][1:]), (0x1008, *lower.code[1][1:])]
    lines = []
    assert checked_store(lower, 0, regs, lines) == 5
    array = replace(regs["g20"], minimum_length=1)
    assert array.exact_vector is None and "IsInstanceOfType(item)" in lines[0]
    assert constant_element(lower, "str", "x21", array, 32, regs, lines)
    assert constant_element(lower, "str", "xzr", array, 32, regs, lines)
    regs["g21"] = Value(1, "other", 64, nonnull=True)
    with pytest.raises(Gap, match="covariant"):
        constant_element(lower, "str", "x21", array, 32, regs, lines)


def test_scheduled_move_cannot_read_overwritten_class():
    lower, regs, _ = fixture()
    regs["g1"] = regs["g21"]
    lower.code[1:3] = [(0x1004, *lower.code[2][1:]), (0x1008, "mov", "x0, x1")]
    assert checked_store(lower, 0, regs, []) is None


def test_derived_item_needs_a_registered_path_to_the_element():
    lower, regs, _ = fixture()
    lower.layout.signature_registration = SimpleNamespace(parent=lambda i: "object")
    lower.bindings.open_closure = True
    regs["g21"] = replace(regs["g21"], kind=3, allocation=None)
    with pytest.raises(Gap, match="item ancestry"):
        checked_store(lower, 0, regs, [])
