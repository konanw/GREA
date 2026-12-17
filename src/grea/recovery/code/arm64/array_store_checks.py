"""Bind the v29 SZARRAY element class test before the caller's bounds check."""

from dataclasses import replace
import re

from .array_elements import exact_vector, live_array
from .layout import Gap
from .lowering import clobber_call_registers, reg_key
from .raise_boundary import raise_dispatch


def wrapper(runtime, entry, size):
    thunk = runtime.instructions(entry)
    address = runtime.destination(thunk[0], "b") if len(thunk) == 1 else None
    code = runtime.instructions(address, limit=size)
    if (not address or len(code) * 4 != size or entry in runtime.image.exception_tables
            or address in runtime.image.exception_tables):
        return None, ()
    return address, code


def store_helpers(runtime, check, factory, throw):
    """Prove both return paths for ordinary objects. The COM path is out of scope."""
    address, code = wrapper(runtime, check, 236)
    create, body = wrapper(runtime, factory, 36)
    assign = runtime.api("class_is_assignable_from")
    corlib = runtime.api("get_corlib")
    exception = runtime.api("exception_from_name_msg")
    if (not code or not body or None in (assign, corlib, exception)
            or raise_dispatch(runtime, throw) is None):
        return False
    image = runtime.image
    spans = ((check, 4), (address, 236), (factory, 4), (create, 36), (throw, 12))
    if image.unread_relocations or any(at in image.relocations for start, size in spans
                                       for at in range(start - 7, start + size)):
        return False
    done = address + 216
    return (code[:15] == (
        ("sub", "sp, sp, #0x30"), ("stp", "x21, x20, [sp, #0x10]"), ("stp", "x19, x30, [sp, #0x20]"),
        ("mov", "x19, x0"), ("cbz", f"x0, #{done:#x}"), ("ldr", "x21, [x19]"), ("mov", "x20, x1"),
        ("mov", "x0, x1"), ("mov", "x1, x21"), ("bl", f"#{assign:#x}"), ("tbnz", f"w0, #0, #{done:#x}"),
        ("ldrb", "w8, [x21, #0x133]"), ("tbnz", f"w8, #4, #{address + 60:#x}"),
        ("mov", "x19, xzr"), ("b", f"#{done:#x}"))
        and code[54:] == (("mov", "x0, x19"), ("ldp", "x19, x30, [sp, #0x20]"),
                          ("ldp", "x21, x20, [sp, #0x10]"), ("add", "sp, sp, #0x30"), ("ret", ""))
        and body[:2] == (("str", "x30, [sp, #-0x10]!"), ("bl", f"#{corlib:#x}"))
        and runtime.literal_equals(body[2], body[4], "x1", "System")
        and runtime.literal_equals(body[3], body[5], "x2", "ArrayTypeMismatchException")
        and body[6:] == (("mov", "x3, xzr"), ("ldr", "x30, [sp], #0x10"), ("b", f"#{exception:#x}")))


def exact_instance(lower, item):
    return isinstance(item.kind, int) and (item.exact_loop_class == item.kind or (
        item.allocation is not None and any(
            site.get("pc") == item.allocation and site.get("runtime") == "objectNew"
            and site.get("typeIndex") == item.kind for site in lower.call_bindings)))


def loop_checks(lower, head, latch, regs):
    """Select header facts for a guarded array reload. Every backedge must re-prove the item class."""
    arrays, items = set(), set()
    for i in range(head + 1, latch - 4):
        if lower.code[i][1] != "ldr" or lower.code[i + 3][1] != "bl":
            continue
        load = re.fullmatch(r"(x\d+), \[(x\d+)\]", lower.code[i][2])
        move = re.fullmatch(r"x0, (x\d+)", lower.code[i + 1][2])
        if (not load or not move or lower.code[i + 1][1] != "mov"
                or lower.code[i + 2][1:] != ("ldr", f"x1, [{load[1]}, #0x40]")
                or lower.code[i + 4][1] != "cbz"):
            continue
        array, element = live_array(regs, load[2])
        item = regs.get(reg_key(move[1]))
        if not array or not item or item.kind != element or not exact_instance(lower, item):
            continue
        if lower.code[i - 1][1] == "cbz" and lower.code[i - 1][2].startswith(load[2] + ", "):
            arrays.add(reg_key(load[2]))
        items.add(reg_key(move[1]))
    return arrays, items


