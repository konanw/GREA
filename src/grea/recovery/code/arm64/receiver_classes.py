"""Recognize the guarded v29 class hierarchy lookup, never a managed field."""

from dataclasses import dataclass, replace
import re

from .components import projected_type_definitions
from .indirect_dispatch import ObjectClass
from .interface_dispatch import InterfaceClass
from .layout import ClosedReference, Gap
from .lowering import reg_key
from .reference_projection import definition, project_upcast


def hierarchy(layout, owner):
    """Root-first, including the primitive System.Object signature."""
    path, seen = [], set()
    registration = layout.signature_registration
    while owner != "object":
        tid = definition(owner)
        closed = isinstance(owner, ClosedReference)
        if (not isinstance(tid, int) or not 0 <= tid < len(layout.types) or tid in seen
                or not layout.is_ref(owner) or path and layout.types[tid]["flags"] & 0x100
                or len(path) >= 254 or layout.types[tid]["flags"] & 0x20
                or (layout.types[tid]["genericContainerIndex"] >= 0) != closed):
            raise Gap("unproven registered class hierarchy")
        seen.add(tid)
        path.append(owner)
        if closed:
            index = layout.types[tid]["parentTypeIndex"]
            if index < 0 or len(registration.generic_parameters(tid)[1]) != len(owner.arguments):
                raise Gap("unproven registered class hierarchy")
            owner = registration.generic_type(index, owner)
        else:
            owner = registration.parent(owner)
    return ("object", *reversed(path))


@dataclass(frozen=True)
class TargetDepth:
    """Opaque class operand, only reusable for the same ancestor test."""
    target: object
    minus_one: bool = False


def depth_guard(lower, pos, regs, frame):
    """Track W writes as X clobbers, including scheduled metadata loads."""
    from .lowering import Value

    work = regs.copy()
    depths = {}
    pair = None
    reads = 0
    for at in range(pos, min(pos + 10, len(lower.code))):
        _, op, args = lower.code[at]
        if op == "ldrb" and pair is None and (load := re.fullmatch(r"(w\d+), \[(x\d+), #0x12c\]", args)):
            base = work.get(reg_key(load[2]))
            reads += 1
            if (reads > 2 or not base or base.width != 64 or base.high_unknown or base.defined_low
                    or not (isinstance(base.kind, (ObjectClass, InterfaceClass)) or base.kind == "metadata-class")):
                return None
            key = reg_key(load[1])
            work.pop(key, None)
            depths[key] = base
        elif op == "cmp" and pair is None and (cmp := re.fullmatch(r"(w\d+), (w\d+)", args)):
            actual, expected = depths.get(reg_key(cmp[1])), depths.get(reg_key(cmp[2]))
            if expected is None and reads == 1:
                prior = work.get(reg_key(cmp[2]))
                if prior and isinstance(prior.kind, TargetDepth) and not prior.kind.minus_one:
                    expected = prior.kind.target
            pair = actual, expected
        elif op == "adrp" and (page := re.fullmatch(r"(x\d+), #(0x[0-9a-f]+)", args)):
            key = reg_key(page[1])
            depths.pop(key, None)
            work[key] = Value("literal-address", "", 64, address=int(page[2], 0))
        elif op == "ldr" and (load := re.fullmatch(r"(x\d+), \[(x\d+)(?:, #(?:0x[0-9a-f]+|\d+))?\]", args)):
            base = work.get(reg_key(load[2]))
            if not base or base.kind not in ("literal-address", "metadata-slot"):
                return None
            key = reg_key(load[1])
            depths.pop(key, None)
            lines = []
            lower.memory(op, args, work, lines, frame=frame)
            if lines:
                return None
        elif op in ("b.lo", "b.hs") and pair:
            actual, expected = pair
            if (not actual or not isinstance(actual.kind, (ObjectClass, InterfaceClass))
                    or not expected or expected.kind != "metadata-class"
                    or expected.literal_slot not in frame.initialized
                    or not isinstance(expected.address, (int, ClosedReference))):
                return None
            return at, actual, expected, work, depths
        else:
            return None


