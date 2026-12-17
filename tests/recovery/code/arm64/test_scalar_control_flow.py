"""Scalar control-flow proofs and executable AArch64 examples."""

import os
import shutil
import subprocess

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
import pytest

from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer

from .test_aggregate_abi import RegisteredLayout, code
from .test_methods import Layout, definition, lower


def test_backward_exit_keeps_predecessor_values_and_checks_both_successors():
    ops = ["cbnz w0, #0x100c", "add w0, w0, #1", "ret", "mov w0, #7", "b #0x1004"]
    lift, body = lower(ops)
    assert "backward-exit" in lift.features
    assert "7u" in body[2] and "@p0" in body[-1]
    with pytest.raises(Gap, match="loop or backward branch"):
        lower([ops[0], "cbz w0, #0x1010", *ops[2:]])
    with pytest.raises(Gap, match="loop or backward branch"):
        lower(["b #0x100c", "br x8", *ops[2:]])


# Each body takes a uint in W0 and returns a uint in W0.
SHARED_EXIT = "52800061 340000a0 11000400 36080060 71000421 54ffff81 11001c00 d65f03c0"
EXAMPLES = (
    SHARED_EXIT,
    # The inner test can continue the outer loop, or repeat the inner one.
    "52800061 51000421 52800042 11000400 35ffffa1 71000442 54ffffa1 d65f03c0",
    # Extract the upper S lane of a D word on each trip.
    "52800061 2a0003e2 d3607c42 9e670040 5e0c0401 1e260020 71000421 54ffff41 d65f03c0",
    # Reload the exact floating spill through W with all bits intact.
    "d10043ff 1e270000 bd0003e0 b94003e0 910043ff d65f03c0",
    # Borrow and restore the register holding an ADR result each trip.
    "10000002 52800061 aa0203e3 aa1f03e2 11000400 aa0303e2 71000421 54ffff61 d65f03c0",
    # Only the side exit consumes W2, conditionally rewritten each trip.
    "52800061 528000a2 340000a1 36000040 2a0103e2 51000421 17fffffc 2a0203e0 d65f03c0",
    # X2 starts at zero and the W2 update defines its whole next X value.
    "52800061 aa1f03e2 11000442 0b020000 71000421 54ffffa1 d65f03c0",
    # REV64 reads the D word, including when input and output alias.
    "52800061 2a0003e2 9e670040 0ea00800 9e660002 d360fc42 0b020000 71000421 54ffff21 d65f03c0",
    "35000060 11000400 d65f03c0 528000e0 17fffffd",
    # Two nested loops. A skipped addition still reaches the inner latch.
    "52800061 52800042 36000040 11000800 0b020000 71000442 54ffff81 71000421 54ffff21 d65f03c0",
    # Leave both loops on zero, or only the inner loop on a clear bit.
    "52800061 52800062 34000100 36080080 51000400 71000442 54ffff81 11001c00 71000421 54ffff01 d65f03c0",
    # One predecessor redefines W2, the other reads the carried value.
    "52800061 52800042 36000040 2a0103e2 0b020000 71000421 54ffff81 d65f03c0",
    # Unconditional backedge with a separate early exit.
    "52800081 34000081 51000421 0b010000 17fffffd d65f03c0",
    # An if/else inside the loop, with a forward jump over the other arm.
    "52800081 36000060 11000c00 14000002 11001400 71000421 54ffff61 d65f03c0",
    # Two paths return to the same head with different W0 expressions.
    "52800081 51000421 11000400 34000081 3707ffa0 11001000 35ffff61 d65f03c0",
    # Enter either at the head or directly at the first decrement.
    "52800081 36000060 11000c00 2a2003e0 71000421 54ffffa1 d65f03c0",
    # Two NZCV latches. TST, then CMP, independently select the next trip.
    "52800081 71000421 540000c0 7200001f 54ffffa1 11000400 7100003f 54ffff41 d65f03c0",
    # Four wrapping additions, with SUBS setting the latch flags.
    "52800081 11000c00 71000421 54ffffc1 d65f03c0",
    # Skip a counted loop on zero. The common tail increments W0 once.
    "34000080 52800061 71000421 54ffffe1 11000400 d65f03c0",
    # CMP W0, #1 refines the word bound only on the loop path.
    "7100041f 5400008b 52800061 71000421 54ffffe1 11000400 d65f03c0",
    # CBZ and TBNZ share a constant return block.
    "34000060 37000040 d65f03c0 528000e0 d65f03c0",
    # Both arms end in unconditional branches to the same header.
    "52800081 340000e1 51000421 36000060 11000c00 17fffffc 11000400 17fffffa d65f03c0",
    # Two branches in an out-of-line arm return to the common SUBS.
    "52800081 360000a0 11000c00 71000421 54ffffa1 14000004 11000400 370fff80 17fffffb d65f03c0",
    # A diamond and a second conditional update feed one common return.
    "34000060 11000400 14000002 528000e0 36000040 11000800 d65f03c0",
    # Three arms, two different forward jumps to the same addition.
    "34000080 360000a0 52800020 14000004 52800040 14000002 52800060 11000400 d65f03c0",
    # Branch-local stack spills must be joined before the reload.
    "d10043ff 34000060 b90003e0 14000003 528000e1 b90003e1 b94003e0 910043ff d65f03c0",
    # A guarded loop with an internal diamond and a single shared tail.
    "340000c0 52800081 36000040 2a0003e2 71000421 54ffffa1 11000400 d65f03c0",
    # Short-circuit return through a shared RET or continue to the next test.
    "34000080 36000060 528000e0 14000006 34000080 36080060 52800040 14000002 52800000 d65f03c0",
    # Branch-local S spill versus an all-zero word, reloaded through S.
    "d10043ff 1e270000 36000060 bd0003e0 14000002 b90003ff bd4003e0 1e260000 910043ff d65f03c0",
    # Dead W/X spills overlap, but neither edge reloads them.
    "d10043ff 34000060 b90003e0 14000002 f90003ff 910043ff 11000400 d65f03c0",
    # A Q spill defines both words on every trip. BFI reads its old destination.
    "d10043ff 52800061 6f00e400 3d8003e0 f94007e2 33001c20 0b020000 71000421 54ffff41 910043ff d65f03c0",
    # A conditional out-of-line rejoin can also return directly.
    "52800081 360000a0 11000c00 71000421 54ffffa1 14000003 11000400 370fff80 d65f03c0",
    # A bounded two-entry byte table at the end of the code. All three
    # paths (including default) consume the actual latch condition.
    "52800061 7100041f 54000128 10000169 1000008a 3860492b 8b0b094a d61f0140 "
    "52800020 14000002 52800000 71000421 54fffea1 d65f03c0 00000200",
    # Crossing forward arms inside a counted loop.
    "52800081 36000060 36080060 11000400 11000800 11000c00 71000421 54ffff41 d65f03c0",
    # A cold arm has two different targets in a forward-only suffix.
    "52800081 360000e0 11000c00 34000040 11000800 71000421 54ffff61 14000004 11000400 370fff40 17fffffb d65f03c0",
    # Two floating comparisons branch back with identical carried values.
    "1e270000 1e2703e1 1e212000 1e204003 1e2703e0 54ffffac 1e2703e2 1e222060 54ffff44 1e260060 d65f03c0",
)


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and .NET 8")
def test_control_flow_matches_unicorn(tmp_path):
    unicorn = pytest.importorskip("unicorn")
    from unicorn import arm64_const as abi

    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip(".NET SDK unavailable")
    cases = (0, 1, 3, 7, 0x80000000, 0xbf800000, 0x7fc12345, 0xffffffff)
    expected, source = [], ["using System;"]
    for i, words in enumerate(EXAMPLES):
        instructions = [(pc, op, args) for pc, _, op, args in
                        Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(code(words), 0x1000)]
        method = definition(result="uint", inputs=("uint",))
        layout = RegisteredLayout()
        if words.endswith("00000200"):
            layout.elf.scalar_data = lambda at, size: {0x1038: 0, 0x1039: 2}.get(at) if size == 1 else None
        lift = Lowerer(layout, 0, method, instructions, {}, ())
        lift.join_loops = True
        lift.join_branches = True
        lift.graph_joins = True
        lift.region_joins = True
        lift.converge = True
        lift.loop_graph = True
        lift.exit_inputs = True
        if words == SHARED_EXIT:
            lift.repeated_targets = {6}
        lines = lift.lower()
        source.extend([f"static uint Run{i}(uint p0) {{ unchecked {{", *lines, "}}"])
        for value in cases:
            source.append(f"Console.WriteLine(Run{i}({value}u));")
            cpu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
            cpu.mem_map(0x1000, 0x1000)
            cpu.mem_write(0x1000, code(words))
            cpu.reg_write(abi.UC_ARM64_REG_W0, value)
            cpu.mem_map(0x3000, 0x1000)
            cpu.reg_write(abi.UC_ARM64_REG_SP, 0x4000)
            cpu.reg_write(abi.UC_ARM64_REG_LR, 0x2000)
            cpu.emu_start(0x1000, 0x2000, count=256)
            assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x2000
            expected.append(cpu.reg_read(abi.UC_ARM64_REG_W0))
    source.append("static class NativeFloat { internal static float FromBits(int bits) "
                  "=> BitConverter.Int32BitsToSingle(bits); internal static double FromBits(long bits) "
                  "=> BitConverter.Int64BitsToDouble(bits); }")
    (tmp_path / "Program.cs").write_text("\n".join(source))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    built = subprocess.run([dotnet, "build", "--nologo", "-v:q"], cwd=tmp_path, text=True,
                           capture_output=True, timeout=90, env={**os.environ,
                           "DOTNET_CLI_HOME": str(tmp_path / "home"), "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
    assert built.returncode == 0, built.stdout + built.stderr
    actual = subprocess.check_output([dotnet, "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True, timeout=15)
    assert [int(x) for x in actual.splitlines()] == expected


def test_loop_accepts_paired_dispatch_only_with_proven_slot_and_context():
    from .test_indirect_dispatch import fixture, translate

    ops = [
        ("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x19, x0"),
        ("ldr", "x8, [x19]"), ("mov", "x0, x19"), ("mov", "w1, #1"),
        ("ldp", "x9, x2, [x8, #0x138]"), ("blr", "x9"), ("cbnz", "w0, #0x1008"),
        ("ldp", "x19, x30, [sp], #0x10"), ("ret", ""),
    ]
    lift, body = translate(fixture(), ops)
    assert {"structured-loop", "exact-vtable-invocation"} <= lift.features
    assert body.index("while (true)") < next(i for i, line in enumerate(body) if "SlotBody" in line)
    with pytest.raises(Gap, match="MethodInfo"):
        translate(fixture(), [*ops[:5], ("ldp", "x9, x3, [x8, #0x138]"), *ops[6:]])
    # W1 is implicitly read by the call and killed on the first iteration.
    with pytest.raises(Gap, match="unbound"):
        translate(fixture(), [*ops[:4], *ops[5:]])


def test_link_traversal_widens_to_registered_base_and_rechecks_null():
    from .test_registered_fields import Hierarchy, lower as project

    ops = [("mov", "x8, x0"), ("ldr", "w0, [x8, #0x10]"),
           ("ldr", "x8, [x8, #0x18]"), ("cbnz", "x8, #0x1004"), ("ret", "")]
    lift, body = project(Hierarchy(), "uint", (), ops)
    assert lift.receiver_bases == {2: 1, 1: 0}
    assert "Base_T0 v1 = ((Base_T0)(this));" in body
    with pytest.raises(Gap, match="unstable loop-carried reference"):
        project(Hierarchy(), "uint", (), [*ops[:3], ("cbnz", "w0, #0x1004"), ops[-1]])


def test_early_exit_cannot_use_dead_preheader_register():
    with pytest.raises(Gap, match="unbound"):
        lower(["mov w1, #3", "cbz w1, #0x1014", "mov w0, #2",
               "subs w1, w1, #1", "b.ne #0x1004", "ret"])


def test_linked_instance_call_carries_implicit_receiver(monkeypatch):
    from grea.recovery.code.arm64.layout import Field

    monkeypatch.setattr(Layout, "field_map", lambda self, owner: {16: Field(0, 0, "next", 0, 16)})
    ops = ["stp x19, x30, [sp, #-0x10]!", "mov x19, x0", "mov x1, xzr",
           "bl #0x2000", "ldr x0, [x19, #0x10]", "cbnz x0, #0x1008",
           "ldp x19, x30, [sp], #0x10", "ret"]
    method = definition(static=False, result="void", inputs=())
    child = definition(2, "Visit", static=False, result="void", inputs=())
    _, body = lower(ops, method=method, targets={0x2000: child})
    assert "    v1.Visit_M2();" in body and "    v1 = v2;" in body


def test_guarded_loops_share_continuation_without_leaking_body_locals():
    ops = ["cbz w0, #0x1010", "mov w1, #3", "subs w1, w1, #1", "b.ne #0x1008", "ret"]

    def project(sequence):
        ins = [(0x1000 + 4*i, *text.partition(" ")[::2]) for i, text in enumerate(sequence)]
        lift = Lowerer(Layout(), 0, definition(), ins, {}, ())
        lift.join_loops = True
        return lift.lower()

    body = project(ops)
    assert body.count("return @p0;") == 1 and "            break;" in body
    with pytest.raises(Gap, match="unbound register"):
        project([*ops[:-1], "mov w0, w1", "ret"])


def test_guarded_word_join_requires_the_same_snapshot_and_extension():
    from dataclasses import replace
    from grea.recovery.code.arm64.branch_join import common_snapshot
    from grea.recovery.code.arm64.lowering import Value

    original = Value("uint", "count", 32, high_unknown=True)
    refined = replace(original, word_max=7)
    assert common_snapshot(Layout(), original, refined) == original
    assert common_snapshot(Layout(), refined, replace(refined, word_max=2)) == refined
    for other in (None, replace(refined, text="other"), replace(refined, high_unknown=False)):
        assert common_snapshot(Layout(), original, other) is None
    # An equality edge or an extra array check proves nothing on the other path.
    equal = replace(original, equal_word="limit", prior_bounds=frozenset(("p0", "p1")))
    assert common_snapshot(Layout(), original, equal) == original
    other = replace(equal, equal_word="other", prior_bounds=frozenset(("p1",)))
    assert common_snapshot(Layout(), equal, other) == replace(original, prior_bounds=frozenset(("p1",)))


def test_unique_walk_and_verified_throw_do_not_consume_duplicate_path_budget():
    ops = ["cbz w0, #0x1648", "cbz w0, #0x1648"] + ["nop"] * 399 + ["ret", "bl #0x2000"]
    ins = [(0x1000 + 4*i, *text.partition(" ")[::2]) for i, text in enumerate(ops)]
    lift = Lowerer(Layout(), 0, definition(), ins, {}, (), null_helper=lambda target: target == 0x2000)
    body = lift.lower()
    assert body.count("    throw new System.NullReferenceException();") == 2
    assert len(lift.call_bindings) == 1 and lift.steps == len(ops)
    with pytest.raises(Gap, match="expansion limit"):
        lower(["cbz w0, #0x1008", *(["nop"] * 400), "ret"])


def test_shared_return_requires_identical_link_and_stack_proofs():
    ops = ["cbz w0, #0x1010", "nop", "cbnz w0, #0x1010", "ret", "mov w0, #7", "ret"]
    lift, body = lower(ops)
    assert "shared-return-exit" in lift.features and lift.steps == len(ops)
    assert body.count("    return (int)(7u);") == 2
    for mutation in ("mov x30, xzr", "sub sp, sp, #0x10"):
        with pytest.raises(Gap, match="unrestored"):
            lower([ops[0], mutation, *ops[2:]])


def test_corpus_retries_expanding_guarded_loops_with_a_single_tail():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.corpus import scan

    layout = Layout()
    layout.methods = [definition(idx=0) | {"token": "0x06000001"}]
    layout.names, layout.assembly = [("", "Example")], ["Fixture"]
    layout.method_address = lambda method: 0x1000
    raw = code("34000080 52800061 71000421 54ffffe1 " * 8 + "11000400 d65f03c0")
    elf = SimpleNamespace(data=raw, extents={0x1000: (0, len(raw))})
    rows, candidates, _ = scan(layout, elf, {"Fixture"}, None)
    assert rows[0]["status"] == "generated"
    assert "guarded-loop-join" in candidates[0].features
    assert candidates[0].body.count("    while (true)") == 8


def test_two_backedges_require_a_pure_comparison_and_dead_scratch_register():
    ops = ["fmov s0, w0", "fmov s1, wzr", "fcmp s0, s1", "fmov s3, s0",
           "fmov s0, wzr", "b.gt #0x1008", "fmov s2, w0", "fcmp s3, s2",
           "b.mi #0x1008", "fmov w0, s3", "ret"]
    lift, body = lower(ops)
    assert "short-circuit-loop" in lift.features and " || " in "\n".join(body)
    for op in ("fmov s0, w0", "str w0, [x1]"):
        with pytest.raises(Gap, match="loop or backward branch"):
            lower([*ops[:6], op, *ops[7:]])


def test_array_bound_must_be_reestablished_at_latch():
    from .test_array_elements import lift

    ops = ["cbz x0, #0x1028", "ldr w9, [x0, #0x18]", "add w8, wzr, wzr",
           "cmp w8, w9", "b.hs #0x1028", "add x10, x0, w8, sxtw #2", "str wzr, [x10, #0x20]",
           "add w8, w8, #1", "cmp w8, w9", "b.lo #0x1014", "ret"]
    assert "array-element-write" in lift(ops)[0].features
    with pytest.raises(Gap, match="unstable loop-carried array bound"):
        lift([*ops[:8], "cmp w8, #8", *ops[9:]])


def test_carried_string_cannot_lose_literal_identity(monkeypatch):
    from grea.recovery.code.arm64 import lowering

    def inputs(lowerer, kind, text, record):
        slot = 0x4000 if text == "@p0" else None
        return [lowering.Value(kind, text, 64, literal_slot=slot)]

    monkeypatch.setattr(lowering, "abi_inputs", inputs)
    method = definition(result="string", inputs=("string", "string"))
    with pytest.raises(Gap, match="unstable loop-carried reference"):
        lower(["cbz x0, #0x100c", "mov x0, x1", "cbnz x0, #0x1000", "ret"], method=method)


def test_skip_inside_loop_preserves_live_input_and_checks_each_latch():
    ops = ["mov w1, #3", "mov w2, #2", "tbz w0, #0, #0x1010", "mov w2, w1",
           "add w0, w0, w2", "subs w1, w1, #1", "b.ne #0x1008", "ret"]
    lift, body = lower(ops)
    assert "branched-loop" in lift.features and "g2" in lift.loops[2].carried
    assert sum("continue;" in line for line in body) == 2
    with pytest.raises(Gap, match="unstable loop-carried register width"):
        lower([*ops[:3], "mov x2, xzr", *ops[4:]])
    with pytest.raises(Gap, match="unbound branch flags"):
        lower([*ops[:2], "b.eq #0x1010", *ops[3:]])


def test_nested_exit_reaches_parent_latch_or_returns_with_its_own_state():
    ops = ["mov w1, #3", "mov w2, #3", "cbz w0, #0x1028", "tbz w0, #1, #0x101c",
           "sub w0, w0, #1", "subs w2, w2, #1", "b.ne #0x1008",
           "add w0, w0, #7", "subs w1, w1, #1", "b.ne #0x1004", "ret"]
    lift, body = lower(ops)
    assert "nested-loop" in lift.features
    assert sum("return " in line for line in body) == 3
    with pytest.raises(Gap, match="unrestored"):
        lower([*ops[:2], "cbz w0, #0x102c", *ops[3:], "mov x30, xzr", "ret"])


def test_linked_static_call_carries_implicit_gp_and_fp_arguments():
    child = definition(2, "Combine", inputs=("uint", "float"), result="uint")
    method = definition(inputs=("uint", "float"), result="uint")
    ops = ["stp x19, x30, [sp, #-0x10]!", "mov w19, #2", "bl #0x2000", "fmov s0, w0",
           "subs w19, w19, #1", "b.ne #0x1008", "ldp x19, x30, [sp], #0x10", "ret"]
    lift, body = lower(ops, method=method, targets={0x2000: child})
    assert {"g0", "v0"} <= set(lift.loops[2].carried)
    assert any("Combine_M2(v1," in line for line in body)
    with pytest.raises(Gap, match="unbound|unstable loop-carried"):
        lower([*ops[:3], "nop", *ops[4:]], method=method, targets={0x2000: child})


def test_early_latch_requires_independent_width_proof():
    ops = ["mov w1, #4", "sub w1, w1, #1", "add w0, w0, #1", "cbz w1, #0x101c",
           "tbnz w0, #0, #0x1004", "add w0, w0, #4", "cbnz w1, #0x1004", "ret"]
    lift, body = lower(ops)
    assert "multiple-loop-latches" in lift.features
    assert sum("continue;" in line for line in body) == 2
    with pytest.raises(Gap, match="unstable loop-carried register width"):
        lower([*ops[:3], "mov x0, xzr", *ops[4:]])


def test_stable_privately_spilled_input_can_be_read_each_iteration():
    ops = ["str w0, [sp, #-0x10]!", "mov w1, #3", "ldr w2, [sp]", "add w0, w2, w0",
           "subs w1, w1, #1", "b.ne #0x1008", "ldr w2, [sp], #0x10", "ret"]
    lift, body = lower(ops)
    assert "structured-loop" in lift.features and "@p0" in "\n".join(body)
    with pytest.raises(Gap, match="stack slot"):
        lower([*ops[:2], "ldr w2, [sp, #4]", *ops[3:]])


def test_loop_compares_full_counter_with_zero_extended_array_length():
    from .test_array_elements import DATA, lift

    ops = [line.replace("cmp w8, w9", "cmp x8, x9") for line in DATA]
    assert "array-element-read" in lift(ops)[0].features
    with pytest.raises(Gap, match="unproven array element index"):
        lift([*ops[:1], "ldr w9, [x0, #0x18]", *ops[2:4], "cmp x8, x8", *ops[5:]])


def test_proven_terminal_call_before_latch_preserves_prior_effects():
    ops = ["str w1, [x0, #0x10]", "bl #0x2000", "mov w1, #1", "cbnz w1, #0x1000", "ret"]
    code = [(0x1000 + 4*i, *text.partition(" ")[::2]) for i, text in enumerate(ops)]
    method = definition(static=False, inputs=("int",), result="void")
    lift = Lowerer(Layout(), 0, method, code, {}, (), null_helper=lambda target: target == 0x2000)
    body = lift.lower()
    assert body[-1] == "throw new System.NullReferenceException();" and ".@first =" in body[-2]
    with pytest.raises(Gap, match="unbound or shared direct call"):
        lower(ops, method=method)


def test_optional_argument_needs_a_definition_reaching_the_backedge():
    from .test_indirect_dispatch import fixture

    # S0 has an entry value and a write between calls, but neither
    # supplies a value at the latch. Neither slot reads the FP bank.
    ops = [
        ("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x19, x0"),
        ("ldr", "x8, [x19]"), ("mov", "x0, x19"), ("mov", "w1, #1"),
        ("ldp", "x9, x2, [x8, #0x138]"), ("blr", "x9"),
        ("fmov", "s0, w0"), ("ldr", "x8, [x19]"), ("mov", "x0, x19"),
        ("mov", "w1, #2"), ("ldp", "x9, x2, [x8, #0x138]"), ("blr", "x9"),
        ("cbnz", "w0, #0x1008"), ("ldp", "x19, x30, [sp], #0x10"), ("ret", ""),
    ]
    method = definition(static=False, result="uint", inputs=("float",))
    code = [(0x1000 + 4*i, *op) for i, op in enumerate(ops)]
    layout = fixture()
    lift = Lowerer(layout, 0, method, code, {}, ())
    assert sum("SlotBody" in line for line in lift.lower()) == 2
    assert "v0" not in lift.loops[2].optional
    # An actual FP argument must still be bound on every iteration.
    layout.signature_registration.virtual_method(0, 0)["inputs"] = ("uint", "float")
    with pytest.raises(Gap, match="unbound"):
        Lowerer(layout, 0, method, code, {}, ()).lower()


def test_loop_scratch_slots_require_fresh_stores_and_preserve_exit_values():
    ops = ["sub sp, sp, #16", "str w0, [sp]", "mov w1, #3", "stp w0, w1, [sp]",
           "ldr w2, [sp, #4]", "add w0, w0, w2", "subs w1, w1, #1", "b.ne #0x100c",
           "ldr w0, [sp]", "add sp, sp, #16", "ret"]
    lift, body = lower(ops)
    assert "structured-loop" in lift.features and any("return " in line for line in body)
    # A preheader spill cannot stand in for the prior iteration's value.
    with pytest.raises(Gap, match="stack slot"):
        lower([*ops[:3], "cbz w0, #0x1014", ops[3], "ldr w2, [sp]", *ops[5:]])
    with pytest.raises(Gap, match="unrestored"):
        lower(["str x30, [sp, #-0x10]!", "mov w1, #3", "str xzr, [sp]",
               "subs w1, w1, #1", "b.ne #0x1008", "ldr x30, [sp], #0x10", "ret"])


def test_forward_entry_peels_only_the_partial_first_iteration():
    ops = ["mov w1, #4", "tbz w0, #0, #0x1010", "add w0, w0, #3", "mvn w0, w0",
           "subs w1, w1, #1", "b.ne #0x1008", "ret"]
    lift, body = lower(ops)
    assert "peeled-loop-entry" in lift.features
    assert sum("while (true)" in line for line in body) == 2
    with pytest.raises(Gap, match="unbound branch flags"):
        lower([ops[0], "tbz w0, #0, #0x1014", *ops[2:]])


def test_multiple_flag_latches_recheck_flags_and_values_independently():
    ops = ["mov w1, #4", "subs w1, w1, #1", "b.eq #0x1020", "tst w0, #1", "b.ne #0x1004",
           "add w0, w0, #1", "cmp w1, #0", "b.ne #0x1004", "ret"]
    lift, body = lower(ops)
    assert "multiple-loop-latches" in lift.features and sum("continue;" in line for line in body) == 2
    with pytest.raises(Gap, match="unstable loop-carried register width"):
        lower([*ops[:3], "mov x1, xzr", *ops[4:]])


def test_unconditional_latches_validate_both_predecessors():
    ops = ["mov w1, #4", "cbz w1, #0x1020", "sub w1, w1, #1", "tbz w0, #0, #0x1018",
           "add w0, w0, #3", "b #0x1004", "add w0, w0, #1", "b #0x1004", "ret"]
    lift, body = lower(ops)
    assert "multiple-loop-latches" in lift.features
    assert sum("continue;" in line for line in body) == 2
    for at in (4, 6):
        with pytest.raises(Gap, match="unstable loop-carried register width"):
            lower([*ops[:at], "mov x0, xzr", *ops[at + 1:]])
    with pytest.raises(Gap, match="loop or backward branch"):
        lower([*ops[:3], "nop", *ops[4:]])


def test_out_of_line_arm_rejoins_only_a_proven_straight_suffix():
    ops = ["mov w1, #4", "tbz w0, #0, #0x1018", "add w0, w0, #3", "subs w1, w1, #1",
           "b.ne #0x1004", "b #0x1024", "add w0, w0, #1", "tbnz w0, #1, #0x100c",
           "b #0x100c", "ret"]
    lift, body = lower(ops)
    assert "out-of-line-loop-arm" in lift.features
    assert sum("continue;" in line for line in body) == 3
    with pytest.raises(Gap, match="unstable loop-carried register width"):
        lower([*ops[:6], "mov x0, xzr", *ops[7:]])
    with pytest.raises(Gap, match="unbound branch flags"):
        lower([*ops[:3], "sub w1, w1, #1", *ops[4:]])
    with pytest.raises(Gap, match="loop or backward branch"):
        lower([*ops[:3], "cbz w0, #0x1018", "cbnz w1, #0x1004", *ops[5:]])


def test_backward_throw_can_be_the_first_visit_to_the_helper():
    ops = ["cbz w0, #0x1008", "bl #0x2000", "cbnz w1, #0x1004", "ret"]
    code = [(0x1000 + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
    method = definition(inputs=("int", "int"))
    lift = Lowerer(Layout(), 0, method, code, {}, (), null_helper=lambda target: target == 0x2000)
    body = lift.lower()
    assert "backward-exit" in lift.features and len(lift.call_bindings) == 1
    assert sum("throw new" in line for line in body) == 2
    with pytest.raises(Gap):
        lower(ops, method=method)


def test_forward_entry_into_acyclic_suffix_keeps_both_predecessors():
    ops = ["cbz w0, #0x1010", "mov w1, #2", "add w0, w0, w1", "b #0x1018",
           "mov w1, #5", "cbnz w1, #0x1008", "ret"]
    lift, body = lower(ops)
    assert "backward-exit" in lift.features and "structured-loop" not in lift.features
    assert "+ 5)" in "\n".join(body) and "+ 2)" in "\n".join(body)


def test_paired_store_in_loop_needs_a_live_receiver():
    method = definition(inputs=(0,), result="void")
    ops = ["mov w1, #3", "stp w1, wzr, [x0, #0x10]", "subs w1, w1, #1", "b.ne #0x1004", "ret"]
    with pytest.raises(Gap, match="unproven loop field receiver"):
        lower(ops, method=method)
    lift, body = lower(["cbz x0, #0x1014", *ops[:3], "b.ne #0x1008", "ret"], method=method)
    assert "structured-loop" in lift.features
    assert sum(".@" in line for line in body) == 2


def test_large_extent_keeps_its_exact_end_and_bounded_profile():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.corpus import scan

    layout = Layout()
    layout.methods = [definition(idx=0) | {"token": "0x06000001"}]
    layout.names, layout.assembly = [("", "Example")], ["Fixture"]
    layout.method_address = lambda method: 0x1000

    def scan_body(words):
        raw = code(words)
        elf = SimpleNamespace(data=raw, extents={0x1000: (0, len(raw))})
        return scan(layout, elf, {"Fixture"}, None)[0][0]

    prefix = "d503201f " * 4096
    assert scan_body(prefix + "d65f03c0")["status"] == "generated"
    assert scan_body(prefix + "d503201f")["reason"] == "control flow falls through method extent"
    assert scan_body(prefix * 5 + "d65f03c0")["reason"] == "method extent outside lowering profile"


def test_guarded_loop_preserves_receiver_but_not_path_local_nonnull():
    def project(method, ops):
        code = [(0x1000 + 4*i, *text.partition(" ")[::2]) for i, text in enumerate(ops)]
        lift = Lowerer(Layout(), 0, method, code, {}, ())
        lift.join_loops = True
        return lift.lower()

    ops = ["cbz w1, #0x1014", "mov w2, #3", "ldr w8, [x0, #0x10]", "subs w2, w2, #1",
           "b.ne #0x1008", "ldr w0, [x0, #0x14]", "ret"]
    assert "this.@second" in "\n".join(project(definition(static=False), ops))
    nullable = definition(inputs=(0, "int"))
    with pytest.raises(Gap, match="unproven non-null field address"):
        project(nullable, [*ops[:2], "cbz x0, #0x1018", *ops[3:5], "add x8, x0, #0x10", "mov w0, #1", "ret"])


def test_retry_widens_only_a_complete_w_input_and_rechecks_every_latch():
    ops = ["mov w1, #2", "mov w2, #9", "add x2, x2, #1", "subs w1, w1, #1",
           "b.ne #0x1008", "mov w0, w2", "ret"]
    ins = [(0x1000 + 4*i, *text.partition(" ")[::2]) for i, text in enumerate(ops)]
    first = Lowerer(Layout(), 0, definition(), ins, {}, ())
    with pytest.raises(Gap, match="register width"):
        first.lower()
    assert first.loop_register_candidates == {(2, "g2", "widen")}
    retry = Lowerer(Layout(), 0, definition(), ins, {}, ())
    retry.loop_register_facts = frozenset(first.loop_register_candidates)
    assert any("ulong" in line and "9UL" in line for line in retry.lower())
    # An incoming W argument may have unspecified high bits.
    ins[1] = (0x1004, "nop", "")
    ins[2] = (0x1008, "add", "x0, x0, #1")
    ins[5] = (0x1014, "nop", "")
    retry = Lowerer(Layout(), 0, definition(), ins, {}, ())
    retry.loop_register_facts = frozenset({(2, "g0", "widen")})
    with pytest.raises(Gap, match="high bits"):
        retry.lower()


def test_retry_weaker_reference_requires_a_new_null_check():
    from .test_registered_fields import Hierarchy

    ops = ["mov x8, x0", "cbz x8, #0x1014", "ldr x8, [x8, #0x18]", "b #0x1004", "nop", "ret"]
    ins = [(0x1000 + 4*i, *text.partition(" ")[::2]) for i, text in enumerate(ops)]
    method = definition(static=False, result="void", inputs=())
    first = Lowerer(Hierarchy(), 0, method, ins, {}, ())
    with pytest.raises(Gap, match="unstable loop-carried reference"):
        first.lower()
    assert first.loop_register_candidates == {(1, "g8", "nullable")}
    retry = Lowerer(Hierarchy(), 0, method, ins, {}, ())
    retry.loop_register_facts = frozenset(first.loop_register_candidates)
    assert any("ReferenceEquals" in line for line in retry.lower())
    ins[1] = (0x1004, "cbz", "x0, #0x1014")
    retry = Lowerer(Hierarchy(), 0, method, ins, {}, ())
    retry.loop_register_facts = frozenset(first.loop_register_candidates)
    with pytest.raises(Gap, match="field receiver"):
        retry.lower()


def test_loop_slot_retry_can_expose_a_new_need_for_forward_joins():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.corpus import scan

    # The first LDR reads a loop-carried spill. Only after binding it can
    # the walk reach the repeated CBZ/ADD diamonds after the epilogue.
    words = ("d10043ff b90003ff 52800061 b94003e2 11000442 b90003e2 "
             "71000421 54ffff81 b94003e0 910043ff " + "34000040 11000400 " * 12)
    layout = Layout()
    layout.methods = [definition(idx=0) | {"token": "0x06000001"}]
    layout.names, layout.assembly = [("", "Example")], ["Fixture"]
    layout.method_address = lambda method: 0x1000
    for last in ("d65f03c0", "d4000001"):
        raw = code(words + last)
        elf = SimpleNamespace(data=raw, extents={0x1000: (0, len(raw))})
        rows, candidates, _ = scan(layout, elf, {"Fixture"}, None)
        if last == "d65f03c0":
            assert {"loop-stack-phi", "forward-branch-join"} <= candidates[0].features
        else:
            assert not candidates and rows[0]["reason"] == "instruction svc"


def test_conditional_write_used_only_on_loop_side_exit(monkeypatch):
    ops = ["mov w1, #3", "mov w2, #5", "cbz w1, #0x1020", "tbz w0, #0, #0x1014",
           "mov w2, w1", "sub w1, w1, #1", "b #0x1008", "nop", "mov w0, w2", "ret"]
    with pytest.raises(Gap, match="unbound register"):
        lower(ops)  # The corpus retries with this assumption only after a rejection.
    monkeypatch.setattr(Lowerer, "exit_inputs", True)
    lift, body = lower(ops)
    assert "g2" in lift.loops[2].optional and "5u" in body[1]
    with pytest.raises(Gap, match="unbound register"):
        lower([ops[0], "nop", *ops[2:]])
    with pytest.raises(Gap, match="unstable loop-carried register width"):
        lower([*ops[:4], "mov x2, #1", *ops[5:]])


def test_loop_ignores_detached_predecessor_but_checks_real_cold_arm():
    ops = ["mov w1, #4", "add w0, w0, #3", "subs w1, w1, #1", "b.ne #0x1004", "ret", "b #0x1008"]
    lift, lines = lower(ops)
    assert "structured-loop" in lift.features and "while (true)" in lines
    with pytest.raises(Gap, match="loop or backward branch"):
        lower([ops[0], "cbz w0, #0x1014", *ops[2:]])


def test_loop_quad_store_and_insert_model_both_word_spills_and_read_before_write():
    ops = ["sub sp, sp, #16", "mov w1, #3", "movi v0.2d, #0", "str q0, [sp]",
           "ldr x2, [sp, #8]", "bfi w0, w1, #0, #8", "add w0, w0, w2",
           "subs w1, w1, #1", "b.ne #0x1008", "add sp, sp, #16", "ret"]
    lift, _ = lower(ops)
    assert "g0" in lift.loops[2].carried
    assert {(0, 8), (8, 8), (0, 16)} <= lift.loops[2].spills
    with pytest.raises(Gap, match="stack slot"):
        lower([*ops[:3], "nop", *ops[4:]])


def test_loop_partial_input_preserves_the_abi_bit_limit():
    method = definition(result="uint", inputs=("byte",))
    ops = ["mov w1, #3", "add w0, w0, #1", "subs w1, w1, #1", "b.ne #0x1004", "uxtb w0, w0", "ret"]
    lift, lines = lower(ops, method=method)
    assert "loop-partial-word" in lift.features and "255u" in "\n".join(lines)
    with pytest.raises(Gap, match="unspecified"):
        lower([*ops[:4], "ret"], method=method)


def test_loop_reference_retry_projects_both_siblings_to_their_registered_base():
    from .test_registered_fields import Hierarchy

    ops = ["mov x8, x0", "cbz x8, #0x1010", "mov x8, x1", "cbnz x8, #0x1004", "mov x0, x8", "ret"]
    instructions = [(0x1000 + i * 4, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
    method = definition(static=False, inputs=(5,), result=0)
    first = Lowerer(Hierarchy(), 2, method, instructions, {}, ())
    with pytest.raises(Gap, match="unproven managed reference conversion"):
        first.lower()
    assert (1, "g8", ("base", 0)) in first.loop_register_candidates
    retry = Lowerer(Hierarchy(), 2, method, instructions, {}, ())
    retry.loop_register_facts = frozenset(first.loop_register_candidates)
    lines = retry.lower()
    assert retry.receiver_bases == {2: 1, 1: 0, 5: 0}
    assert "Base_T0 v1" in "\n".join(lines)


def test_loop_private_slot_rechecks_bit_patterns_and_scalar_lane():
    from grea.recovery.code.arm64.lowering import Value
    from grea.recovery.code.arm64.player_blocks import _loop_assignments

    lift = Lowerer(Layout(), 0, definition(), [], {}, ())
    slot = (-16, 4)
    bindings = {slot: Value("float", "x", 32), "v1": Value("float", "y", 32)}
    incoming = {slot: Value("uint", "bits", 32), "v1": Value("double", "pair", 64)}
    lines = _loop_assignments(lift, bindings, set(), incoming)
    assert "NativeFloat.FromBits" in lines[0] and "DoubleToInt64Bits" in lines[0]
    incoming[slot] = Value("uint", "partial", 32, defined_low=16)
    with pytest.raises(Gap, match="width"):
        _loop_assignments(lift, bindings, set(), incoming)


def test_loop_switch_requires_all_cases_to_reach_a_checked_backedge_or_exit():
    from types import SimpleNamespace

    ops = ["mov w1, #3", "cmp w0, #1", "b.hi #0x102c", "adr x9, #0x2000", "adr x10, #0x1020",
           "ldrb w11, [x9, w0, uxtw]", "add x10, x10, x11, lsl #2", "br x10",
           "mov w0, #1", "b #0x102c", "mov w0, #0", "subs w1, w1, #1", "b.ne #0x1004", "ret"]

    def project(offset, bad=False):
        layout = Layout()
        layout.elf = SimpleNamespace(scalar_data=lambda addr, width: {0x2000: 0, 0x2001: offset}.get(addr))
        code = [(0x1000 + i * 4, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
        if bad:
            code[10] = (0x1028, "mov", "x0, xzr")
        return Lowerer(layout, 0, definition(), code, {}, ()).lower()

    lines = project(2)
    assert any("switch (" in s for s in lines) and sum("continue;" in s for s in lines) == 3
    with pytest.raises(Gap, match="forward instruction"):
        project(5)
    with pytest.raises(Gap, match="width"):
        project(2, bad=True)


def test_cold_arm_can_rejoin_a_forward_diamond_but_cannot_cycle_into_itself():
    ops = ["mov w1, #4", "tbz w0, #0, #0x1020", "add w0, w0, #3", "cbz w0, #0x1014",
           "add w0, w0, #2", "subs w1, w1, #1", "b.ne #0x1004", "b #0x102c",
           "add w0, w0, #1", "tbnz w0, #1, #0x100c", "b #0x1014", "ret"]
    lift, lines = lower(ops)
    assert lift.loops[1].rejoins == {3, 5} and "out-of-line-loop-arm" in lift.features
    assert not any("goto " in line for line in lines)
    with pytest.raises(Gap, match="loop or backward branch"):
        lower([*ops[:3], "cbz w0, #0x1020", *ops[4:]])