def checked_store(lower, pos, regs, lines, *, end=None, scope=None):
    """Consume just the type check. Length, address and store still lower independently."""
    block = lower.code[pos:pos + 6]
    if len(block) < 4 or block[0][1] != "ldr":
        return None
    head = re.fullmatch(r"(x(?:[2-9]|1[0-7])), \[(x\d+)\]", block[0][2])
    if not head:
        return None
    # Some callers save the array after reading its class, before replacing X0.
    save = re.fullmatch(r"(x(?:19|2[0-8])), x0", block[1][2]) if (
        head[2] == "x0" and block[1][1] == "mov") else None
    at = 2 if save else 1
    # The item can be copied into X0 on either side of the element-class
    # load, or saved from X0 into a callee-saved register for the store.
    slot = ("ldr", f"x1, [{head[1]}, #0x40]")
    source, keep = "x0", None
    if block[at][1:] == slot:
        at += 1
        if block[at][1] == "mov":
            move = re.fullmatch(r"x0, (x\d+)", block[at][2])
            if not move or move[1] == "x1":
                return None
            source = move[1]
            at += 1
    else:
        if block[at][1] != "mov" or block[at+1][1:] != slot:
            return None
        move = re.fullmatch(r"x0, (x\d+)", block[at][2])
        keep = re.fullmatch(r"(x(?:19|2\d)), x0", block[at][2])
        if move:
            source = move[1]
        elif not keep or save:
            return None
        at += 2
    size = at + 2
    if (size > len(block) or block[at][1] != "bl" or block[at+1][1] != "cbz"
            or isinstance(end, int) and pos + size > end
            or scope and (pos + size > scope.latch or any(pos < i < pos + size for i in scope.early_latches))
            or save and source in ("x0", save[1])):
        return None
    call, branch = block[at:at+2]
    miss = re.fullmatch(r"x0, #(0x[0-9a-f]+)", branch[2])
    if not miss or head[1] == source:
        return None
    array, element = live_array(regs, head[2])
    item = regs.get(reg_key(source))
    if (not array or not item or not item.text or not (item.nonnull or item.receiver)
            or not all(v.width == 64 and not v.defined_low and not v.high_unknown and not v.known_null
                       for v in (array, item))
            or not lower.layout.is_ref(item.kind) or not lower.layout.is_ref(element)):
        return None
    # A precise vector allocation or sealed element excludes a narrower
    # runtime type. An exact fresh T stored into T[] also narrows the array:
    # any proper subtype array rejects that T, even for an out-of-range index.
    nominal = isinstance(element, int)
    derived = element != item.kind and element != "object"
    if derived and (not nominal or not isinstance(item.kind, int)
                    or not getattr(lower.bindings, "open_closure", False)
                    or any(lower.layout.types[kind]["genericContainerIndex"] >= 0
                           or lower.layout.types[kind]["flags"] & 0x5020 for kind in (element, item.kind))):
        return None
    flags = lower.layout.types[element]["flags"] if nominal else 0
    if flags & 0x5020 or not nominal and element not in ("string", "object"):
        return None
    exact = exact_vector(array) or element == "string" or flags & 0x100
    dynamic = not exact and not (nominal and not derived and exact_instance(lower, item))
    if dynamic and (not nominal or not getattr(lower.bindings, "open_closure", False)
                    or item.allocation is not None and not exact_instance(lower, item)
                    or lower.layout.types[element]["genericContainerIndex"] >= 0):
        return None
    failure = lower.pc.get(int(miss[1], 0))
    if failure is None or failure + 2 >= len(lower.code):
        return None
    first, clear, last = lower.code[failure:failure + 3]
    if first[1] != "bl" or clear[1:] != ("mov", "x1, xzr") or last[1] != "bl":
        return None
    runtime = getattr(lower.bindings, "runtime", None)
    if not runtime:
        return None
    evidence = {}
    if lower.code[0][0] in lower.layout.elf.exception_tables:
        from .scalar_eh import unprotected

        if not all(unprotected(lower.layout.elf, lower.code[0][0], len(lower.code) * 4, ins[0])
                   for ins in (call, first, last)):
            # Only the always-assignable path into a freshly allocated
            # System.Object[] can omit a protected mismatch edge.
            site = dict(pc=call[0], runtime="arrayStoreCheck", mismatchPc=first[0],
                        exactArray=bool(exact), element=element, vectorPc=array.allocation)
            if not protected_vector(lower.layout.elf, lower.code[0][0], len(lower.code)*4, site,
                                    getattr(lower, "exception_sites", {}).get(array.allocation)):
                return None
            evidence["vectorPc"] = array.allocation
    check, factory, throw = (int(ins[2][1:], 0) for ins in (call, first, last))
    if (any(addr in lower.targets for addr in (check, factory, throw))
            or not store_helpers(runtime, check, factory, throw)):
        raise Gap("unproven array store type check or mismatch throw")
    if derived and lower.reference_upcast(item, element) is None:
        raise Gap("unproven array store item ancestry")
    if dynamic:
        # Covariance can admit a derived value into a narrower vector. Do
        # not infer an exact array type from this successful comparison.
        lines.append(f"if (!({array.text}).GetType().GetElementType().IsInstanceOfType({item.text})) "
                     "throw new global::System.ArrayTypeMismatchException();")
        lower.features.add("dynamic-array-store-check")
    elif not exact:
        lower.types.add(element)
        lines.append(f"if (({array.text}).GetType() != typeof({lower.layout.type_name(element)}[])) "
                     "throw new global::System.ArrayTypeMismatchException();")
    lower.call_bindings.append(dict(pc=call[0], target=check, runtime="arrayStoreCheck",
                                    mismatchPc=first[0], factory=factory, raiseTarget=throw,
                                    element=element, exactArray=bool(exact), **evidence))
    lower.features.add("array-store-type-check")
    if save:
        regs[reg_key(save[1])] = array
    if keep:
        regs[reg_key(keep[1])] = item
    clobber_call_registers(regs)
    if dynamic:
        # Only these two snapshots share the proof. A new load or a loop
        # phi gets no credit for an earlier test of the same static types.
        pair = (call[0], array.text, item.text)
        for key, value in regs.items():
            if value is array or value is item:
                regs[key] = replace(value, store_pair=pair)
        item = replace(item, store_pair=pair)
    elif not exact:
        # The emitted GetType test narrows this snapshot only. A field
        # reload or a loop phi must establish the runtime type anew.
        for key, value in regs.items():
            if value is array:
                regs[key] = replace(value, exact_vector=array.kind)
    regs.pop("g30", None)
    regs["g0"] = item
    return pos + size