def hierarchy_branch(lower, pos, regs, frame, depth, *, stop=None):
    """Consume both depth bytes and ancestor[expectedDepth - 1] as one test."""
    from .branch_join import JoinEnd, join_branch
    from .lowering import Value
    from .scalar_control_flow import LoopScope

    header = depth_guard(lower, pos, regs, frame)
    if header is None:
        return None
    guard_pos, source, target, work, depths = header
    _, guard, destination = lower.code[guard_pos]
    lookup = guard_pos + 1
    if guard == "b.hs":
        lookup = lower.pc.get(int(destination.removeprefix("#"), 0))
        if lookup is None or lookup < guard_pos + 3:
            return None
    tail = lower.code[lookup:lookup + 6]
    prefix = [op for _, op, _ in tail[:4]]
    cached = prefix[:3] == ["ldr", "ldr", "cmp"]
    count = 4 if cached else 5
    if len(tail) < count or not (cached or prefix in (["ldr", "add", "ldur", "cmp"], ["ldr", "sub", "ldr", "cmp"])):
        return None
    # Symbolically execute the tiny address calculation. Overwriting any
    # source before its last use invalidates the corresponding equality.
    remaining = work.copy()
    work.update({key: Value(TargetDepth(base), "", 64) for key, base in depths.items()})
    touched = set()

    def write(register, value):
        key = reg_key(register)
        touched.add(key)
        work[key] = value

    def read(register):
        return work.get(reg_key(register))

    expected = Value(TargetDepth(target), "", 64)
    index = Value(TargetDepth(target, minus_one=True), "", 64)
    table = re.fullmatch(r"(x\d+), \[(x\d+), #0xc8\]", tail[0][2])
    compare = re.fullmatch(r"(x\d+), (x\d+)", tail[count - 2][2])
    if not table or not compare or read(table[2]) != source:
        return None
    write(table[1], "table")
    if prefix[1] == "add":
        add = re.fullmatch(r"(x\d+), (x\d+), (x\d+), lsl #3", tail[1][2])
        if not add or read(add[2]) != "table" or read(add[3]) != expected:
            return None
        write(add[1], "end")
        entry = re.fullmatch(r"(x\d+), \[(x\d+), #-8\]", tail[2][2])
        if not entry or read(entry[2]) != "end":
            return None
    else:
        if not cached:
            sub = re.fullmatch(r"(x\d+), (x\d+), #1", tail[1][2])
            if not sub or read(sub[2]) != expected:
                return None
            write(sub[1], index)
        entry = re.fullmatch(r"(x\d+), \[(x\d+), (x\d+), lsl #3\]", tail[count - 3][2])
        if not entry or read(entry[2]) != "table" or read(entry[3]) != index:
            return None
    write(entry[1], "ancestor")
    if read(compare[1]) != "ancestor" or read(compare[2]) != target:
        return None
    interface = isinstance(source.kind, InterfaceClass)
    receiver = source.kind.receiver
    if receiver is not None and (not (receiver.nonnull or receiver.receiver) or receiver.known_null
                                 or receiver.width != 64 or receiver.high_unknown or receiver.defined_low):
        return None
    if interface:
        kind, reference = receiver.kind, receiver.text
    else:
        kind, reference = source.kind.kind, source.kind.reference
    _, branch, label = tail[count - 1]
    selected = None
    end = lookup + count
    boolean = branch == "cset" and guard == "b.hs"
    if boolean or branch == "csel":
        select = (re.fullmatch(r"(w\d+), eq", label) if boolean
                  else re.fullmatch(r"(x\d+), (x\d+), xzr, eq", label))
        if not select:
            return None
        if not boolean:
            value = read(select[2])
            if not isinstance(value, Value) or (value.kind, value.text, value.width) != (kind, reference, 64):
                return None
        selected = reg_key(select[1])
        touched.add(selected)
        if guard == "b.hs":
            # The short-depth arm must clear exactly the result and skip
            # directly to the join. Intervening blocks have other predecessors.
            zero, jump = lower.code[guard_pos + 1:guard_pos + 3]
            if zero[1:] != ("mov", f"{select[1]}, {'wzr' if boolean else 'xzr'}"):
                return None
            if jump[1] == "b":
                if lower.target(jump[2], guard_pos + 2) != end:
                    return None
            elif (len(tail) > count and tail[count][1] == "b"
                  and lower.target(tail[count][2], end) == guard_pos + 2):
                # The lookup jumps back to the short arm's return sequence.
                end = guard_pos + 2
            else:
                return None
        else:
            if len(tail) <= count:
                return None
            _, branch, label = tail[count]
            end += 1
    if guard == "b.lo":
        miss = lower.target(destination, guard_pos, stop)
        if branch == "b.eq" and miss == end:
            hit = lower.target(label, end - 1, stop)
        elif branch == "b.ne" and label == destination and (miss >= end or miss < pos):
            hit = end
        else:
            return None
    elif selected is None:
        return None

    scope = stop.scope if isinstance(stop, JoinEnd) else stop if isinstance(stop, LoopScope) else None
    limit = stop.position if isinstance(stop, JoinEnd) else stop if isinstance(stop, int) else None
    # Never skip a required phi, loop entry or latch in the collapsed region.
    consumed = {*range(pos, guard_pos + 1), *range(lookup, lookup + count)}
    if guard == "b.hs":
        consumed.add(guard_pos + 1)
        consumed.add(lookup + count if end == guard_pos + 2 else guard_pos + 2)
    elif selected is not None:
        consumed.add(lookup + count)
    if (limit is not None and max(consumed) >= limit
            or any(at != pos and at in lower.loops for at in consumed)
            or scope and (max(consumed) >= scope.latch or consumed.intersection(scope.early_latches)
                          or scope.joins and consumed.intersection(scope.joins.targets))):
        return None
    owner = target.address
    chain = hierarchy(lower.layout, owner)
    if not reference or not interface and kind not in chain:
        return None
    if kind != "object" and not project_upcast(lower, owner, kind):
        return None
    lower.types.update(projected_type_definitions(owner))
    lower.features.add("class-hierarchy-test")
    # A miss can take either branch. Neither the flags nor any intermediate
    # pointer or depth is available as a managed value on either successor.
    remaining = {key: value for key, value in remaining.items() if key not in touched}
    name = lower.layout.type_name(owner)
    if guard == "b.hs":
        remaining[selected] = (Value("bool", f"({reference} is {name})", 32, one_bit=True) if boolean
                               else Value(owner, f"({reference} as {name})", 64))
        return [], end, remaining, None
    matched = remaining.copy()
    if prefix[1] == "sub":
        # Only this arm executed the subtraction. No integer interpretation.
        matched.update((key, value) for key, value in work.items()
                       if key != selected and value in (expected, index))
    if selected is not None:
        # A short depth bypasses CSEL. The miss arm cannot assume a null.
        matched[selected] = Value(owner, f"(({name})({reference}))", 64, nonnull=True)
    for key, value in remaining.items():
        if value.kind == kind and value.text == reference:
            matched[key] = replace(value, kind=owner, text=f"(({name})({reference}))", nonnull=True)
    if stop is not None:
        test = f"({reference} is {name})"
        to, taken, fall = (hit, matched, remaining) if branch == "b.eq" else (miss, remaining, matched)
        if branch == "b.ne":
            test = "!" + test
        other = frame.copy()
        if (lower.join_branches and not isinstance(stop, int)
                and (scope is None or lower.region_joins and scope.joins is None)):
            joined = join_branch(lower, end - 1, to, fall, taken, None, depth, frame, other, test, stop)
            if joined is not None:
                return joined
        arm = lower.path(to, taken, None, depth + 1, other, stop=scope)
        return [f"if ({test})", "{", *("    " + line for line in arm), "}"], end, fall, None
    success = lower.path(hit, matched, None, depth + 1, frame.copy())
    failure = lower.path(miss, remaining, None, depth + 1, frame.copy())
    return [f"if ({reference} is {name})", "{", *("    " + line for line in success), "}", *failure]


