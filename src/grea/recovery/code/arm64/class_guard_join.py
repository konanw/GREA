"""Lower a class readiness branch whose cold edge refreshes live values."""

import re

from .branch_join import JoinEnd, merge_inputs
from .class_guard_paths import destination, transparent_guard
from .layout import Gap
from .lowering import reg_key
from .player_eh import scalar_exception_escapes
from .scalar_control_flow import throw_target


# These instructions remain in the same basic block. When there are
# intervening reads the predicate is captured before them, not at the join.
_INTERLEAVED = {"mov", "ldr", "ldrb", "ldp", "adrp", "cmp", "fmov", "fsub", "fmul", "fadd", "fdiv", "fcvt", "fcsel"}


def check_ready_site(elf, decoder, row, binding):
    """Rebind the query, branch polarity and actual initializer PC to the pinned method."""
    load = binding.get("classReadyPc")
    branch = binding.get("classBranchPc")
    call = binding["pc"]
    limit = row["rva"] + row["byteLength"]
    if (not isinstance(load, int) or not isinstance(branch, int) or binding.get("runtime") != "classInit"
            or not row["rva"] <= load < branch < call < limit
            or (load | branch | call) % 4 or branch - load > 48 or call - branch > 28):
        raise Gap("invalid class readiness interval")
    size = call + 4 - load
    offset = elf.offset(load, size)
    code = [(op, text) for _, _, op, text in decoder.disasm_lite(elf.data[offset:offset+size], load)]
    if len(code)*4 != size or code[0][0] != "ldr" or code[-1][0] != "bl":
        raise Gap("invalid class readiness instructions")
    flag = re.fullmatch(r"(w\d+), \[x\d+, #0xe0\]", code[0][1])
    index = (branch - load)//4
    op, text = code[index]
    if (not flag or op not in ("cbz", "cbnz") or not text.startswith(flag[1] + ", #")
            or any(m not in _INTERLEAVED for m, _ in code[1:index])):
        raise Gap("invalid class readiness test")
    target = int(text.split("#")[1], 0)
    start = target if op == "cbz" else branch + 4
    if (not branch < start <= call or (op == "cbnz" and not call < target < limit)
            or call != start and (call != start + 4 or code[-2][0] != "mov"
                                 or not re.fullmatch(r"x0, x\d+", code[-2][1]))):
        raise Gap("class readiness test does not guard its initializer")


