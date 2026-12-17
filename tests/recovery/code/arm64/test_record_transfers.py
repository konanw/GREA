"""Whole member transfers through registered field addresses and padded words."""

import pytest

from grea.recovery.code.arm64.layout import ByReference, Field, Gap

from .test_aggregate_abi import RegisteredLayout, lower
from .test_packed_fields import instance


def test_pair_rebinds_adjacent_structs_but_never_a_standalone_reference():
    layout = instance((2, 16), (2, 32), size=48)
    # add x8,x0,#16; movi v0.2d,#0; stp q0,q0,[x8]
    lift, body = lower(layout, 0, "void", (0,), "b4000080 91004008 6f00e400 ad000100 d65f03c0")
    assert "adjacent-field-address" in lift.features
    assert sum(".@slot1." in line for line in body) == 4
    with pytest.raises(Gap, match="padding or a partial"):
        lower(layout, 0, "void", (ByReference(2, "ref"),), "6f00e400 ad000000 d65f03c0")
    with pytest.raises(Gap, match="outside its referent"):
        lower(layout, 0, "void", (ByReference("object", "ref"),), "a9007c1f d65f03c0")
    with pytest.raises(Gap):
        lower(instance((2, 16), (2, 32), size=46), 0, "void", (0,),
              "b4000080 91004008 6f00e400 ad000100 d65f03c0")


def test_word_snapshot_keeps_boolean_mask_and_padding_unobservable():
    layout = RegisteredLayout()
    layout.members[9] = (Field(100, 9, "A", "bool", 0), Field(101, 9, "B", "bool", 1),
                         Field(102, 9, "C", "uint", 4))
    ref = ByReference(9, "ref")
    lift, body = lower(layout, 0, "void", (ref, ref), "b9400009 b9000029 d65f03c0")
    assert "masked-value-word" in lift.features
    assert "@p0.@A" in body[0] and "@p0.@B" in body[0]
    assert "@p1.@A" in body[1] and "@p1.@B" in body[2]
    with pytest.raises(Gap, match="unspecified"):
        lower(layout, 0, "uint", (ref,), "b9400000 d65f03c0")
    with pytest.raises(Gap):
        lower(layout, 0, "void", (ref, "uint"), "b9000001 d65f03c0")


def test_unaligned_padded_subrecord_preserves_both_islands():
    layout = instance(("int", 16), (9, 20))
    lift, body = lower(layout, 0, "void", (0, 9), "b4000040 f8014001 d65f03c0")
    assert "masked-value-word" in lift.features
    assert any("slot1.@B" in s and ">> 32" in s for s in body)


def test_zero_out_padded_value_checks_full_coverage():
    layout = RegisteredLayout()
    out = ByReference(9, "out")
    _, body = lower(layout, 0, "void", (out,), "f900001f d65f03c0")
    assert body[:2] == ["@p0.@A = default;", "@p0.@B = default;"]
    with pytest.raises(Gap):
        lower(layout, 0, "void", (out,), "a9007c1f d65f03c0")
    with pytest.raises(Gap):
        lower(layout, 0, "void", (out,), "b800201f d65f03c0")


def test_typed_member_arguments_and_receivers_keep_original_storage():
    from grea.recovery.code.arm64.address_arguments import address_argument, field_address, value_receiver
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Lowerer, ManagedAddress, Value
    from .test_methods import definition

    layout = instance((2, 16))
    lift = Lowerer(layout, 0, definition(inputs=()), [], {}, ())
    frame = Frame()
    def argument(value, element, direction):
        return address_argument(lift, value, ByReference(element, direction), frame, [], {})

    root = Value(ManagedAddress(2, "in"), "src", 64)
    assert argument(root, 1, "in") == "in src.@First"
    with pytest.raises(Gap):
        argument(root, 1, "ref")
    assert argument(Value(ManagedAddress(2, "ref"), "dst", 64), "float", "ref") == "ref dst.@First.@A"
    assert argument(Value(2, "this", 64, receiver=True), 2, "ref") == "ref this"
    member = field_address(lift, Value(0, "obj", 64, nonnull=True), 24)
    assert argument(member, 1, "ref") == "ref obj.@slot0.@Second"
    assert value_receiver(lift, {"declaringType": 1}, 0, member, frame, [], {}, pc=4) == "obj.@slot0.@Second"
    with pytest.raises(Gap):
        argument(member, 2, "ref")
    with pytest.raises(Gap):
        argument(field_address(lift, Value(0, "obj", 64, nonnull=True), 28), 1, "ref")