def exact_class_test(lower, pos, flags, regs, frame, depth, *, stop=None):
    """A full class pointer comparison tests exact identity, not assignability."""
    from .lowering import Value

    source, target, width = flags
    if (width != 64 or not isinstance(source.kind, ObjectClass)
            or target.literal_slot not in frame.initialized or pos + 1 >= len(lower.code)):
        return None
    origin = source.kind.kind
    if stop is not None or origin != "object":
        # Only the equality edge proves a narrower nominal reference. Within
        # a loop both successors must still reach their own latch or exit.
        if (lower.code[pos + 1][1] not in ("b.eq", "b.ne") or target.kind != "metadata-class"
                or not isinstance(target.address, int) or not lower.layout.is_ref(target.address)
                or lower.layout.types[target.address]["flags"] & 0x20
                or lower.layout.types[target.address]["genericContainerIndex"] >= 0
                or origin != "object" and (not isinstance(origin, int)
                                            or not project_upcast(lower, target.address, origin))):
            return None
    if target.kind == "metadata-class" and isinstance(target.address, int) and not lower.layout.is_ref(target.address):
        from .boxed_records import guarded_unbox

        return guarded_unbox(lower, pos, source, target, regs, frame, depth)
    if target.kind == "framework-string-class":
        owner = "string"
        lower.features.add("string-class-test")
    elif (target.kind == "metadata-class" and isinstance(target.address, int)
          and lower.layout.is_ref(target.address) and not lower.layout.types[target.address]["flags"] & 0x20
          and lower.layout.types[target.address]["genericContainerIndex"] < 0):
        owner = target.address
        lower.types.add(owner)
    else:
        raise Gap("unproven exact reference class test")
    reference = source.kind.reference
    name = lower.layout.type_name(owner)
    test = f"(((object)({reference})).GetType() == typeof({name}))"
    cast = f"(({name})({reference}))"
    lower.features.add("exact-class-test")
    _, op, args = lower.code[pos + 1]
    branch = pos + 1
    selected = None
    if op == "cset" and (result := re.fullmatch(r"(w\d+), eq", args)):
        regs[reg_key(result[1])] = Value("bool", test, 32)
    elif op == "csel" and (select := re.fullmatch(r"(x\d+), (x\d+), xzr, eq", args)):
        value = regs.get(reg_key(select[2]))
        if value is None or (value.kind, value.text) != ("object", reference):
            raise Gap("exact class select uses another reference")
        # CSEL leaves NZCV intact. The immediately following EQ/NE
        # sees the same class comparison, even if the source was replaced.
        selected = reg_key(select[1])
        if pos + 2 < len(lower.code) and lower.code[pos + 2][1] in ("b.eq", "b.ne"):
            branch += 1
            _, op, args = lower.code[branch]
        else:
            regs[selected] = Value(owner, f"({test} ? {cast} : null)", 64)
    elif op not in ("b.eq", "b.ne"):
        raise Gap("unsupported exact class comparison consumer")
    if op in ("b.eq", "b.ne"):
        to = lower.target(args, branch, stop)
        hit, miss = (to, branch + 1) if op == "b.eq" else (branch + 1, to)
        matched = {key: replace(value, kind=owner, text=cast, nonnull=True)
                   if value.kind == origin and value.text == reference else value
                   for key, value in regs.items()}
        missed = regs.copy()
        if selected:
            matched[selected] = Value(owner, cast, 64, nonnull=True)
            missed[selected] = Value(owner, "null", 64, known_null=True)
        success = lower.path(hit, matched, None, depth + 1, frame.copy(), stop=stop)
        failure = lower.path(miss, missed, None, depth + 1, frame.copy(), stop=stop)
        return [f"if ({test})", "{", *("    " + line for line in success), "}", *failure]
    return lower.path(pos + 2, regs, None, depth + 1, frame)


