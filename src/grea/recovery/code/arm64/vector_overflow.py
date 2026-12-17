"""Prove the negative W1 edge of the v29 SZARRAY allocation adapter."""

from .runtime_throws import message_factory


MESSAGE = "Arithmetic operation resulted in an overflow."


def overflow_escapes(elf, entry, size, pc):
    """A different call in this method may have a catch or cleanup."""
    from .scalar_eh import unprotected

    return entry not in elf.exception_tables or unprotected(elf, entry, size, pc)


def overflow_site(runtime, target):
    """Return the failing BL inside array_new_specific, never a guessed CLR limit."""
    if not hasattr(runtime, "api"):
        return None
    image = runtime.image
    entry = runtime.api("array_new_specific")
    if (not entry or image.unread_relocations
            or runtime.instructions(target) != (("mov", "w1, w1"), ("b", f"#{entry:#x}"))):
        return None
    code = runtime.instructions(entry, 304)
    fail = entry + 300
    if (len(code) != 76 or code[:5] != (
            ("str", "x22, [sp, #-0x30]!"), ("stp", "x21, x20, [sp, #0x10]"),
            ("stp", "x19, x30, [sp, #0x20]"), ("mov", "x20, x1"), ("mov", "x19, x0"))
            or code[6:9] != (("lsr", "x8, x20, #0x1f"), ("cbnz", f"x8, #{fail:#x}"), ("mov", "x0, x19"))):
        return None
    # The exported allocator prepares class metadata before examining X20.
    # Identify the v29 ready-bit fast return, distinct from a managed .cctor.
    setup = runtime.destination(code[5], "bl")
    prepare = runtime.instructions(setup, 236)
    if (not setup or len(prepare) != 59 or prepare[:3] != code[:3]
            or prepare[3:5] != (("ldrb", "w8, [x0, #0x132]"), ("tbnz", f"w8, #1, #{setup + 188:#x}"))
            or prepare[47:51] != (("ldp", "x19, x30, [sp, #0x20]"), ("ldp", "x21, x20, [sp, #0x10]"),
                                  ("ldr", "x22, [sp], #0x30"), ("ret", ""))):
        return None
    throw = runtime.destination(code[-1], "bl")
    body = runtime.instructions(throw)
    api = runtime.api("raise_exception")
    wrapper = runtime.instructions(api)
    if (len(body) != 6 or len(wrapper) != 3 or wrapper[:2] != (
            ("str", "x30, [sp, #-0x10]!"), ("mov", "x1, xzr"))
            or body[0] != wrapper[0] or body[4:] != wrapper[1:]
            or runtime.destination(body[5], "bl") not in image.extents
            or not runtime.literal_equals(body[1], body[2], "x0", MESSAGE)):
        return None
    factory = runtime.destination(body[3], "bl")
    if not factory or not message_factory(runtime, factory, "OverflowException"):
        return None
    spans = ((target, 8), (entry, 304), (throw, 24), (factory, 40), (api, 12))
    if (any(addr in image.exception_tables for addr, _ in spans)
            or any(at in image.relocations for addr, size in (*spans, (setup, 236))
                   for at in range(addr - 7, addr + size))):
        return None
    return fail