def test_out_can_reuse_scalar_slots_but_not_a_live_argument_or_link():
    from grea.recovery.code.arm64.address_arguments import StackAddress, stack_argument
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Lowerer, Value, integer
    from .test_methods import definition

    lift = Lowerer(RegisteredLayout(), 0, definition(inputs=()), [], {}, ())
    frame = Frame()
    frame.adjust(-16)
    for at in (-16, -12):
        frame.store_slot(at, 4, integer(3, 32))
    address = StackAddress(-16, frame.stack_epoch)
    def bind(active):
        return stack_argument(lift, address, ByReference("double", "out"), frame, [], active)

    assert bind({}) == "v1"
    with pytest.raises(Gap, match="overlapping"):
        bind({(-12, 4): integer(0, 32)})
    frame.store_slot(-16, 4, Value("link", "", 32))
    with pytest.raises(Gap, match="overlapping"):
        bind({})


def test_d_spill_from_s_retains_only_the_low_lane():
    # A pending X spill must not supply the overwritten upper word.
    ops = "d10043ff f90003ff fd0003e0 "
    _, body = lower(RegisteredLayout(), 0, "float", ("float",), ops + "bd4003e0 910043ff d65f03c0")
    assert "@p0" in body[-1]
    for result, load in [("double", "fd4003e0"), ("uint", "b94007e0"), ("ulong", "f94003e0")]:
        with pytest.raises(Gap):
            lower(RegisteredLayout(), 0, result, ("float",), ops + load + " 910043ff d65f03c0")


def test_nested_base_field_keeps_declaring_type_and_extent():
    layout = RegisteredLayout(with_holder=True)
    layout.types[10].update(genericContainerIndex=-1, parentTypeIndex=11)
    layout.kind = layout.signature_kind
    layout.elf.data = layout.elf.data[:40] + layout.elf.data[44:48] + layout.elf.data[44:]
    lift, body = lower(layout, 10, "uint", (), "b9401400 d65f03c0")
    assert "Holder_T11" in body[0] and "@Data.@B" in body[0]
    assert lift.receiver_bases == {10: 11}
    layout.members[10] = (Field(100, 10, "overlap", "uint", 16),)
    with pytest.raises(Gap):
        lower(layout, 10, "uint", (), "b9401400 d65f03c0")


def test_stack_receiver_requests_only_its_own_erased_loop_slot():
    from grea.recovery.code.arm64.address_arguments import StackAddress, stack_receiver
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Lowerer
    from .test_address_arguments import fixture
    from .test_methods import definition

    layout, targets, _ = fixture()
    lift = Lowerer(layout, 0, definition(inputs=()), [], targets, ())
    frame = Frame()
    frame.adjust(-16)
    lift.loop_spill_candidates = {2: {(-8, 4): "uint", (-4, 4): "float"}}
    with pytest.raises(Gap, match="stack receiver storage"):
        stack_receiver(lift, 8, StackAddress(-8, frame.stack_epoch), frame, [], {})
    assert lift.loop_slot_candidates == {2: {(-8, 4): "uint"}}


def test_partial_q_reload_needs_both_s_lanes_before_simd_math():
    from .test_methods import definition, lower as instructions

    method = definition(inputs=("float", "float"), result="float")
    ops = ["sub sp, sp, #32", "str d0, [sp, #16]", "str d1, [sp]", "ldp q2, q1, [sp]"]
    tail = ["fmul v0.2s, v1.2s, v1.2s", "add sp, sp, #32", "ret"]
    _, body = instructions([*ops, "mov v1.s[1], v2.s[0]", *tail], method=method)
    assert any("NativeFloat.Multiply" in line for line in body)
    with pytest.raises(Gap):
        instructions([*ops, *tail], method=method)
    with pytest.raises(Gap):
        instructions([*ops, "mov v1.s[1], v2.s[1]", *tail], method=method)


def test_result_can_tail_call_only_a_verified_store_constructor():
    from grea.recovery.code.arm64.lowering import Lowerer
    from .test_aggregate_abi import code
    from .test_methods import definition

    layout = RegisteredLayout(with_holder=True)
    layout.members[5] = tuple(Field(71+i, 5, name, "ulong", 8*i) for i, name in enumerate("ABC"))
    target = dict(definition(2, ".ctor", False, "void", ("ulong",)*3), declaringType=5)
    source = definition(static=False, inputs=("ulong",)*3, result=5)
    def build(words, *, partial=False):
        layout.elf.data += code(words)
        layout.elf.extents = {0x2000: (len(layout.elf.data) - len(code(words)), len(code(words)))}
        ops = [("stp", "xzr, xzr, [x8]"), ("str", "xzr, [x8, #16]"), ("mov", "x0, x8"), ("b", "#0x2000")]
        if partial:
            del ops[1]
        ins = [(0x1000 + 4*i, op, args) for i, (op, args) in enumerate(ops)]
        return Lowerer(layout, 11, source, ins, {0x2000: target}, ()).lower()

    words = "a9000801 f9000803 d65f03c0"
    assert any("v0." in line and "ctor" in line for line in build(words))
    for change in ("f9400001 " + words, "a9000801 f9000c03 d65f03c0", "a9000821 f9000803 d65f03c0"):
        with pytest.raises(Gap):
            build(change)
    with pytest.raises(Gap):
        build(words, partial=True)