def split_guard(lower, pos, end, regs, frame, lines, flag, recent, depth, stop):
    from .runtime_class_init import (class_initializer, emit_class_init, is_init_wrapper,
                                     ready_key, trivial_initializer)

    # Only accept the actual readiness load from the current straight-line walk.
    owner = flag.address
    if (recent[1] is not flag or not isinstance(owner, int)
            or flag.literal_slot not in frame.initialized
            or lower.global_memory.checking_startup):
        return None
    load = recent[0]
    code = lower.code
    if (not 1 <= pos - load <= 12 or not code[load][2].startswith(code[pos][2].split(", ")[0] + ", ")
            or any(op not in _INTERLEAVED for _, op, _ in code[load+1:pos])):
        return None
    reverse = code[pos][1] == "cbz"
    start = end if reverse else pos + 1
    if reverse:
        # Hot MOVs reuse the old snapshots. Cold loads may see new values.
        if (not 2 <= start - pos <= 6 or code[start-1][1] != "b"
                or any(op != "mov" for _, op, _ in code[pos+1:start-1])):
            return None
        end = destination(lower, code[start-1][2])
    if end is None or not 2 <= end - start <= 8:
        return None
    hot_start = pos + 1 if reverse else end
    hot_end = start - 1 if reverse else end
    call = start
    source = "x0"
    if code[start][1] == "mov":
        move = re.fullmatch(r"x0, (x\d+)", code[start][2])
        if not move:
            return None
        source = move[1]
        call += 1
    pc, op, text = code[call]
    klass = regs.get(reg_key(source))
    if (op != "bl" or not klass or klass.kind != "metadata-class"
            or (klass.address, klass.literal_slot) != (owner, flag.literal_slot)):
        return None
    target = int(text[1:], 0)
    tail = code[call+1:end]
    # A second guard may occupy the end of the cold block. Re-enter
    # ordinary lowering there so both helpers and their exits are checked.
    if (len(tail) >= 3 and tail[-2][1] == "cbnz" and destination(lower, tail[-2][2]) == end
            and tail[-1][1] == "bl" and tail[-3][1:] == ("ldr", f"{tail[-2][2].split(', ')[0]}, [x0, #0xe0]")
            and tail[-1][2] == text):
        tail = tail[:-2]
    if len(tail) >= 2 and tail[-1][1] == "cbz":
        nested = destination(lower, tail[-1][2])
        if (nested is not None and nested > end and code[nested][1:] == ("bl", text)
                and tail[-2][1:] == ("ldr", f"{tail[-1][2].split(', ')[0]}, [x0, #0xe0]")):
            # The normal reverse guard proof checks both successors of
            # the copied continuation and the second call's EH region.
            tail = tail[:-1]
            if code[end][1] == "ldr" and re.fullmatch(r"x\d+, \[x0, #0xb8\]", code[end][2]):
                if reverse or end + 1 >= len(code):
                    return None
                # The nested cold edge may duplicate this storage load.
                # Walk it on the outer hot edge too, then join after it.
                end += 1
                hot_end = end
    bound = getattr(stop, "position", getattr(stop, "latch", stop))
    scope = getattr(stop, "scope", stop if hasattr(stop, "latch") else None)
    if ((bound is not None and end > bound) or any(i in lower.loops for i in range(pos + 1, end))
            or any(pos < i < end for i in getattr(scope, "early_latches", ()))):
        return None
    for _, mnemonic, operands in tail:
        if mnemonic == "cbz":
            failure = destination(lower, operands)
            if failure is None or not throw_target(lower, failure):
                return None
        elif mnemonic not in ("ldr", "ldrb", "ldrh", "ldp", "mov", "add", "sub"):
            return None
    if not tail or target in lower.targets or not is_init_wrapper(lower.bindings.runtime, target):
        return None
    ctor = class_initializer(lower.layout, owner)
    if (not ctor or trivial_initializer(lower, ctor) or lower.layout.types[owner]["genericContainerIndex"] >= 0
            or lower.layout.globals.direct_slot(klass.literal_slot) != (
                klass.literal_slot, 1, lower.layout.types[owner]["byvalTypeIndex"])):
        return None

    cold = regs.copy()
    cold["g0"] = klass
    if not (scalar_exception_escapes(lower.layout.elf, code, call)
            or transparent_guard(lower, code[call], cold, frame)):
        raise Gap("class guard reload has a protected initialization call")
    predicate = f"{lower.layout.type_name(owner)}.GreaClassReady"
    if recent[2] != len(lines):
        lower.locals += 1
        name = f"{lower.local_prefix}{lower.locals}"
        lines.insert(recent[2], f"bool {name} = {predicate};")
        predicate = name
    cold_lines, hot_lines = [], []
    binding = emit_class_init(lower, pc, target, klass, cold, cold_lines)
    binding.update(classReadyPc=code[load][0], classBranchPc=code[pos][0])
    lower.call_bindings.append(binding)
    cold.pop("g30", None)
    # The hot successor saw a nonzero flag. On the cold successor only
    # normal completion of Run authorizes accesses to the static storage.
    frame.initialized |= {ready_key(owner), ready_key((owner, klass.literal_slot))}
    other = frame.copy()
    result = lower.path(call + 1, cold, None, depth + 1, other, stop=JoinEnd(end, scope))
    if not isinstance(result, tuple):
        raise Gap("class guard reload does not reach its join")
    body, cold, _ = result
    cold_lines.extend(body)
    hot = regs.copy()
    if hot_start < hot_end:
        result = lower.path(hot_start, hot, None, depth + 1, frame, stop=JoinEnd(hot_end, scope))
        if not isinstance(result, tuple):
            raise Gap("hot class guard path does not reach its join")
        hot_lines, hot, _ = result
    declarations, common = merge_inputs(lower, end, hot, cold, frame, other, cold_lines, hot_lines, None)
    lines.extend([*declarations, f"if (!{predicate})", "{",
                  *("    " + line for line in cold_lines), "}"])
    if hot_lines:
        lines.extend(["else", "{", *("    " + line for line in hot_lines), "}"])
    regs.clear()
    regs.update(common)
    lower.features.add("class-guard-conditional-reload")
    return end, frame.initialized
