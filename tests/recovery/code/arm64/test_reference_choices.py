"""Reference evidence must survive scheduling, joins and every loop latch."""

import os
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.branch_join import JoinEnd
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer, Value
from grea.recovery.code.arm64.receiver_classes import hierarchy_branch
from grea.recovery.code.arm64.scalar_control_flow import LoopScope

from .test_methods import Layout, definition
from .test_receiver_classes import selection_fixture


def scheduled():
    lower, frame, regs = selection_fixture()
    target = regs.pop("g8")
    regs["g7"] = Value("literal-address", "", 64, address=target.literal_slot)

    def memory(op, reg, base, offset, work, lines, initialized):
        assert (op, base, offset) == ("ldr", regs["g7"], 0)
        work["g" + reg[1:]] = target
        return True

    lower.global_memory = SimpleNamespace(memory=memory)
    ops = [row[1:] for row in lower.code]
    ops.insert(1, ("ldr", "x8, [x7]"))
    ops[4] = "b.hs", "#0x101c"
    ops[6] = "b", "#0x1030"
    lower.code = [(0x1000 + 4*i, *op) for i, op in enumerate(ops)]
    lower.pc = {pc: i for i, (pc, _, _) in enumerate(lower.code)}
    return lower, frame, regs


def test_interleaved_class_load_reaches_outer_join_without_temporary_pointers():
    lower, frame, regs = scheduled()
    lines, result, flags = lower.path(0, regs, None, 0, frame, stop=JoinEnd(12))
    assert lines == [] and flags is None
    assert result == {"g8": Value(2, "(@arg as Leaf_T2)", 64),
                      **{k: regs[k] for k in ("g0", "g7", "g30")}}
    for at in (1, 3, 5, 7, 11):
        assert hierarchy_branch(lower, 0, regs, frame, 0, stop=JoinEnd(at)) is None
    frame.initialized.clear()
    assert hierarchy_branch(lower, 0, regs, frame, 0) is None


def test_clobbers_and_interleaved_side_effects_do_not_match():
    for op, args in (("ldr", "x11, [x7]"), ("str", "x8, [x7]"), ("bl", "#0x2000")):
        lower, frame, regs = scheduled()
        lower.code[1] = 0x1004, op, args
        assert hierarchy_branch(lower, 0, regs, frame, 0) is None


def test_hierarchy_branch_in_loop_keeps_latch_and_short_depth_exit():
    lower, frame, regs = selection_fixture(False)
    arrivals = []

    def finish(pos, out, flags, depth, frame):
        arrivals.append((pos, out["g0"].kind))
        return ["continue;"]

    scope = LoopScope(0, 10, (), finish, None, 10, frozenset())
    lines = lower.path(0, regs, None, 0, frame, stop=scope)
    assert lines[-1] == "continue;" and arrivals == [(10, 2)]
    assert "return" in " ".join(lines)
    scope.early_latches = (5,)
    assert hierarchy_branch(lower, 0, regs, frame, 0, stop=scope) is None


