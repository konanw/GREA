"""Prove a v29 interface offset search, runtime fallback and joined invoke pair."""

from dataclasses import dataclass, replace
import re

from .layout import ByReference, ClosedReference, Gap
from .lowering import Value, clobber_call_registers, read_reg, reg_key
from .open_closure import Boundary
from .player_aggregates import abi_record
from .scalar_stack import parameter_location
from .interface_setup import invocation_unwind, lookup_unwind, pair_loads, stack_setup
from .reference_projection import declared_edge, definition, interface_only, project_upcast


@dataclass(frozen=True)
class InterfaceClass:
    receiver: Value


@dataclass(frozen=True)
class InterfaceEntry:
    receiver: Value
    contract: int | ClosedReference
    slot: int
    metadata: int
    lookup: int
    helper: int
    invocation: int
    context: bool
    resolver: int | None = None


def declaration(layout, receiver, slot):
    owner = definition(receiver)
    entry = layout.types[owner]
    if (entry["flags"] & 0xa0 != 0xa0 or (entry["genericContainerIndex"] >= 0) != isinstance(receiver, ClosedReference)
            or not 0 <= slot < 65535 or not interface_only(layout, owner)):
        raise Gap("unsupported interface declaration")
    first = entry["methodStart"]
    found = [m for m in layout.methods[first:first + entry["methodCount"]] if m["slot"] == slot]
    if len(found) != 1 or found[0]["flags"] & 0x457 != 0x446 or found[0]["genericContainerIndex"] >= 0:
        raise Gap("unproven interface slot declaration")
    return found[0]


def interface_index(layout, receiver, metadata):
    slot, tag, index = layout.globals.direct_slot(metadata)
    if (slot, tag) == (metadata, 1):
        if isinstance(receiver, ClosedReference):
            if layout.signature_kind(index) == receiver and layout.is_ref(receiver):
                return index
        elif layout.types[receiver]["byvalTypeIndex"] == index:
            return None
    raise Gap("interface class differs from the guarded receiver")


def dispatch_contract(lower, source, metadata):
    """Only an exact, uniquely declared interface edge can change the slot owner."""
    layout = lower.layout
    if isinstance(source, int) and not layout.types[source]["flags"] & 0x20:
        # Do not infer an interface from the native search alone. A concrete
        # receiver must already implement this exact registered declaration.
        slot, tag, index = layout.globals.direct_slot(metadata)
        target = layout.signature_kind(index) if (slot, tag) == (metadata, 1) else None
        if (not isinstance(target, (int, ClosedReference)) or not layout.is_ref(target)
                or not layout.types[definition(target)]["flags"] & 0x20
                or declared_edge(layout, source, target, True) is None):
            raise Gap("unproven concrete interface declaration")
        interface_index(layout, target, metadata)
        return target
    try:
        interface_index(layout, source, metadata)
        return source
    except Gap:
        if not layout.types[definition(source)].get("interfacesCount"):
            raise
    slot, tag, index = layout.globals.direct_slot(metadata)
    if (slot, tag) == (metadata, 1):
        target = layout.signature_kind(index)
        if (isinstance(target, (int, ClosedReference)) and definition(target) != definition(source)
                and layout.types[definition(target)]["flags"] & 0x20 and layout.is_ref(target)):
            interface_index(layout, target, metadata)
            if project_upcast(lower, source, target):
                return target
    raise Gap("interface class differs from the guarded receiver")


def closed_signature(layout, receiver, method):
    """Substitute the exact class VARs, including a top-level out T."""
    from .player_specializations import projected_signature_kind

    registration = layout.signature_registration
    first, names = registration.generic_parameters(receiver.definition)
    if len(names) != len(receiver.arguments) or method["declaringType"] != receiver.definition:
        raise Gap("unproven closed interface container")

    def resolve(index):
        return projected_signature_kind(registration, index, context=receiver)

    def parameter(index):
        ordinal, bits = layout.descriptor(index)
        if bits != 0x20130002:
            return resolve(index)
        if not first <= ordinal < first + len(names):
            raise Gap("interface out parameter outside its generic container")
        return ByReference(receiver.arguments[ordinal - first], "out")

    return tuple(layout.parameters(method, parameter)), resolve(method["returnTypeIndex"])


