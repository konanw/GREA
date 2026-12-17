"""Bounded proof of calls that cannot write or publish a metadata slot."""

from functools import lru_cache
import re


_READ_ONLY = frozenset("""
    nop ldr ldrb ldrh ldrsb ldrsh ldrsw ldur ldurb ldurh ldursw ldp
    mov movk movi add sub and orr eor cmp tst cset csel fmov fcmp fadd
    fsub fmul fdiv lsl lsr asr sxtw uxtw ubfx sbfx mul neg mvn adr adrp
""".split())
_SPECIAL = re.compile(r"\b(?:[wx]30|lr|sp|wsp)\b")
_SAVE = re.compile(r"(x(?:19|2[0-9])), x30, \[sp, #-0x10\]!")


class MetadataEffects:
    """Cache only context-independent facts for one pinned image."""

    def __init__(self, runtime):
        self.runtime = runtime
        self.readonly = lru_cache(maxsize=4096)(self._readonly)

    def preserves_slots(self, instruction, pc, target):
        # Bind the actual BL encoding, including its signed displacement.
        word = int.from_bytes(instruction.bytes, "little")
        delta = ((word & 0x3ffffff) ^ 0x2000000) - 0x2000000
        return (instruction.address == pc and word >> 26 == 0b100101
                and pc + 4 * delta == target and self.readonly(target, 6))

    def _readonly(self, address, remaining):
        elf = self.runtime.elf
        if not remaining or address % 4 or elf.unread_relocations:
            return False
        code = self.runtime.body(address, 512)
        size = 4 * len(code)
        if (not code or not any(lo <= address and address + size <= hi and flags & 7 == 5
                                for lo, hi, _, flags in elf.segments)
                or any(i in elf.relocations for i in range(address - 7, address + size))):
            return False

        # Forward edges only. At a join every predecessor must agree on
        # whether the original return link is in the private frame or live.
        incoming = {0: None}
        for i, (op, text) in enumerate(code):
            if i not in incoming:
                return False
            saved = incoming[i]
            if op == "ret" and not text and saved is None:
                continue
            if op == "stp" and saved is None and (push := _SAVE.fullmatch(text)):
                saved = push[1]
            elif op == "ldp" and saved and text == f"{saved}, x30, [sp], #0x10":
                saved = None
            elif op == "bl":
                if not saved or not self.readonly(int(text[1:], 0), remaining - 1):
                    return False
            elif op in ("b", "cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
                target = int(text.rsplit("#", 1)[-1], 0)
                if op == "b" and not address <= target < address + size:
                    if saved or not self.readonly(target, remaining - 1):
                        return False
                    continue
                dest = (target - address) // 4
                if not i < dest < len(code) or incoming.setdefault(dest, saved) != saved:
                    return False
                if op == "b":
                    continue
            elif op not in _READ_ONLY or _SPECIAL.search(text):
                return False
            if i + 1 == len(code) or incoming.setdefault(i + 1, saved) != saved:
                return False
        return True
