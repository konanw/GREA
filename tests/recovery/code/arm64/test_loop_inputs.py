"""Proofs for inputs that look like mutable loop counters."""

import pytest

from grea.recovery.code.arm64.layout import Gap

from .test_methods import lower


def test_address_must_be_restored_on_every_latch():
    ops = ["adrp x8, #0x2000", "mov w1, #3", "ldr w0, [x8]", "mov x9, x8",
           "mov x8, xzr", "mov x8, x9", "subs w1, w1, #1", "b.ne #0x1008", "ret"]
    lift, _ = lower(ops)
    assert {"loop-invariant-address", "read-only-literal"} <= lift.features
    with pytest.raises(Gap, match="unstable loop address identity"):
        lower([*ops[:5], "adrp x8, #0x3000", *ops[6:]])
    with pytest.raises(Gap, match="unstable loop address identity"):
        lower([*ops[:5], "cbnz w1, #0x1008", *ops[5:]])


def test_only_current_private_addresses_and_direct_byref_inputs_survive():
    from grea.recovery.code.arm64.address_arguments import StackAddress
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.loop_values import symbolic_address
    from grea.recovery.code.arm64.lowering import ManagedAddress, Value

    frame = Frame()
    frame.adjust(-16)
    address = Value(StackAddress(-8, frame.stack_epoch), "", 64)
    assert symbolic_address(address, frame)
    assert not symbolic_address(Value(StackAddress(-24, frame.stack_epoch), "", 64), frame)
    frame.adjust(16)
    frame.adjust(-16)
    assert not symbolic_address(address, frame)
    assert symbolic_address(Value(ManagedAddress("int", "ref"), "@input", 64), frame)
    assert not symbolic_address(Value(ManagedAddress("int", "ref"), "@input.field", 64), frame)
    assert not symbolic_address(Value("metadata-slot", "", 64, address=0x2000, high_unknown=True), frame)


def test_backward_jump_to_shared_load_is_not_a_loop():
    ops = ["adrp x8, #0x2000", "cbz w0, #0x1010", "ldr w0, [x8]", "ret",
           "adrp x8, #0x2000", "cbnz w0, #0x1008", "ret"]
    lift, _ = lower(ops)
    assert not lift.loops and {"backward-return", "backward-exit"} & lift.features
    with pytest.raises(Gap, match="immutable"):
        lower([*ops[:4], "adrp x8, #0x3000", "b #0x1008"])


def test_later_call_does_not_consume_preheader_argument():
    from .test_methods import definition

    ops = ["stp x19, x30, [sp, #-0x10]!", "mov w19, #3", "bl #0x2000",
           "cbz w0, #0x1014", "bl #0x3000", "subs w19, w19, #1",
           "b.ne #0x1008", "ldp x19, x30, [sp], #0x10", "ret"]
    targets = {0x2000: definition(2), 0x3000: definition(3)}
    lift, _ = lower(ops, targets=targets)
    assert lift.loops[2].argument_sites["g0"] == {0x2000}
    lift, _ = lower([*ops[:2], "cbz w19, #0x1010", "bl #0x2000", *ops[4:]], targets=targets)
    assert lift.loops[2].argument_sites["g0"] == {0x2000, 0x3000}


def test_mixed_string_phi_does_not_alias_the_initial_literal():
    from grea.recovery.code.arm64.loop_values import propose, widen_reference
    from grea.recovery.code.arm64.lowering import Value, comparison
    from grea.recovery.code.arm64.player_blocks import _loop_assignments

    lift, _ = lower(["ret"])
    literal = Value("string", '"a"', 64, nonnull=True, literal_slot=0x2000)
    other = Value("string", "result", 64)
    propose(lift, 0, "g1", literal, other)
    lift.loop_register_facts = frozenset(lift.loop_register_candidates)
    local = widen_reference(lift, 0, "g1", literal)
    assert not local.nonnull and local.literal_slot < 0
    with pytest.raises(Gap, match="string reference identity"):
        comparison(local, literal, "eq", 64, lift.layout)
    assert _loop_assignments(lift, {"g1": local}, set(), {"g1": other}, head=0)
    with pytest.raises(Gap, match="unstable loop-carried reference"):
        _loop_assignments(lift, {"g1": local}, set(), {"g1": other}, head=1)


def test_private_byte_phi_checks_both_boolean_inputs_and_does_not_split_references():
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Value, integer
    from grea.recovery.code.arm64.player_blocks import _loop_assignments
    from grea.recovery.code.arm64.scalar_control_flow import bind_loop_slots, suggest_loop_slots

    lift, _ = lower(["ret"])
    frame = Frame()
    frame.adjust(-16)
    key = (-8, 1)
    frame.slots = {key: integer(0, 32), (-16, 8): Value("object", "obj", 64)}
    suggest_loop_slots(lift, 0, frame, {key: Value("bool", "flag", 32), (-16, 4): integer(1, 32)})
    assert lift.loop_slot_candidates[0] == {key: "bool"}
    lift.loop_slot_types = lift.loop_slot_candidates
    slots = bind_loop_slots(lift, 0, frame, [])
    assert _loop_assignments(lift, slots, set(), {key: integer(1, 32)})
    with pytest.raises(Gap, match="boolean"):
        _loop_assignments(lift, slots, set(), {key: integer(2, 32)})
    frame.slots[key] = integer(2, 32)
    with pytest.raises(Gap, match="boolean"):
        bind_loop_slots(lift, 0, frame, [])


def test_inner_exit_rechecks_outer_latch_and_inner_fallthrough():
    ops = ["mov w1, #3", "sub w1, w1, #1", "mov w2, #2", "add w0, w0, #1",
           "cbnz w1, #0x1004", "subs w2, w2, #1", "b.ne #0x100c", "ret"]
    lift, lines = lower(ops)
    assert "nested-loop-continue" in lift.features
    assert any("continue;" in line for line in lines)
    with pytest.raises(Gap, match="unbound branch flags"):
        lower([*ops[:5], "sub w2, w2, #1", *ops[6:]])
    with pytest.raises(Gap, match="unstable loop-carried register width"):
        lower([*ops[:3], "mov x1, xzr", *ops[4:]])


def test_repeated_exit_is_shared_only_after_ordinary_proofs_exhaust_the_budget():
    from grea.recovery.code.arm64.corpus import lower_method
    from grea.recovery.code.arm64.diagnostics import DiagnosticLowerer

    from .test_methods import Layout, definition

    ops = ["mov w1, #3", "cbz w0, #0x1018", "add w0, w0, #1", "tbz w0, #1, #0x1018",
           "subs w1, w1, #1", "b.ne #0x1004", *(["nop"] * 1100), "add w0, w0, #7", "ret"]

    def create():
        code = [(0x1000 + 4*i, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
        return DiagnosticLowerer(Layout(), 0, definition(), code, {}, ())

    lift, body = lower_method(create)
    assert "shared-method-tail" in lift.features and not lift.blockers
    assert lift.steps < len(ops) and sum("goto vTail6;" in line for line in body) == 3
    assert sum("return " in line for line in body) == 1
    ops[-2] = "add w0, w2, #7"
    lift = create()
    lift.repeated_targets = {6}
    lift.lower()
    assert lift.blockers[0]["reason"] == "unbound register"