def lookup_helper(runtime, address):
    """Identify the object overload and the class overload's slot computation."""
    ops = runtime.instructions(address, limit=132)
    if len(ops) != 33:
        return False
    calls = [runtime.destination(ops[i], "bl") for i in (8, 18, 23, 32)]
    if not all(target in runtime.image.extents for target in calls) or len(set(calls)) != 4:
        return False
    fail = address + 0x74
    expected = (
        ("stp", "x23, x22, [sp, #-0x30]!"), ("stp", "x21, x20, [sp, #0x10]"),
        ("stp", "x19, x30, [sp, #0x20]"), ("ldr", "x21, [x0]"), ("mov", "x22, x0"),
        ("mov", "w19, w2"), ("mov", "x20, x1"), ("mov", "x0, x21"), ops[8], ("mov", "x23, x0"),
        ("cbnz", f"x0, #{address + 0x60:#x}"), ("ldrb", "w8, [x21, #0x133]"),
        ("tbz", f"w8, #4, #{fail:#x}"), ("ldr", "x8, [x22, #0x10]"), ("cbz", f"x8, #{fail:#x}"),
        ("mov", "x0, x22"), ("mov", "x1, x20"), ("mov", "w2, w19"), ops[18],
        ("cbz", f"x0, #{fail:#x}"), ("ldr", "x8, [x0, #8]"), ("mov", "x23, x0"),
        ("ldr", "x0, [x8, #0x20]"), ops[23], ("ldp", "x19, x30, [sp, #0x20]"),
        ("ldp", "x21, x20, [sp, #0x10]"), ("mov", "x0, x23"), ("ldp", "x23, x22, [sp], #0x30"),
        ("ret", ""), ("mov", "x0, x21"), ("mov", "x1, x20"), ("mov", "w2, w19"), ops[32])
    nested = runtime.instructions(calls[0], limit=1024)
    return (ops == expected and nested[10:16] == (
        ("ldrh", "w8, [x0, #0x12a]"), ("mov", "x20, x0"), ("cbz", f"w8, #{calls[0]+0x254:#x}"),
        ("mov", "x26, xzr"), ("str", "w2, [sp, #0xc]"), ("ldr", "x19, [x20, #0xb0]"))
        and nested[-14:-8] == (
            ("add", "x8, x19, x26, lsl #4"), ("ldr", "w8, [x8, #8]"), ("ldr", "w9, [sp, #0xc]"),
            ("add", "w8, w8, w9, uxth"), ("add", "x8, x20, w8, sxtw #4"), ("add", "x0, x8, #0x138")))


def invocation_site(lower, join, entry, context):
    """Prove argument setup and frame restores lead to exactly one call.

    Leave every instruction to Lowerer.path for the actual register, stack,
    width and return proofs. Never collapse a lookup whose result could be
    overwritten, bypassed or used for a different transfer.
    """
    code = lower.code
    protected = {reg_key(entry), reg_key(context)}
    pages = {}
    pos = join
    seen = set()
    while pos + 1 < len(code) and pos not in seen:
        seen.add(pos)
        pos += 1
        _, op, text = code[pos]
        if op in ("br", "blr") and text == entry:
            return pos
        if op == "b":
            target = lower.pc.get(int(text[1:], 0))
            if target is not None:
                pos = target - 1
                continue
            break
        if op in ("str", "stp", "stur", "strb") and ", [sp" in text and text.endswith("]"):
            # Lowerer.path performs the store. The ABI check below reads
            # MethodInfo back at the exact end of the explicit arguments.
            continue
        if op == "cmp":
            continue
        if op in ("ldr", "ldp") and ", [sp" in text:
            written = text.split(", [sp")[0].split(", ")
        elif op == "ldr" and (load := re.fullmatch(r"(x\d+), \[\1(?:, #(0x[0-9a-f]+|[0-9]+))?\]", text)):
            if load[1] not in pages:
                break
            lower.layout.globals.relocated_slot(pages[load[1]] + int(load[2] or "0", 0))
            written = [load[1]]
        elif op in ("mov", "movk", "fmov", "fadd", "fdiv", "and", "cset", "sxtw", "add", "adrp"):
            written = [text.split(", ")[0]]
        else:
            break
        if any(reg != "sp" and reg_key(reg) in protected for reg in written):
            raise Gap("overwritten interface entry or MethodInfo")
        for reg in written:
            pages.pop("x" + reg[1:], None)
        if op == "adrp":
            pages[written[0]] = int(text.split("#")[1], 0)
    raise Gap("interface lookup lacks an immediate invocation")


