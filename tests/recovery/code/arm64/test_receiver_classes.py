"""Only a complete class-depth guard proves a reference downcast."""

import os
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.frame import Frame
from grea.recovery.code.arm64.indirect_dispatch import ObjectClass
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer, Value
from grea.recovery.code.arm64.receiver_classes import hierarchy, hierarchy_branch

from .test_methods import definition
from .test_registered_fields import Hierarchy


def fixture():
    layout = Hierarchy()
    layout.signature_registration = SimpleNamespace(parent=lambda owner: (owner - 1 if owner else "object"))
    ops = [
        ("ldrb", "w11, [x9, #0x12c]"), ("ldrb", "w10, [x8, #0x12c]"),
        ("cmp", "w11, w10"), ("b.lo", "#0x102c"), ("ldr", "x9, [x9, #0xc8]"),
        ("add", "x9, x9, x10, lsl #3"), ("ldur", "x9, [x9, #-8]"),
        ("cmp", "x9, x8"), ("b.ne", "#0x102c"), ("ldr", "w0, [x0, #0x20]"),
        ("ret", ""), ("mov", "w0, wzr"), ("ret", ""),
    ]
    code = [(0x1000 + pos * 4, op, args) for pos, (op, args) in enumerate(ops)]
    lower = Lowerer(layout, 0, definition(inputs=(0,), result="uint"), code, {}, ())
    lower.loops = {}
    lower.metadata_result = False
    lower.result_record = lower.result_gap = None
    frame = Frame()
    frame.initialized = {0x4000}
    regs = dict(g0=Value(0, "@arg", 64, nonnull=True), g30=Value("link", "", 64),
                g9=Value(ObjectClass(0, "@arg"), "", 64),
                g8=Value("metadata-class", "", 64, address=2, literal_slot=0x4000))
    return lower, frame, regs


def test_guard_refines_only_the_matched_reference():
    lower, frame, regs = fixture()
    lines = lower.path(0, regs, None, 0, frame)
    assert lines[0] == "if (@arg is Leaf_T2)"
    assert "((Leaf_T2)(@arg)).@number" in lines[2]
    assert lower.receiver_bases == {2: 1, 1: 0}
    assert hierarchy(lower.layout, 2) == ("object", 0, 1, 2)
    lower.layout.signature_registration.parent = lambda owner: owner
    with pytest.raises(Gap, match="class hierarchy"):
        hierarchy(lower.layout, 2)


@pytest.mark.parametrize("pos, operands", [
    (0, "w11, [x9, #0x12d]"), (1, "w10, [x9, #0x12c]"), (2, "w10, w11"),
    (3, "#0x1028"), (4, "x9, [x8, #0xc8]"), (4, "x10, [x9, #0xc8]"),
    (5, "x9, x9, x11, lsl #3"), (6, "x9, [x9, #-4]"), (7, "x9, x9"),
])
def test_reject_partial_or_clobbered_hierarchy_lookup(pos, operands):
    lower, frame, regs = fixture()
    pc, op, _ = lower.code[pos]
    lower.code[pos] = pc, op, operands
    assert hierarchy_branch(lower, 0, regs, frame, 0) is None


def test_class_pointer_equality_uses_exact_type_and_only_the_same_snapshot():
    lower, frame, regs = fixture()
    regs["g9"] = Value(ObjectClass("object", "@arg"), "", 64)
    regs["g0"] = Value("object", "@arg", 64, nonnull=True)
    lower.code[7] = 0x101c, "cmp", "x9, x8"
    assert "GetType() == typeof(Leaf_T2)" in lower.path(7, regs, None, 0, frame)[0]
    lower.code[8] = 0x1020, "csel", "x0, x2, xzr, eq"
    with pytest.raises(Gap, match="another reference"):
        lower.path(7, regs, None, 0, frame)
    lower.code[8] = 0x1020, "b.ne", "#0x102c"
    frame.initialized = set()
    with pytest.raises(Gap):
        lower.path(7, regs, None, 0, frame)


def selection_fixture(join=True):
    lower, frame, regs = fixture()
    ops = [entry[1:] for entry in lower.code]
    if join:
        ops[3:4] = [("b.hs", "#0x1018"), ("mov", "x8, xzr"), ("b", "#0x102c")]
        ops[10:] = [("csel", "x8, x0, xzr, eq"), ("mov", "x0, x8"), ("ret", "")]
        lower.result = 2
    else:
        ops[3] = ("b.lo", "#0x1030")
        ops[8:10] = [("csel", "x8, x0, xzr, eq"), ("b.ne", "#0x1030"), ("ldr", "w0, [x8, #0x20]")]
    lower.code = [(0x1000 + i * 4, *entry) for i, entry in enumerate(ops)]
    lower.pc = {pc: i for i, (pc, _, _) in enumerate(lower.code)}
    return lower, frame, regs


def test_guard_selects_a_nullable_downcast_at_the_common_join():
    lower, frame, regs = selection_fixture()
    assert lower.path(0, regs, None, 0, frame) == ["return (@arg as Leaf_T2);"]


