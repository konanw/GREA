"""Address arguments must preserve the referent, writes and native lifetime."""

from collections import defaultdict
import os
import shutil
import struct
import subprocess

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
import pytest

from grea.recovery.code.arm64.corpus import render
from grea.recovery.code.arm64.layout import ByReference, Field, Gap, method_name
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.player_specializations import projected_signature_kind

from .test_aggregate_abi import RegisteredLayout, code
from .test_methods import definition

REF, OUT, IN = (ByReference("uint", mode) for mode in ("ref", "out", "in"))
RET = "d65f03c0"
# Isolated AArch64 methods at their linked addresses.
BODIES = [
    ("FieldRef", 0x1000, 0, False, "void", (), "91004000 14000021"),
    ("FieldOut", 0x1008, 0, False, "void", (), "91004000 14000023"),
    ("ForwardOut", 0x1010, 0, True, "void", (OUT,), "14000022"),
    ("StackRef", 0x1014, 0, True, "uint", ("uint",),
     "d10083ff a9017bf3 b9000fe0 910033e0 94000019 b9400fe0 a9417bf3 910083ff " + RET),
    ("StackOut", 0x1038, 0, True, "uint", (),
     "d10083ff a9017bf3 910033e0 94000015 b9400fe0 a9417bf3 910083ff " + RET),
    ("FieldIn", 0x1058, 0, False, "uint", (), "91004000 14000012"),
    ("RecordRef", 0x1060, 0, False, "void", (), "91006000 14000012"),
    ("ForwardValue", 0x1068, 0, True, "uint", (5,), "14000015"),
    ("ScalarReceiver", 0x106c, 0, False, "uint", (), "91004000 14000015"),
    ("RecordReceiver", 0x1074, 0, False, "uint", (), "91006000 14000015"),
    ("NestedField", 0x107c, 0, False, "uint", (), "91007000 b9400000 " + RET),
    ("Ref", 0x1088, 0, True, "void", (REF,), "b9400008 11000508 b9000008 " + RET),
    ("Out", 0x1098, 0, True, "void", (OUT,), "528000e8 b9000008 " + RET),
    ("In", 0x10a4, 0, True, "uint", (IN,), "b9400000 " + RET),
    ("Record", 0x10ac, 0, True, "void", (ByReference(5, "ref"),), "b9400408 11000508 b9000408 " + RET),
    ("Value", 0x10bc, 0, True, "uint", (5,), "b9401400 " + RET),
    ("Wrapper", 0x10c4, 8, False, "uint", (), "b9400000 " + RET),
    ("Getter", 0x10cc, 5, False, "uint", (), "b9400400 " + RET),
    ("UpdatedField", 0x1114, 0, False, "void", (), "f8430c09 17fffff2"),
    ("StackValue", 0x1120, 0, False, "uint", (),
     "d10083ff f9000ffe 91006000 3dc00000 f9400809 3d8003e0 f9000be9 910003e0 97ffffdf f9400ffe 910083ff " + RET),
    ("Flag", 0x1160, 0, True, "void", (ByReference("bool", "out"),), "52800029 39000009 " + RET),
    ("StackFlag", 0x1170, 0, True, "uint", (),
     "f81f0ffe 910033e0 390033ff 97fffff9 394033e0 f84107fe " + RET),
    ("ClearField", 0x10d4, 0, False, "void", (), "9100c000 14000002"),
    ("Clear", 0x10e0, 0, True, "void", (ByReference(0, "ref"),), "f900001f " + RET),
    ("OutString", 0x10e8, 0, True, "void", (ByReference("string", "out"),), "f900001f " + RET),
    ("StackString", 0x10f0, 0, True, "bool", (),
     "f81f0ffe 910023e0 f90007ff 97fffffb f94007e0 f100001f 1a9f17e0 f84107fe " + RET),
    ("StackReceiver", 0x1200, 0, True, "uint", ("uint",),
     "d10083ff a9017bf3 b9000fe0 910033e0 94000005 b9400fe0 a9417bf3 910083ff " + RET),
    ("RebasedReceiver", 0x1260, 0, False, "uint", (), "b8410c08 17ffff98"),
    ("ConditionalField", 0x1240, 0, False, "uint", (), "f9401801 91004009 9100402a f100003f 9a8a0128 b9400100 " + RET),
    ("Mutate", 0x1224, 8, False, "void", (), "b9400008 11000508 b9000008 " + RET),
    ("StackRecordRef", 0x1300, 0, True, "uint", ("uint",),
     "d10083ff f9000ffe 290003ff a900ffff 910003e0 97ffff66 b94007e0 f9400ffe 910083ff " + RET),
    ("StackRecordThis", 0x1340, 0, True, "uint", ("uint",),
     "d10083ff f9000ffe 290003ff a900ffff 910003e0 97ffff5e f9400ffe 910083ff " + RET),
    ("StackRecordOut", 0x1380, 0, True, "uint", ("uint",),
     "d10083ff f9000ffe 2a0003e1 910003e0 9400000c b94007e0 f9400ffe 910083ff " + RET),
    ("Fill", 0x13c0, 0, True, "void", (ByReference(5, "out"), "uint"),
     "2900041f a900fc1f " + RET),
    ("ByValueGetter", 0x14c0, 0, True, "uint", (5,), "17ffff03"),
    # Refresh a private ref argument, call, then reload the writeback three times.
    ("LoopRef", 0x1400, 0, True, "uint", ("uint",),
     "d10083ff a9017bf3 52800073 b9000fe0 910033e0 97ffff1d b9400fe0 71000673 54ffff61 a9417bf3 910083ff " + RET),
    ("CarryRef", 0x1440, 0, True, "uint", ("uint",),
     "d10083ff a9017bf3 52800073 b9000fe0 910033e0 97ffff0d b9400fe0 71000673 54ffff81 a9417bf3 910083ff " + RET),
    ("CarryOut", 0x1480, 0, True, "bool", (),
     "d10083ff a9017bf3 52800073 f90007ff 910023e0 97ffff15 71000673 54ffffa1 f94007e0 f100001f "
     "1a9f17e0 a9417bf3 910083ff " + RET),
    # Pack the input into the high W of an X spill. Both loop headers
    # carry the six fields after a ref call increments the second field.
    ("CarryRecord", 0x17a0, 0, True, "uint", ("uint",),
     "d10103ff a9027bf3 a90357f4 2a0003e8 d3607d08 f90003e8 a900ffff 52800053 52800054 910003e0 "
     "97fffe39 71000694 54ffffa1 71000673 54ffff41 b94007e0 a94357f4 a9427bf3 910103ff " + RET),
    # Read the prior trip's word, then overwrite the same slot.
    ("CarrySpill", 0x1840, 0, True, "uint", ("uint",),
     "d10043ff b90003e0 52800061 b94003e2 11000442 b90003e2 71000421 54ffff81 b94003e0 910043ff " + RET),
    ("Result", 0x1500, 0, True, 5, ("uint",), "2900011f a900fd1f " + RET),
    ("UseResult", 0x1540, 0, True, "uint", ("uint",),
     "d10083ff f9000ffe 910003e8 97ffffed b94007e0 f9400ffe 910083ff " + RET),
    # The x8 buffer first exists inside the loop and is fully redefined
    # by the call each time. The next argument comes from the last result.
    ("LoopResult", 0x1800, 0, True, "uint", ("uint",),
     "d100c3ff a9027bf3 52800073 910003e8 97ffff3c b94007e0 11000400 71000673 54ffff61 "
     "a9427bf3 9100c3ff " + RET),
    ("Both", 0x1580, 0, True, "void", ("uint", OUT, OUT), "b9000020 11000400 b9000040 " + RET),
    ("Adjacent", 0x15c0, 0, True, "uint", ("uint",),
     "f81f0ffe f90007ff 910033e1 910023e2 97ffffec b9400be0 f84107fe " + RET),
    ("StackPadded", 0x1600, 0, True, "uint", ("uint",),
     "d10083ff f9000ffe a9007fff b90013e0 910003e0 9400000b f9400ffe 910083ff " + RET),
    ("SplitReceiver", 0x1680, 0, True, "uint", ("uint",),
     "d10083ff f9000ffe 2a0003e8 aa088108 f90007e8 910023e8 b27e0100 97fffee2 "
     "294127e8 4a090100 f9400ffe 910083ff " + RET),
    ("HalfOut", 0x1a00, 0, True, "uint", (),
     "f81f0ffe f90007ff 910033e0 97fffda3 294107e0 0b010000 f84107fe " + RET),
    ("SplitLast", 0x1a40, 0, True, "uint", ("uint",),
     "d10083ff f9000ffe a9007fff f9000bff 79002fe0 910003e0 97fffd99 f9400ffe 910083ff " + RET),
    ("PaddedLast", 0x1640, 0, True, "uint", (11,), "b9401000 " + RET),
    ("FloatBits", 0x1700, 12, False, "uint", (), "b9400000 " + RET),
    ("FloatSlot", 0x1740, 0, True, "uint", ("uint",),
     "f81f0ffe b9000fe0 910033e0 97ffffed f84107fe " + RET),
    # Recompute the address of the same field on each iteration.
    ("LoopField", 0x1880, 0, False, "void", (),
     "52800048 91004009 b940012a 1100054a b900012a 71000508 54ffff61 " + RET),
    ("LoopFieldOut", 0x18c0, 0, False, "void", (),
     "a9be7bf3 f9000bf4 aa0003f3 52800054 91004260 97fffdf1 71000694 54ffffa1 f9400bf4 a8c27bf3 " + RET),
    # Seven S arguments leave no room for the pair. Its two members
    # occupy [sp, sp+8), followed by a float in the low word of an X spill.
    ("SpilledFloat", 0x1b00, 0, True, "uint", ("uint",),
     "d10083ff f9000ffe 2a0003e0 a90003ff 1e270000 1e270001 1e270002 1e270003 "
     "1e270004 1e270005 1e270006 94000005 f9400ffe 910083ff " + RET),
    ("AfterPair", 0x1b40, 0, True, "uint", ("float",) * 7 + (1, "float"), "bd400be0 1e260000 " + RET),
    # RELOAD and store the out reference in the loop. Its declared type
    # is a retry hint only; the preheader stores a full null first.
    ("SpilledOut", 0x1b80, 0, True, "bool", (),
     "d10083ff a9017bf3 52800073 f90007ff 910023e0 97fffd55 f94007e8 f90007e8 71000673 54ffff61 "
     "f94007e0 f100001f 1a9f17e0 a9417bf3 910083ff " + RET),
    ("PrivateMutation", 0x1bc0, 0, True, "uint", (5,),
     "a9bf7bf3 aa0003f3 52800028 b9000408 97fffd37 b9400660 a8c17bf3 " + RET),
    ("ByteGetter", 0x1c00, 13, False, "uint", (), "39400000 " + RET),
    ("ByteCaller", 0x1c40, 0, True, "uint", ("uint",),
     "f81f0ffe 390033e0 910033e0 97ffffed f84107fe " + RET),
    ("HalfRef", 0x1a80, 0, True, "uint", (),
     "f81f0ffe f90007ff 910033e0 97fffd7f 294107e0 0b010000 f84107fe " + RET),
    ("ZeroReceiver", 0x1c80, 0, True, "uint", (),
     "f81f0ffe f90007ff 910023e0 97fffd66 294107e0 0b010000 f84107fe " + RET),
    ("ConstructResult", 0x1cc0, 0, False, 14, ("ulong",)*3,
     "a9007d1f f900091f aa0803e0 1400000d"),
    (".ctor", 0x1d00, 14, False, "void", ("ulong",)*3, "a9000801 f9000803 " + RET),
]


