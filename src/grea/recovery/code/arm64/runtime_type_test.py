"""Open v29 object type tests, including the native interface cache path."""

from dataclasses import replace
import re
import struct

from .layout import ClosedReference, Gap, ReferenceVector, VECTOR_ELEMENTS
from .open_closure import Boundary
from .runtime_throws import guarded_class
from .scalar_eh import unprotected


def type_test_entry(runtime, target):
    """All normal exits return the saved source or zero, including COM fallbacks."""
    thunk = runtime.instructions(target)
    if len(thunk) != 1 or (entry := runtime.destination(thunk[0], "b")) is None:
        return None
    elf = runtime.image
    code = runtime.instructions(entry, 236)
    if (len(code) != 59 or elf.unread_relocations or target in elf.exception_tables or entry in elf.exception_tables
            or any(at in elf.relocations for start, size in ((target, 4), (entry, 236))
                   for at in range(start - 7, start + size))):
        return None
    assign, interface = runtime.api("class_is_assignable_from"), runtime.api("class_is_interface")
    lookup, publish = (runtime.destination(code[i], "bl") for i in (24, 37))
    calls = {assign, interface, lookup, publish}
    if (len(calls) != 4 or not calls <= elf.extents.keys() or calls & {entry, target}
            or code[49][0] != "adrp" or code[50][0] != "ldr"):
        return None
    page = re.fullmatch(r"x8, #(0x[0-9a-f]+)", code[49][1])
    offset = re.fullmatch(r"x8, \[x8(?:, #(0x[0-9a-f]+|[0-9]+))?\]", code[50][1])
    if not page or not offset or not elf.readonly_pointer(int(page[1], 0) + int(offset[1] or "0", 0)):
        return None
    done, fallback = entry + 216, entry + 196
    if code != (
            ("sub", "sp, sp, #0x30"), ("stp", "x21, x20, [sp, #0x10]"), ("stp", "x19, x30, [sp, #0x20]"),
            ("mov", "x19, x0"), ("cbz", f"x0, #{done:#x}"), ("ldr", "x21, [x19]"),
            ("mov", "x20, x1"), ("mov", "x0, x1"), ("mov", "x1, x21"), ("bl", f"#{assign:#x}"),
            ("tbnz", f"w0, #0, #{done:#x}"), ("ldrb", "w8, [x21, #0x133]"),
            ("tbnz", f"w8, #4, #{entry + 60:#x}"), ("mov", "x19, xzr"), ("b", f"#{done:#x}"),
            ("mov", "x0, x20"), ("bl", f"#{interface:#x}"), ("tbz", f"w0, #0, #{fallback:#x}"),
            ("ldr", "x8, [x20, #0x70]"), ("cbz", f"x8, #{fallback:#x}"),
            ("ldr", "x21, [x8, #0x28]"), ("cbz", f"x21, #{fallback:#x}"),
            ("mov", "x0, x19"), ("mov", "x1, x21"), ("bl", f"#{lookup:#x}"),
            ("str", "x0, [sp, #8]"), ("cbnz", f"x0, #{done:#x}"), ("ldr", "x0, [x19, #0x10]"),
            ("add", "x2, sp, #8"), ("mov", "x1, x21"), ("ldr", "x8, [x0]"), ("ldr", "x8, [x8]"),
            ("blr", "x8"), ("tbnz", f"w0, #0x1f, #{fallback:#x}"), ("ldr", "x2, [sp, #8]"),
            ("mov", "x0, x19"), ("mov", "x1, x21"), ("bl", f"#{publish:#x}"),
            ("ldr", "x8, [sp, #8]"), ("tbnz", f"w0, #0, #{entry + 192:#x}"),
            ("ldr", "x9, [x8]"), ("mov", "x0, x8"), ("ldr", "x9, [x9, #0x10]"), ("blr", "x9"),
            ("mov", "x0, x19"), ("mov", "x1, x21"), ("bl", f"#{lookup:#x}"), ("mov", "x8, x0"),
            ("cbnz", f"x8, #{done:#x}"), code[49], code[50], ("ldr", "x8, [x8, #0x10]"),
            ("cmp", "x8, x20"), ("csel", "x19, x19, xzr, eq"), ("mov", "x0, x19"),
            ("ldp", "x19, x30, [sp, #0x20]"), ("ldp", "x21, x20, [sp, #0x10]"),
            ("add", "sp, sp, #0x30"), ("ret", "")):
        return None
    return entry


def exact_test_class(layout, kind):
    """IsInstance on a sealed, non-variant class proves exact object identity."""
    owner = kind.definition if isinstance(kind, ClosedReference) else kind
    if not isinstance(owner, int) or not layout.is_ref(kind):
        return False
    entry = layout.types[owner]
    if entry["flags"] & 0x1a0 != 0x100:  # sealed, neither abstract nor an interface
        return False
    if not isinstance(kind, ClosedReference):
        return entry["genericContainerIndex"] < 0
    first, parameters = layout.signature_registration.generic_parameters(owner)
    if len(kind.arguments) != len(parameters):
        return False
    # Standalone generic classes are invariant. A variant parameter can
    # still match exactly when instantiated with a value type.
    start, _ = layout.tables[12]
    for i, argument in enumerate(kind.arguments):
        flags, = struct.unpack_from("<H", layout.raw, start + 16 * (first + i) + 14)
        if flags & 3 and layout.is_ref(argument):
            return False
    return True


def emit_type_test(lower, pc, target, entry, regs, lines, frame):
    source, context = regs.get("g0"), regs.get("g1")
    if (source is None or source.width != 64 or source.defined_low or not source.text
            or not lower.layout.is_ref(source.kind) or not guarded_class(lower, context, frame)):
        raise Gap("unbound or shared direct call (type test needs a reference and guarded class)")
    slot = context.literal_slot
    _, _, index = lower.layout.globals.direct_slot(slot)
    mid = lower.method["index"]
    start = lower.code[0][0]
    if start in lower.layout.elf.exception_tables:
        if not unprotected(lower.layout.elf, start, 4 * len(lower.code), pc):
            raise Gap("unbound or shared direct call (type test has a native handler)")
        lower.features.add("unprotected-exception-site")
    boundary = Boundary(mid, type_test=index)
    if lower.receiver_forms.setdefault(pc, (boundary, slot)) != (boundary, slot):
        raise Gap("unbound or shared direct call (ambiguous type test class)")
    lower.open_specs[boundary] = ("bool", (("object", "arg0"),))
    # Snapshot before any host effects. COM-backed interfaces in particular
    # cannot supply a projected C# downcast.
    lower.locals += 1
    saved = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"object {saved} = {source.text};")
    call = f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({saved})"
    lower.call_result("object", f"{call} ? {saved} : null", regs, lines)
    # Only the selected object-or-null result has the tested type.
    # Keep the original register and all other aliases unchanged.
    vector = context.address
    if (context.kind == "metadata-array-class" and isinstance(vector, ReferenceVector)
            and vector.rank == 1 and vector.element in VECTOR_ELEMENTS):
        regs["g0"] = replace(regs["g0"], tested_vector=vector)
    elif context.kind == "metadata-class" and exact_test_class(lower.layout, context.address):
        regs["g0"] = replace(regs["g0"], tested_class=context.address)
    lower.features.add("open-runtime-type-test")
    lower.call_bindings.append(dict(pc=pc, target=target, method=mid, runtime="IsInstance", typeTest=index,
                                    implementation=entry, metadataSlot=slot, contextRegister="x1",
                                    openBoundary=boundary.key))
