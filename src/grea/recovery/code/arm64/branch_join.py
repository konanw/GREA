"""Converge simple forward branches without duplicating their continuation."""

from dataclasses import dataclass, replace

from .branch_graph import forward_graph
from .vector_bounds import merged_bound
from .layout import Gap
from .lowering import Value, integer, read_reg, unsigned
from .forward_values import reference_phi
from .scalar_control_flow import LoopScope, reusable_return
from .player_blocks_support import scalar_is_one_bit


@dataclass(frozen=True)
class JoinEnd:
    position: int
    scope: LoopScope | None = None


def continuation(lower, pos, to, outer):
    """A skipped block or two forward arms separated by B to a shared tail.

    An inner guard may leave for a terminal suffix. Its taken path is
    lowered independently, with the usual return/throw and extent checks.
    """
    if to <= pos + 1 or (lower.code[to][1] in ("ldr", "ldp") and reusable_return(lower, to)):
        return None
    end = to
    _, op, text = lower.code[to - 1]
    if op == "b":
        end = lower.pc.get(int(text.removeprefix("#"), 0))
        if end is None or end <= to:
            return None
    if outer is not None and end > outer.position:
        return None
    for at in range(pos + 1, end):
        _, op, text = lower.code[at]
        if at == to - 1 and op == "b":
            continue
        if op in ("b", "br", "ret") or at in lower.loops:
            return None
        if op.startswith("b.") or op in ("cbz", "cbnz", "tbz", "tbnz"):
            dest = lower.pc.get(int(text.rsplit("#", 1)[-1], 0))
            if dest is None or dest <= at:
                return None
            if dest > end and lower.code[dest][1] != "bl" and not reusable_return(lower, dest):
                return None
    return end


def phi(lower, a, b, name):
    """Return a typed local and its two assignments, or forget this register."""
    # A full-pointer null test also proves W == 0. Do not treat a
    # non-null pointer, or an unknown upper word, as an integer.
    integers = ("bool", "byte", "sbyte", "short", "ushort", "char", "int", "uint", "long", "ulong")
    if a.known_null and b.width == 32 and b.kind in integers:
        a = integer(0, 32)
    if b.known_null and a.width == 32 and a.kind in integers:
        b = integer(0, 32)
    if a.known_null and b.width == 64 and b.kind in integers and b.immediate != 0:
        a = integer(0, 64)
    if b.known_null and a.width == 64 and a.kind in integers and a.immediate != 0:
        b = integer(0, 64)
    if {a.width, b.width} == {32, 64} and a.kind in integers and b.kind in integers:
        # A real W write zeroes the upper half. Otherwise retain only W,
        # keeping the unknown upper half inaccessible to subsequent X reads.
        reg = "w0" if a.high_unknown or b.high_unknown else "x0"
        a, b = (read_reg({"g0": v}, reg) for v in (a, b))
    if a.width != b.width or not a.text or not b.text:
        return None
    if lower.layout.is_ref(a.kind) or lower.layout.is_ref(b.kind):
        return reference_phi(lower, a, b, name)
    if a.literal_slot is not None or b.literal_slot is not None:
        return None
    if a.defined_low or b.defined_low:
        if a.width not in (32, 64) or a.kind not in integers or b.kind not in integers:
            return None
        low = min(a.defined_low or a.width, b.defined_low or b.width)
        # Use a representative word only for the common low bits. Preserve
        # a canonical boolean byte without asserting that W is zero-extended.
        kind = "uint" if a.width == 32 else "ulong"
        canonical = low >= 8 and all(v.kind == "bool" or scalar_is_one_bit(v) for v in (a, b))
        bits = [unsigned(replace(v, defined_low=0), v.width) for v in (a, b)]
        if canonical:
            kind, bits = "bool", [f"(({text} & 1u) != 0)" for text in bits]
        return Value(kind, name, a.width, defined_low=low, high_unknown=a.high_unknown or b.high_unknown,
                     boolean_bytes=a.boolean_bytes & b.boolean_bytes), *bits
    if a.kind == b.kind and a.kind in ("float", "double"):
        return Value(a.kind, name, a.width, cleared_upper_lane=a.cleared_upper_lane and b.cleared_upper_lane), a.text, b.text
    if a.kind in integers and b.kind in integers and a.width in (32, 64):
        kind = "uint" if a.width == 32 else "ulong"
        value = Value(kind, name, a.width, high_unknown=a.high_unknown or b.high_unknown,
                      word_max=merged_bound(a, b), boolean_bytes=a.boolean_bytes & b.boolean_bytes,
                      one_bit=scalar_is_one_bit(a) and scalar_is_one_bit(b), ext32=a.ext32 and b.ext32)
        return value, unsigned(a, a.width), unsigned(b, b.width)
    return None