def protected_vector(elf, start, size, site, handler):
    """The check and dead factory/raise pair must share the allocation catch."""
    from .player_eh import protected_sites
    from .scalar_eh import wrapper_type

    if (site.get("runtime") != "arrayStoreCheck" or site.get("exactArray") is not True
            or site.get("element") != "object" or not handler or handler.get("allocation") != "arrayNew"
            or not start <= site["vectorPc"] < site["pc"] < site["mismatchPc"] < handler["handlerRva"]):
        return False
    sites = protected_sites(elf, start, size)
    for pc in (site["pc"], site["mismatchPc"], site["mismatchPc"] + 8):
        row = next((r for r in sites if r[0] <= pc and pc + 4 <= r[1]), None)
        if not row or any(n % 4 for n in row[:3]) or wrapper_type(elf, start, row[3]) != handler["wrapperRtti"]:
            return False
        pad = row[2]
        if pad != handler["handlerRva"]:
            delta = handler["handlerRva"] - pad
            off = elf.offset(pad, 4, executable=True)
            if int.from_bytes(elf.data[off:off+4], "little") != 0x14000000 | ((delta // 4) & 0x3ffffff):
                return False
    return True


def bind_store_check(heap, runtime, row, binding):
    """Rebind the failure edge and both helpers to the supplied ELF."""
    pc, target = binding["pc"], binding["target"]
    miss, factory, throw = binding["mismatchPc"], binding["factory"], binding["raiseTarget"]
    elf = runtime.image
    start, end = row["rva"], row["rva"] + row["byteLength"]
    if "vectorPc" in binding:
        owner = next((b.get("exceptionHandler") for b in row["callBindings"]
                      if b["pc"] == binding["vectorPc"] and b.get("runtime") == "arrayNew"), None)
        if not protected_vector(elf, start, end-start, binding, owner):
            raise Gap("Array check differs from its protected vector allocation")
    if (not start <= miss <= end - 12 or miss % 4 or pc + 8 > end
            or not store_helpers(runtime, target, factory, throw)):
        raise Gap("Unverified heap array check helpers")
    for address, ops in ((pc, [("bl", f"#{target:#x}"), ("cbz", f"x0, #{miss:#x}")]),
                         (miss, [("bl", f"#{factory:#x}"), ("mov", "x1, xzr"), ("bl", f"#{throw:#x}")])):
        size = len(ops) * 4
        offset = elf.offset(address, size, executable=True)
        if [ins[2:] for ins in heap.decoder.disasm_lite(elf.data[offset:offset + size], address)] != ops:
            raise Gap("Heap array check differs from its native call site")
    element = binding["element"]
    if not heap.layout.is_ref(element):
        raise Gap("Invalid array store element")
    for address, role, at, identity in ((target, "arrayStoreCheck", pc, heap.name(element)),
                                        (factory, "arrayStoreMismatch", miss, throw)):
        entry = heap.helpers.setdefault(str(address), dict(role=role, sites={}))
        if entry["role"] != role or entry["sites"].setdefault(str(at), identity) != identity:
            raise Gap("Conflicting array store call sites")
