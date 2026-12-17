"""Open v29 exception helpers with a native diagnostic string and cleanup."""

from .layout import Gap
from .open_closure import Boundary
from .player_eh import plt_name
from .raise_boundary import raise_dispatch
from .scalar_eh import unprotected


def message_factory(runtime, entry, exception):
    code = runtime.instructions(entry)
    corlib = runtime.api("get_corlib")
    api = runtime.api("exception_from_name_msg")
    return (entry not in runtime.image.exception_tables and len(code) == 10
            and code[:2] == (("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x19, x0"))
            and corlib is not None and runtime.destination(code[2], "bl") == corlib
            and runtime.literal_equals(code[3], code[5], "x1", "System")
            and runtime.literal_equals(code[4], code[6], "x2", exception)
            and code[7:9] == (("mov", "x3, x19"), ("ldp", "x19, x30, [sp], #0x10"))
            and api is not None and runtime.destination(code[9], "b") == api)


def diagnostic_builder(runtime, address, cast, delete, resume):
    """Pin the formatter ABI and diagnostic; the host owns the actual string operations."""
    code = runtime.instructions(address, 272)
    if len(code) != (48 if cast else 68) or address not in runtime.image.exception_tables:
        return False
    append = runtime.destination(code[13 if cast else 21], "bl")
    if (append not in runtime.image.extents or append == address
            or code[-3:] != (("bl", f"#{delete:#x}"), ("mov", "x0, x20"), ("bl", f"#{resume:#x}"))
            or code[-5:-3] != (("tbz", f"w8, #0, #{address + 4 * (len(code) - 2):#x}"),
                               ("ldr", "x0, [x19, #0x10]"))):
        return False
    if cast:
        length = runtime.destination(code[16], "bl")
        if length is None or plt_name(runtime.image, runtime.decoder, length) != "strlen":
            return False
        for i, reg in ((14, "x21"), (26, "x20")):
            if code[i:i + 7] != (
                    ("ldr", f"{reg}, [{reg}, #0x10]"), ("mov", f"x0, {reg}"), code[16],
                    ("mov", "x2, x0"), ("mov", "x0, x19"), ("mov", f"x1, {reg}"), code[13]):
                return False
        return (code[:9] == (
            ("stp", "x21, x20, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]"),
            ("stp", "xzr, xzr, [x8]"), ("str", "xzr, [x8, #0x10]"),
            ("cbz", f"x0, #{address + 152:#x}"), ("mov", "x20, x1"),
            ("cbz", f"x1, #{address + 152:#x}"), ("mov", "x21, x0"), ("mov", "x19, x8"))
            and runtime.literal_equals(code[9], code[10], "x1", "Unable to cast object of type '")
            and runtime.literal_equals(code[21], code[22], "x1", "' to type '")
            and runtime.literal_equals(code[33], code[34], "x1", "'.")
            and code[11:13] == (("mov", "w2, #0x1f"), ("mov", "x0, x8"))
            and code[23:26] == (("mov", "w2, #0xb"), ("mov", "x0, x19"), code[13])
            and code[35:43] == (("mov", "w2, #2"), ("mov", "x0, x19"), code[13],
                                ("ldp", "x19, x30, [sp, #0x10]"), ("ldp", "x21, x20, [sp], #0x20"),
                                ("ret", ""), ("ldrb", "w8, [x19]"), ("mov", "x20, x0")))
    for i in (12, 34):
        if (runtime.destination(code[i], "bl") not in runtime.image.extents or code[i + 1:i + 14] != (
                ("ldrb", "w8, [sp, #8]"), ("ldp", "x10, x9, [sp, #0x10]"), ("orr", "x11, x21, #1"),
                ("tst", "w8, #1"), ("lsr", "x12, x8, #1"), ("csel", "x1, x11, x9, eq"),
                ("csel", "x2, x12, x10, eq"), ("mov", "x0, x19"), code[21], ("ldrb", "w8, [sp, #8]"),
                ("tbz", f"w8, #0, #{address + (i + 14) * 4:#x}"), ("ldr", "x0, [sp, #0x18]"), code[-3])):
            return False
    return (code[:12] == (
        ("sub", "sp, sp, #0x40"), ("stp", "x21, x20, [sp, #0x20]"), ("stp", "x19, x30, [sp, #0x30]"),
        ("stp", "xzr, xzr, [x8]"), ("str", "xzr, [x8, #0x10]"), ("mov", "x19, x8"),
        ("ldr", "x8, [x0, #0x20]"), ("mov", "x20, x0"), ("add", "x0, x8, #0x20"),
        ("add", "x8, sp, #8"), ("mov", "w1, #2"), ("add", "x21, sp, #8"))
        and runtime.literal_equals(code[26], code[27], "x1", "::")
        and code[28:34] == (("mov", "w2, #2"), ("mov", "x0, x19"), code[21],
                            ("add", "x8, sp, #8"), ("mov", "x0, x20"), ("add", "x21, sp, #8"))
        and code[48:63] == (
            ("ldp", "x19, x30, [sp, #0x30]"), ("ldp", "x21, x20, [sp, #0x20]"),
            ("add", "sp, sp, #0x40"), ("ret", ""), ("b", f"#{address + 220:#x}"),
            ("b", f"#{address + 244:#x}"), ("b", f"#{address + 244:#x}"),
            ("ldrb", "w8, [sp, #8]"), ("mov", "x20, x0"), ("tbz", f"w8, #0, #{address + 248:#x}"),
            ("ldr", "x0, [sp, #0x18]"), code[-3], ("b", f"#{address + 248:#x}"),
            ("mov", "x20, x0"), ("ldrb", "w8, [x19]")))


