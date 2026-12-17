"""Prove the v29 non-nullable scalar box path through Object::New."""

from .layout import Gap


def allocation_call(runtime):
    """Match the registered value_box entry's class argument and exact allocation call."""
    entry = runtime.api("value_box")
    allocator = runtime.allocator()
    if entry is None or allocator is None:
        return None
    wrapper = runtime.instructions(allocator)
    if len(wrapper) == 1:
        allocator = runtime.destination(wrapper[0], "b")
    init = runtime.api("runtime_class_init")
    if (allocator is None or init is None or entry in runtime.image.exception_tables
            or allocator in runtime.image.exception_tables):
        return None
    # Object::New must invoke the registered class initializer on its saved
    # class immediately before restoring and returning the new object.
    body = runtime.instructions(allocator, 256)
    if (len(body) < 16 or body[:3] != (
            ("str", "x20, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]"), ("mov", "x19, x0"))
            or body[-6:] != (
            ("mov", "x0, x19"), ("bl", f"#{init:#x}"), ("ldp", "x19, x30, [sp, #0x10]"),
            ("mov", "x0, x20"), ("ldr", "x20, [sp], #0x20"), ("ret", ""))):
        return None
    for op, text in body[10:-6]:
        if op not in ("str", "stp") and text.split(", ")[0] in ("x19", "w19"):
            return None
        if op == "b" or op.startswith("b.") or op in ("cbz", "cbnz", "tbz", "tbnz"):
            if not allocator + 40 <= int(text.split(", ")[-1][1:], 0) <= allocator + 4 * (len(body) - 6):
                return None
        elif op not in ("str", "stp", "mov", "bl", "ldr", "ldrb", "adrp", "ldaxr", "add", "stlxr"):
            return None
    code = runtime.instructions(entry, 256)
    # A canonical non-generic value descriptor excludes both the reference
    # return and Nullable<T> paths. X21 retains the actual class; X19 the spill.
    if (len(code) != 39 or code[:5] != (
            ("stp", "x23, x22, [sp, #-0x30]!"), ("stp", "x21, x20, [sp, #0x10]"),
            ("stp", "x19, x30, [sp, #0x20]"), ("mov", "x19, x1"), ("mov", "x21, x0"))
            or code[6:8] != (("ldr", "w8, [x21, #0x28]"), ("tbnz", f"w8, #0x1f, #{entry + 40:#x}"))
            or code[10] != ("mov", "x0, x21") or code[12:14] != (
                ("mov", "w22, w0"), ("tbz", f"w0, #0, #{entry + 64:#x}"))
            or code[16] != ("mov", "x0, x21") or any(code[i][0] != "bl" for i in (5, 11, 17, 31))
            or code[18:24] != (("sxtw", "x23, w0"), ("mov", "x0, x21"), ("bl", f"#{allocator:#x}"),
                               ("mov", "x20, x0"), ("sub", "x2, x23, #0x10"),
                               ("tbz", f"w22, #0, #{entry + 116:#x}"))
            or code[29:31] != (("add", "x0, x20, #0x10"), ("mov", "x1, x19"))
            or code[32] != ("b", f"#{entry + 136:#x}") or code[34:] != (
                ("mov", "x0, x20"), ("ldp", "x19, x30, [sp, #0x20]"), ("ldp", "x21, x20, [sp, #0x10]"),
                ("ldp", "x23, x22, [sp], #0x30"), ("ret", ""))):
        return None
    # Both entries test Nullable<T> with the same helper. Only its
    # unreachable true arm may substitute a different class in X19.
    if (body[3:8] != (code[5], ("mov", "x0, x19"), code[11],
                      ("tbz", f"w0, #0, #{allocator + 40:#x}"), ("mov", "x0, x19"))
            or body[8][0] != "bl" or body[9] != ("mov", "x19, x0")):
        return None
    return entry + 80


def initializer(layout, runtime, index):
    from .runtime_class_init import class_initializer

    owner, _ = layout.descriptor(index)
    ctor = class_initializer(layout, owner)
    site = allocation_call(runtime)
    if (ctor is None or not layout.bits[owner] & 8 or layout.bits[owner] & 2 or site is None):
        raise Gap("unproven scalar class identity or initialization")
    return owner, ctor, site
