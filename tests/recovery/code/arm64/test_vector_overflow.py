"""A high W1 bit alone does not identify an exception or its position."""

import os
import struct

import pytest

from grea.recovery.code.arm64.vector_overflow import MESSAGE, overflow_site
from .test_raise_boundary import fixture
from .test_shared_calls import arm64_words, branch


def allocation_adapter():
    lower, _ = fixture()
    elf = lower.layout.elf
    elf.constants = (0x2000, 0x2300)
    for addr, text in ((0x2000, "System"), (0x2010, "OverflowException"), (0x2040, MESSAGE)):
        elf.data[addr:addr + len(text) + 1] = text.encode() + b"\0"
    elf.function_exports.update(il2cpp_get_corlib={0x1500}, il2cpp_exception_from_name_msg={0x1510},
                                il2cpp_array_new_specific={0x1700})
    for addr in (0x1500, 0x1510):
        arm64_words(elf, addr, 0xd65f03c0)
    arm64_words(elf, 0x1400, 0xa9bf7bf3, 0xaa0003f3, 0x9400003e, 0xb0000001, 0xb0000002,
                0x91000021, 0x91004042, 0xaa1303e3, 0xa8c17bf3, branch(0x1424, 0x1510))
    arm64_words(elf, 0x1600, 0x2a0103e1, branch(0x1604, 0x1700))
    save = (0xf81d0ff6, 0xa90153f5, 0xa9027bf3)
    trap = 0xd4200000
    # Save W1's zero extension in X20, prepare the class, test X20 >> 31.
    arm64_words(elf, 0x1700, *save, 0xaa0103f4, 0xaa0003f3, 0x9400007b, 0xd35ffe88,
                0xb5000888, 0xaa1303e0, *([trap] * 66), 0x80000000 | branch(0x182c, 0x1a00))
    arm64_words(elf, 0x1900, *save, 0x3944c808, 0x37080568, *([trap] * 42),
                0xa9427bf3, 0xa94153f5, 0xf84307f6, 0xd65f03c0, *([trap] * 8))
    arm64_words(elf, 0x1a00, 0xf81f0ffe, 0xb0000000, 0x91010000, 0x80000000 | branch(0x1a0c, 0x1400),
                0xaa1f03e1, 0x80000000 | branch(0x1a14, 0x1300))
    return lower.bindings.runtime


@pytest.mark.parametrize("address", [0x1600, 0x170c, 0x1714, 0x1718, 0x171c, 0x182c, 0x1910,
                                    0x1a08, 0x1a0c, 0x1a10, 0x1a14, 0x2010])
def test_checked_vector_requires_intact_length_test_and_exception_path(address):
    runtime = allocation_adapter()
    struct.pack_into("<I", runtime.image.data, address, 0xd503201f)
    assert overflow_site(runtime, 0x1600) is None


def test_checked_vector_rejects_handler_or_relocation():
    runtime = allocation_adapter()
    assert overflow_site(runtime, 0x1600) == 0x182c
    runtime.image.exception_tables[0x1a00] = 0
    assert overflow_site(runtime, 0x1600) is None
    runtime.image.exception_tables.clear()
    runtime.image.relocations[0x1718] = 0
    assert overflow_site(runtime, 0x1600) is None


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT")
def test_native_adapter_uses_w1_before_entering_the_overflow_factory():
    unicorn = pytest.importorskip("unicorn")
    from unicorn import arm64_const as abi

    runtime = allocation_adapter()
    # Execute the actual test and factory instructions, without the heap hook.
    # Stop at the normal allocation path or at the VM throw dispatcher.
    for length in (0, 0x7fffffff, 0x80000000, 0xffffffff):
        cpu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x4000)
        cpu.mem_write(0x1000, bytes(runtime.image.data[0x1000:0x2300]))
        cpu.mem_write(0x3132, b"\x02")  # ready class
        cpu.reg_write(abi.UC_ARM64_REG_SP, 0x5000)
        cpu.reg_write(abi.UC_ARM64_REG_X0, 0x3000)
        cpu.reg_write(abi.UC_ARM64_REG_X1, 0xffffffff00000000 | length)
        stop = 0x1300 if length >> 31 else 0x1724
        cpu.emu_start(0x1600, stop, count=64)
        assert cpu.reg_read(abi.UC_ARM64_REG_PC) == stop
        assert cpu.reg_read(abi.UC_ARM64_REG_X20) == length
        if length >> 31:
            assert cpu.reg_read(abi.UC_ARM64_REG_X1) == 0
            assert cpu.reg_read(abi.UC_ARM64_REG_X2) == 0x2010
            assert cpu.reg_read(abi.UC_ARM64_REG_X3) == 0x2040