def common_snapshot(layout, a, b):
    """Intersect path facts about an otherwise identical snapshot."""
    if a == b:
        return a
    if a is None or b is None or a.kind != b.kind:
        return None
    if a.kind in ("int", "uint", "long", "ulong"):
        # A guard can refine W on just one path without changing X.
        # Do not widen defined bits or retain a one-sided range, equality
        # edge or extra array check.
        if replace(a, word_max=b.word_max, equal_word=b.equal_word, prior_bounds=b.prior_bounds) == b:
            bound = None if None in (a.word_max, b.word_max) else max(a.word_max, b.word_max)
            return replace(a, word_max=bound, equal_word=a.equal_word if a.equal_word == b.equal_word else None,
                           prior_bounds=a.prior_bounds & b.prior_bounds)
    elif layout.is_ref(a.kind):
        facts = dict(nonnull=a.nonnull and b.nonnull, known_null=a.known_null and b.known_null)
        shared = replace(a, **facts)
        if shared == replace(b, **facts):
            return shared
    return None


def join_branch(lower, pos, to, regs, taken, flags, depth, frame, other, test, outer):
    if isinstance(outer, LoopScope):
        outer = JoinEnd(outer.latch, outer)
    scope = outer.scope if outer else None
    end = continuation(lower, pos, to, outer)
    live = None
    prefer_graph = lower.converge and (scope is None or lower.loop_graph) and to > pos + 1
    if end is None or prefer_graph:
        if not lower.graph_joins or to <= pos + 1:
            return None
        if not hasattr(lower, "branch_graph"):
            lower.branch_graph = forward_graph(lower, side_exits=lower.converge)
        joins, inputs = lower.branch_graph
        # A short-circuit test can target the enclosing join directly,
        # while the fallthrough exits through a separate return block.
        if prefer_graph and outer is not None and to == outer.position:
            end = to
        elif pos in joins and (end is None or joins[pos] < end):
            end = joins[pos]
            lower.features.add("postdominator-join")
        if end is None or outer is not None and end > outer.position:
            return None
        if prefer_graph and (end < to or any(pos < head < end for head in lower.loops)):
            return None
        live = inputs.get(end)
    if scope is not None:
        # A local join may reach the latch but must never run through
        # a latch or nested header without its loop-carried assignments.
        if (end <= pos or to > end or any(pos < at < end for at in scope.early_latches)
                or any(pos < at < end for at in lower.loops)):
            return None
        lower.features.add("loop-branch-join")
    stop = JoinEnd(end, scope)
    yes = lower.path(to, taken, flags, depth + 1, other, stop=stop)
    no = lower.path(pos + 1, regs, flags, depth + 1, frame, stop=stop)
    if lower.converge and isinstance(yes, tuple) != isinstance(no, tuple):
        # The ordinary lowerer has already emitted and checked the entire
        # terminating arm. Keep the surviving locals in the enclosing scope.
        if isinstance(yes, tuple):
            test = f"!({test})"
            terminal, (rest, common, saved) = no, yes
            frame.sp, frame.stack_epoch, frame.slots = other.sp, other.stack_epoch, other.slots
            frame.initialized, frame.writes = other.initialized, other.writes
            frame.switch_bound = other.switch_bound
        else:
            terminal, (rest, common, saved) = yes, no
        lower.features.add("early-branch-exit")
        return [f"if ({test})", "{", *("    " + s for s in terminal), "}", *rest], end, common, saved
    if not isinstance(yes, tuple) or not isinstance(no, tuple):
        raise Gap("branch arm terminated before its join")
    left, taken, left_flags = yes
    right, regs, right_flags = no
    declarations, common = merge_inputs(lower, end, regs, taken, frame, other, left, right, live)
    if not left:
        test, left, right = f"!({test})", right, []
    block = [*declarations, f"if ({test})", "{", *("    " + s for s in left), "}"]
    if right:
        block.extend(["else", "{", *("    " + s for s in right), "}"])
    return block, end, common, left_flags if left_flags == right_flags else None


