"""Scalar word operations, bounded addressing, and argument slot proofs."""
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.corpus import scan
from grea.recovery.code.arm64.layout import Field, Gap
from grea.recovery.code.arm64.lowering import Lowerer
from .test_methods import Layout, definition, lower


def test_bitfield_insert_only_reads_observable_bits():
    method = definition(inputs=("uint", "ulong"), result="ulong")
    lift, body = lower(["bfi x0, x1, #32, #32", "ret"], method=method)
    assert lift.features == {"integer-bfi"}
    assert "4294967295" in body[-1]
    with pytest.raises(Gap, match="unspecified high bits"):
        lower(["bfi x0, x1, #16, #32", "ret"], method=method)
    with pytest.raises(Gap, match="argument extension"):
        lower(["bfi x0, x1, #32, #32", "ret"], method=definition(inputs=("byte", "ulong"), result="ulong"))


def test_shifted_register_and_condition_flags_keep_width():
    lift, body = lower(["add w8, w0, w1, asr #3", "adds w8, w8, #1", "csetm w0, vs", "ret"],
                       method=definition(inputs=("int", "int")))
    assert lift.features == {"shifted-register", "arithmetic", "integer-condition-flags", "conditional-csetm"}
    assert ">> 3" in "\n".join(body)
    assert "2147483648u" in "\n".join(body)
    assert "4294967295u" in "\n".join(body)


def test_bounded_table_requires_the_matching_guard_and_all_entries(monkeypatch):
    monkeypatch.setattr(Layout, "elf", SimpleNamespace(constant=lambda address, size: {
        (8192, 4): 11, (8196, 4): 22, (8200, 4): 33,
    }.get((address, size))))
    ops = ["cmp w0, #2", "b.hi #0x1014", "adrp x8, #0x2000",
           "ldr w0, [x8, w0, sxtw #2]", "ret", "mov w0, wzr", "ret"]
    lift, body = lower(ops, method=definition(inputs=("uint",)))
    assert "bounded-immutable-indexed-load" in lift.features
    assert "11u" in body[-1] and "33u" in body[-1]
    with pytest.raises(Gap, match="unsupported memory addressing"):
        lower([ops[0], "b.lo #0x1014", *ops[2:]], method=definition(inputs=("uint",)))
    with pytest.raises(Gap, match="unproven immutable"):
        lower(["cmp w0, #3", *ops[1:]], method=definition(inputs=("uint",)))


def test_conditional_offsets_and_writeback_keep_typed_receivers():
    method = definition(static=False, inputs=("int",))
    lift, body = lower(["cmp w1, #0", "mov w8, #0x10", "mov w9, #0x14", "csel x8, x8, x9, eq",
                        "ldr w0, [x0, x8]", "ret"], method=method)
    assert "conditional-register-offset" in lift.features
    assert "    var v1 = this.@first;" in body and "    var v2 = this.@second;" in body
    lift, body = lower(["ldr w8, [x0, #0x10]!", "ldr w0, [x0, #4]", "ret"], method=method)
    assert "typed-memory-writeback" in lift.features
    assert body == ["var v1 = this.@first;", "var v2 = this.@second;", "return v2;"]
    with pytest.raises(Gap, match="writeback"):
        lower(["ldr x0, [x0, #0x10]!", "ret"], method=method)


def test_private_stack_addresses_and_narrow_spills_check_extents():
    ops = ["sub sp, sp, #16", "strh w0, [sp, #2]", "add x8, sp, #2",
           "ldrsh w0, [x8]", "add sp, sp, #16", "ret"]
    lift, body = lower(ops)
    assert "private-stack-address" in lift.features
    assert "(short)" in body[-1]
    with pytest.raises(Gap, match="uninitialized or overlapping"):
        lower([*ops[:3], "ldr w0, [x8]", *ops[4:]])
    with pytest.raises(Gap, match="outside private frame"):
        lower([*ops[:3], "add sp, sp, #16", "ldrsh w0, [x8]", "ret"])


def test_scalar_stack_arguments_only_read_declared_incoming_and_outgoing_slots():
    method = definition(inputs=("int",) * 9)
    lift, body = lower(["ldr w0, [sp]", "ret"], method=method)
    assert "incoming-stack-argument" in lift.features
    assert body == ["return @p8;"]
    with pytest.raises(Gap, match="outside private frame"):
        lower(["ldr x0, [sp]", "ret"], method=method)
    with pytest.raises(Gap, match="outside private frame"):
        lower(["str w0, [sp]", "ret"], method=method)
    callee = definition(2, inputs=("int",) * 9)
    ops = ["str x30, [sp, #-0x10]!", "str w0, [sp, #8]",
           "mov w1, wzr", "mov w2, wzr", "mov w3, wzr", "mov w4, wzr",
           "mov w5, wzr", "mov w6, wzr", "mov w7, wzr", "bl #0x2000",
           "ldr x30, [sp], #0x10", "ret"]
    with pytest.raises(Gap, match="unproven outgoing"):
        lower(ops, targets={0x2000: callee})
    ops[:2] = ["sub sp, sp, #16", "str x30, [sp, #8]", "str w0, [sp]"]
    ops[-2:] = ["ldr x30, [sp, #8]", "add sp, sp, #16", "ret"]
    lift, body = lower(ops, targets={0x2000: callee})
    assert "outgoing-stack-argument" in lift.features
    assert body[0].endswith("0u), @p0);")
    with pytest.raises(Gap, match="uninitialized or overlapping"):
        lower([*ops[:-3], "ldr w0, [sp]", *ops[-3:]], targets={0x2000: callee})


