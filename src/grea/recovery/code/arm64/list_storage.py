"""Prove the private backing vector of a locally allocated core List<T>."""

from .empty_array_receiver import empty_initializer, setup_helper
from .layout import Gap, ReferenceVector
from .runtime_class_init import class_initializer, is_init_wrapper


def initializer_entry(reg, method, closed):
    """Require a single registered code address for this instantiation or its canonical body."""
    exact, shared = set(), set()
    canonical = reg.canonical_arguments(closed.arguments)
    for address in reg.implementations(method):
        for _, (mid, instance, args) in reg.bodies[address]:
            if mid != method or args != -1 or instance < 0:
                continue
            try:
                actual = reg.instance_arguments(instance)
            except Gap:
                continue
            if actual == closed.arguments:
                exact.add(address)
            elif actual == canonical:
                shared.add(address)
    entries = exact or shared
    if len(entries) != 1:
        raise Gap("ambiguous list initializer implementation")
    return entries.pop()


def default_storage(runtime, entry, setup):
    """Only the default constructor's load of the readonly vector may initialize _items."""
    ops = runtime.instructions(entry)
    if len(ops) != 27 or not runtime.destination(ops[5], "bl"):
        return False
    init = runtime.destination(ops[14], "bl")
    if not init or not is_init_wrapper(runtime, init):
        return False

    def storage(index):
        return (("ldr", "x8, [x20, #0x20]"), ("ldr", "x8, [x8, #0xc0]"), ("ldr", "x0, [x8]"),
                ("ldrb", "w8, [x0, #0x132]"), ("tbnz", f"w8, #0, #{entry + 4 * index:#x}"),
                ("bl", f"#{setup:#x}"))

    return ops == (
        ("str", "x20, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]"), ("mov", "x20, x1"),
        ("mov", "x1, xzr"), ("mov", "x19, x0"), ops[5], *storage(12),
        ("ldr", "w8, [x0, #0xe0]"), ("cbnz", f"w8, #{entry + 60:#x}"), ops[14], *storage(21),
        ("ldr", "x8, [x0, #0xb8]"), ("ldr", "x8, [x8]"), ("str", "x8, [x19, #0x10]"),
        ("ldp", "x19, x30, [sp, #0x10]"), ("ldr", "x20, [sp], #0x20"), ("ret", ""))


def growth_path(runtime, add, ensure):
    """Follow the two RGCTX calls. Neither body can replace the vector itself."""
    resize = runtime.instructions(add)
    grow = runtime.instructions(ensure)

    def throws(op, role):
        target = runtime.destination(op, "bl")
        return target and runtime.role(target) == role

    if (len(resize) != 27 or len(grow) != 24 or not throws(resize[25], "NullReferenceException")
            or not throws(resize[26], "IndexOutOfRangeException") or not throws(grow[23], "NullReferenceException")):
        return False
    return resize == (
        ("str", "x22, [sp, #-0x30]!"), ("stp", "x21, x20, [sp, #0x10]"), ("stp", "x19, x30, [sp, #0x20]"),
        ("ldr", "x8, [x2, #0x20]"), ("ldrsw", "x22, [x0, #0x18]"), ("mov", "x19, x1"), ("mov", "x20, x0"),
        ("ldr", "x8, [x8, #0xc0]"), ("add", "w21, w22, #1"), ("mov", "w1, w21"), ("ldr", "x2, [x8, #0x60]"),
        ("ldr", "x8, [x2, #8]"), ("blr", "x8"), ("ldr", "x8, [x20, #0x10]"), ("str", "w21, [x20, #0x18]"),
        ("cbz", f"x8, #{add + 100:#x}"), ("ldr", "w9, [x8, #0x18]"), ("cmp", "w22, w9"),
        ("b.hs", f"#{add + 104:#x}"), ("add", "x8, x8, x22, lsl #3"), ("str", "x19, [x8, #0x20]"),
        ("ldp", "x19, x30, [sp, #0x20]"), ("ldp", "x21, x20, [sp, #0x10]"), ("ldr", "x22, [sp], #0x30"),
        ("ret", ""), *resize[25:]) and grow == (
        ("str", "x30, [sp, #-0x10]!"), ("ldr", "x8, [x0, #0x10]"), ("cbz", f"x8, #{ensure + 92:#x}"),
        ("ldr", "x8, [x8, #0x18]"), ("cmp", "w8, w1"), ("b.ge", f"#{ensure + 48:#x}"),
        ("cbz", f"x8, #{ensure + 56:#x}"), ("lsl", "w8, w8, #1"), ("mov", "w9, #0x7fefffff"),
        ("cmp", "w8, w9"), ("csel", "w8, w8, w9, lo"), ("b", f"#{ensure + 60:#x}"),
        ("ldr", "x30, [sp], #0x10"), ("ret", ""), ("mov", "w8, #4"), ("ldr", "x9, [x2, #0x20]"),
        ("cmp", "w8, w1"), ("csel", "w1, w1, w8, lt"), ("ldr", "x9, [x9, #0xc0]"),
        ("ldr", "x2, [x9, #0xb0]"), ("ldr", "x3, [x2, #8]"), ("ldr", "x30, [sp], #0x10"),
        ("br", "x3"), grow[23])