def reference_loop(entry="mov x2, xzr", update="csel x2, x2, x0, eq"):
    ops = [entry, "mov w3, #2", "cmp w1, #0", update, "subs w3, w3, #1",
           "b.ne #0x1008", "mov x0, x2", "ret"]
    ins = [(0x1000 + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
    return Lowerer(Layout(), 0, definition(inputs=(0, "int"), result=0), ins, {}, ())


def test_csel_proposes_a_reference_only_for_zero_then_rechecks_backedge():
    first = reference_loop()
    with pytest.raises(Gap, match="integer operation"):
        first.lower()
    assert first.loop_register_candidates == {(2, "g2", ("reference", 0))}
    retry = reference_loop()
    retry.loop_register_facts = frozenset(first.loop_register_candidates)
    body = "\n".join(retry.lower())
    assert "Example_T0 v" in body and " = null;" in body and "@p0" in body
    for invalid in (reference_loop(entry="mov x2, #1"), reference_loop(update="mov x2, #1")):
        invalid.loop_register_facts = retry.loop_register_facts
        with pytest.raises(Gap):
            invalid.lower()


def test_nested_string_select_checks_every_slot_and_keeps_index_order():
    from grea.recovery.code.arm64.scalar_addressing import conditional_reference, select_string_slot

    lower, frame, regs = selection_fixture()
    frame.initialized.update((0x4010, 0x4020))
    lower.global_memory = SimpleNamespace(
        checking_startup=False, index=SimpleNamespace(direct_slot=lambda addr: (addr, 5, 0)),
        slot_value=lambda addr: Value("string", f'"{addr}"', 64))
    a, b, c = [Value("literal-address", "", 64, address=addr) for addr in (0x4000, 0x4010, 0x4020)]
    pair = conditional_reference(lower, a, b, "p", frame, [], 0)
    nested = conditional_reference(lower, c, pair, "q", frame, [], 0)
    assert nested.text == "(q ? 2u : (p ? 0u : 1u))"
    lines = []
    select_string_slot(lower, "ldr", "x0", nested, 0, regs, lines)
    assert all(str(v.address) in lines[0] for v in (a, b, c))
    frame.initialized.remove(0x4010)
    with pytest.raises(Gap, match="string slots"):
        conditional_reference(lower, pair, c, "q", frame, [], 0)


def list_store(monkeypatch):
    from dataclasses import replace
    from grea.recovery.code.arm64 import list_storage
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.layout import ClosedReference, ReferenceVector
    from .test_receiver_fields import ContainerLayout
    from .test_nonnull import evidence

    layout = ContainerLayout()
    closed = ClosedReference(1, (0,))
    layout.names = {1: ("System.Collections.Generic", "List`1")}
    layout.assembly = {1: "mscorlib"}
    layout.methods = [dict(name=".ctor", parameterCount=0)]
    layout.signature_kind = lambda index: closed if index == 4 else index
    layout.types = [dict(flags=0, genericContainerIndex=-1), layout.types[1]]
    members = layout.instance_fields(1)
    layout.instance_fields = lambda owner: (replace(members[0], name="_items"), *members[1:])
    ops = ["bl #0x2000", "bl #0x2100", "ldr x2, [x0, #0x10]", "cbz x2, #0x1028",
           "ldr w3, [x2, #0x18]", "ldr w4, [x0, #0x18]", "cmp w4, w3", "b.hs #0x1028",
           "add x2, x2, x4, lsl #3", "str x1, [x2, #0x20]", "ret"]
    code = [(0x1000 + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
    lower = Lowerer(layout, 0, definition(result="void", inputs=()), code, {}, ())
    lower.loops = {}
    _, lower.receivers = evidence({}, {})
    lower.features.add("loop-data-length")
    lower.bindings = SimpleNamespace(open_closure=True, registration=SimpleNamespace(method_class=lambda _: closed))
    lower.call_bindings = [dict(pc=0x1000, runtime="objectNew", classInitBoundary="init", signatureTypeIndex=4),
                           dict(pc=0x1004, methodSpec=7, method=0)]
    # Supply only the framework allocation proof. The caller, snapshot,
    # array bound, item type and actual store are checked by the lowerer.
    monkeypatch.setattr(list_storage, "allocated_storage",
                        lambda _, owner, vector, ctor: ctor["methodSpec"] == 7 and owner == closed and vector == ReferenceVector(0))
    regs = dict(g0=Value(closed, "list", 64, nonnull=True, allocation=0x1000),
                g1=Value(0, "item", 64), g30=Value("link", "", 64))
    return lower, regs, Frame()


def test_list_store_needs_fresh_receiver_constructor_and_intact_private_storage(monkeypatch):
    from dataclasses import replace

    lower, regs, frame = list_store(monkeypatch)
    body = lower.path(2, regs, None, 0, frame)
    assert "list-backing-vector" in lower.features
    assert "= item;" in "\n".join(body)
    for mutation in ("external", "owner", "constructor", "overwrite", "element"):
        lower, regs, frame = list_store(monkeypatch)
        if mutation == "external":
            regs["g0"] = replace(regs["g0"], allocation=None)
        elif mutation == "owner":
            lower.layout.assembly[1] = "Other"
        elif mutation == "constructor":
            lower.call_bindings.pop()
        elif mutation == "overwrite":
            lower.code.append((0x102c, "str", "x2, [x0, #0x10]"))
        else:
            regs["g1"] = Value("object", "different", 64)
        with pytest.raises(Gap, match="covariant array store|managed reference conversion"):
            lower.path(2, regs, None, 0, frame)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_scheduled_test_loop_and_list_write_match_native(tmp_path, monkeypatch):
    import struct
    import subprocess

    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, arm64_const as abi
    from .test_aggregate_abi import code

    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(0x1000, 0x6000)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    expected = []

    def load(words, instructions):
        raw = code(words)
        pc = instructions[0][0]
        assert [(a, op, s) for a, _, op, s in decoder.disasm_lite(raw, pc)] == instructions
        cpu.mem_write(pc, raw)
        cpu.ctl_remove_cache(pc, pc + len(raw))

    def run(start, obj, arg):
        cpu.reg_write(abi.UC_ARM64_REG_X0, obj)
        cpu.reg_write(abi.UC_ARM64_REG_X1, arg)
        cpu.reg_write(abi.UC_ARM64_REG_LR, 0x2000)
        cpu.emu_start(start, 0x2000, count=32)
        assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x2000
        return cpu.reg_read(abi.UC_ARM64_REG_X0)

    lower, frame, regs = scheduled()
    load("3944b12b f94000e8 3944b10a 6b0a017f 54000062 aa1f03e8 14000006 "
         "f9406529 8b0a0d29 f85f8129 eb08013f 9a9f0008 aa0803e0 d65f03c0", lower.code)
    lines, result, flags = lower.path(0, regs, None, 0, frame, stop=JoinEnd(12))
    lines.extend(lower.path(12, result, flags, 0, frame))
    source = ["using System;", "class Example_T0 {}", "class Child : Example_T0 {}",
              "class Box { public Example_T0[] _items; public int size; }",
              "class Base_T0 {}", "class Leaf_T2 : Base_T0 {}", "class Derived : Leaf_T2 {}",
              "class Check { static Leaf_T2 Cast(Base_T0 arg) {", *lines, "}"]
    calls = []
    for name, depth, ancestor in (("Base_T0", 2, 0), ("Derived", 5, 0x3000)):
        cpu.mem_write(0x4000, struct.pack("<Q", 0x3000))
        cpu.mem_write(0x312c, bytes([4]))
        cpu.mem_write(0x512c, bytes([depth]))
        cpu.mem_write(0x50c8, struct.pack("<Q", 0x6000 if ancestor else 0))
        cpu.mem_write(0x6018, struct.pack("<Q", ancestor))
        cpu.reg_write(abi.UC_ARM64_REG_X7, 0x4000)
        cpu.reg_write(abi.UC_ARM64_REG_X9, 0x5000)
        expected.append(str(run(0x1000, 0x2800, 0) == 0x2800))
        calls.append(f"{{ var x = new {name}(); Console.WriteLine(ReferenceEquals(x, Cast(x))); }}")

    loop = reference_loop()
    load("aa1f03e2 52800043 7100003f 9a800042 71000463 54ffffa1 aa0203e0 d65f03c0", loop.code)
    loop.loop_register_facts = {(2, "g2", ("reference", 0))}
    source.extend(["static Example_T0 Pick(Example_T0 p0, int p1) {", *loop.lower(), "}"])
    for n in (0, 1):
        expected.append(str(run(0x1000, 0x2800, n) == 0x2800))
        calls.append(f"Console.WriteLine(ReferenceEquals(item, Pick(item, {n})));")

    lower, regs, frame = list_store(monkeypatch)
    load("f9400802 b40000e2 b9401843 b9401804 6b03009f 54000062 8b040c42 f9001041 d65f03c0",
         lower.code[2:])
    source.extend(["static void Store(Box list, Example_T0 item) {", *lower.path(2, regs, None, 0, frame), "}"])
    for n in (0, 1, -1):
        cpu.mem_write(0x3010, struct.pack("<Qi", 0x4000, n))
        cpu.mem_write(0x4018, struct.pack("<QQ", 1, 0))
        run(0x1008, 0x3000, 0x2800)
        expected.append(str(struct.unpack("<Q", cpu.mem_read(0x4020, 8))[0] == 0x2800))
        calls.extend([f"{{ var box = new Box {{ _items = new Example_T0[1], size = {n} }};",
                      "Store(box, item); Console.WriteLine(ReferenceEquals(item, box._items[0])); }"])
    source.extend(["static void Main() { var item = new Child();", *calls, "}}"])
    (tmp_path / "Check.cs").write_text("\n".join(source))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1")
    subprocess.run(["dotnet", "build", "--nologo", "-v:q"], cwd=tmp_path, env=env, timeout=90, check=True)
    actual = subprocess.check_output(["dotnet", "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True, env=env)
    assert actual.splitlines() == expected == ["False", "True", "False", "True", "True", "False", "False"]


def test_ancestor_index_can_only_be_reused_for_the_same_initialized_class():
    from .test_receiver_classes import fixture

    lower, frame, regs = fixture()
    lower.code[5:7] = [(0x1014, "sub", "x12, x10, #1"), (0x1018, "ldr", "x9, [x9, x12, lsl #3]")]
    _, hit, _ = lower.path(0, regs, None, 0, frame, stop=JoinEnd(9))
    assert hit["g0"].kind == 2
    hit["g9"] = regs["g9"]
    lower.code[2:9] = [(0x1008 + 4*i, *op) for i, op in enumerate((
        ("ldrb", "w11, [x9, #0x12c]"), ("cmp", "w11, w10"), ("b.lo", "#0x102c"),
        ("ldr", "x9, [x9, #0xc8]"), ("ldr", "x9, [x9, x12, lsl #3]"),
        ("cmp", "x9, x8"), ("b.ne", "#0x102c")))]
    assert hierarchy_branch(lower, 2, hit, frame, 0, stop=JoinEnd(9))
    for reg in ("g10", "g12", "g8"):
        assert hierarchy_branch(lower, 2, {**hit, reg: Value("ulong", "3UL", 64)}, frame, 0) is None


def test_backward_guard_exit_requires_an_independent_terminating_arm():
    lower, frame, regs = selection_fixture(False)
    lower.code[:0] = [(0xff8, "mov", "w0, wzr"), (0xffc, "ret", "")]
    lower.pc = {pc: i for i, (pc, _, _) in enumerate(lower.code)}
    for i in (5, 11):
        lower.code[i] = *lower.code[i][:2], "#0xff8"
    assert "return" in "\n".join(lower.path(2, regs, None, 0, frame))
    lower.code[1] = (0xffc, "b", "#0x1000")
    with pytest.raises(Gap, match="loop or backward branch"):
        hierarchy_branch(lower, 2, regs, frame, 0)


def test_list_constructor_must_use_the_guarded_readonly_field(monkeypatch):
    from grea.recovery.code.arm64 import list_storage
    from grea.recovery.code.arm64.image import RuntimeFunctions

    text = """str x20, [sp, #-0x20]!
stp x19, x30, [sp, #0x10]
mov x20, x1
mov x1, xzr
mov x19, x0
bl #0x2100
ldr x8, [x20, #0x20]
ldr x8, [x8, #0xc0]
ldr x0, [x8]
ldrb w8, [x0, #0x132]
tbnz w8, #0, #0x1030
bl #0x2000
ldr w8, [x0, #0xe0]
cbnz w8, #0x103c
bl #0x2200
ldr x8, [x20, #0x20]
ldr x8, [x8, #0xc0]
ldr x0, [x8]
ldrb w8, [x0, #0x132]
tbnz w8, #0, #0x1054
bl #0x2000
ldr x8, [x0, #0xb8]
ldr x8, [x8]
str x8, [x19, #0x10]
ldp x19, x30, [sp, #0x10]
ldr x20, [sp], #0x20
ret"""
    ops = [op.partition(" ")[::2] for op in text.splitlines()]
    runtime = SimpleNamespace(instructions=lambda _: tuple(ops), destination=RuntimeFunctions.destination)
    monkeypatch.setattr(list_storage, "is_init_wrapper", lambda _, dest: dest == 0x2200)
    assert list_storage.default_storage(runtime, 0x1000, 0x2000)
    for i, args in ((14, "#0x2300"), (17, "x0, [x8, #8]"), (22, "x8, [x8, #8]"), (23, "x9, [x19, #0x10]")):
        original = ops[i]
        ops[i] = original[0], args
        assert not list_storage.default_storage(runtime, 0x1000, 0x2000)
        ops[i] = original


def test_two_references_select_a_proven_parent_without_a_downcast():
    from grea.recovery.code.arm64.scalar_addressing import conditional_reference

    lower, frame, _ = selection_fixture()
    child = Value(2, "this", 64, receiver=True)
    parent = Value(0, "other", 64)
    selected = conditional_reference(lower, child, parent, "p", frame, [], 0)
    assert selected.kind == 0 and "Base_T0" in selected.text and "Leaf_T2" not in selected.text
    assert lower.receiver_bases == {2: 1, 1: 0}
    with pytest.raises(Gap, match="managed reference conversion"):
        lower.convert(selected, 2)