def scheduled_input(op, args):
    """Only straight-line work that preserves the class, count and interface."""
    if re.search(r"\b[wx](?:1|8|9)\b", args):
        return False
    if op in ("cmp", "fcmp"):
        return True
    if op in ("ldr", "ldrb", "ldp"):
        return re.fullmatch(
            r"(?:[xw](?:19|2\d)|[sd]\d+(?:, [sd]\d+)?), \[x(?:10|11|19|2\d)(?:, #(?:0x[0-9a-f]+|\d+))?\]",
            args) is not None
    if op == "str":
        return re.fullmatch(r"s\d+, \[sp, #(?:0x[0-9a-f]+|\d+)\]", args) is not None
    return (op in ("mov", "bfi", "fmov", "fadd", "fsub", "fmul", "fdiv", "fneg", "scvtf",
                   "add", "sub", "mul", "msub", "lsr", "sxth", "cinc", "csel")
            and re.match(r"(?:[sdv]\d+|[wx](?:10|11|19|2\d))\b", args) is not None)


def search_inputs(lower, pos, regs, frame, lines, flags):
    """Prove the class slot and execute independent work before the loop."""
    code = lower.code
    if pos + 14 >= len(code):
        raise Gap("truncated interface offset search")
    # Clear the actual count register before reading a possible slot.
    count = reg_key(code[pos][2].split(", ")[0])
    regs.pop(count, None)
    # X1 can be defined *after* the count load. Follow only the actual
    # slot register, including a scheduled immutable GOT load into X10.
    op, args = code[pos+1][1:]
    got = re.fullmatch(r"x10, \[x10(?:, #(0x[0-9a-f]+|\d+))?\]", args)
    if op == "ldr" and got and code[pos+2][1:] == ("ldr", "x1, [x10]"):
        page = read_reg(regs, "x10")
        if page.kind != "literal-address":
            raise Gap("unproven interface slot page")
        slot, _, _ = lower.layout.globals.relocated_slot(page.address + int(got[1] or "0", 0))
        regs["g10"] = Value("literal-address", "", 64, address=slot)
        pos += 1
        op, args = code[pos+1][1:]
    # The class and count cannot supply a pre-search pointer.
    load_slot = re.fullmatch(r"x1, \[(x(?:[0-9]|[12]\d|30))\]", args)
    resolver = None
    if op == "ldr" and load_slot:
        pointer = read_reg(regs, load_slot[1])
        metadata = pointer.address if pointer.kind == "literal-address" else None
        pos += 2
    else:
        klass = read_reg(regs, "x1")
        metadata = klass.literal_slot if klass.kind == "metadata-class" else None
        # The returned class itself may be copied to X1. This proves
        # neither publication of the slot nor any subsequent reload.
        if (metadata is not None and klass.direct_result_pc is not None
                and any(b.get("runtime") == "resolveMetadata" and b["metadataSlot"] == metadata
                        and b["pc"] == klass.direct_result_pc for b in lower.call_bindings)):
            resolver = klass.direct_result_pc
        pos += 1
    if metadata is None or metadata not in frame.initialized and resolver is None:
        raise Gap("interface lookup requires an initialized class slot")
    # The live count has already been killed. Execute independent work
    # through the ordinary scalar rules before simulating the fallback call.
    start = pos
    while pos < len(code) and scheduled_input(*code[pos][1:]):
        if count == "g10" and re.search(r"\b[wx]10\b", code[pos][2]):
            raise Gap("overwritten interface search count")
        pos += 1
    if pos + 12 >= len(code):
        raise Gap("truncated interface offset search")
    if start != pos:
        regs.pop("g1", None)
        setup, _, _ = lower.path(start, regs, flags, 0, frame, stop=pos)
        lines.extend(setup)
    return pos, metadata, resolver