def fixture():
    layout = RegisteredLayout()
    layout.members[0] = (Field(98, 0, "Slot", "uint", 16), Field(99, 0, "Data", 5, 24),
                         Field(100, 0, "Child", 0, 48))
    layout.members[8] = (Field(97, 8, "Value", "uint", 0),)
    raw = bytearray(layout.elf.data)
    struct.pack_into("<I", raw, 0, 56)
    struct.pack_into("<I", raw, 8 * 4, 20)
    layout.types.append(dict(name="Gapped", flags=8, genericContainerIndex=-1))
    layout.bits.append(0xc01)
    layout.names[11] = ("", "Gapped")
    layout.assembly[11] = "Example"
    raw.extend(struct.pack("<I", 40))
    layout.members[11] = (Field(101, 11, "Flag", "bool", 0), Field(102, 11, "Id", "uint", 4),
                          Field(103, 11, "Tag", "string", 8), Field(104, 11, "Last", "uint", 16))
    layout.types.append(dict(name="SingleField", flags=8, genericContainerIndex=-1))
    layout.bits.append(0xc01)
    layout.names[12] = ("", "SingleField")
    layout.assembly[12] = "Example"
    raw.extend(struct.pack("<I", 20))
    layout.members[12] = (Field(105, 12, "Number", "float", 0),)
    layout.types.append(dict(name="TinyByte", flags=8, genericContainerIndex=-1))
    layout.bits.append(0xc01)
    layout.names[13] = ("", "TinyByte")
    layout.assembly[13] = "Example"
    raw.extend(struct.pack("<I", 17))
    layout.members[13] = (Field(106, 13, "Number", "byte", 0),)
    layout.types.append(dict(name="Words", flags=8, genericContainerIndex=-1))
    layout.bits.append(0xc01)
    layout.names[14] = ("", "Words")
    layout.assembly[14] = "Example"
    raw.extend(struct.pack("<I", 40))
    layout.members[14] = tuple(Field(107+i, 14, name, "ulong", 8*i) for i, name in enumerate("ABC"))
    layout.elf.extents = {}
    targets, entries = {}, {}
    for index, (name, address, owner, static, kind, params, words) in enumerate(BODIES):
        method = dict(definition(index, name, static, kind, params), declaringType=owner)
        body = code(words)
        layout.elf.extents[address] = (len(raw), len(body))
        targets[address] = method
        entries[name] = address, method, body
        raw.extend(body)
    layout.elf.data = bytes(raw)
    return layout, targets, entries


