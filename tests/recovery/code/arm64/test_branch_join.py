"""Forward-only scalar convergence and independent decoding/expansion limits."""

import pytest

from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer

from .test_methods import Layout, definition


def join(ops, method=None, *, merge=True):
    ins = [(0x1000 + i * 4, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
    lift = Lowerer(Layout(), 0, method or definition(), ins, {}, ())
    lift.join_branches = merge
    lift.graph_joins = merge
    lift.split_budget = True
    return lift, lift.lower()


def test_many_diamonds_share_a_single_continuation():
    ops = []
    for _ in range(20):
        start = 0x1000 + len(ops) * 4
        ops += [f"cbz w0, #{start + 12:#x}", "add w0, w0, #1", f"b #{start + 16:#x}", "mov w0, #7"]
    lift, body = join([*ops, "ret"])
    assert lift.steps == len(ops) + 1 and body.count("else") == 20
    assert {"branch-phi", "forward-branch-join"} <= lift.features
    assert body[-1] == "return (int)(v20);"


def test_join_requires_valid_inputs_on_every_arm():
    with pytest.raises(Gap, match="unbound register"):
        join(["cbz w0, #0x1008", "mov w1, #2", "mov w0, w1", "ret"])
    # A full-register copy keeps the unknown upper word. Returning X reads it.
    with pytest.raises(Gap, match="unspecified high"):
        join(["cbz w0, #0x1008", "mov w0, #2", "mov x0, x0", "ret"], definition(result="long", inputs=("int",)))
    with pytest.raises(Gap, match="branch stack states"):
        join(["cbz w0, #0x1008", "sub sp, sp, #16", "ret"])
    with pytest.raises(Gap, match="instruction svc"):
        join(["cbz w0, #0x1008", "svc #0", "ret"])
    with pytest.raises(Gap, match="unbound branch flags"):
        join(["cbz w0, #0x1008", "cmp w0, #1", "b.eq #0x1010", "ret", "ret"])


def test_conditional_field_store_stays_in_its_arm():
    method = definition(static=False, inputs=("int",))
    lift, body = join(["cbz w1, #0x1008", "str w1, [x0, #16]", "ldr w0, [x0, #16]", "ret"], method)
    assert "    this.@first = @p0;" in body
    # The zero arm refines W1 to a single bit, so both arms assign one phi first.
    assert body[-2:] == ["var v2 = this.@first;", "return v2;"]
    assert lift.steps == 4


def test_split_budget_counts_revisits_and_still_bounds_path_explosion():
    ops = ["cbz w0, #0x1008", "nop", *(["nop"] * 320), "ret"]
    lift, _ = join(ops, merge=False)
    assert lift.steps == len(ops) + 321
    with pytest.raises(Gap, match="expansion limit"):
        join([*ops[:-1], *(["nop"] * 64), "ret"], merge=False)
    lift, _ = join([*ops[:-1], *(["nop"] * 64), "ret"])
    assert lift.steps == len(ops) + 64


def test_nested_forward_guards_preserve_the_outer_tail():
    lift, body = join(["cbz w0, #0x1010", "cbz w1, #0x1010", "mov w0, #3", "b #0x1014",
                       "mov w0, #5", "add w0, w0, #1", "ret"], definition(inputs=("int", "int")))
    assert body[-1].startswith("return ") and sum("return " in line for line in body) == 1
    assert "branch-phi" in lift.features


def test_join_can_use_the_low_word_of_a_proven_null_only_on_the_null_edge():
    method = definition(inputs=(0,))
    _, lines = join(["cbz x0, #0x1008", "ldr w0, [x0, #16]", "ret"], method)
    assert "    v2 = 0u;" in lines
    with pytest.raises(Gap, match="unbound register"):
        join(["cbnz x0, #0x1008", "mov w0, #3", "ret"], method)


def test_shared_epilogue_uses_each_paths_result_and_requires_identical_spills():
    ops = ["stp x19, x30, [sp, #-16]!", "cbz w0, #0x100c", "mov w0, #7",
           "ldp x19, x30, [sp]", "add sp, sp, #16", "ret"]
    lift, body = join(ops, merge=False)
    assert "shared-return-exit" in lift.features
    assert "    return @p0;" in body and body[-1] == "return (int)(7u);"
    with pytest.raises(Gap, match="unrestored"):
        join([*ops[:2], "str xzr, [sp, #8]", *ops[3:]], merge=False)
    with pytest.raises(Gap, match="unbound register"):
        join([*ops[:3], "ldp x0, x30, [sp]", *ops[4:]], merge=False)


def test_shared_enum_return_uses_registered_storage_width():
    from grea.recovery.code.arm64.layout import Field

    class EnumLayout(Layout):
        bits = [0, 3]

        def payload(self, kind):
            return Field(0, 1, "value", "int", 0) if kind == 1 else None

        def scalar(self, kind):
            return "int" if kind == 1 else kind

        def type_name(self, kind):
            return "Mode" if kind == 1 else super().type_name(kind)

    ops = ["stp x19, x30, [sp, #-16]!", "cbz w0, #0x100c", "mov w0, #7",
           "ldp x19, x30, [sp], #16", "ret"]
    ins = [(0x1000 + i * 4, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
    lift = Lowerer(EnumLayout(), 0, definition(result=1), ins, {}, ())
    lift.split_budget = True
    body = lift.lower()
    assert "shared-return-exit" in lift.features
    assert "    return (Mode)(@p0);" in body and body[-1] == "return (Mode)((int)(7u));"


def test_joined_spills_require_compatible_definitions_on_every_read():
    arms = ["sub sp, sp, #16", "cbz w0, #0x1010", "str w0, [sp]", "b #0x1014", "str w1, [sp]"]
    tail = ["ldr w0, [sp]", "add sp, sp, #16", "ret"]
    method = definition(inputs=("int", "int"))
    lift, body = join(arms + tail, method)
    assert "branch-stack-join" in lift.features
    assert body[-1].startswith("return (int)(v")
    single = [*arms[:-1], "nop"]
    with pytest.raises(Gap, match="uninitialized|unbound"):
        join(single + tail, method)
    join([*single, "str w1, [sp]", *tail], method)
    with pytest.raises(Gap, match="stack states"):
        join([*arms[:-1], "str x1, [sp]", *tail], definition(inputs=("int", "long")))


def test_three_arms_converge_at_postdominator_before_implicit_call_arguments():
    # The first two successors each jump over a different arm.
    ops = ["cbz w0, #0x1010", "cbz w1, #0x1018", "mov w0, #1", "b #0x101c",
           "mov w0, #2", "b #0x101c", "mov w0, #3", "add w0, w0, #1", "ret"]
    lift, body = join(ops, definition(inputs=("int", "int")))
    assert "postdominator-join" in lift.features
    assert sum("return " in line for line in body) == 1
    from grea.recovery.code.arm64.branch_graph import forward_graph
    lift.code[7] = 0x101c, "blr", "x12"
    joins, live = forward_graph(lift)
    assert joins[0] == joins[1] == 7
    assert {"g0", "g7", "g8", "g12", "v7", "g30"} <= live[7]


def test_chunked_revisits_are_bounded_locally_and_globally():
    from grea.recovery.code.arm64.branch_graph import ExpansionBudget

    budget = ExpansionBudget()
    for i in range(384):
        budget.revisit(i % 32)
    budget.revisit(32)
    with pytest.raises(Gap, match="expansion limit"):
        budget.revisit(0)
    budget = ExpansionBudget()
    for i in range(2048):
        budget.revisit(i)
    with pytest.raises(Gap, match="expansion limit"):
        budget.revisit(2048)


def regions(ops, method=None):
    code = [(0x1000 + i * 4, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
    lower = Lowerer(Layout(), 0, method or definition(), code, {}, ())
    lower.join_branches = lower.join_loops = lower.graph_joins = lower.region_joins = True
    return lower, lower.lower()


def test_guarded_branched_loop_keeps_only_common_exit_values():
    ops = ["cbz w0, #0x1018", "mov w1, #4", "tbz w0, #0, #0x1010",
           "mov w2, w0", "subs w1, w1, #1", "b.ne #0x1008"]
    lift, lines = regions([*ops, "add w0, w0, #1", "ret"])
    assert {"guarded-loop-join", "loop-branch-join", "branched-loop"} <= lift.features
    assert sum("return" in line for line in lines) == 1
    assert any("continue;" in line for line in lines)
    with pytest.raises(Gap, match="unbound register"):
        regions([*ops, "mov w0, w2", "ret"])
    with pytest.raises(Gap, match="unbound register"):
        regions([*ops[:3], "mov w2, w3", *ops[4:], "ret"])


def test_full_zero_spill_can_join_reference_without_proving_nonnull():
    method = definition(result=0, inputs=("int", 0))
    arms = ["sub sp, sp, #16", "cbz w0, #0x1010", "str xzr, [sp]", "b #0x1014", "str x1, [sp]"]
    tail = ["ldr x0, [sp]", "add sp, sp, #16", "ret"]
    lift, body = regions(arms + tail, method)
    assert "branch-stack-join" in lift.features
    assert any(" = null;" in line for line in body)
    with pytest.raises(Gap, match="instruction svc"):
        regions(arms + tail[:-1] + ["cbz x0, #0x1024", "ret", "svc #0"], method)
    with pytest.raises(Gap, match="stack states"):
        regions([*arms[:2], "str wzr, [sp]", *arms[3:], *tail], method)


def test_region_budget_charges_hot_chunks_and_shared_total_separately():
    from grea.recovery.code.arm64.branch_graph import ExpansionBudget

    budget = ExpansionBudget(2048, chunk_limit=1024)
    for _ in range(1024):
        budget.revisit(0)
    with pytest.raises(Gap, match="expansion limit"):
        budget.revisit(1)


def test_loop_join_keeps_alias_identity_but_drops_one_sided_null_facts():
    from dataclasses import replace
    from grea.recovery.code.arm64.branch_join import common_snapshot
    from grea.recovery.code.arm64.lowering import Value

    ref = Value(0, "p0", 64)
    assert common_snapshot(Layout(), ref, replace(ref, nonnull=True)) == ref
    assert common_snapshot(Layout(), replace(ref, known_null=True), replace(ref, nonnull=True)) == ref
    assert common_snapshot(Layout(), ref, replace(ref, text="p1")) is None
    assert common_snapshot(Layout(), ref, None) is None


def converge(ops, method=None):
    code = [(0x1000 + i * 4, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
    lower = Lowerer(Layout(), 0, method or definition(), code, {}, ())
    lower.join_branches = lower.join_loops = lower.graph_joins = lower.region_joins = lower.converge = lower.loop_graph = True
    return lower, lower.lower()


def test_dead_spills_are_forgotten_only_until_the_next_definition():
    arms = ["sub sp, sp, #16", "cbz w0, #0x1010", "str w0, [sp]", "b #0x1014", "str xzr, [sp]"]
    exit_ops = ["add sp, sp, #16", "ret"]
    reload = ["ldr x0, [sp]", *exit_ops]
    for tail in (exit_ops, ["str xzr, [sp]", *reload]):
        lift, _ = converge(arms + tail)
        assert "dead-branch-spill" in lift.features
    with pytest.raises(Gap, match="overlapping stack slot"):
        converge([*arms, "str w0, [sp]", *reload])
    for prefix in ([], ["cbz w0, #0x101c", "str xzr, [sp]"]):
        with pytest.raises(Gap, match="branch stack states"):
            converge([*arms, *prefix, *reload])
    with pytest.raises(Gap, match="overlapping stack slot"):
        converge([*arms, "ldr w0, [sp, #4]", *exit_ops])
    with pytest.raises(Gap, match="branch stack states"):
        converge([*arms, "mov x1, sp", "ldr w0, [x1]", *exit_ops])


def test_paired_spill_liveness_includes_the_second_register():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.branch_spills import live_spills

    for op, size in (("ldnp", 8), ("ldp", 8), ("ldpsw", 4)):
        keys = {(-16, size), (-16 + size, size)}
        load = (0, op, "x0, x1, [sp]")
        assert live_spills(SimpleNamespace(code=[load]), 0, -16, keys) == keys
        store = (0, "stnp", "x2, x3, [sp]")
        assert not live_spills(SimpleNamespace(code=[store, load]), 0, -16, keys)


def test_short_circuit_exits_share_the_next_guard_and_check_every_return():
    ops = []
    for i in range(16):
        skip = 0x1000 + 4 * (len(ops) + 4)
        ops += [f"cbz w0, #{skip:#x}", f"tbz w0, #0, #{skip:#x}", f"mov w0, #{i}", "b #0x1104"]
    ops += ["mov w0, #0", "ret"]
    lift, lines = converge(ops)
    assert {"early-branch-exit", "postdominator-join"} <= lift.features
    assert lift.steps < 2 * len(ops)
    assert not any("goto" in line for line in lines)
    with pytest.raises(Gap, match="unbound register"):
        converge([*ops[:2], "mov w0, w3", *ops[3:]])


def test_typed_float_join_accepts_whole_zero_and_rejects_partial_definition():
    ops = ["sub sp, sp, #16", "cbz w0, #0x1010", "str s0, [sp]", "b #0x1014", "str wzr, [sp]",
           "ldr s0, [sp]", "add sp, sp, #16", "ret"]
    method = definition(result="float", inputs=("int", "float"))
    lift, lines = converge(ops, method)
    assert "branch-stack-join" in lift.features
    assert any(" = 0f;" in line for line in lines)
    with pytest.raises(Gap, match="branch stack states"):
        converge([*ops[:4], "strh wzr, [sp]", *ops[5:]], method)


def test_guarded_loop_discards_only_the_dead_spill_at_its_exit():
    prefix = ["sub sp, sp, #16", "str wzr, [sp]", "cbz w0, #0x101c", "mov w1, #3",
              "str w1, [sp]", "subs w1, w1, #1", "b.ne #0x1010"]
    tail = ["add sp, sp, #16", "ret"]
    lift, _ = converge([*prefix, "add x2, sp, #8", *tail])
    assert {"dead-branch-spill", "guarded-loop-join"} <= lift.features
    with pytest.raises(Gap, match="guarded loop stack states"):
        converge([*prefix, "ldr w0, [sp]", *tail])


def test_loop_side_exit_proves_the_throw_instead_of_returning_a_latch_state():
    ops = ["mov w1, #3", "cbz w0, #0x1010", "tbnz w0, #0, #0x1010", "b #0x101c",
           "subs w1, w1, #1", "b.ne #0x1004", "ret", "bl #0x2000"]
    code = [(0x1000 + i * 4, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
    lift = Lowerer(Layout(), 0, definition(), code, {}, (), null_helper=lambda target: target == 0x2000)
    lift.join_loops = lift.join_branches = lift.graph_joins = lift.region_joins = lift.converge = True
    body = lift.lower()
    assert {"early-branch-exit", "loop-branch-join", "null-exception"} <= lift.features
    assert sum("throw new" in line for line in body) == 1
    with pytest.raises(Gap):
        converge(ops)


def test_join_retains_only_defined_low_bits_and_proven_null():
    ops = ["cbz w0, #0x1008", "mov w1, #1"]
    for kind in ("byte", "bool"):
        method = definition(inputs=("int", kind))
        join([*ops, "and w0, w1, #1", "ret"], method)
        with pytest.raises(Gap, match="argument extension"):
            join([*ops, "mov w0, w1", "ret"], method)
    join([*ops, "mov w0, w1", "ret"], definition(inputs=("int", "bool"), result="bool"))
    with pytest.raises(Gap, match="boolean"):
        join([*ops, "mov w0, w1", "ret"], definition(inputs=("int", "byte"), result="bool"))
    ref = definition(inputs=("int", 0), result=0)
    _, body = join(["cbz w0, #0x1008", "mov x1, xzr", "mov x0, x1", "ret"], ref)
    assert any(" = null;" in line for line in body)
    with pytest.raises(Gap, match="unbound"):
        join(["cbz w0, #0x1008", "mov x1, #1", "mov x0, x1", "ret"], ref)


def test_crossing_forward_edges_inside_loop_share_each_join_once():
    # Two skips overlap, so neither arm can own the common increment.
    ops = ["mov w1, #4", "tbz w0, #0, #0x1010", "tbz w0, #1, #0x1014",
           "add w0, w0, #1", "add w0, w0, #2", "add w0, w0, #3",
           "subs w1, w1, #1", "b.ne #0x1004", "ret"]
    lift, lines = converge(ops)
    assert {"loop-branch-join", "branch-phi"} <= lift.features
    assert lift.steps == len(ops) - 1 and "while (true)" in lines
    assert sum("return " in line for line in lines) == 1
    with pytest.raises(Gap, match="unproven loop-carried register"):
        converge([*ops[:3], "mov w2, #1", "mov w0, w2", *ops[5:]])