def shared_suffix(lower, pos):
    """Allow one direct branch at each step of a fixed, finite sequence."""
    if pos >= len(lower.code):
        raise Gap("truncated interface lookup")
    if lower.code[pos][1] == "b":
        pos = lower.pc.get(int(lower.code[pos][2][1:], 0))
        if pos is None:
            raise Gap("unproven interface lookup fallback or join")
    return pos


def search_paths(lower, pos, regs, receiver, contract, registers):
    """Check both miss edges, the helper ABI and the match destination."""
    code = lower.code
    if pos + 9 >= len(code):
        raise Gap("truncated interface offset search")
    pc = code[pos][0]
    ops = [(op, args) for _, op, args in code[pos:pos + 10]]
    # The empty and exhausted table edges must reach the same fallback.
    fallback = pos + 9
    runtime = lower.bindings.runtime
    if ops[9][0] == "b":
        fallback = lower.pc.get(runtime.destination(ops[9], "b"))
        if fallback is None or pos <= fallback <= pos + 9 or fallback + 3 >= len(code):
            raise Gap("unproven interface offset search")
    # Each register role is fixed from the LDRH through the fast-path add.
    table, count, cursor = registers
    # LDRH zero-extends the count, so W and X test the same bits.
    if (ops[0] not in (("cbz", f"{reg}, #{code[fallback][0]:#x}") for reg in (f"x{count}", f"w{count}"))
            or ops[1:5] != [("ldr", f"x{cursor}, [x{table}, #0xb0]"), ("add", f"x{cursor}, x{cursor}, #8"),
                            ("ldur", f"x11, [x{cursor}, #-8]"), ("cmp", "x11, x1")]
            or ops[6:9] != [("subs", f"x{count}, x{count}, #1"), ("add", f"x{cursor}, x{cursor}, #0x10"), ("b.ne", f"#{pc+12:#x}")]):
        raise Gap("unproven interface offset search")
    second = shared_suffix(lower, fallback + 1)
    moves = dict(args.split(", ") for _, op, args in (code[fallback], code[second])
                 if op == "mov" and args.count(", ") == 1)
    if (moves.keys() != {"w2", "x0"} or not re.fullmatch(r"x(?:19|2\d)", moves["x0"])
            or read_reg(regs, moves["x0"]) != receiver
            or not re.fullmatch(r"wzr|#(?:0x[0-9a-f]+|[0-9]+)", moves["w2"])):
        raise Gap("unproven interface fallback receiver or slot")
    slot = 0 if moves["w2"] == "wzr" else int(moves["w2"][1:], 0)
    declaration(lower.layout, contract, slot)
    fast = lower.pc.get(runtime.destination(ops[5], "b.eq"))
    call = shared_suffix(lower, second + 1)
    if call + 1 >= len(code):
        raise Gap("truncated interface lookup")
    spill = code[call][1:] == ("str", "q0, [sp]")
    if spill:
        if call + 3 >= len(code) or code[call+2][1:] != ("ldr", "q0, [sp]"):
            raise Gap("unproven interface fallback vector restore")
        call += 1
    branch = call + 1 + spill
    join = lower.pc.get(runtime.destination(code[branch][1:], "b"))
    helper = runtime.destination(code[call][1:], "bl")
    if (fast is None or join is None or not branch < join or helper is None
            or fallback < pos and not (branch < pos and pos + 9 < join)
            or helper in lower.targets or not lookup_helper(runtime, helper)):
        raise Gap("unproven interface lookup fallback or join")
    return slot, fast, join, call, helper, spill


SEARCH_REGISTERS = {
    "w9, [x8, #0x12a]": (8, 9, 10),
    "w8, [x9, #0x12a]": (9, 8, 10),
    "w10, [x9, #0x12a]": (9, 10, 8),
}