def test_registered_field_prefix_is_a_read_only_bit_slice(monkeypatch):
    monkeypatch.setattr(Layout, "field_map", lambda self, owner: {16: Field(0, 0, "word", "long", 16)})
    method = definition(static=False, inputs=())
    lift, body = lower(["ldrsh w0, [x0, #16]", "ret"], method=method)
    assert "integer-field-prefix" in lift.features
    assert body == ["var v1 = (int)((short)(this.@word));", "return v1;"]
    with pytest.raises(Gap, match="field access width"):
        lower(["strh wzr, [x0, #16]", "ret"], method=method)


def test_long_extent_is_decoded_but_path_expansion_has_a_hard_budget():
    method = definition() | {"token": "0x06000001"}
    layout = Layout()
    layout.methods = [method]
    layout.assembly = ["Fixture"]
    layout.names = [("", "Fixture")]
    layout.method_address = lambda method: 0x1000
    data = bytes.fromhex("1f2003d5") * 1040 + bytes.fromhex("c0035fd6")
    elf = SimpleNamespace(extents={0x1000: (0, len(data))}, data=data)
    rows, _, _ = scan(layout, elf, {"Fixture"}, None)
    assert rows[0]["status"] == "generated"
    operations = [(0x1000, "cmp", "w0, #0"), (0x1004, "b.eq", "#0x100c"),
                  (0x1008, "nop", "")]
    operations.extend((0x100c + i * 4, "nop", "") for i in range(1037))
    operations.append((operations[-1][0] + 4, "ret", ""))
    lift = Lowerer(layout, 0, method, operations, {}, ())
    with pytest.raises(Gap, match="control-flow expansion limit"):
        lift.lower()
    assert lift.steps == len(operations) + 1


def test_string_table_uses_only_initialized_relocated_literal_slots():
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Value
    from grea.recovery.code.arm64.scalar_addressing import select_string_slot, string_slot_table

    base = Value("literal-address", "", 64, address=0x2000)
    frame = Frame()
    frame.initialized = frozenset({0x3000, 0x3010})
    lowerer = SimpleNamespace(features=set(), locals=0, local_prefix="v", global_memory=SimpleNamespace(
        index=SimpleNamespace(pointer={0x2000: 0x3000, 0x2008: 0x3010}.get,
                              direct_slot=lambda address: (address, 5, 1)),
        slot_value=lambda address: Value("string", '"' + str(address) + '"', 64)))
    value = string_slot_table(lowerer, base, "@index", "x0", 2, frame)
    regs, lines = {}, []
    select_string_slot(lowerer, "ldr", "x0", value, 0, regs, lines)
    assert lines == ['var v1 = ((@index) == 0u ? "12288" : "12304");']
    assert regs["g0"].literal_slot == -1
    with pytest.raises(Gap, match="indexed string slot consumer"):
        select_string_slot(lowerer, "ldr", "x0", value, 8, regs, lines)
    assert string_slot_table(lowerer, base, "@index", "x0", 3, frame) is None
    lowerer.global_memory.index.direct_slot = lambda address: (address, 1, 1)
    assert string_slot_table(lowerer, base, "@index", "x0", 2, frame) is None


def test_full_vector_spills_keep_both_words_and_invalidate_overlaps():
    method = definition(inputs=(), result="ulong")
    start = ["sub sp, sp, #32", "movi v0.16b, #0xab", "stur q0, [sp, #8]"]
    _, body = lower([*start, "ldr x0, [sp, #16]", "add sp, sp, #32", "ret"], method=method)
    assert body == [f"return {0xabababababababab}UL;"]
    with pytest.raises(Gap, match="full vector"):
        lower([start[0], "movi v0.8b, #0xab", start[2]], method=method)
    with pytest.raises(Gap, match="uninitialized or overlapping"):
        lower([*start, "str w1, [sp, #12]", "ldur q1, [sp, #8]"], method=method)
    with pytest.raises(Gap, match="vector stack lanes"):
        lower([start[0], "stp x0, xzr, [sp]", "ldr q1, [sp]"], method=definition(inputs=("object",)))
    with pytest.raises(Gap, match="outside private frame"):
        lower([*start, "str q0, [sp, #24]"], method=method)


def test_word_spill_truncates_but_does_not_invent_unknown_high_bits():
    _, body = lower(["str w0, [sp, #-16]!", "ldr w0, [sp], #16", "ret"],
                    method=definition(inputs=("ulong",), result="uint"))
    assert "(uint)" in body[-1]
    with pytest.raises(Gap, match="unspecified high bits"):
        lower(["str x0, [sp, #-16]!", "ldr x0, [sp], #16", "ret"])


def test_partial_q_spill_exposes_only_known_lanes_and_kills_old_slots():
    start = ["sub sp, sp, #16", "str q0, [sp]"]
    end = ["add sp, sp, #16", "ret"]
    scalar = definition(inputs=("float",), result="float")
    for reload in ("ldr q0, [sp]", "ldr s0, [sp]"):
        _, body = lower([*start, "fmov s0, wzr", reload, *end], method=scalar)
        assert body[-1] == "return @p0;"
    with pytest.raises(Gap, match="width mismatch"):
        lower([*start, "ldr q0, [sp]", *end], method=definition(inputs=("float",), result="double"))
    with pytest.raises(Gap, match="uninitialized or overlapping"):
        lower([*start, "str wzr, [sp, #12]", "ldr q0, [sp]", *end], method=scalar)
    with pytest.raises(Gap, match="unproven vector stack lanes"):
        lower([start[0], "str xzr, [sp]", "str q1, [sp]", "ldr x0, [sp]", *end], method=scalar)
    with pytest.raises(Gap, match="unbound register"):
        lower([start[0], "str q1, [sp]", "ldr q0, [sp]", *end], method=scalar)
