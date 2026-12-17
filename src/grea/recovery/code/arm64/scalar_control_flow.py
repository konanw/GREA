"""Graph checks for the scalar ARM64 lowerer."""

from collections.abc import Callable
from dataclasses import dataclass, replace
import re

from .components import immediate
from .layout import Gap
from .lowering import Value


def throw_target(lower, at):
    """A known non-returning BL. Normal lowering still checks the call site."""
    _, op, args = lower.code[at]
    if op != "bl":
        return False
    target = immediate(args)
    if target in lower.targets or target in lower.noops:
        return False
    runtime = getattr(lower.bindings, "runtime", None)
    return (runtime is not None and runtime.role(target) in ("NullReferenceException", "IndexOutOfRangeException")
            or lower.null_helper is not None and lower.null_helper(target))


def cannot_reenter(code, positions, target, origin, *, lower=None):
    """Prove that a jump to an earlier block cannot return to its source.

    Follow both successors even when a condition looks constant. External B
    transfers are tail calls (validated by the lowerer), while an unanalysed
    BR might dispatch back into the method. BL/BLR may return normally.
    """
    pending = [target]
    seen = set()
    while pending:
        at = pending.pop()
        if at == origin:
            return False
        # Reaching the extent cannot close a cycle. Actual fallthrough
        # is still rejected by path(), unless the last call never returns.
        if at >= len(code) or at in seen:
            continue
        seen.add(at)
        _, op, text = code[at]
        if op == "br":
            # A restored tail cannot be an in-method switch if no
            # instruction can have built a TableBranch. Still require the
            # real tail binder and SP/LR checks on every path to BR.
            if (lower is not None and at and " [sp], #" in code[at - 1][2]
                    and not any(ins == "add" and args.endswith(("lsl #2", "sxtw #2", "uxtw #2"))
                                for _, ins, args in code)):
                continue
            return False
        if op == "ret" or lower is not None and throw_target(lower, at):
            continue
        if op == "b" or op.startswith("b.") or op in ("cbz", "cbnz", "tbz", "tbnz"):
            dest = positions.get(immediate(text.rsplit(", ", 1)[-1]))
            if dest is not None:
                pending.append(dest)
            if op == "b":
                continue
        pending.append(at + 1)
    return True


@dataclass(frozen=True)
class LoopRegisters:
    latch: int
    carried: tuple[str, ...]
    killed: frozenset[str]
    first_test: int | None
    branched: bool
    early_latches: tuple[int, ...]
    optional: frozenset[str]
    spills: frozenset[tuple[int, int]]
    side_entry: bool
    extent: int
    rejoins: frozenset[int]
    argument_sites: dict[str, set[int]]


@dataclass
class LoopScope:
    """An active loop. Each path to its latch has its own machine state."""
    head: int
    latch: int
    early_latches: tuple[int, ...]
    finish: Callable
    parent: "LoopScope | None"
    extent: int
    rejoins: frozenset[int]
    joins: object = None


_CALL_CLOBBERS = frozenset(
    [f"g{i}" for i in (*range(19), 30)] + [f"v{i}" for i in range(32) if not 8 <= i < 16])
_ARGUMENTS = frozenset(f"{bank}{i}" for bank in "gv" for i in range(8))


def _call_inputs(lower, op, args):
    from .lowering import reg_key
    from .player_aggregates import abi_record
    from .scalar_stack import parameter_location

    address = immediate(args) if op == "bl" else None
    if address in lower.noops:
        return set(), set()
    target = lower.targets.get(address)
    if target is None:
        # Shared/indirect signatures require the actual MethodInfo snapshot.
        # Keep possible arguments only when we can prove a backedge value.
        # The ordinary binder still has to read every required register.
        return set(), _ARGUMENTS
    gp = int(not target["flags"] & 16)
    uses = {"g0"} if gp else set()
    fp = offset = 0
    try:
        for kind, _ in lower.layout.parameters(target, lower.signature_kind):
            names, gp, fp, _, offset = parameter_location(lower, kind, gp, fp, abi_record(lower, kind), offset)
            uses.update(map(reg_key, names))
    except Gap:
        return uses, _ARGUMENTS
    return uses, set()