def test_auto_layout_stack_ref_uses_registered_members_only():
    from grea.recovery.code.arm64.address_arguments import StackAddress
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Lowerer, integer
    from grea.recovery.code.arm64.player_aggregates import abi_record
    from grea.recovery.code.arm64.stack_records import stack_record
    from .test_methods import definition

    layout = RegisteredLayout()
    layout.types[1]["flags"] = 0
    lift = Lowerer(layout, 0, definition(inputs=()), [], {}, ())
    frame = Frame()
    frame.adjust(-16)
    frame.store_slot(-8, 8, integer(0, 64))
    address = StackAddress(-8, frame.stack_epoch)
    assert stack_record(lift, 1, "ref", address, frame, [], {}) == "v1"
    with pytest.raises(Gap, match="alignment"):
        abi_record(lift, 1)
    layout.bits[1] &= ~0x400
    with pytest.raises(Gap):
        stack_record(lift, 1, "ref", address, frame, [], {})


def test_overlapping_record_arguments_share_one_local_and_one_writeback():
    from grea.recovery.code.arm64.address_arguments import StackAddress
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Lowerer, Value, integer
    from .test_methods import definition

    def project(offset):
        lift = Lowerer(RegisteredLayout(), 0, definition(inputs=()), [], {}, ())
        frame = Frame()
        frame.adjust(-32)
        for at in (-32, -24):
            frame.store_slot(at, 8, integer(0, 64))
        regs = {f"g{i}": Value(StackAddress(at, frame.stack_epoch), "", 64)
                for i, at in enumerate((-32 + offset, -32))}
        temps = {}
        params = [(ByReference(k, "ref"), "") for k in (1, 2)]
        args = lift.call_arguments(params, regs, frame=frame, lines=[], stack_temps=temps)
        assert args == ["ref v1.@Second", "ref v1"]
        assert list(temps) == [(-32, 16)]
        assert frame.slots[-24, 4].text == "v1.@Second.@A"

    project(8)
    with pytest.raises(Gap):
        project(4)


def test_nested_byte_view_is_a_single_explicit_word(tmp_path):
    import struct

    from grea.recovery.code.arm64.corpus import render
    from .test_explicit_words import union

    layout = union()
    data = bytearray(layout.elf.data)
    struct.pack_into("<I", data, 32, 20)
    layout.elf.data = bytes(data)
    layout.types[7]["fieldCount"] = 2
    word, *parts = layout.members[7]
    layout.members[7] = (word, Field(60, 7, "view", 8, 0))
    layout.members[8] = tuple(Field(f.index, 8, f.name, f.kind, f.offset) for f in parts)
    assert layout.payload(7) == word
    assert len(layout.value_record(7).leaves) == 1
    render(layout, {}, {word}, {7}, set(), tmp_path)
    source = (tmp_path / "Sources/Example/Aliased_T7.cs").read_text()
    assert source.count("FieldOffset(0)") == 2 and "Tiny_T8 @view" in source
    assert "byte @part3" in (tmp_path / "Sources/Example/Tiny_T8.cs").read_text()
    layout.members[8] = (*layout.members[8][:3], Field(65, 8, "alias", "object", 3))
    with pytest.raises(Gap):
        layout.value_record(7)


def test_integer_receiver_can_use_the_upper_word_of_a_zero_spill():
    from grea.recovery.code.arm64.address_arguments import StackAddress, stack_receiver
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Lowerer, Value, integer
    from .test_address_arguments import fixture
    from .test_methods import definition

    layout, targets, _ = fixture()
    lift = Lowerer(layout, 0, definition(inputs=()), [], targets, ())
    frame = Frame()
    frame.adjust(-16)
    address = StackAddress(-12, frame.stack_epoch)
    frame.store_slot(-16, 8, integer(0, 64))
    temps = {}
    assert stack_receiver(lift, 8, address, frame, [], temps) == "v1"
    assert list(temps) == [(-12, 4)] and frame.slots[-16, 4].immediate == 0
    for spill in (Value("ulong", "x", 64, defined_low=32), Value("object", "o", 64)):
        frame.store_slot(-16, 8, spill)
        with pytest.raises(Gap):
            stack_receiver(lift, 8, address, frame, [], {})


def test_narrow_reload_consumes_only_defined_bytes_of_a_wider_spill():
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Value, integer
    from grea.recovery.code.arm64.scalar_stack import narrow_stack_access

    frame, regs = Frame(), {}
    frame.adjust(-16)
    frame.store_slot(-16, 8, integer(1 << 40, 64))
    narrow_stack_access(frame, "ldrb", "w0, [sp, #5]", regs)
    assert regs["g0"].one_bit and "1u" in regs["g0"].text
    for spill in (Value("ulong", "x", 64, defined_low=32), Value("object", "o", 64)):
        frame.store_slot(-16, 8, spill)
        with pytest.raises(Gap):
            narrow_stack_access(frame, "ldrh", "w0, [sp, #3]", regs)
