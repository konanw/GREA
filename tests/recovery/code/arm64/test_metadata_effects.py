"""Prove transitive absence of non-private writes on decoded direct edges."""

import struct

import pytest
from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from grea.recovery.code.arm64.global_lowering import RuntimeMetadata

from .test_global_memory import Fixture


@pytest.mark.parametrize("change", ["valid", "store", "indirect", "cycle", "unbalanced", "join",
                                    "exception", "relocation", "wrong_site", "wrong_target", "not_bl"])
def test_direct_effects_require_every_edge_and_an_intact_return_link(change):
    layout = Fixture()
    elf = layout.elf
    elf.extents, elf.exception_tables = {}, {}
    elf.segments[0] = (0x2000, 0x3000, 0x2000, 5)

    def body(address, *words):
        elf.extents[address] = (address, len(words) * 4)
        struct.pack_into(f"<{len(words)}I", elf.data, address, *words)

    # B wrapper; STP X19,X30; BL reader; LDP X19,X30; RET.
    body(0x2000, 0x14000040)
    pop = 0xD503201F if change == "unbalanced" else 0xA8C17BF3
    call = 0xB4000040 if change == "join" else 0x9400003F
    body(0x2100, 0xA9BF7BF3, call, pop, 0xD65F03C0)
    # CBZ X0,return; LDR W0,[X0]; RET.
    load = {"store": 0xB9000000, "indirect": 0xD63F0000, "cycle": 0x17FFFF7F}.get(change, 0xB9400000)
    body(0x2200, 0xB4000040, load, 0xD65F03C0)
    if change == "exception":
        elf.exception_tables[0x2200] = None
    if change == "relocation":
        elf.relocations[0x21fc] = None
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    word = 0x14000400 if change == "not_bl" else 0x94000400
    inst, = decoder.disasm(struct.pack("<I", word), 0x1000)
    pc = 0x1004 if change == "wrong_site" else 0x1000
    target = 0x2200 if change == "wrong_target" else 0x2000
    effects = RuntimeMetadata(layout.globals).effects
    assert effects.preserves_slots(inst, pc, target) == (change == "valid")