def lookup(lower, pos, regs, frame, lines, flags=None):
    """Consume the search only when both paths load the same VirtualInvokeData."""
    from .indirect_dispatch import ObjectClass

    registers = SEARCH_REGISTERS.get(lower.code[pos][2])
    if registers is None:
        return None
    table = regs.get(f"g{registers[0]}")
    if not table or not isinstance(table.kind, (InterfaceClass, ObjectClass)):
        return None
    receiver = table.kind.receiver
    if isinstance(table.kind, ObjectClass) and (
            not getattr(lower.bindings, "open_closure", False) or receiver is None
            or receiver.width != 64 or receiver.defined_low or receiver.high_unknown or receiver.known_null
            or not receiver.text or not (receiver.receiver or receiver.nonnull)):
        return None
    pos, metadata, resolver = search_inputs(lower, pos, regs, frame, lines, flags)
    return bind_pair(lower, pos, regs, frame, receiver, metadata, registers, resolver)


def split_lookup(lower, pos, regs, flags, frame, depth, scope=None):
    """A single LDRH may feed two disjoint searches for different slots."""
    from .player_blocks_support import scalar_branch_test

    table = regs.get("g8")
    if not table or not isinstance(table.kind, InterfaceClass) or pos + 2 >= len(lower.code):
        return None
    branch = pos + 1
    while branch < len(lower.code) and scheduled_input(*lower.code[branch][1:]):
        branch += 1
    if branch + 1 >= len(lower.code):
        return None
    _, op, text = lower.code[branch]
    if op not in ("b.eq", "b.ne", "b.ge", "cbz", "cbnz", "tbz", "tbnz") or text.startswith(("x9,", "w9,")):
        return None
    args = text.split(", ")
    target = lower.pc.get(int(args[-1][1:], 0))
    if target is None or target <= branch + 1 or any(
            lower.code[i][1] != "cbz" for i in (target, branch + 1)):
        return None
    if scope and any(pos < i <= branch for i in (scope.latch, *scope.early_latches)):
        return None
    setup = []
    regs.pop("g9", None)
    if branch != pos + 1:
        setup, _, flags = lower.path(pos + 1, regs, flags, depth, frame, stop=branch)
    klass = read_reg(regs, "x1")
    if klass.kind != "metadata-class" or klass.literal_slot not in frame.initialized:
        raise Gap("interface lookup requires an initialized class slot")
    receiver = table.kind.receiver
    test = scalar_branch_test(regs, flags, op, args, lower.layout)

    def arm(start):
        state, stack = regs.copy(), frame.copy()
        resume = bind_pair(lower, start, state, stack, receiver, klass.literal_slot)
        return lower.path(resume, state, None, depth + 1, stack, stop=scope)

    taken, other = arm(target), arm(branch + 1)
    lower.features.update(("branch", "split-interface-search"))
    return [*setup, f"if ({test})", "{", *("    " + line for line in taken), "}", *other]


def pair_position(lower, join):
    """Rebind immutable GOT loads scheduled between the join and LDP."""
    pages = {}
    pos = join
    while pos < len(lower.code):
        _, op, text = lower.code[pos]
        page = re.fullmatch(r"(x(?:19|2\d)), #(0x[0-9a-f]+|\d+)", text)
        load = re.fullmatch(r"(x(?:19|2\d)), \[\1(?:, #(0x[0-9a-f]+|\d+))?\]", text)
        if op == "adrp" and page:
            pages[page[1]] = int(page[2], 0)
        elif op == "ldr" and load and load[1] in pages:
            lower.layout.globals.relocated_slot(pages.pop(load[1]) + int(load[2] or "0", 0))
        elif pages or not stack_setup(op, text):
            break
        pos += 1
    if pages or pos >= len(lower.code):
        raise Gap("unproven interface pair relocation")
    return pos


