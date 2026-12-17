"""Raw stack words used by scalar SIMD instructions and AAPCS64 arguments."""

import pytest

from grea.recovery.code.arm64.layout import Gap
from .test_methods import definition, lower


def test_fp_overflow_uses_eight_byte_slots_and_only_the_declared_bits():
    caller = definition(inputs=("ulong",) + ("float",) * 8, result="float")
    callee = definition(2, inputs=("float",) * 9 + ("double",), result="float")
    ops = ["sub sp, sp, #32", "str x30, [sp, #24]", "stp x0, xzr, [sp]",
           "bl #0x2000", "ldr x30, [sp, #24]", "add sp, sp, #32", "ret"]
    _, body = lower(ops, method=caller, targets={0x2000: callee})
    assert body[0].count("NativeFloat.FromBits") == 2
    for bad in ("stp w0, wzr, [sp]", "str xzr, [sp, #8]", "stp x30, xzr, [sp]"):
        with pytest.raises(Gap, match="unproven outgoing"):
            lower([*ops[:2], bad, *ops[3:]], method=caller, targets={0x2000: callee})


def test_simd_scalar_reload_requires_all_consumed_bits():
    ops = ["sub sp, sp, #16", "str w0, [sp]", "ldr s0, [sp]",
           "scvtf s0, s0", "add sp, sp, #16", "ret"]
    _, body = lower(ops, method=definition(result="float"))
    assert "SingleToInt32Bits" in body[0]
    with pytest.raises(Gap):
        lower(ops, method=definition(inputs=("byte",), result="float"))
    with pytest.raises(Gap):
        lower([ops[0], "str x0, [sp]", "ldr d0, [sp]", "scvtf d0, d0", *ops[-2:]],
              method=definition(inputs=("object",), result="double"))