def throw_kind(runtime, entry):
    """Match the entire non-returning wrapper, including its cleanup-only LSDA."""
    code = runtime.instructions(entry)
    if len(code) not in (20, 22) or code[:2] != (
            ("sub", "sp, sp, #0x30"), ("stp", "x19, x30, [sp, #0x20]")):
        return None
    cast = len(code) == 22
    kind = "InvalidCastException" if cast else "NotSupportedException"
    if cast:
        if code[2:6] != (("ldr", "x8, [x0]"), ("add", "x19, sp, #8"),
                         ("ldr", "x0, [x8, #0x40]"), ("add", "x8, sp, #8")):
            return None
    elif code[2:4] != (("add", "x8, sp, #8"), ("add", "x19, sp, #8")):
        return None
    if (code[-15:-10] != (("ldrb", "w8, [sp, #8]"), ("ldr", "x9, [sp, #0x18]"),
                          ("orr", "x10, x19, #1"), ("tst", "w8, #1"), ("csel", "x0, x10, x9, eq"))
            or code[-9] != ("mov", "x1, xzr")
            or code[-7:-3] != (("ldrb", "w8, [sp, #8]"), ("mov", "x19, x0"),
                               ("tbz", f"w8, #0, #{entry + 4 * (len(code) - 2):#x}"), ("ldr", "x0, [sp, #0x18]"))
            or code[-2] != ("mov", "x0, x19")):
        return None
    builder, factory, dispatch, delete, resume = (
        runtime.destination(code[i], "bl") for i in (-16, -10, -8, -3, -1))
    elf = runtime.image
    table = elf.exception_tables.get(entry)
    if (not table or elf.unread_relocations or None in (builder, factory, dispatch, delete, resume)
            or builder not in elf.extents or builder == entry):
        return None
    # The loader must not rewrite the wrapper, LSDA or any checked helper bytes.
    spans = ((entry, len(code) * 4), (table, 16), (builder, 192 if cast else 272),
             (factory, 40), (dispatch, 12), (delete, 16), (resume, 16))
    if any(at in elf.relocations for address, size in spans for at in range(address - 7, address + size)):
        return None
    # No type actions. Only construction and raise share the cleanup pad.
    start = 4 * (len(code) - 10)
    pad = start + 12
    expected = bytes((255, 255, 1, 12, 0, start, 0, 0, start, 12, pad, 0, pad, 28, 0, 0))
    try:
        at = elf.offset(table, len(expected))
        if (elf.data[at:at + len(expected)] == expected
                and diagnostic_builder(runtime, builder, cast, delete, resume)
                and message_factory(runtime, factory, kind)
                and raise_dispatch(runtime, dispatch) is not None
                and plt_name(elf, runtime.decoder, delete) == "_ZdlPv"
                and plt_name(elf, runtime.decoder, resume) == "_Unwind_Resume"):
            return kind
    except ValueError:
        pass
    return None