def carried_bodies(layout, targets):
    from grea.recovery.code.arm64.corpus import scan

    layout.methods = [dict(method, token=0x06000001 + method["index"], address=address)
                      for address, method in targets.items()]
    layout.method_address = lambda method: method["address"]
    layout.kind = layout.signature_kind
    selection = {m["index"] for m in layout.methods if m["name"] in ("CarryRef", "CarryOut", "CarryRecord", "CarrySpill", "SpilledOut")}
    rows, candidates, _ = scan(layout, layout.elf, {"Example"}, selection)
    assert candidates.keys() == selection, rows
    return candidates


def test_retry_infers_only_the_stack_type_and_validates_the_entry():
    layout, targets, entries = fixture()
    candidates = carried_bodies(layout, targets)
    assert all("loop-stack-phi" in candidate.features for candidate in candidates.values())
    for name in ("CarryRef", "CarryOut", "CarryRecord"):
        with pytest.raises(Gap, match="unstable loop stack slots"):
            project(layout, targets, entries[name])
    # A nonzero bit pattern cannot initialize a reference local.
    address, method, body = entries["CarryOut"]
    instructions = [(pc, op, args) for pc, _, op, args in
                    Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(body, address)]
    instructions[3] = (address + 12, "str", "x19, [sp, #8]")
    lift = Lowerer(layout, 0, method, instructions, targets, ())
    lift.loop_slot_types = {4: {(-24, 8): "string"}}
    with pytest.raises(Gap, match="unstable loop stack slots"):
        lift.lower()


def test_loop_record_requires_defined_words_and_never_splits_references():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Value
    from grea.recovery.code.arm64.scalar_control_flow import bind_loop_slots

    frame = Frame()
    frame.adjust(-16)
    lift = SimpleNamespace(loop_slot_types={0: {(-12, 4): "uint"}}, layout=RegisteredLayout(),
                           locals=0, local_prefix="v", features=set())
    for word in (Value("ulong", "x", 64, defined_low=32), Value("string", "s", 64),
                 Value("ulong", "x", 64, high_unknown=True)):
        frame.store_slot(-16, 8, word)
        with pytest.raises(Gap, match="unstable loop stack slots"):
            bind_loop_slots(lift, 0, frame, [])
    frame.store_slot(-16, 8, Value("ulong", "x", 64))
    lines = []
    bind_loop_slots(lift, 0, frame, lines)
    assert ">> 32" in lines[0]
    lift.loop_slot_types = {0: {(-12, 4): "float"}}
    lift.fp_ops = set()
    bind_loop_slots(lift, 0, frame, lines)
    assert "NativeFloat.FromBits" in lines[-1]
    with pytest.raises(Gap, match="uninitialized"):
        frame.load_slot(-16, 4)


def test_loop_indirect_buffer_does_not_initialize_an_earlier_read():
    layout, targets, entries = fixture()
    lift, _ = project(layout, targets, entries["LoopResult"])
    assert {"private-stack-indirect-result", "structured-loop"} <= lift.features
    assert "loop-stack-phi" not in lift.features
    address, method, body = entries["LoopResult"]
    instructions = [(pc, op, args) for pc, _, op, args in
                    Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(body, address)]
    instructions[3] = (address + 12, "ldr", "w0, [sp, #4]")
    with pytest.raises(Gap, match="uninitialized"):
        Lowerer(layout, 0, method, instructions, targets, ()).lower()


def project(layout, targets, entry):
    address, method, body = entry
    decoded = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm_lite(body, address)
    ops = [(pc, op, args) for pc, _, op, args in decoded]
    lower = Lowerer(layout, method["declaringType"], method, ops, targets, ())
    return lower, lower.lower()


@pytest.mark.parametrize(("name", "needle"), [
    ("ByteCaller", "new TinyByte_T13"),
    ("FloatSlot", "NativeFloat.FromBits"), ("HalfRef", "ref v1"),
    ("StackPadded", "new Gapped_T11 { @Flag = false"),
    ("UpdatedField", "ref this.@Child"), ("StackValue", "new Large_T5"), ("StackFlag", "out v1"),
    ("ClearField", "ref this.@Child"), ("StackString", "out v1"),
    ("FieldRef", "ref this.@Slot"), ("FieldOut", "out this.@Slot"), ("ForwardOut", "out @p0"),
    ("LoopFieldOut", "out this.@Slot"),
    ("StackRef", "ref v1"), ("StackOut", "out v1"), ("FieldIn", "in this.@Slot"),
    ("RecordRef", "ref this.@Data"), ("ForwardValue", "Value_M15(@p0)"),
    ("ScalarReceiver", "new Tiny_T8 { @Value = this.@Slot }"),
    ("RecordReceiver", "this.@Data.Getter_M17()"), ("NestedField", "this.@Data.@B"),
    ("StackReceiver", "return v1.@Value;"),
    ("StackRecordRef", "ref v1"), ("StackRecordThis", "v1.Getter_M17()"),
    ("StackRecordOut", "out v1"), ("ByValueGetter", "@p0.Getter_M17()"),
    ("UseResult", "return v1.@B;"),
    ("Adjacent", "out v1, out v2"), ("HalfOut", "out v1"), ("SplitLast", "new Large_T5"),
])
def test_call_uses_the_proven_storage(name, needle):
    layout, targets, entries = fixture()
    _, body = project(layout, targets, entries[name])
    assert needle in "\n".join(body)