def capacity_storage(runtime, entry, setup):
    """Both writes use either the new array or the class's readonly empty vector."""
    ops = runtime.instructions(entry, 236)
    if len(ops) != 59 or entry in runtime.image.exception_tables:
        return False
    allocate = runtime.destination(ops[26], "bl")
    init = runtime.destination(ops[45], "bl")
    if (not allocate or runtime.role(allocate) != "arrayNew" or not init or not is_init_wrapper(runtime, init)
            or not all(runtime.destination(ops[i], "bl") for i in (11, 36, 58))):
        return False

    def ready(index):
        return (("ldrb", "w8, [x0, #0x132]"), ("tbnz", f"w8, #0, #{entry + 4 * index:#x}"),
                ("bl", f"#{setup:#x}"))

    return ops == (
        ("stp", "x21, x20, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]"),
        ("ldr", "w8, [x0, #0x18]"), ("mov", "x19, x0"), ("mov", "w21, w1"), ("mov", "x20, x2"),
        ("cmp", "w8, w1"), ("b.le", f"#{entry + 48:#x}"), ("mov", "w0, #0xf"),
        ("mov", "w1, #0x15"), ("mov", "x2, xzr"), ops[11], ("ldr", "x8, [x19, #0x10]"),
        ("cbz", f"x8, #{entry + 232:#x}"), ("ldr", "w8, [x8, #0x18]"), ("cmp", "w8, w21"),
        ("b.eq", f"#{entry + 220:#x}"), ("ldr", "x8, [x20, #0x20]"), ("cmp", "w21, #1"),
        ("ldr", "x8, [x8, #0xc0]"), ("b.lt", f"#{entry + 156:#x}"), ("ldr", "x0, [x8, #8]"),
        *ready(25), ("mov", "w1, w21"), ops[26], ("ldr", "w4, [x19, #0x18]"), ("mov", "x20, x0"),
        ("cmp", "w4, #1"), ("b.lt", f"#{entry + 148:#x}"), ("ldr", "x0, [x19, #0x10]"),
        ("mov", "w1, wzr"), ("mov", "x2, x20"), ("mov", "w3, wzr"), ("mov", "x5, xzr"), ops[36],
        ("str", "x20, [x19, #0x10]"), ("b", f"#{entry + 220:#x}"), ("ldr", "x0, [x8]"),
        *ready(43), ("ldr", "w8, [x0, #0xe0]"), ("cbnz", f"w8, #{entry + 184:#x}"), ops[45],
        ("ldr", "x8, [x20, #0x20]"), ("ldr", "x8, [x8, #0xc0]"), ("ldr", "x0, [x8]"),
        *ready(52), ("ldr", "x8, [x0, #0xb8]"), ("ldr", "x8, [x8]"), ("str", "x8, [x19, #0x10]"),
        ("ldp", "x19, x30, [sp, #0x10]"), ("ldp", "x21, x20, [sp], #0x20"), ("ret", ""), ops[58])