def bind_pair(lower, pos, regs, frame, receiver, metadata, registers=(8, 9, 10), resolver=None):
    code = lower.code
    contract = dispatch_contract(lower, receiver.kind, metadata)
    slot, fast, join, call, helper, spill = search_paths(lower, pos, regs, receiver, contract, registers)
    table, _, pointer = registers
    temp = 9 if table == 8 else 8
    add = f"#{slot}" if slot < 10 else f"#{slot:#x}"
    sequence = ([("ldr", f"w{temp}, [x{pointer}]"), ("add", f"w{temp}, w{temp}, {add}"),
                 ("add", f"x8, x{table}, w{temp}, sxtw #4")]
                if slot else [("ldrsw", f"x{temp}, [x{pointer}]"), ("add", f"x8, x{table}, x{temp}, lsl #4")])
    at = pair_position(lower, join)
    cursor = fast
    for expected in (*sequence, ("add", "x0, x8, #0x138")):
        cursor = shared_suffix(lower, cursor)
        if code[cursor][1:] != expected:
            raise Gap("interface fast path differs from fallback slot or pair")
        cursor += 1
    if shared_suffix(lower, cursor) != join:
        raise Gap("interface fast path differs from fallback slot or pair")
    last, entry_reg, context_reg = pair_loads(code, at)
    invocation = invocation_site(lower, last, entry_reg, context_reg)
    if (invocation <= call or join <= pos) and code[invocation][1] != "br":
        raise Gap("unproven interface lookup fallback or join")
    lookup_unwind(lower, call, join, invocation, regs, frame, spill)
    saved = regs.get("v0") if spill else None
    if spill:
        # The no-stack-argument lookup saves and restores all of Q0. Its
        # private spill bytes differ from the hit path, so kill overlapping
        # slots at the join even though the register itself is unchanged.
        frame.store_slot(frame.sp, 16, None)
    clobber_call_registers(regs)
    if saved is not None:
        regs["v0"] = saved
    regs.pop("g30", None)
    if join != at:
        setup, _, _ = lower.path(join, regs, None, 0, frame, stop=at)
        if setup:
            raise Gap("unexpected interface pair relocation effects")
    if last != at:
        regs.pop(reg_key(entry_reg), None)
        setup, _, _ = lower.path(at + 1, regs, None, 0, frame, stop=last)
        if setup:
            raise Gap("unexpected split interface pair effects")
        lower.features.add("split-interface-pair")
    for context, register in enumerate((entry_reg, context_reg)):
        entry = InterfaceEntry(receiver, contract, slot, metadata, code[call][0], helper, invocation, bool(context), resolver)
        regs[reg_key(register)] = Value(entry, "", 64)
    return last + 1