def test_loop_field_requires_a_unique_registered_slot():
    layout, targets, entries = fixture()
    lift, body = project(layout, targets, entries["LoopField"])
    assert "loop-field-address" in lift.features and "this.@Slot =" in "\n".join(body)
    layout.types[0]["flags"] = 16
    with pytest.raises(Gap, match="explicit layout"):
        project(layout, targets, entries["LoopField"])
    layout.types[0]["flags"] = 0
    layout.members[0] += (Field(106, 0, "Overlap", "ushort", 18),)
    with pytest.raises(Gap, match="overlap"):
        project(layout, targets, entries["LoopField"])


@pytest.mark.parametrize(("kind", "ops", "reason"), [
    ((), ["add x0, x0, #0x11", "b #0x1088"], "field layout"),
    ((0,), ["add x0, x0, #0x10", "b #0x1088"], "non-null field address"),
    ((0,), ["mov w8, #2", "add x9, x0, #16", "str wzr, [x9]", "subs w8, w8, #1", "b.ne #0x2004", "ret"],
     "non-null loop field address"),
    ((ByReference(0, "out"),), ["ldr x1, [x0]", "ret"], "unassigned out"),
    ((ByReference(0, "ref"),), ["add x0, x0, #16", "ret"], "outside its referent"),
    ((ByReference(0, "ref"),), ["str wzr, [x0]", "ret"], "field access width"),
    ((ByReference("object", "ref"),), ["b #0x10e0"], "unproven address argument"),
    ((), ["sub sp, sp, #16", "mov x0, sp", "mov x1, #1", "str x1, [sp]", "b #0x10e8"],
     "unproven private reference slot"),
    ((IN,), ["b #0x1088"], "unproven address argument"),
    ((IN,), ["str wzr, [x0]", "ret"], "read-only managed address"),
    ((OUT,), ["b #0x1088"], "unassigned out parameter"),
    ((), ["sub sp, sp, #32", "mov x0, sp", "str wzr, [sp]", "stp xzr, xzr, [sp, #8]",
          "bl #0x1640"], "indirect argument word"),
    ((), ["sub sp, sp, #32", "mov x0, sp", "mov x1, #2", "stp x1, xzr, [sp]", "str xzr, [sp, #16]",
          "bl #0x1640"], "boolean"),
    ((), ["sub sp, sp, #32", "mov x0, sp", "stp xzr, xzr, [sp]", "bl #0x10bc"], "indirect argument word"),
    ((), ["sub sp, sp, #32", "mov x0, sp", "stp xzr, xzr, [sp]", "str xzr, [sp, #16]",
          "bl #0x10bc", "ldr x1, [sp]"], "uninitialized or overlapping"),
    ((), ["sub sp, sp, #16", "mov x0, sp", "add sp, sp, #16", "b #0x1098"], "private stack argument"),
    ((), ["sub sp, sp, #16", "mov x0, sp", "b #0x1088"], "unassigned private stack argument"),
    ((), ["sub sp, sp, #16", "str xzr, [sp]", "add x0, sp, #4", "b #0x1098"], "unrestored stack"),
    ((), ["sub sp, sp, #16", "str x30, [sp]", "add x0, sp, #4", "b #0x1098"], "overlapping private stack argument"),
    ((), ["sub sp, sp, #16", "str xzr, [sp]", "mov x0, sp", "bl #0x1700"], "stack receiver storage"),
    ((), ["sub sp, sp, #16", "mov x0, sp", "bl #0x1224"], "stack receiver storage"),
    ((), ["sub sp, sp, #16", "mov x0, sp", "bl #0x13c0"], "private stack argument"),
    ((), ["sub sp, sp, #16", "mov x8, sp", "bl #0x1500"], "address result"),
    ((), ["sub sp, sp, #32", "add x8, sp, #1", "bl #0x1500"], "address result"),
    ((), ["sub sp, sp, #32", "mov x8, sp", "sub sp, sp, #16", "bl #0x1500"], "address result"),
    ((), ["sub sp, sp, #32", "mov x0, sp", "str xzr, [sp]", "bl #0x10ac"], "private stack argument"),
    ((), ["sub sp, sp, #32", "mov x0, sp", "str x30, [sp]", "bl #0x13c0"], "overlapping private"),
    ((), ["sub sp, sp, #32", "mov x0, sp", "sub sp, sp, #16", "bl #0x13c0"], "private stack argument"),
    ((), ["sub sp, sp, #16", "str x30, [sp]", "mov x0, sp", "bl #0x1224"], "stack receiver storage"),
    ((), ["sub sp, sp, #16", "str wzr, [sp]", "mov x0, sp", "sub sp, sp, #16", "bl #0x1224"],
     "stack receiver storage"),
])
def test_rejects_unproven_call_or_storage(kind, ops, reason):
    layout, targets, _ = fixture()
    method = definition(static=bool(kind) or ops[0].startswith("sub"), result="void", inputs=kind)
    instructions = [(0x2000 + 4 * i, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
    with pytest.raises(Gap, match=reason):
        Lowerer(layout, 0, method, instructions, targets, ()).lower()


@pytest.mark.parametrize("words", [
    "b9000401",  # store
    "b9401800",  # just past the record
    "b9400408",  # leaves the receiver address in x0
    "f9400000",  # wrong bank and width
    "b9400400 94000001",  # nested call
])
def test_by_value_receiver_requires_a_complete_readonly_getter(words):
    layout, targets, entries = fixture()
    data = code(words + " " + RET)
    layout.elf.extents[0x10cc] = (len(layout.elf.data), len(data))
    layout.elf.data += data
    with pytest.raises(Gap, match="value-type call receiver"):
        project(layout, targets, entries["ByValueGetter"])


def test_signed_in_descriptor_needs_readonly_storage():
    layout, _, _ = fixture()
    layout.descriptor = lambda _: (0, 0x20080001)
    assert projected_signature_kind(layout.signature_registration.__class__(layout=layout, elf=layout.elf), 0) == ByReference("int", "in")


@pytest.mark.skipif(os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1", reason="requires Unicorn and the .NET 8 SDK")
def test_address_patterns_match_unicorn(tmp_path):
    unicorn = pytest.importorskip("unicorn")
    from unicorn import arm64_const as abi

    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip(".NET SDK unavailable")
    layout, targets, entries = fixture()
    methods, fields, types = defaultdict(list), set(), set()
    fp_ops = set()
    carried = carried_bodies(layout, targets)
    for name, entry in entries.items():
        if candidate := carried.get(entry[1]["index"]):
            methods[0].append((candidate.signature, candidate.body, "synthetic AArch64 body"))
            fields.update(candidate.fields)
            types.update(candidate.types)
            continue
        lift, body = project(layout, targets, entry)
        method = entry[1]
        params = ", ".join(f"{layout.type_name(kind)} @{label}" for kind, label in lift.params)
        signature = (f"public {'static ' if lift.static else ''}{layout.type_name(lift.result)} "
                     f"{method_name(method)}({params})")
        methods[lift.owner].append((signature, body, "synthetic AArch64 body"))
        fields.update(lift.fields)
        types.update(lift.types)
        fp_ops.update(lift.fp_ops)
    render(layout, methods, fields, types, fp_ops, tmp_path)

    calls = [
        ("UpdatedField", "obj.Child = obj; obj.{call}(); Emit(obj.Child == null ? 0u : 1u);", False, 0x3030),
        ("StackValue", "Emit(obj.{call}());", False, None),
        ("StackFlag", "Emit(Api_T0.{call}());", False, None),
        ("ClearField", "obj.Child = obj; obj.{call}(); Emit(obj.Child == null ? 0u : 1u);", False, 0x3030),
        ("StackString", "Emit(Api_T0.{call}() ? 1u : 0u);", False, None),
        ("FieldRef", "obj.{call}(); Emit(obj.Slot);", False, 0x3010),
        ("LoopField", "obj.{call}(); Emit(obj.Slot);", False, 0x3010),
        ("LoopFieldOut", "obj.{call}(); Emit(obj.Slot);", False, 0x3010),
        ("FieldOut", "obj.{call}(); Emit(obj.Slot);", False, 0x3010),
        ("ForwardOut", "Api_T0.{call}(out var result); Emit(result);", False, 0x3000),
        ("StackRef", "Emit(Api_T0.{call}(input));", True, None),
        ("LoopRef", "Emit(Api_T0.{call}(input));", True, None),
        ("CarrySpill", "Emit(Api_T0.{call}(input));", True, None),
        ("CarryRecord", "Emit(Api_T0.{call}(input));", True, None),
        ("CarryRef", "Emit(Api_T0.{call}(input));", True, None),
        ("SpilledOut", "Emit(Api_T0.{call}() ? 1u : 0u);", False, None),
        ("PrivateMutation", "Emit(Api_T0.{call}(obj.Data)); Emit(obj.Data.B);", False, None),
        ("CarryOut", "Emit(Api_T0.{call}() ? 1u : 0u);", False, None),
        ("SplitReceiver", "Emit(Api_T0.{call}(input));", True, None),
        ("ZeroReceiver", "Emit(Api_T0.{call}());", False, None),
        ("ConstructResult", "var r = obj.{call}(input, (ulong)input << 32, ~(ulong)input); "
         "Emit(r.A); Emit(r.B); Emit(r.C);", False, None),
        ("StackPadded", "Emit(Api_T0.{call}(input));", True, None),
        ("StackReceiver", "Emit(Api_T0.{call}(input));", True, None),
        ("StackRecordRef", "Emit(Api_T0.{call}(input));", True, None),
        ("StackRecordThis", "Emit(Api_T0.{call}(input));", True, None),
        ("StackRecordOut", "Emit(Api_T0.{call}(input));", True, None),
        ("LoopResult", "Emit(Api_T0.{call}(input));", True, None),
        ("UseResult", "Emit(Api_T0.{call}(input));", True, None),
        ("Adjacent", "Emit(Api_T0.{call}(input));", True, None),
        ("ByteCaller", "Emit(Api_T0.{call}(input));", True, None),
        ("SpilledFloat", "Emit(Api_T0.{call}(input));", True, None),
        ("FloatSlot", "Emit(Api_T0.{call}(input));", True, None),
        ("HalfOut", "Emit(Api_T0.{call}());", False, None),
        ("HalfRef", "Emit(Api_T0.{call}());", False, None),
        ("SplitLast", "Emit(Api_T0.{call}(input));", True, None),
        ("StackOut", "Emit(Api_T0.{call}());", False, None),
        ("FieldIn", "Emit(obj.{call}());", False, None),
        ("RecordRef", "obj.{call}(); Emit(obj.Data.B);", False, 0x301c),
        ("ForwardValue", "Emit(Api_T0.{call}(obj.Data));", False, None),
        ("ByValueGetter", "Emit(Api_T0.{call}(obj.Data));", False, None),
        ("ScalarReceiver", "Emit(obj.{call}());", False, None),
        ("RebasedReceiver", "Emit(obj.{call}());", False, None),
        ("RecordReceiver", "Emit(obj.{call}());", False, None),
        ("NestedField", "Emit(obj.{call}());", False, None),
        ("ConditionalField", "if (input != 0) obj.Child = new Api_T0 {{ Slot = ~input }}; Emit(obj.{call}());",
         False, None),
    ]
    vectors = (0, 1, 0x7fffffff, 0x7f812345, 0x80000000, 0xffffffff)
    lines = ["using System;", "using GreaRecovered.Arm64;", "static class Harness {",
             'static void Emit(ulong bits) => Console.WriteLine(bits.ToString("x"));', "static void Main() {"]
    for value in vectors:
        for name, expression, _, _ in calls:
            lines.extend(["{", f"uint input = {value}u;",
                          "var obj = new Api_T0 { Slot = input, Data = new Large_T5 { B = input, F = input } };",
                          expression.format(call=method_name(entries[name][1])), "}"])
    (tmp_path / "Harness.cs").write_text("\n".join([*lines, "}}"]))
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    result = subprocess.run([dotnet, "build", "--nologo", "-v:q"], cwd=tmp_path, text=True,
                            capture_output=True, timeout=90, env={**os.environ,
                            "DOTNET_CLI_HOME": str(tmp_path / "dotnet-home"), "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
    assert result.returncode == 0, result.stdout + result.stderr
    managed = subprocess.check_output([dotnet, "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, text=True)
    expected = []
    for value in vectors:
        for name, _, scalar_arg, memory_result in calls:
            cpu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
            cpu.mem_map(0x1000, 0x5000)
            for address, _, body in entries.values():
                cpu.mem_write(address, body)
            cpu.mem_write(0x3030, struct.pack("<Q", 0x3000))
            if name == "ConditionalField":
                cpu.mem_write(0x3030, struct.pack("<Q", 0x3100 if value else 0))
                cpu.mem_write(0x3110, struct.pack("<I", value ^ 0xffffffff))
            at = 0x3018 if name in ("ForwardValue", "ByValueGetter", "PrivateMutation") else 0x3000
            for offset in (0x10, 0x1c, 0x2c):
                cpu.mem_write(0x3000 + offset, struct.pack("<I", value))
            cpu.reg_write(abi.UC_ARM64_REG_X0, value if scalar_arg else at)
            if name == "ConstructResult":
                cpu.reg_write(abi.UC_ARM64_REG_X8, 0x3200)
                cpu.reg_write(abi.UC_ARM64_REG_X1, value)
                cpu.reg_write(abi.UC_ARM64_REG_X2, value << 32)
                cpu.reg_write(abi.UC_ARM64_REG_X3, value ^ 0xffffffffffffffff)
            cpu.reg_write(abi.UC_ARM64_REG_SP, 0x5000)
            cpu.reg_write(abi.UC_ARM64_REG_LR, 0x2000)
            cpu.emu_start(entries[name][0], 0x2000, count=64)
            assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x2000
            if name == "ConstructResult":
                expected.extend(struct.unpack("<3Q", cpu.mem_read(0x3200, 24)))
                continue
            expected.append(int.from_bytes(cpu.mem_read(memory_result, 4), "little") if memory_result else
                            cpu.reg_read(abi.UC_ARM64_REG_W0))
            if name == "PrivateMutation":
                assert int.from_bytes(cpu.mem_read(at + 4, 4), "little") == 2
                expected.append(value)  # caller's original, separate from the native copy
    assert [int(line, 16) for line in managed.splitlines()] == expected


def test_reference_fixtures_resolve_only_proven_declaring_classes():
    from types import SimpleNamespace
    from grea.recovery.code.arm64.address_fixtures import fixture_fields

    layout, _, _ = fixture()
    layout.members[0] = (Field(101, 0, "Title", "string", 16),)
    cases = SimpleNamespace(layout=layout, receiver_owners=lambda owner: {owner, 0},
                            type_name=layout.type_name, field_owners={101: 0, 102: 2})
    assert fixture_fields(cases, 10, ["101"], {}, 64)["101"] == dict(
        name="Title", path=["Title"], kind="ref:System.String", offset=16, declaringType="Api_T0")
    with pytest.raises(Gap, match="declaring class"):
        fixture_fields(cases, 10, ["102"], {}, 64)


def test_stack_receiver_cannot_alias_a_byref_argument():
    layout, targets, _ = fixture()
    targets[0x1224]["inputs"] = (REF,)
    ops = ["sub sp, sp, #16", "str wzr, [sp]", "mov x0, sp", "mov x1, sp", "bl #0x1224"]
    code = [(0x2000 + 4 * i, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
    with pytest.raises(Gap, match="aliased stack argument"):
        Lowerer(layout, 0, definition(inputs=()), code, targets, ()).lower()


def test_stack_result_cannot_alias_an_out_argument():
    layout, targets, _ = fixture()
    targets[0x1500]["inputs"] = (OUT,)
    ops = ["sub sp, sp, #32", "mov x8, sp", "add x0, sp, #20", "bl #0x1500"]
    code = [(0x2000 + 4 * i, *s.partition(" ")[::2]) for i, s in enumerate(ops)]
    with pytest.raises(Gap, match="overlapping private stack argument"):
        Lowerer(layout, 0, definition(inputs=()), code, targets, ()).lower()


def test_conditional_address_dereferences_only_the_selected_field():
    layout, _, _ = fixture()
    caller = definition(static=False, inputs=(0,), result="uint")
    ops = ["add x9, x0, #0x10", "add x10, x1, #0x10", "cmp x1, #0",
           "csel x8, x9, x10, eq", "ldr w0, [x8]", "ret"]

    def project_ops(code):
        ins = [(0x2000 + 4 * i, *s.partition(" ")[::2]) for i, s in enumerate(code)]
        return Lowerer(layout, 0, caller, ins, {}, ()).lower()

    assert project_ops(ops) == [
        "var v1 = (object.ReferenceEquals(@p0, null) ? this.@Slot : @p0.@Slot);", "return v1;"]
    for index, invalid in [(2, "cmp w1, #0"), (2, "cmp x0, #0"), (3, "csel x8, x9, x10, ne"),
                           (3, "csel x8, x10, x10, eq"), (4, "ldr x0, [x8]")]:
        with pytest.raises(Gap):
            project_ops([*ops[:index], invalid, *ops[index+1:]])


def test_rebased_receiver_copy_checks_width_and_pointer_lifetime():
    from grea.recovery.code.arm64.address_arguments import proven_receiver_copy

    layout, targets, entries = fixture()
    lift, _ = project(layout, targets, entries["RebasedReceiver"])
    assert lift.call_bindings[0]["receiverCopy"] == 97
    assert not proven_receiver_copy(layout.elf, 0x10c4, 8)
    # LDR W1,[X0] followed by RET would return the pointer itself.
    layout.elf.data = code("b9400001 " + RET)
    layout.elf.extents = {0x1100: (0, 8)}
    assert not proven_receiver_copy(layout.elf, 0x1100, 4)


def test_displaced_private_slot_observes_writeback_and_rejects_stale_base():
    from .test_methods import lower

    target = definition(7, "Update", result="void", inputs=(REF,))
    prefix = ["sub sp, sp, #0x20", "str x30, [sp, #0x18]", "str w0, [sp, #0xc]", "mov x8, sp"]
    tail = ["add x0, x8, #0xc", "bl #0x2000", "ldr w0, [sp, #0xc]",
            "ldr x30, [sp, #0x18]", "add sp, sp, #0x20", "ret"]
    lifter, body = lower(prefix + tail, targets={0x2000: target})
    assert "displaced-stack-address" in lifter.features
    assert "Update_M7(ref v1)" in body[1] and "v1" in body[-1]
    for extra in (["add sp, sp, #0x10", "sub sp, sp, #0x10"], ["add x8, x8, #0x20"]):
        with pytest.raises(Gap, match="displaced private stack address"):
            lower(prefix + extra + tail, targets={0x2000: target})


@pytest.mark.parametrize("ldp, accepted", [
    ("2d400400", True),   # ldp s0, s1, [x0]
    ("2d400800", False),  # ldp s0, s2, [x0]
    ("2d428400", False),  # ldp s0, s1, [x0, #20] crosses the record end
])
def test_by_value_getter_checks_hfa_lanes_and_generator_parameters(ldp, accepted):
    from grea.recovery.code.arm64.address_arguments import readonly_record_getter

    layout, targets, entries = fixture()
    layout.members[5] = tuple(Field(i, 5, name, "float", 4*i) for i, name in enumerate("ABCDEF"))
    layout.parameters = lambda method, resolve: iter(())
    address, method, _ = entries["Getter"]
    data = code(ldp + " " + RET)
    layout.elf.extents[address] = (len(layout.elf.data), len(data))
    layout.elf.data += data
    lower = Lowerer(layout, 0, definition(inputs=()), [], targets, ())
    assert readonly_record_getter(lower, dict(method, returnTypeIndex=1), address, layout.value_record(5)) == accepted


def test_padded_record_only_publishes_its_members():
    layout, targets, _ = fixture()
    targets[0x1500].update(inputs=(ByReference(9, "ref"),), returnTypeIndex="void")
    ops = ["sub sp, sp, #16", "str x30, [sp, #8]", "str xzr, [sp]", "mov x0, sp", "bl #0x1500"]

    def run(load):
        code = [(0x2000 + 4 * i, *s.partition(" ")[::2]) for i, s in enumerate(
            [*ops, load, "ldr x30, [sp, #8]", "add sp, sp, #16", "ret"])]
        return Lowerer(layout, 0, definition(inputs=(), result="uint"), code, targets, ()).lower()

    assert "v1.@A" in run("ldrb w0, [sp]")[-1]
    with pytest.raises(Gap, match="uninitialized or overlapping"):
        run("ldrb w0, [sp, #1]")


def test_q_spill_carries_reference_members_without_exposing_bits():
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Value, read_reg, integer
    from grea.recovery.code.arm64.scalar_stack import vector_stack_access

    frame = Frame()
    frame.adjust(-32)
    parts = Value("object", "obj", 64, reference_lane=True), integer(7, 64)
    regs = {"v0": Value("vector-refs", "", 128, parts=parts)}
    vector_stack_access(frame, "str", -32, regs, "v0")
    vector_stack_access(frame, "ldr", -32, regs, "v1")
    assert regs["v1"] == regs["v0"]
    with pytest.raises(Gap):
        read_reg(regs, "d1")
    with pytest.raises(Gap):
        vector_stack_access(frame, "str", -28, regs, "v0")


def test_stack_mask_requires_known_clear_bits_and_a_live_frame():
    from .test_methods import lower

    prefix = ["sub sp, sp, #0x20", "add x8, sp, #8"]
    for mask in ("#8", "#0x10"):
        with pytest.raises(Gap, match="stack address mask"):
            lower([*prefix, f"orr x0, x8, {mask}", "ret"])
    with pytest.raises(Gap, match="displaced private stack"):
        lower([*prefix, "add sp, sp, #0x10", "sub sp, sp, #0x10", "orr x0, x8, #4", "ret"])


def test_masked_q_copy_preserves_only_defined_member_bits():
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Value, read_reg
    from grea.recovery.code.arm64.scalar_stack import vector_stack_access
    from grea.recovery.code.arm64.stack_records import member_slot, stack_member

    layout, targets, _ = fixture()
    lower = Lowerer(layout, 0, definition(inputs=()), [], targets, ())
    record = layout.value_record(11)
    frame = Frame()
    frame.adjust(-64)
    for leaf in record.leaves:
        frame.store_slot(-64 + leaf.offset, leaf.size, member_slot(lower, leaf, "data", record))
    regs = {}
    from grea.recovery.code.arm64.padded_words import padded_transfer

    vector_stack_access(frame, "ldr", -64, regs, "v0")
    low, high = regs["v0"].parts
    assert low.aggregate_mask == 0xffffffff000000ff and not low.covers(0xff00)
    lines = []
    assert padded_transfer(lower, "str", "q0", "dst", 0, 16, record.leaves[:3], regs, lines, live=True)
    assert lines[-1] == "dst.@Tag = data.@Tag;"
    regs["v0"] = Value("vector-private", "", 128, parts=(high, low))
    assert not padded_transfer(lower, "str", "q0", "dst", 0, 16, record.leaves[:3], regs, lines, live=True)
    vector_stack_access(frame, "ldr", -56, regs, "v0")
    vector_stack_access(frame, "str", -32, regs, "v0")
    assert stack_member(lower, frame, -40, record.leaves[2]) == "data.@Tag"
    assert "data.@Last" in stack_member(lower, frame, -40, record.leaves[3])
    with pytest.raises(Gap, match="private stack argument"):
        stack_member(lower, frame, -36, record.leaves[3])
    with pytest.raises(Gap):
        read_reg(regs, "d0")
    with pytest.raises(Gap):
        vector_stack_access(frame, "str", -31, regs, "v0")
    frame.store_slot(-32, 4, Value("uint", "n", 32))
    with pytest.raises(Gap, match="private stack argument"):
        stack_member(lower, frame, -40, record.leaves[2])


def test_zero_padded_result_requires_complete_members():
    layout, targets, _ = fixture()
    method = dict(definition(inputs=(), result=11), declaringType=0)
    lift, body = project(layout, targets, (0x2000, method, code("a9007d1f f900091f d65f03c0")))
    assert "zero-padded-result" in lift.features and any("@Flag = default" in line for line in body)
    with pytest.raises(Gap):
        project(layout, targets, (0x2000, method, code("f800211f a9007d1f f900091f d65f03c0")))
    # A separate zero store of trailing padding defines no member of the x8 local.
    from grea.recovery.code.arm64.layout import ByReference

    split = code("a9007d1f b900111f b900151f d65f03c0")
    tail, rows = project(layout, targets, (0x2000, method, split))
    assert "zero-padded-result" in tail.features and any("@Last = 0u" in line for line in rows)
    method = dict(definition(inputs=(ByReference(11, "out"),), result="void"), declaringType=0)
    with pytest.raises(Gap):
        project(layout, targets, (0x2000, method, code("a9007c1f b900101f b900141f d65f03c0")))


def test_split_spills_reject_missing_bytes_and_keep_high_islands():
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Value, integer
    from grea.recovery.code.arm64.stack_fragments import assembled_member

    frame = Frame()
    frame.adjust(-16)
    frame.store_slot(-16, 8, Value("ulong", "a", 64, defined_low=8, aggregate_mask=0xffffffff000000ff))
    frame.store_slot(-15, 2, integer(42, 32))
    assert assembled_member(frame.slots, -16, 4) is None
    assert "a" in assembled_member(frame.slots, -12, 4).text
    frame.store_slot(-13, 1, integer(0, 32))
    assert assembled_member(frame.slots, -16, 4) is not None
    frame.store_slot(-16, 8, Value("object", "obj", 64))
    frame.store_slot(-16, 4, integer(0, 32))
    assert assembled_member(frame.slots, -12, 4) is None


def test_wide_load_through_a_reference_field_address_reads_both_references():
    """The address names one reference slot; a Q access is still a read of its owner."""
    from types import SimpleNamespace

    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.lowering import Lowerer
    from .test_methods import Layout, definition

    class Pair(Layout):
        types = [{"genericContainerIndex": -1, "parentTypeIndex": -1, "flags": 0}]
        fields = [dict(typeIndex=0)] * 5
        size_ptrs = 0x8000
        # The registered size record: a 48-byte instance.
        elf = SimpleNamespace(pointer=lambda address: 0x9000, offset=lambda address, size: 0, data=struct.pack("<I", 48))

        def field_map(self, owner):
            return {at: Field(i, 0, f"text{i}", "string", at) for i, at in enumerate(range(16, stop, 8))}

        def descriptor(self, index):
            return 0, 0x0E << 16

    def project(*ops):
        ins = [(0x1000 + 4*i, *op.partition(" ")[::2]) for i, op in enumerate(ops)]
        return Lowerer(Pair(), 0, definition(static=False, result="void", inputs=()), ins, {}, ()).lower()

    ops = ["add x8, x0, #0x10", "ldr q0, [x8]", "str q0, [x0, #0x20]", "ret"]
    stop = 48
    direct = project("nop", "ldr q0, [x0, #0x10]", *ops[2:])
    assert project(*ops) == direct and [line for line in direct if "@text2 = " in line or "@text3 = " in line]
    stop = 24  # The second word has no registered reference.
    with pytest.raises(Gap):
        project(*ops)


def test_nested_receiver_preserves_the_exact_zero_offset_lvalue():
    from grea.recovery.code.arm64.lowering import ManagedAddress, Value
    from grea.recovery.code.arm64.receiver_storage import first_member

    layout, targets, _ = fixture()
    lower = Lowerer(layout, 0, definition(inputs=()), [], targets, ())
    for mode in ("ref", "byval"):
        source = Value(ManagedAddress(2, mode), "@pair", 64)
        nested = first_member(lower, source, 1)
        assert nested.text == "@pair.@First" and nested.kind == ManagedAddress(1, mode)
        assert first_member(lower, source, "float").text == "@pair.@First.@A"
        assert first_member(lower, source, "uint") == source
    for mode in ("in", "out", "result"):
        source = Value(ManagedAddress(2, mode), "@pair", 64)
        assert first_member(lower, source, 1) == source


def test_readonly_receiver_computation_requires_whole_member_and_no_store():
    from grea.recovery.code.arm64.receiver_storage import computed_getter

    layout, _, _ = fixture()
    record = layout.value_record(5)
    tail = (("cmp", "w8, #0"), ("cset", "w0, ne"), ("ret", ""))
    assert computed_getter((("ldr", "w8, [x0, #4]"), *tail), record, "bool")
    for first in (("str", "w8, [x0, #4]"), ("ldr", "w8, [x0, #2]"), ("ldr", "w8, [x0, #24]")):
        assert not computed_getter((first, *tail), record, "bool")


def test_guarded_scalar_receiver_requires_dead_aliases_on_both_edges(monkeypatch):
    from types import SimpleNamespace

    from grea.recovery.code.arm64.image import RuntimeFunctions
    from grea.recovery.code.arm64.receiver_storage import guarded_scalar_read

    layout, targets, _ = fixture()
    layout.elf.exception_tables = {}
    lower = Lowerer(layout, 0, definition(inputs=()), [], targets, ())
    lower.global_memory = SimpleNamespace(runtime=SimpleNamespace(entry=lambda address: address == 0x4000))
    cold = [("adrp", "x0, #0x8000"), ("ldr", "x0, [x0]"), ("bl", "#0x4000")]
    code = [("str", "x22, [sp, #-0x30]!"), ("stp", "x21, x20, [sp, #0x10]"),
            ("stp", "x19, x30, [sp, #0x20]"), ("adrp", "x22, #0x8000"), ("adrp", "x20, #0x8000"),
            ("adrp", "x21, #0x8000"), ("ldrb", "w8, [x22]"), ("ldr", "x20, [x20]"),
            ("ldr", "x21, [x21]"), ("mov", "x19, x0"), ("tbnz", "w8, #0, #0x304c"), *cold, *cold,
            ("mov", "w8, #1"), ("strb", "w8, [x22]"), ("ldr", "x1, [x20]"), ("ldr", "w19, [x19]"),
            ("mov", "x0, xzr"), ("ret", "")]
    monkeypatch.setattr(RuntimeFunctions, "instructions", lambda *args, **kwargs: tuple(code))
    assert guarded_scalar_read(lower, 0x3000, "uint")
    assert not guarded_scalar_read(lower, 0x3000, "ulong")
    for pos, change in [(8, ("ldr", "x21, [x0]")), (10, ("tbnz", "w8, #0, #0x3054")),
                        (13, ("bl", "#0x5000")), (21, ("mov", "x2, xzr"))]:
        old, code[pos] = code[pos], change
        assert not guarded_scalar_read(lower, 0x3000, "uint")
        code[pos] = old


def test_forwarded_copy_cannot_alias_a_mutable_reference():
    layout, targets, _ = fixture()
    targets[0x10bc].update(inputs=(5, ByReference(5, "ref")))
    ops = [(0x2000, "mov", "x1, x0"), (0x2004, "b", "#0x10bc")]
    with pytest.raises(Gap, match="overlapping indirect value argument"):
        Lowerer(layout, 0, definition(inputs=(5,), result="uint"), ops, targets, ()).lower()