def sealed_select(lower, flags, args, regs, frame):
    """CSEL on a non-null base reference, including inside a join or loop."""
    from .lowering import Value

    if (len(flags) != 3 or flags[2] != 64 or args[2:] != ["xzr", "eq"]
            or not args[0].startswith("x") or not args[1].startswith("x")):
        return False
    source, target, _ = flags
    if (not isinstance(source.kind, ObjectClass) or target.kind != "metadata-class"
            or target.literal_slot not in frame.initialized or not isinstance(target.address, int)
            or not lower.layout.is_ref(target.address)):
        return False
    origin, owner = source.kind.kind, target.address
    value = regs.get(reg_key(args[1]))
    info = lower.layout.types[owner]
    if (info["flags"] & 0x1a0 != 0x100 or info["genericContainerIndex"] >= 0
            or not value or not value.text or value.width != 64 or value.defined_low or value.high_unknown
            or value.known_null or not (value.nonnull or value.receiver)
            or (value.kind, value.text) != (origin, source.kind.reference)
            or origin != "object" and (not isinstance(origin, int) or not project_upcast(lower, owner, origin))):
        return False
    lower.types.add(owner)
    lower.features.add("exact-class-test")
    regs[reg_key(args[0])] = Value(owner, f"({value.text} as {lower.layout.type_name(owner)})", 64)
    return True