def allocated_storage(bindings, closed, vector, constructor):
    reg, runtime = bindings.registration, bindings.runtime
    layout, owner = reg.layout, closed.definition
    # list_storage checks the private VAR[] descriptor, size and version,
    # and the registered shared Add fast path including its exact stride.
    if (reg.list_storage(closed).get(16) != ("_items", "object[]", 8)
            or reg.context_operand(closed, 0) != ("class", closed)
            or reg.context_operand(closed, 1) != ("class", vector)):
        return False
    info = layout.types[owner]
    start = info["fieldStart"]
    statics = [f for f in layout.fields[start:start + info["fieldCount"]]
               if layout.descriptor(f["typeIndex"])[1] & 0x50 == 0x10]
    if len(statics) != 1:
        return False
    index = statics[0]["typeIndex"]
    if layout.descriptor(index)[1] != 0x1d0031 or reg.generic_type(index, closed) != vector:
        return False
    ctor = class_initializer(layout, owner)
    if not ctor:
        return False
    initialize = initializer_entry(reg, ctor["index"], closed)
    default = constructor["target"]
    chain = []
    for slot, name, parameter in ((11, "AddWithResize", vector.element), (12, "EnsureCapacity", "int"),
                                  (22, "set_Capacity", "int")):
        _, spec, address, signature = bindings.shared.context_method(constructor["methodSpec"], slot)
        method = layout.methods[reg.specification(spec)[0]]
        if method["name"] != name or signature.parameters != (parameter,) or signature.result != "void":
            return False
        chain.append(address)
    add, ensure, resize = chain
    code = runtime.instructions(initialize, 168)
    setup = runtime.destination(code[6], "bl") if len(code) == 42 else None
    elf = runtime.image
    return (setup and setup_helper(runtime, setup) and setup not in elf.exception_tables
            and empty_initializer(runtime, initialize, setup, array_first=False)
            and default_storage(runtime, default, setup) and growth_path(runtime, add, ensure)
            and capacity_storage(runtime, resize, setup) and not elf.unread_relocations
            and all(entry not in elf.exception_tables for entry in (default, add, ensure))
            and not any(pc in elf.relocations for start in (initialize, default, setup, *chain)
                        for pc in range(start - 7, start + elf.extents[start][1])))


def list_vector(lower, receiver, vector):
    """Do not infer an exact runtime type from an arbitrary T[] field or parameter."""
    closed = receiver.kind
    if (receiver.allocation is None or not isinstance(vector, ReferenceVector) or vector.rank != 1
            or closed.arguments != (vector.element,) or not lower.layout.is_ref(vector.element)
            or lower.layout.names[closed.definition] != ("System.Collections.Generic", "List`1")
            or lower.layout.assembly[closed.definition] != "mscorlib" or not getattr(lower.bindings, "open_closure", False)
            or not any(site.get("pc") == receiver.allocation and site.get("runtime") == "objectNew"
                       and "signatureTypeIndex" in site and "classInitBoundary" in site
                       and lower.layout.signature_kind(site["signatureTypeIndex"]) == closed
                       for site in lower.call_bindings)):
        return False
    try:
        constructor = local_constructor(lower, receiver)
        return bool(constructor and allocated_storage(lower.bindings, closed, vector, constructor))
    except Gap:
        return False


def local_constructor(lower, receiver):
    """Require an unescaped allocation followed by the registered default constructor."""
    from .components import immediate

    after = lower.pc[receiver.allocation] + 1
    for pc, op, args in lower.code[after:]:
        if op == "bl":
            break
        if op == "cbz" and args.startswith("x0, "):
            continue
        if op not in ("adrp", "ldr", "mov") or args.split(", ")[0] in ("x0", "w0"):
            return False
    else:
        return False
    closed = receiver.kind
    reg = lower.bindings.registration
    calls = [site for site in lower.call_bindings if site.get("pc") == pc and "methodSpec" in site]
    if len(calls) != 1 or reg.method_class(calls[0]["methodSpec"]) != closed:
        return False
    method = lower.layout.methods[calls[0]["method"]]
    if method["name"] != ".ctor" or method["parameterCount"]:
        return False
    # Exclude bypasses, publication through another slot and explicit
    # replacement of the private array. Only the Add field/element stores
    # may follow. Indirect calls must still bind to the registered resize.
    stores = 0
    for at, op, args in lower.code[after:]:
        if op == "str" and args.startswith("x"):
            stores += 1
            if stores > 1:
                return False
        if op.startswith("st") and not (
                op == "str" and (args.startswith("w") and args.endswith((", #0x18]", ", #0x1c]"))
                                 or args.startswith("x") and args.endswith(", #0x20]"))):
            return False
        if op in ("b", "cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
            target = immediate(args.split(", ")[-1])
            if target <= pc or target not in lower.pc:
                return False
            if at < pc and (lower.code[lower.pc[target]][1] != "bl" or
                            lower.bindings.runtime.role(immediate(lower.code[lower.pc[target]][2])) != "NullReferenceException"):
                return False
        if op == "bl" and at != pc and lower.bindings.runtime.role(immediate(args)) not in (
                "NullReferenceException", "IndexOutOfRangeException"):
            return False
        if op == "blr":
            sites = [site for site in lower.call_bindings if site.get("pc") == at]
            if not sites or any(site.get("dispatch") != "class-rgctx"
                                or site["rgctxSlot"] != 11 or reg.method_class(site["rgctxSpec"]) != closed
                                or lower.layout.methods[site["method"]]["name"] != "AddWithResize" for site in sites):
                return False
        if op == "br":
            return False
    return calls[0]
