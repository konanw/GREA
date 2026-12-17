"""Exercise the guarded MethodSpec table through real shared-call lowering."""

import struct

import pytest
from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.metadata_tables import table_site
from grea.recovery.code.arm64.player_calls import ScalarCallBindings

from .test_shared_calls import arm64_words, reference_fixture


def indexed_caller(change=None):
    layout, caller = reference_fixture()
    caller["inputs"] = (1, 1, "uint")
    elf = layout.elf
    elf.scalar_sections = []
    layout.globals.runtime.entry = lambda pc: {6} if pc == 0x1180 else set()
    # Neither registered specialization can be inlined.
    arm64_words(elf, 0x1100, 0xF9400040, 0xD65F03C0)
    if change == "missing":
        elf.relocations.pop(0x2008)
    if change == "mixed":
        struct.pack_into("<Q", elf.data, 0x3008, 0x60000001)
    ops = [
        "stp x19, x30, [sp, #-0x20]!", "stp x0, x1, [sp, #0x10]", "mov w19, w2",
        "adrp x8, #0x3000", "ldrb w9, [x8, #0x10]", "cbnz w9, #0x103c",
        "adrp x0, #0x2000", "ldr x0, [x0]", "bl #0x1180", "adrp x0, #0x2000",
        "ldr x0, [x0, #8]", "bl #0x1180", "adrp x8, #0x3000", "mov w9, #1", "strb w9, [x8, #0x10]",
        "ldp x0, x1, [sp, #0x10]", "mov w2, w19", "ldp x19, x30, [sp], #0x20",
        "cmp w2, #1", "b.hi #0x1060", "adrp x9, #0x2000", "ldr x2, [x9, w2, sxtw #3]",
        "ldr x2, [x2]", "b #0x1100", "ret",
    ]
    if change == "unpublished":
        ops[10] = "ldr x0, [x0]"
    if change == "signed":
        ops[19] = "b.gt #0x1060"
    if change == "wrong_context":
        ops[22] = "ldr x3, [x2]"
    code = [(0x1000 + 4*i, *line.partition(" ")[::2]) for i, line in enumerate(ops)]
    struct.pack_into("<II", elf.data, 0x1054, 0xF862D922, 0xF9400042)  # table address, then LDR X2,[X2]
    return Lowerer(layout, 0, caller, code, {}, (), ScalarCallBindings(layout, open_closure=True))


def test_method_table_keeps_separate_registered_contexts_at_one_pc():
    lower = indexed_caller()
    body = "\n".join(lower.lower())
    assert "switch (" in body and "default:" in body
    assert "MethodSpec_0(" in body and "MethodSpec_1(" in body
    assert [b["tableIndex"] for b in lower.call_bindings] == [0, 1]
    row = dict(rva=0x1000, metadataGuards={"12304": [0x3000, 0x3008]})
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    choices = {}
    for call in lower.call_bindings:
        site = table_site(lower.layout, decoder, row, call, choices)
    assert site["bySlot"] == {"12288": "MethodSpec_0", "12296": "MethodSpec_1"}
    with pytest.raises(Gap, match="relocation or guard"):
        table_site(lower.layout, decoder, row, dict(call, tableIndex=0), choices)
    struct.pack_into("<I", lower.layout.elf.data, 0x1058, 0xF9400043)  # Changes the context register.
    with pytest.raises(Gap, match="table instruction"):
        table_site(lower.layout, decoder, row, call, choices)


@pytest.mark.parametrize("change", ["missing", "mixed", "unpublished", "signed", "wrong_context"])
def test_method_table_requires_every_entry_and_the_abi_consumer(change):
    with pytest.raises(Gap):
        indexed_caller(change).lower()


def test_saved_got_methodspec_is_an_address_only_before_dereference():
    lower = indexed_caller()
    code = ["stp x19, x30, [sp, #-0x10]!", "adrp x19, #0x2000", "ldr x19, [x19]",
            "nop", "adrp x8, #0x3000", "ldrb w9, [x8, #0x10]", "cbnz w9, #0x1030",
            "mov x0, x19", "bl #0x1180", "adrp x8, #0x3000", "mov w9, #1",
            "strb w9, [x8, #0x10]", "ldp x19, x30, [sp], #0x10", "ret"]

    def lift():
        ops = [(0x1000 + i * 4, *s.partition(" ")[::2]) for i, s in enumerate(code)]
        caller = Lowerer(lower.layout, 0, lower.method, ops, {}, (), lower.bindings, signature=("void", []))
        caller.lower()
        return caller.metadata_guards

    assert lift() == {0x3010: {0x3000}}
    code[3] = "ldr x19, [x19]"
    with pytest.raises(Gap, match="lacks a proven address"):
        lift()