def invoke_interface(lower, pos, entry, regs, lines, frame):
    from .indirect_result import reserve_result

    first = len(lines)
    receiver = entry.receiver
    if (entry.context or "g0" not in regs or read_reg(regs, "x0") != receiver or pos != entry.invocation
            or not invocation_unwind(lower, entry, regs)):
        raise Gap("unproven interface receiver or exception path")
    if lower.code[pos][1] == "br":
        if frame.sp or regs.get("g30") != Value("link", "", 64):
            raise Gap("unrestored interface tail frame")
        lower.features.add("interface-tail-call")
    contract = entry.contract
    subject = receiver.text if contract == receiver.kind else lower.convert(receiver, contract)
    method = declaration(lower.layout, contract, entry.slot)
    index = interface_index(lower.layout, contract, entry.metadata)
    if index is not None:
        parameters, result = closed_signature(lower.layout, contract, method)
    else:
        parameters = tuple(lower.layout.parameters(method, lower.signature_kind))
        result = lower.signature_kind(method["returnTypeIndex"])
    gp, fp, offset = 1, 0, 0
    for kind, _ in parameters:
        _, gp, fp, _, offset = parameter_location(lower, kind, gp, fp, abi_record(lower, kind), offset)
    stack = gp == 8
    context = frame.slots.get((frame.sp + offset, 8)) if stack else regs.get(f"g{gp}")
    if context != Value(replace(entry, context=True), "", 64):
        raise Gap("unproven interface MethodInfo argument")
    temps = {}
    buffer = reserve_result(lower, result, regs, frame, temps)
    args = lower.call_arguments(parameters, regs, 1, frame=frame, lines=lines,
                                stack_temps=temps, result_buffer=buffer)
    if stack:
        frame.slots.pop((frame.sp + offset, 8), None)
    boundary = Boundary(method["index"], interface=definition(contract), interface_signature=index)
    call = f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join([subject, *args])})"
    lower.call_result(result, call, regs, lines, result_buffer=buffer)
    kinds = (contract, *(kind for kind, _ in parameters))
    lower.open_specs[boundary] = (result, tuple((kind, f"arg{i}") for i, kind in enumerate(kinds)))
    lower.features.add("open-interface-invocation")
    lower.call_bindings.append(dict(pc=lower.code[pos][0], dispatch="open-interface", method=method["index"],
                                    receiverType=boundary.interface, slot=entry.slot, metadataSlot=entry.metadata,
                                    lookupPc=entry.lookup, lookupHelper=entry.helper, openBoundary=boundary.key))
    if entry.resolver is not None:
        lower.call_bindings[-1]["resolverPc"] = entry.resolver
    if isinstance(receiver.kind, int) and not lower.layout.types[receiver.kind]["flags"] & 0x20:
        lower.features.add("concrete-interface-invocation")
        lower.call_bindings[-1]["concreteReceiver"] = receiver.kind
    elif contract != receiver.kind:
        lower.features.add("inherited-interface-invocation")
        lower.call_bindings[-1]["sourceInterface"] = lower.layout.type_name(receiver.kind)
    if index is not None:
        lower.features.add("closed-interface-invocation")
        lower.call_bindings[-1]["signatureTypeIndex"] = index
    if region := getattr(lower, "interface_region", None):
        if lower.code[pos][0] == region.cleanup and (parameters or result != "void"):
            raise Gap("interface cleanup requires a parameterless void method")
        region.invoke(lower, entry, lower.code[pos][0], lines, first)
    return True


def checked_interface(cases, row, call):
    """Rebind a fixture's lookup instruction and abstract slot to the pinned input."""
    layout = cases.layout
    owner, slot, metadata = call["receiverType"], call["slot"], call["metadataSlot"]
    index = call.get("signatureTypeIndex")
    receiver = owner if index is None else layout.signature_kind(index)
    method = declaration(layout, receiver, slot)
    if "concreteReceiver" in call:
        source = call["concreteReceiver"]
        if (type(source) is not int or not 0 <= source < len(layout.types) or not layout.is_ref(source)
                or layout.types[source]["flags"] & 0x20 or "sourceInterface" in call
                or (edge := declared_edge(layout, source, receiver, True)) is None
                or (source, layout.type_name(edge)) not in map(tuple, row.get("declaredBases", ()))):
            raise ValueError("Unverified concrete interface receiver")
    pc, helper = call["lookupPc"], call["lookupHelper"]
    flags = [int(flag) for flag, slots in row.get("metadataGuards", {}).items() if metadata in slots]
    resolved = "resolverPc" in call
    if resolved and not any(
            b.get("runtime") == "resolveMetadata" and b["metadataSlot"] == metadata
            and b["pc"] == call["resolverPc"] < pc and 1 in layout.globals.runtime.entry(b["target"])
            for b in row.get("callBindings", ())):
        raise ValueError("Interface lookup differs from its metadata resolver")
    if (not (flags or resolved) or any(not layout.elf.zero_byte(flag) for flag in flags)
            or definition(receiver) != owner or interface_index(layout, receiver, metadata) != index
            or method["index"] != call["method"] or pc % 4 or not row["rva"] <= pc < row["rva"] + row["byteLength"]
            or not lookup_helper(cases.bindings.runtime, helper)):
        raise ValueError("Interface boundary differs from its lookup or metadata")
    offset = layout.elf.offset(pc, 4, executable=True)
    _, _, op, text = next(cases.decoder.disasm_lite(layout.elf.data[offset:offset+4], pc))
    if op != "bl" or int(text[1:], 0) != helper:
        raise ValueError("Interface fallback does not enter its registered helper")
    identity = owner if index is None else f"{owner}_S{index}"
    return dict(mode="interface", interface=identity, slot=slot, metadataSlot=metadata, flags=flags,
                lookupPc=pc, lookupHelper=helper)