def test_select_followed_by_branch_refines_destination_only_on_hit():
    lower, frame, regs = selection_fixture(False)
    lines = lower.path(0, regs, None, 0, frame)
    assert "((Leaf_T2)(@arg)).@number" in lines[2]
    lower.code[12] = (0x1030, "ldr", "w0, [x8, #0x20]")
    with pytest.raises(Gap, match="unbound register"):
        lower.path(0, regs, None, 0, frame)


@pytest.mark.parametrize("pos, operands", [
    (3, "#0x101c"), (4, "x7, xzr"), (4, "x8, x0"), (5, "#0x1030"),
    (10, "x8, x1, xzr, eq"), (10, "x8, x0, xzr, ne"), (10, "x8, x9, xzr, eq"),
])
def test_select_rejects_other_sources_arms_and_joins(pos, operands):
    lower, frame, regs = selection_fixture()
    regs["g1"] = Value(0, "@other", 64, nonnull=True)
    pc, op, _ = lower.code[pos]
    lower.code[pos] = pc, op, operands
    assert hierarchy_branch(lower, 0, regs, frame, 0) is None


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
@pytest.mark.parametrize("interface", [False, True])
def test_guarded_select_preserves_reference_identity(tmp_path, interface):
    import struct
    import subprocess

    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, arm64_const as abi

    from .test_nonnull import evidence

    words = (0x3944b12b, 0x3944b10a, 0x6b0a017f, 0x54000062, 0xaa1f03e8, 0x14000006,
             0xf9406529, 0x8b0a0d29, 0xf85f8129, 0xeb08013f, 0x9a9f0008, 0xaa0803e0, 0xd65f03c0)
    lower, frame, regs = selection_fixture()
    if interface:
        use_interface_source(lower, regs)
    _, proof = evidence({0x1000: words}, {})
    assert list(proof.runtime.instructions(0x1000)) == [row[1:] for row in lower.code]
    body = lower.path(0, regs, None, 0, frame)
    source = "IShape" if interface else "Base_T0"
    lines = ["interface IShape {}", "class Base_T0 : IShape {}", "class Middle_T1 : Base_T0 {}", "class Leaf_T2 : Middle_T1 {}",
             "class Other : Middle_T1 {}", "class Child : Leaf_T2 {}", "class Check {",
             f"static Leaf_T2 Test({source} arg) {{", *body, "}", "static void Main() {"]
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(0x1000, 0x5000)
    cpu.mem_write(0x1000, struct.pack("<13I", *words))
    cpu.mem_write(0x312c, bytes([4]))
    expected = []
    for name, depth, ancestor in (("Base_T0", 2, None), ("Other", 4, 0x4000),
                                  ("Leaf_T2", 4, 0x3000), ("Child", 5, 0x3000)):
        lines += ["{", f"var arg = new {name}();",
                  "System.Console.WriteLine(object.ReferenceEquals(arg, Test(arg)));", "}"]
        cpu.mem_write(0x412c, bytes([depth]))
        # A short depth must bypass the inaccessible table entirely.
        cpu.mem_write(0x40c8, struct.pack("<Q", 0x5000 if ancestor else 0))
        cpu.mem_write(0x5018, struct.pack("<Q", ancestor or 0))
        cpu.reg_write(abi.UC_ARM64_REG_X0, 0x2500)
        cpu.reg_write(abi.UC_ARM64_REG_X8, 0x3000)
        cpu.reg_write(abi.UC_ARM64_REG_X9, 0x3000 if name == "Leaf_T2" else 0x4000)
        cpu.mem_write(0x30c8, struct.pack("<Q", 0x5000))
        cpu.reg_write(abi.UC_ARM64_REG_LR, 0x2000)
        cpu.emu_start(0x1000, 0x2000, count=16)
        assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x2000
        result = cpu.reg_read(abi.UC_ARM64_REG_X0)
        assert result in (0, 0x2500)
        expected.append(str(result == 0x2500))
    (tmp_path / "Check.cs").write_text("\n".join([*lines, "}}"]))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1")
    subprocess.run(["dotnet", "build", "--nologo", "-v:q"], cwd=tmp_path, env=env, timeout=90, check=True)
    actual = subprocess.check_output(["dotnet", "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True, env=env)
    assert actual.splitlines() == expected == ["False", "False", "True", "True"]


def test_closed_ancestor_uses_substituted_parent_and_exact_arguments():
    from grea.recovery.code.arm64.layout import ClosedReference

    lower, frame, regs = fixture()
    layout = lower.layout
    layout.types[3]["parentTypeIndex"] = 77
    actual = ClosedReference(3, (0,))
    registration = layout.signature_registration
    registration.parent = lambda owner: actual if owner == 2 else "object"
    registration.generic_parameters = lambda owner: (0, ("T",))
    registration.generic_type = lambda index, closed: 0 if index == 77 else actual
    assert hierarchy(layout, 2) == ("object", 0, actual, 2)
    assert "if (@arg is Leaf_T2)" in lower.path(0, regs, None, 0, frame)
    assert lower.receiver_bases == {2: actual}
    assert lower.declared_bases == {(3, 0)}
    for invalid in (ClosedReference(3, ()), 3, 6):
        with pytest.raises(Gap, match="class hierarchy"):
            hierarchy(layout, invalid)
    registration.generic_type = lambda index, closed: ClosedReference(3, (closed,))
    with pytest.raises(Gap, match="class hierarchy"):
        hierarchy(layout, actual)


@pytest.mark.parametrize("branch", ["b.ne", "b.eq"])
def test_exact_class_select_preserves_the_comparisons_next_branch(branch):
    lower, frame, regs = fixture()
    regs["g9"] = Value(ObjectClass("object", "@arg"), "", 64)
    regs["g0"] = Value("object", "@arg", 64, nonnull=True)
    lower.code[7:11] = [(0x101c, "cmp", "x9, x8"), (0x1020, "csel", "x0, x0, xzr, eq"),
                        (0x1024, branch, "#0x102c" if branch == "b.ne" else "#0x1034"),
                        (0x1028, "b", "#0x1034" if branch == "b.ne" else "#0x102c")]
    lower.code.extend([(0x1034, "ldr", "w0, [x0, #0x20]"), (0x1038, "ret", "")])
    lower.pc.update({0x1034: 13, 0x1038: 14})
    lines = lower.path(7, regs, None, 0, frame)
    assert "GetType() == typeof(Leaf_T2)" in lines[0]
    assert "((Leaf_T2)(@arg)).@number" in lines[2]


def test_hierarchy_cset_requires_same_zero_destination_on_short_arm():
    lower, frame, regs = selection_fixture()
    lower.code[4] = 0x1010, "mov", "w8, wzr"
    lower.code[10] = 0x1028, "cset", "w8, eq"
    lower.code[11] = 0x102c, "mov", "w0, w8"
    lower.result = "bool"
    assert "(@arg is Leaf_T2)" in lower.path(0, regs, None, 0, frame)[0]
    lower.code[4] = 0x1010, "mov", "w9, wzr"
    assert hierarchy_branch(lower, 0, regs, frame, 0) is None


def use_interface_source(lower, regs):
    from grea.recovery.code.arm64.interface_dispatch import InterfaceClass

    layout = lower.layout
    layout.types[6].update(fieldCount=0, methodStart=0, methodCount=0)
    layout.types[2]["interfacesCount"] = 1
    layout.signature_registration.interfaces = lambda kind: (6,) if kind == 2 else ()
    regs["g0"] = Value(6, "@arg", 64, nonnull=True)
    regs["g9"] = Value(InterfaceClass(regs["g0"]), "", 64)


def test_hierarchy_interface_source_needs_registered_implementation():
    lower, frame, regs = selection_fixture()
    use_interface_source(lower, regs)
    layout = lower.layout
    assert lower.path(0, regs, None, 0, frame) == ["return (@arg as Leaf_T2);"]
    assert lower.declared_bases == {(2, 6)}
    layout.signature_registration.interfaces = lambda kind: ()
    assert hierarchy_branch(lower, 0, regs, frame, 0) is None


def test_hierarchy_selection_can_jump_back_to_the_shared_return():
    lower, frame, regs = selection_fixture()
    ops = [row[1:] for row in lower.code]
    ops[3:6] = [("b.hs", "#0x1018"), ("mov", "x0, xzr"), ("ret", "")]
    ops[10:] = [("csel", "x0, x0, xzr, eq"), ("b", "#0x1014")]
    lower.code = [(0x1000 + i * 4, *entry) for i, entry in enumerate(ops)]
    lower.pc = {pc: i for i, (pc, _, _) in enumerate(lower.code)}
    assert lower.path(0, regs, None, 0, frame) == ["return (@arg as Leaf_T2);"]


def test_sealed_class_select_in_join_requires_same_base_and_guard():
    from grea.recovery.code.arm64.branch_join import JoinEnd

    lower, frame, regs = fixture()
    lower.code[7:9] = [(0x101c, "cmp", "x9, x8"), (0x1020, "csel", "x1, x0, xzr, eq")]
    lower.layout.types[2]["flags"] = 0x100
    _, result, flags = lower.path(7, regs.copy(), None, 0, frame, stop=JoinEnd(9))
    assert result["g1"] == Value(2, "(@arg as Leaf_T2)", 64)
    assert flags == (regs["g9"], regs["g8"], 64)
    assert lower.receiver_bases == {2: 1, 1: 0}
    for change in ("unsealed", "slot", "object"):
        lower.layout.types[2]["flags"] = 0 if change == "unsealed" else 0x100
        frame.initialized = set() if change == "slot" else {0x4000}
        if change == "object":
            regs["g0"] = Value(0, "other", 64, nonnull=True)
        with pytest.raises(Gap):
            lower.path(7, regs.copy(), None, 0, frame, stop=JoinEnd(9))