def _live_in(blocks, head, optional):
    """Backward liveness over basic blocks, including skips and inner cycles."""
    live = {start: set() for start in blocks}
    changed = True
    while changed:
        changed = False
        for start, (uses, possible, defs, successors) in reversed(blocks.items()):
            out = set().union(*(live[s] for s in successors if s in live))
            incoming = (possible if optional else uses) | (out - defs)
            if incoming != live[start]:
                live[start] = incoming
                changed = True
    return live[head]


def _reaching_writes(blocks, outputs, calls, head):
    """Explicit argument writes reaching a backedge without an intervening call."""
    predecessors = {start: [] for start in blocks}
    for start, (_, _, _, successors) in blocks.items():
        for dest in successors:
            if dest in blocks:
                predecessors[dest].append(start)
    pending = list(predecessors[head])
    seen, reaching = set(), set()
    while pending:
        start = pending.pop()
        if start in seen:
            continue
        seen.add(start)
        reaching.update(outputs[start])
        # Calls clobber both argument banks. A possible ABI result alone
        # does not establish a new explicit argument for an unknown call.
        if start != head and start not in calls:
            pending.extend(predecessors[start])
    return reaching


def _entry_calls(blocks, head, sites):
    """Only calls reachable before the first definition can read a header input."""
    result = {}
    for key, uses in sites.items():
        pending, seen = [head], set()
        while pending:
            start = pending.pop()
            if start in seen or start not in blocks:
                continue
            seen.add(start)
            if start in uses:
                result.setdefault(key, set()).add(uses[start])
            _, _, defs, successors = blocks[start]
            if key not in defs:
                pending.extend(successors)
    return result