def merge_inputs(lower, end, regs, taken, frame, other, left, right, live):
    """Intersect proofs and write phi inputs on their respective edges."""
    if (frame.sp, frame.stack_epoch) != (other.sp, other.stack_epoch):
        raise Gap("incompatible branch stack states")
    if lower.converge and frame.slots != other.slots:
        from .branch_spills import discard_dead

        discard_dead(lower, end, frame, other)
    frame.initialized &= other.initialized
    frame.writes &= other.writes
    if frame.switch_bound != other.switch_bound:
        frame.switch_bound = None
    declarations, common = [], {}

    def merge(a, b):
        shared = common_snapshot(lower.layout, a, b)
        if shared is not None:
            return shared
        name = f"{lower.local_prefix}{lower.locals + 1}"
        if (a.kind == b.kind == "literal-address" and a.width == b.width == 64 and lower.global_memory
                and all(slot in frame.initialized and lower.global_memory.index.direct_slot(slot)[1] == 5
                        for slot in (a.address, b.address))):
            from .scalar_addressing import IndexedStringSlot

            # The local selects a slot. Only a subsequent full LDR reads its text.
            merged = Value(IndexedStringSlot((a.address, b.address)), name, 64), "0u", "1u"
            type_name = "uint"
        else:
            merged = phi(lower, a, b, name)
            type_name = lower.layout.type_name(merged[0].kind) if merged else None
        if merged is None:
            return None
        value, first, second = merged
        lower.locals += 1
        declarations.append(f"{type_name} {name};")
        left.append(f"{name} = {first};")
        right.append(f"{name} = {second};")
        return value

    if frame.slots != other.slots:
        # A spill is private to this frame epoch. Keep a value only when
        # every incoming path defines the exact same byte range. Missing
        # scalar spills stay opaque until overwritten (including at calls).
        slots = {}
        previous_end = frame.sp
        for key in sorted(frame.slots.keys() | other.slots.keys()):
            address, size = key
            if address < previous_end:
                raise Gap("incompatible branch stack states")
            previous_end = address + size
            a, b = other.slots.get(key), frame.slots.get(key)
            if a == b:
                slots[key] = a
            elif size not in (4, 8) or any(v is not None and v.width != size * 8 for v in (a, b)):
                raise Gap("incompatible branch stack states")
            elif a is None or b is None:
                if (a or b).kind not in ("int", "uint", "long", "ulong", "float", "double"):
                    raise Gap("incompatible branch stack states")
                slots[key] = None
            else:
                if lower.converge:
                    # A full all-zero store is also the exact IEEE +0 bit
                    # pattern. No numeric conversion or partial bytes.
                    kind = "float" if size == 4 else "double"
                    zero = Value(kind, "0f" if size == 4 else "0d", size * 8)
                    if a == integer(0, size * 8) and b.kind == kind:
                        a = zero
                    if b == integer(0, size * 8) and a.kind == kind:
                        b = zero
                slots[key] = merge(a, b)
                if slots[key] is None:
                    raise Gap("incompatible branch stack states")
        frame.slots = slots
        lower.features.add("branch-stack-join")
    for key in sorted(regs.keys() & taken.keys()):
        if live is not None and key not in live and taken[key] != regs[key]:
            continue
        value = merge(taken[key], regs[key])
        if value is not None:
            common[key] = value
    if "g0" in common and end < len(lower.code) and lower.code[end][1] in ("br", "blr"):
        from .indirect_dispatch import join_virtual_pair

        join_virtual_pair(lower.code[end][2], regs, taken, common)
    lower.features.add("forward-branch-join")
    if declarations:
        lower.features.add("branch-phi")
    return declarations, common