def guarded_class(lower, value, frame, *, identity_only=False):
    """Rebind a complete class operand, including a canonical boxed scalar class."""
    if (frame is None or value is None or value.width != 64 or value.defined_low
            or (value.kind not in ("metadata-class", "framework-string-class", "metadata-array-class", "scalar-class")
                and not (identity_only and value.kind == "scalar-init-class"))
            or value.literal_slot not in frame.initialized):
        return False
    slot = value.literal_slot
    if lower.layout.globals.direct_slot(slot)[1] != 1:
        return False
    expected = lower.global_memory.slot_value(slot)
    return (value.kind, value.address) == (expected.kind, expected.address)


def literal_source(lower, value, frame):
    slot = value.literal_slot
    return (value.kind == "string" and slot in frame.initialized
            and lower.layout.globals.direct_slot(slot)[1] == 5
            and lower.global_memory.slot_value(slot).text == value.text)


def emit_throw(lower, pc, entry, kind, regs, lines, frame):
    """Leave message creation, allocation, trace reset and unwinding with the host."""
    mid = lower.method["index"]
    cast = kind == "InvalidCastException"
    context = regs.get("g1" if cast else "g0")
    proof = {}
    if cast:
        if not guarded_class(lower, context, frame, identity_only=True):
            raise Gap("unproven diagnostic exception metadata argument")
        slot = context.literal_slot
        _, _, index = lower.layout.globals.direct_slot(slot)
        source = regs.get("g0")
        if (source is None or not lower.layout.is_ref(source.kind)
                or source.width != 64 or source.defined_low or source.known_null or not source.text
                or not (source.nonnull or source.receiver or literal_source(lower, source, frame))):
            raise Gap("unproven invalid cast source or destination")
        boundary = Boundary(mid, invalid_cast=index)
        params, argument = (("object", "arg0"),), source.text
    else:
        if (frame is None or context is None or context.kind != "method-handle" or context.width != 64
                or context.defined_low or context.literal_slot is None):
            raise Gap("unproven diagnostic exception metadata argument")
        slot = context.literal_slot
        if slot not in frame.initialized:
            if context.direct_result_pc != pc - 4 or not any(
                    b.get("runtime") == "resolveMetadata" and b["pc"] == pc - 4 and b["metadataSlot"] == slot
                    for b in lower.call_bindings):
                raise Gap("unproven diagnostic exception metadata argument")
            proof["resolverPc"] = pc - 4
        _, tag, index = lower.layout.globals.direct_slot(slot)
        if (tag, index, context.address) != (3, mid, mid):
            raise Gap("unsupported-method diagnostic requires the current MethodDef")
        boundary = Boundary(mid, not_supported=True)
        params, argument = (), ""
    start = lower.code[0][0]
    if start in lower.layout.elf.exception_tables:
        if not unprotected(lower.layout.elf, start, 4 * len(lower.code), pc):
            raise Gap("diagnostic exception has a native landing pad")
        lower.features.add("unprotected-exception-site")
    if lower.receiver_forms.setdefault(pc, (boundary, slot)) != (boundary, slot):
        raise Gap("ambiguous diagnostic exception context")
    lower.open_specs[boundary] = ("global::System.Exception", params)
    lines.append(f"throw global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({argument});")
    lower.features.add("open-diagnostic-throw")
    identity = {"invalidCast": index} if cast else {"notSupported": True}
    lower.call_bindings.append(dict(pc=pc, target=entry, method=mid, runtime=kind,
                                    metadataSlot=slot, contextRegister="x1" if cast else "x0",
                                    openBoundary=boundary.key, **identity, **proof))
    return True