def loop_registers(lower, head, latches, writes, reads, edges, loops, detached):
    """Compute liveness for full iterations, after peeling forward entries."""
    from .lowering import reg_key, storage_width
    from .scalar_addressing import _WRITEBACK

    code = lower.code
    spills = set()
    latch, first_test = latches[-1], None
    early = ()
    # Keep the existing fused floating test under its stricter checks.
    floating_pair = (len(latches) == 2 and latches[0] == latch - 3
                     and code[latch - 3][1] == "b.gt" and code[latch][1] == "b.mi")
    if floating_pair:
        if (code[latch - 2][1] != "fmov" or code[latch - 1][1] != "fcmp"
                or not re.fullmatch(r"[sd]\d+, [wx](?:\d+|zr)", code[latch - 2][2])):
            return None
        first_test = latches[0]
    elif len(latches) > 1:
        # An early B terminates its arm. The ordinary arm-entry check
        # below requires a separate predecessor for the next instruction.
        early = tuple(latches[:-1])
    extent, rejoins = latch, frozenset()
    returns = {src: dst for src, dst in edges.items() if src > latch and head < dst <= latch}
    nested = loops.get(next(iter(returns.values()))) if len(returns) == 1 else None
    # A break from an inner loop can jump straight to the outer header.
    # Its fallthrough still belongs to the inner iteration. Include the
    # complete inner body in the outer writes and live-input fixed point.
    crossing = (nested is not None and not nested.side_entry and not nested.rejoins
                and nested.latch == nested.extent == max(returns) and not nested.early_latches
                and first_test is None and code[latch][1] != "b" and returns[nested.latch] < latch
                and all(site < returns[nested.latch] for site in early)
                and not any(ins == "br" for _, ins, _ in code[head:nested.extent]))
    if crossing:
        extent = nested.extent
    elif returns:
        # A conditional latch can have an out-of-line arm behind a
        # jump over it. The suffix from the earliest rejoin may branch
        # forward or exit, but cannot re-enter the arm before the latch.
        extent = max(returns)
        rejoins = frozenset(returns.values())
        first = min(rejoins)
        if (len(latches) != 1 or code[latch][1] == "b"
                or code[latch + 1][1] != "b" or edges.get(latch + 1, -1) <= extent
                or any(first <= src < latch and head <= dst <= extent and not src < dst <= latch
                       for src, dst in edges.items())
                or not any(head <= src < first and dst == latch + 2 for src, dst in edges.items())):
            return None
    starts = {head}
    unconditional = code[latch][1] == "b"
    # Switch targets are decoded only with the actual path's immutable
    # table and index proof. Keep all possible case starts and require
    # their actual reads to bind even if liveness missed an indirect edge.
    switches = [i for i in range(head, latch) if code[i][1] == "br"]
    if switches and (returns or first_test is not None or any(
            src < head < dst <= latch for src, dst in edges.items())):
        return None
    branched = unconditional or bool(switches) or crossing
    has_exit = False
    arm_entries = set()
    side_entry = False
    for source, target in edges.items():
        if head < target <= extent and not head <= source <= extent:
            # A forward entry can execute a partial iteration outside this
            # scope. It cannot carry that state into a full trip except
            # through a separately lowered header. Reject crossing cycles.
            if source > extent or first_test is not None or returns:
                return None
            side_entry = True
        if not head <= source <= extent or source == latch and not returns:
            continue
        starts.add(source + 1)
        if head <= target <= extent:
            starts.add(target)
            if source < target and code[source][1] != "b":
                arm_entries.add(target)
            if source == first_test or source == latch or source in returns:
                continue
            if (target <= source and source not in early
                    and (target not in loops or loops[target].extent > latch
                         or source not in (loops[target].latch, *loops[target].early_latches))):
                return None
            branched = True
        else:
            has_exit = True
    if side_entry and any(cannot_reenter(code, lower.pc, head, at) for at in latches):
        # Shared exits retain the current path's register state. A numeric
        # backward edge alone does not imply a complete iteration.
        return None
    if unconditional and not has_exit:
        return None
    if branched and first_test is not None:
        return None

    blocks, outputs_by_block, calls = {}, {}, set()
    written, explicit = set(), set()
    argument_sites = {}
    for at in range(head, extent + 1):
        if at in starts:
            start = at
            outputs_by_block[start] = set()
            uses, possible, defs = set(), set(), set()
        _, op, args = code[at]
        sources = set(map(reg_key, re.findall(r"\b[wxsdq]\d+\b", args)))
        dests = set()
        if op in ("bl", "blr"):
            required, maybe = _call_inputs(lower, op, args)
            if op == "bl":
                for key in required - defs:
                    argument_sites.setdefault(key, {})[start] = immediate(args)
            sources.update(required)
            possible.update(maybe - defs)
            calls.add(start)
            outputs_by_block[start].clear()
            dests = _CALL_CLOBBERS
        elif op == "br" and at in switches:
            # A case may bypass arbitrary definitions. No written register
            # outside the carried set survives at the next loop header.
            pass
        elif at in detached:
            # A detached direct transfer is not an incoming normal edge.
            # Keep its explicit operands as conservative reads.
            pass
        elif at in edges:
            if op == "b" and at != extent:
                # Skip a competing arm only if it has its own entry.
                if head <= edges[at] <= extent and at + 1 not in arm_entries and not (switches and switches[0] < at):
                    return None
                branched = True
        elif op == "movi" and (dest := re.match(r"[vd](\d+)[.,]", args)):
            dests = {"v" + dest[1]}
            sources = set()
            explicit.update(dests)
        elif op in ("fadd", "fsub", "fmul", "fdiv", "ext", "uzp1", "uzp2", "zip1", "zip2") and args.startswith("v"):
            target, operands = args.split(", ", 1)
            dests = {target.split(".")[0]}
            sources = set(re.findall(r"\bv\d+\b", operands))
            explicit.update(dests)
        elif ((op == "mov" and (copy := re.fullmatch(r"v(\d+)\.16b, v(\d+)\.16b", args)))
              or (op == "rev64" and (copy := re.fullmatch(r"v(\d+)\.2s, v(\d+)\.2s", args)))):
            dests = {"v" + copy[1]}
            sources = {"v" + copy[2]}
            explicit.update(dests)
        elif op == "mov" and (lane := re.fullmatch(r"([sw]\d+), (v\d+)\.s\[[0-3]\]", args)):
            dests = {reg_key(lane[1])}
            sources = {lane[2]}
            explicit.update(dests)
        elif op == "mov" and (insert := re.fullmatch(r"(v\d+)\.s\[1\], (?:w(?:\d+|zr)|v\d+\.s\[[0-3]\])", args)):
            dests = {insert[1]}
            sources.update(re.findall(r"\bv\d+\b", args))  # INS also reads lane zero.
            explicit.update(dests)
        elif op in ("str", "strb", "strh") and (store := _WRITEBACK.fullmatch(args)):
            dests = {reg_key(store[2])}
            explicit.update(dests)
        elif op in ("ldr", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw") and (load := _WRITEBACK.fullmatch(args)):
            # The base is both consumed and defined. A carried interior
            # address still has to pass the ordinary header type checks.
            sources = {reg_key(load[2])}
            dests = sources | {reg_key(load[1])}
            explicit.update(dests)
        elif (op not in writes | reads or re.search(r"\b[bhv]\d+\b|\][!,]", args)
              or re.search(r"\bw?sp\b", args) and ", [sp" not in args
              and not (op in ("mov", "add") and re.fullmatch(r"x\d+, sp(?:, #(?:0x[0-9a-f]+|\d+))?", args))):
            return None
        elif op.startswith("st") and ", [sp" in args:
            match = re.fullmatch(r"(.+), \[sp(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]", args)
            if not match:
                return None
            offset = int(match[2] or "0", 0)
            for reg in match[1].split(", "):
                if not re.fullmatch(r"[wxsdq](?:\d+|zr)", reg):
                    return None
                size = 16 if reg.startswith("q") else storage_width(op, reg)
                # A Q transfer can define two complete words or one opaque
                # vector. Neither spelling may reuse a stale entry snapshot.
                if size == 16:
                    spills.update(((offset, 8), (offset + 8, 8)))
                spills.add((offset, size))
                offset += size
        elif op in writes:
            count = 2 if op == "ldp" else 1
            outputs = args.split(", ")[:count]
            banks = "wxsdq" if op in ("ldr", "ldur", "ldp") else "wxsd"
            if not all(re.fullmatch(rf"[{banks}]\d+|[wx]zr", reg) for reg in outputs):
                return None
            dests = {reg_key(reg) for reg in outputs if not reg.endswith("zr")}
            explicit.update(dests)
            if op not in ("movk", "bfi", "bfxil"):
                sources = set(map(reg_key, re.findall(r"\b[wxsdq]\d+\b", args.split(", ", count)[-1])))
        if op not in ("bl", "blr"):
            outputs_by_block[start].update(dests & _ARGUMENTS)
        uses.update(sources - defs)
        defs.update(dests)
        written.update(dests)
        if at == extent or at + 1 in starts:
            successors = set() if op == "b" else {at + 1}
            if at in edges:
                successors.add(edges[at])
            blocks[start] = uses, possible, defs, successors
    live = _live_in(blocks, head, False)
    possible = _live_in(blocks, head, True)
    if first_test is not None and reg_key(code[latch - 2][2].split(", ")[0]) in live | possible:
        return None
    # A clobber by itself supplies no value on the backedge. Only explicit
    # writes and possible ABI result registers can produce a new snapshot.
    # Kill other volatile inputs; reading one must fail at the actual use.
    live &= explicit | {"g0", "g1", "v0", "v1", "v2", "v3"}
    optional = (possible & explicit) - live
    if optional:
        optional &= _reaching_writes(blocks, outputs_by_block, calls, head)
    # A conditional assignment may only be consumed outside the loop.
    # Propose a header local for explicit writes live through a side exit.
    # The preheader and every latch still have to bind that local.
    if explicit - live and has_exit:
        from .branch_graph import _inputs

        exits = {dst for *_, successors in blocks.values() for dst in successors if dst not in blocks}
        hints = dict(blocks)
        for dst in exits:
            end = dst
            while end < len(code) and code[end][1] not in ("br", "ret"):
                end += 1
                if end - 1 in edges:
                    break
            uses = {key for key in _inputs(code, dst, end, ()) if key.startswith("g")}
            if code[0][0] in getattr(lower.layout.elf, "exception_tables", ()):
                # A cleanup can be followed by several guards before the
                # saved result bit is tested. These are only liveness hints.
                # The optional walk still proves every latch and every use.
                for _, ins, operands in code[end:end + 24]:
                    if ins in ("ret", "br"):
                        break
                    if ins in ("and", "tbz", "tbnz") and (bit := re.fullmatch(
                            r"(?:w\d+, )?w(19|2[0-9]), #(?:1|0, #0x[0-9a-f]+)", operands)):
                        uses.add("g" + bit[1])
            hints[dst] = uses, set(), set(), set()
        outside = (_live_in(hints, head, False) & explicit) - live - optional
        lower.exit_candidates |= bool(outside)
        if lower.exit_inputs:
            optional |= outside
    return LoopRegisters(latch, tuple(sorted(live & written)), frozenset(written - live),
                         first_test, branched, early, frozenset(optional), frozenset(spills),
                         side_entry, extent, rejoins, _entry_calls(blocks, head, argument_sites))


def unused_loop_input(lower, loop, key):
    """A missing input may be dead at every direct call that requested it.

    Never synthesize its value. Explicit reads still fail on the unbound
    register, and each actual call must independently bind or prove it dead.
    """
    sites = loop.argument_sites.get(key)
    return (bool(sites) and lower.receivers is not None and getattr(lower.bindings, "open_closure", False)
            and all(lower.receivers.unused.proven(site, int(key[1:]), bank=key[0]) for site in sites))


def suggest_loop_slots(lower, head, entry, retained):
    """Suggest storage types only. The next walk must prove every initial value."""
    for slot in entry.slots.keys() - retained.keys():
        # Losing a definition is safe only if a new walk from the method
        # entry can prove every read without that slot.
        lower.loop_register_candidates.add((head, slot, "forget"))
    for slot, value in retained.items():
        if value is None or value == entry.slots.get(slot):
            continue
        old = entry.slots.get(slot)
        if (old and (old.reference_lane or value.reference_lane) and old.kind != value.kind
                and (lower.layout.is_ref(old.kind) or lower.layout.is_ref(value.kind))
                and old.immediate != 0 and value.immediate != 0):
            # A reused indirect result buffer may hold unrelated closed
            # records. Re-run without this lane: every read, including on
            # the zero-trip exit, must acquire a fresh definition.
            lower.loop_register_candidates.add((head, slot, "forget"))
            continue
        pos, size = slot
        if size == 1 and value.kind == "bool" and slot in entry.slots:
            lower.loop_slot_candidates.setdefault(head, {})[slot] = "bool"
            continue
        if size not in (4, 8):
            continue
        # A scratch store can reuse the bytes of a dead reference. Its
        # old value must be forgotten, never split into integer members.
        if slot not in entry.slots and not (size == 4 and any(
                (word := entry.slots.get((start, 8))) and word.kind in ("long", "ulong")
                for start in (pos, pos - 4))):
            continue
        if not old and size == 4 and any(
                (word := entry.slots.get((start, 8))) and word.reference_lane for start in (pos, pos - 4)):
            # Never split a former reference into scalar words. The missing
            # 8-byte slot is already a forget candidate above.
            continue
        if lower.layout.is_ref(value.kind) or value.kind in ("int", "uint", "long", "ulong", "float", "double"):
            lower.loop_slot_candidates.setdefault(head, {})[slot] = value.kind


def suggest_loop_registers(lower, head, bindings, optional, incoming):
    """Weaken a failed header assumption. A fresh traversal checks every use."""
    from .loop_values import propose

    for key, local in bindings.items():
        if not isinstance(key, str):
            continue  # A private spill has its own width and alias rules.
        value = incoming.get(key)
        propose(lower, head, key, local, value)
        if local.below and local.induced_index and (not value or value.below != local.below):
            # The latch did not re-establish the counted bound. Retry without
            # it, leaving each element access to its own explicit check.
            lower.loop_register_candidates.add((head, key, "uncounted"))
        if ((not value or value.defined_low or value.width != local.width or value.kind != local.kind)
                and (key in optional or unused_loop_input(lower, lower.loops[head], key))):
            # Only a possible ABI input. The real call binder must succeed
            # without the stale snapshot, as must any read on an exit path.
            action = "forget"
        elif not value or value.defined_low or value.high_unknown:
            continue
        elif (local.width == 32 and not local.high_unknown and local.kind == "uint"
              and value.width == 64 and value.kind in ("long", "ulong")):
            action = "widen"
        elif (local.nonnull and lower.layout.is_ref(local.kind) and not (value.nonnull or value.receiver)
              and value.kind == local.kind and local.literal_slot is None):
            action = "nullable"
        else:
            continue
        lower.loop_register_candidates.add((head, key, action))


def next_loop_slots(lower):
    """Grow the set of proposed locals monotonically across nested loops."""
    result = {head: slots.copy() for head, slots in lower.loop_slot_types.items()}
    candidates = [lower.loop_slot_candidates]
    # The initial scratch walk intentionally erased preheader stores.
    # Retry only a failed read, never replace a successful scratch walk.
    if lower.loop_spill_candidates and any(site["reason"] in (
            "uninitialized or overlapping stack slot", "unassigned private stack argument",
            "unproven private reference slot") for site in lower.blockers):
        candidates.append(lower.loop_spill_candidates)
    for proposals in candidates:
        for head, slots in proposals.items():
            for key, kind in slots.items():
                result.setdefault(head, {}).setdefault(key, kind)
    return result if result != lower.loop_slot_types else None


def _split_loop_words(frame, hints):
    """A copied record may enter in X words and return as individual W fields."""
    from .lowering import unsigned

    for (start, size), word in list(frame.slots.items()):
        if size != 8 or not word or word.width != 64 or word.kind not in ("long", "ulong"):
            continue
        halves = [(pos, 4) for pos in (start, start + 4) if (pos, 4) in hints]
        if not halves:
            continue
        if word.high_unknown or word.receiver or not word.text or word.literal_slot is not None:
            raise Gap("unstable loop stack slots")
        # Only materialize the requested fields. A missing half (e.g. tail
        # padding) has no definition and cannot supply a later load.
        del frame.slots[start, size]
        for pos, width in halves:
            shift = (pos - start) * 8
            if not word.covers(0xffffffff << shift) or hints[pos, width] not in ("int", "uint", "float"):
                raise Gap("unstable loop stack slots")
            bits = unsigned(replace(word, defined_low=0), 64)
            if shift:
                bits = f"({bits} >> {shift})"
            frame.slots[pos, width] = Value("uint", f"unchecked((uint)({bits}))", 32)


def bind_loop_slots(lower, head, frame, initial):
    """Forget all facts except storage width and type. Recheck the latch as for registers."""
    from .lowering import unsigned

    slots = {}
    hints = lower.loop_slot_types.get(head, {})
    if hints:
        _split_loop_words(frame, hints)
    for slot, kind in sorted(hints.items()):
        if slot not in frame.slots and getattr(lower, "exit_inputs", False):
            # Another entry to this loop did not define the proposed slot.
            # Start without it, requiring fresh definitions on this walk.
            continue
        entry = frame.slots.get(slot)
        width = slot[1] * 8
        if width == 8 and kind == "bool":
            width = 32  # Register representation of a single canonical byte.
        if (not entry or entry.width != width or entry.defined_low or width == 64 and entry.high_unknown
                or entry.literal_slot is not None or not entry.text):
            raise Gap("unstable loop stack slots")
        if kind == "bool" and slot[1] == 1:
            expression = lower.convert(entry, kind)
        elif lower.layout.is_ref(kind):
            if width != 64 or (entry.kind != kind and entry.immediate != 0
                               and not lower.layout.is_ref(entry.kind)):
                raise Gap("unstable loop stack slots")
            expression = "null" if entry.immediate == 0 else lower.convert(entry, kind)
        elif kind in ("float", "double"):
            if entry.kind in ("int", "uint", "long", "ulong") and (kind, width) in (("float", 32), ("double", 64)):
                from .player_blocks_support import scalar_field_bitcast

                entry = scalar_field_bitcast(lower, entry, slot[1], True)
            if entry.kind != kind:
                raise Gap("unstable loop stack slots")
            expression = entry.text
        else:
            kind = "uint" if width == 32 else "ulong"
            if entry.kind in ("float", "double"):
                entry = lower.bitcast(entry, "w0" if width == 32 else "x0")
            expression = unsigned(entry, width)
        lower.locals += 1
        name = f"{lower.local_prefix}{lower.locals}"
        initial.append(f"{lower.layout.type_name(kind)} {name} = {expression};")
        frame.slots[slot] = slots[slot] = Value(kind, name, width)
        lower.features.add("loop-stack-phi")
    return slots


def loop_reference(lower, register, value, latch):
    """A derived entry may follow an inherited link typed as its base class."""
    from .registered_fields import inherited_field

    kind, text = value.kind, value.text
    _, op, args = lower.code[latch - 1]
    reg = "x" + register[1:]
    link = re.fullmatch(rf"{reg}, \[{reg}, #(0x[0-9a-f]+|\d+)\]", args)
    if op == "ldr" and link and isinstance(kind, int):
        offset = int(link[1], 0)
        if offset not in lower.layout.field_map(kind):
            try:
                path, _ = inherited_field(lower, kind, offset)
            except Gap:
                pass
            else:
                if len(path) == 1 and path[0].owner == path[0].kind:
                    kind = path[0].kind
                    text = lower.convert(value, kind)
    # Preserve the literal identity restriction. Allocation identity and
    # constant array length need not hold on later iterations.
    return Value(kind, text, 64, nonnull=value.receiver or value.nonnull, literal_slot=value.literal_slot)


def guarded_loop(lower, pos, to, regs, skipped, flags, depth, frame, skip_frame, test):
    """Join a skipped loop at the instruction after its latch."""
    from .branch_join import common_snapshot
    from .player_blocks import scalar_loop

    head = pos + 2
    loop = lower.loops.get(head)
    if lower.region_joins and to > head:
        # A single normal exit may skip an entire loop. Lower every
        # straight-line preheader instruction before the header.
        head = next((i for i in range(pos + 1, to) if i in lower.loops), None)
        loop = lower.loops.get(head)
        if (not loop or loop.latch + 1 != to or loop.early_latches or loop.side_entry
                or lower.code[loop.latch][1] == "b"
                or any(head < nested < to for nested in lower.loops)
                or any(op == "br" for _, op, _ in lower.code[head:to])
                or any(op not in ("mov", "ldr", "add", "sub", "adrp") for _, op, _ in lower.code[pos + 1:head])):
            return None
    elif loop is None or loop.branched or loop.latch + 1 != to or lower.code[pos + 1][1] != "mov":
        return None
    prefix, inputs, _ = lower.path(pos + 1, regs, flags, depth, frame, stop=head)
    body, done = scalar_loop(lower, head, inputs, depth, frame, join=True)
    if lower.converge and frame.slots != skip_frame.slots:
        from .branch_spills import discard_dead

        discard_dead(lower, to, frame, skip_frame)
    if (frame.sp, frame.stack_epoch, frame.slots) != (skip_frame.sp, skip_frame.stack_epoch, skip_frame.slots):
        raise Gap("incompatible guarded loop stack states")
    frame.initialized &= skip_frame.initialized
    frame.writes &= skip_frame.writes
    frame.switch_bound = None
    # Only identical snapshots can be used outside the guarded scope.
    # A consumer of any other register will have to redefine it first.
    common = {key: shared for key, value in skipped.items()
              if (shared := common_snapshot(lower.layout, value, done.get(key))) is not None}
    lower.features.add("guarded-loop-join")
    return [f"if (!({test}))", "{", *("    " + line for line in prefix + body), "}"], common


def scalar_integer_result(lower):
    kind = lower.result
    if isinstance(kind, int):
        if lower.layout.bits[kind] & 3 != 3:
            return False
        kind = lower.layout.scalar(kind)
    return kind in ("int", "uint", "long", "ulong", "bool")


def reusable_return(lower, pos):
    """Constant exit, or an epilogue leaving the scalar result register intact."""
    _, op, text = lower.code[pos]
    if op == "mov" and re.fullmatch(r"[wx]0, (?:[wx]zr|#-?(?:0x[0-9a-f]+|\d+))", text):
        if not (lower.result in ("int", "uint", "long", "ulong", "bool")
                or isinstance(lower.result, int) and lower.layout.bits[lower.result] & 2):
            return False
        pos += 1
    elif lower.result == "void" or (lower.split_budget and op in ("ldr", "ldp")
                                    and scalar_integer_result(lower)):
        while pos < len(lower.code):
            _, op, text = lower.code[pos]
            if op not in ("ldr", "ldp") or ", [sp" not in text:
                break
            if lower.result != "void" and re.search(r"\b[wx]0\b", text):
                return False
            pos += 1
        if (pos < len(lower.code) and lower.code[pos][1] == "add"
                and re.fullmatch(r"sp, sp, #(?:0x[0-9a-f]+|\d+)", lower.code[pos][2])):
            pos += 1
    else:
        return False
    return pos < len(lower.code) and lower.code[pos][1:] == ("ret", "")


def return_state(regs, frame):
    # Only compare states in one method: incoming stack arguments are
    # immutable, local stack slots may supply LR, writes prove out parameters.
    return regs.get("g30"), frame.sp, frame.slots.copy(), frame.writes.copy()
