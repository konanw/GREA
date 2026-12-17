"""Verify a shared Monitor cleanup or a duplicated instance-field reset."""

from dataclasses import replace
import re

from .address_arguments import StackAddress
from .components import immediate
from .layout import ByReference, Gap
from .scalar_handler_paths import rethrows_original


def runtime_pair(lower, begin):
    from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
    from .scalar_eh import plt_name

    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    for index, name in ((begin, "__cxa_begin_catch"), (begin + 2, "__cxa_end_catch")):
        _, op, text = lower.code[index]
        if op != "bl" or plt_name(lower.layout.elf, decoder, immediate(text)) != name:
            return False
    return True


def field_cleanup(lower, pos, site, rtti):
    from .scalar_catch import saved_frame

    code = lower.code
    start = lower.pc[site[2]]
    ops = [item[1:] for item in code[start:start+9]]
    if not saved_frame(lower, pos, "x20"):
        return None
    if code[pos][1] == "bl":
        target = lower.targets.get(immediate(code[pos][2]))
        if not target or target["name"] in (".ctor", ".cctor"):
            return None
    if (len(ops) != 9 or start <= pos + 2 or ops[0] != ("cmp", "w1, #1") or ops[1][0] != "b.ne"
            or ops[3] != ("ldr", "x20, [x0]") or ops[5][0] != "strb"
            or not re.fullmatch(r"wzr, \[x19, #(?:0x[\da-f]+|\d+)\]", ops[5][1])
            or code[pos+1][1:] != ops[5] or ops[6] != ("cbz", f"x20, #{code[pos+2][0]:#x}")
            or not runtime_pair(lower, start+2)):
        return None
    # The original managed payload can unwind into a second, distinct
    # wrapper catch. Only a terminal constant exit needs no register merge.
    rethrow = code[start+8][0]
    outer = next((r for r in lower._protected_sites if r[0] <= rethrow and rethrow+4 <= r[1]), None)
    if not rethrows_original(lower, start+7, "x20", rtti, outer_site=outer):
        return None
    details = {}
    if outer:
        from .scalar_eh import catch_return, wrapper_type

        if (any(n % 4 for n in outer[:3]) or outer[2] not in lower.pc or outer[2] <= rethrow
                or wrapper_type(lower.layout.elf, code[0][0], outer[3]) != rtti):
            return None
        target = catch_return(lower, start+8, outer, rtti, rethrow=True)
        if not target or "statement" not in target or "filters" in target:
            return None
        details["outerCatch"] = target
    return dict(kind="field-finally", landingPad=site[2], wrapperRtti=rtti, begin=code[start+2][0], **details,
                saved=20, cleanups=[code[pos+1][0], code[start+5][0]], rethrowPc=code[start+8][0])


def monitor_method(lower, instruction, name, parameters):
    _, op, text = instruction
    target = lower.targets.get(immediate(text)) if op == "bl" else None
    if not target or target["name"] != name or not target["flags"] & 16:
        return False
    owner = target["declaringType"]
    layout = lower.layout
    return (layout.assembly[owner] == "mscorlib" and layout.names[owner] == ("System.Threading", "Monitor")
            and layout.signature_kind(target["returnTypeIndex"]) == "void"
            and tuple(k for k, _ in layout.parameters(target, layout.signature_kind)) == parameters)


def monitor_region(lower, pos, site, rtti):
    """Single entry. The normal and exceptional edges share one lockTaken byte and Exit call."""
    from .scalar_eh import unprotected

    code = lower.code
    start = lower.pc[site[2]]
    if code[start][1] == "b":
        start = lower.pc.get(immediate(code[start][2]), -1)
    extra = code[0][1:] == ("str", "x22, [sp, #-0x30]!")
    if (not (extra or code[0][1:] == ("sub", "sp, sp, #0x30"))
            or [item[1:] for item in code[1:3]] != [("stp", "x21, x20, [sp, #0x10]"),
                                          ("stp", "x19, x30, [sp, #0x20]")]
            or start < 0 or start + 7 >= len(code)):
        return None
    pad = [item[1:] for item in code[start:start+9]]
    save, compare = ("mov", "x21, x0"), ("cmp", "w1, #1")
    if (pad[:2] not in ([save, compare], [compare, save]) or pad[2][0] != "b.ne"
            or pad[3] != ("mov", "x0, x21") or pad[5] != ("ldr", "x20, [x0]")):
        return None
    jump = 7 + int(pad[7] in (("mov", "w21, wzr"), ("mov", "w21, #-1"), ("mov", "x21, xzr")))
    if len(pad) <= jump or pad[jump][0] != "b":
        return None
    guard = lower.pc.get(immediate(pad[jump][1]))
    if guard is None or not 4 < guard < start - 8:
        return None
    ops = [item[1:] for item in code[guard:guard+12]]
    if (ops[0] != ("ldrb", "w8, [sp, #0xc]") or ops[1] != ("cbz", f"w8, #{code[guard+5][0]:#x}")
            or ops[2:4] != [("mov", "x0, x19"), ("mov", "x1, xzr")]
            or not monitor_method(lower, code[guard+4], "Exit", ("object",))
            or not unprotected(lower.layout.elf, code[0][0], len(code)*4, code[guard+4][0])
            or ops[5][0] != "cbnz" or not ops[5][1].startswith("x20, #")):
        return None
    rethrow = lower.pc.get(immediate(ops[5][1].split(", ")[1]))
    if (rethrow is None or not rethrows_original(lower, rethrow, "x20", rtti)
            or not runtime_pair(lower, start+4)):
        return None
    epilogue = [("ldp", "x19, x30, [sp, #0x20]"), ("ldp", "x21, x20, [sp, #0x10]"),
                ("add", "sp, sp, #0x30"), ("ret", "")]
    if extra:
        epilogue[2] = ("ldr", "x22, [sp], #0x30")
    if ops[6:10] != epilogue and not (ops[6] in (("mov", "w0, w21"), ("mov", "x0, x21"))
                                    and ops[7:11] == epilogue):
        return None
    enter = next((at for at in range(guard-1, max(-1, guard-33), -1)
                  if monitor_method(lower, code[at], "Enter", ("object", ByReference("bool", "ref")))), None)
    if enter is None or pos < enter:
        return None
    # A NULL helper outside the main interval is allowed only as a terminal
    # successor. All ordinary paths must reach the same cleanup.
    sites = {enter}
    zero = False
    for at in range(enter+1, guard):
        _, op, text = code[at]
        if op in ("bl", "blr"):
            sites.add(at)
        elif op == "cbz":
            target = lower.pc.get(immediate(text.rsplit(", ", 1)[1]))
            if (target is None or target <= guard or code[target][1] != "bl"
                    or lower.receivers.runtime.role(immediate(code[target][2])) != "NullReferenceException"):
                return None
            sites.add(target)
        elif (op not in ("mov", "ldr", "ldp", "ldrb", "str", "strb", "strh", "adrp", "add", "tst", "cinc")
              or "sp" in text or "!" in text or "], " in text):
            return None
        elif op not in ("str", "strb", "strh"):
            written = text.split(", [")[0] if op == "ldp" else text.split(", ")[0]
            if re.search(r"\b[wx]19\b", written):
                return None
            if re.search(r"\b[wx]20\b", written):
                zero = (op, text) == ("mov", "x20, xzr")
    if not zero or pos not in sites:
        return None
    for at in sites:
        pc = code[at][0]
        row = next((s for s in lower._protected_sites if s[0] <= pc and pc+4 <= s[1]), None)
        if not row or row[3] != 3 or any(n % 4 for n in row[:3]) or row[2] not in lower.pc:
            return None
        if row[2] != code[start][0] and code[lower.pc[row[2]]][1:] != ("b", f"#{code[start][0]:#x}"):
            return None
    return dict(kind="monitor-finally", landingPad=site[2], wrapperRtti=rtti, begin=code[start+4][0],
                enter=code[enter][0], saved=20, cleanups=[code[guard][0]], rethrowPc=code[rethrow+1][0])


def prepare_monitor(lower, pc, regs, frame, lines):
    from .lowering import ManagedAddress, Value

    handler = lower.exception_sites.get(pc)
    if not handler or handler.get("enter") != pc:
        return
    flag = frame.sp + 12
    obj = regs.get("g19")
    if (frame.sp != -48 or frame.stack_epoch != 1 or not obj or regs.get("g0") != obj
            or not lower.layout.is_ref(obj.kind) or not obj.text
            or not regs.get("g1") or regs["g1"].kind != StackAddress(flag, frame.stack_epoch)
            or not frame.slots.get((flag, 1)) or frame.slots[flag, 1].immediate != 0
            or (lower.code[0][1] == "str" and frame.slots.get((-48, 8), False) is not None)
            or any(frame.slots.get((at, 8), False) is not None for at in (-32, -24, -16))
            or not frame.slots.get((-8, 8)) or frame.slots[-8, 8].kind != "link"
            or any(isinstance(v.kind, StackAddress) for k, v in regs.items() if k != "g1")):
        raise Gap("unproven monitor object or private lockTaken byte")
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"bool {name} = false;")
    regs["g1"] = Value(ManagedAddress("bool", "ref"), name, 64)
    frame.slots[flag, 1] = Value("bool", name, 32)


def finish_monitor(lower, pc, regs, frame, lines, first, depth):
    from .branch_join import JoinEnd
    from .lowering import clobber_call_registers

    handler = lower.exception_sites[pc]
    guard = lower.pc[handler["cleanups"][0]]
    flag = frame.slots[frame.sp+12, 1]
    if len(lines) != first + 2 or f"ref {flag.text}" not in lines[-1]:
        raise Gap("unproven Monitor.Enter projection")
    enter = lines.pop()
    normal = frame.copy()
    # A terminal null check in this body must never be reused outside
    # its protected region, even if the destination PC is shared.
    original = lower.throw_exits
    lower.throw_exits = {}
    lower.active_monitor = pc
    try:
        inputs = regs.copy()
        inputs.pop("g30", None)
        body = lower.path(lower.pc[pc]+1, inputs, None, depth+1, normal, stop=JoinEnd(guard))
    finally:
        lower.active_monitor = None
        lower.throw_exits = original
    if (not isinstance(body, tuple) or normal.slots != frame.slots or normal.sp != frame.sp
            or not body[1].get("g19") or not body[1].get("g20") or body[1]["g20"].immediate != 0
            or replace(body[1]["g19"], nonnull=regs["g19"].nonnull) != regs["g19"]):
        raise Gap("monitor body did not preserve its lock or exit state")
    effects, after, _ = body
    release = lower.path(guard+2, {"g19": regs["g19"]}, None, depth+1, frame.copy(), stop=JoinEnd(guard+5))
    if not isinstance(release, tuple) or len(release[0]) != 1:
        raise Gap("unproven Monitor.Exit projection")
    clobber_call_registers(after)
    after.pop("g30", None)
    result = lower.path(guard+6, after, None, depth+1, normal)
    if len(result) != 1 or not result[0].startswith("return"):
        raise Gap("unproven monitor return")
    lines.extend(["try", "{", *("    " + s for s in [enter, *effects, *result]), "}", "finally", "{",
                  f"    if ({flag.text})", "    {", "        " + release[0][0], "    }", "}"])


def tail_cleanup(lower, pos, site, rtti):
    """The same receiver-only cleanup is a tail call or a BL before rethrow."""
    from .scalar_catch import saved_frame
    from .scalar_eh import unprotected

    code = lower.code
    start = lower.pc[site[2]]
    if code[start][1] == "b":
        start = lower.pc.get(immediate(code[start][2]), -1)
    restores = saved_frame(lower, pos, "x21")
    if (not restores or start <= pos + 1 or lower.result != "void"
            or any(isinstance(k, ByReference) for k, _ in lower.params)):
        return None
    pad = [item[1:] for item in code[start:start+11]]
    save, compare = ("mov", "x20, x0"), ("cmp", "w1, #1")
    if (len(pad) != 11 or pad[:2] not in ([save, compare], [compare, save])
            or pad[2][0] != "b.ne" or pad[3] != ("mov", "x0, x20")
            or pad[5] != ("ldr", "x21, [x0]") or pad[7] != ("mov", "x0, x19")):
        return None
    call = 8 + int(pad[8] == ("mov", "x1, xzr"))
    if pad[call][0] != "bl" or pad[call+1][0] != "cbnz" or not pad[call+1][1].startswith("x21, #"):
        return None
    cleanup = immediate(pad[call][1])
    method = lower.targets.get(cleanup)
    rethrow = lower.pc.get(immediate(pad[call+1][1].split(", ")[1]))
    if (not method or method["flags"] & 16 or method["parameterCount"] or method["name"] in (".ctor", ".cctor")
            or lower.layout.signature_kind(method["returnTypeIndex"]) != "void"
            or cleanup in lower.pc or rethrow is None or not rethrows_original(lower, rethrow, "x21", rtti)
            or not runtime_pair(lower, start+4)):
        return None
    if code[pos][1] == "bl":
        protected = lower.targets.get(immediate(code[pos][2]))
        if not protected or protected["name"] in (".ctor", ".cctor"):
            return None
    normal = pos + 1
    if code[normal][1] == "b":
        normal = lower.pc.get(immediate(code[normal][2]), -1)
    tail = normal + 1 + len(restores)
    if call == 9:
        # The null MethodInfo may be scheduled between the two restores.
        restores = [restores[0], pad[8], *restores[1:]]
        tail += 1
    if (normal <= pos or tail >= start or code[normal][1:] != pad[7]
            or [item[1:] for item in code[normal+1:tail]] != restores
            or code[tail][1:] != ("b", pad[call][1])
            or not all(unprotected(lower.layout.elf, code[0][0], len(code)*4, code[i][0])
                       for i in (tail, start+call))):
        return None
    return dict(kind="tail-finally", landingPad=site[2], wrapperRtti=rtti, begin=code[start+4][0],
                saved=21, cleanupPc=code[start+call][0], cleanups=[code[pos+1][0], code[start+7][0]], rethrowPc=code[rethrow+1][0])


def finish_tail(lower, handler, regs, frame, depth):
    from .branch_join import JoinEnd

    obj = regs.get("g19")
    if not obj or not (obj.receiver or obj.nonnull) or not lower.layout.is_ref(obj.kind):
        raise Gap("unproven tail cleanup receiver")
    normal, exceptional = (lower.pc[pc] for pc in handler["cleanups"])
    # Only X19 and the proven frame survive both edges. Neither the
    # protected result nor a new definite assignment may feed the cleanup.
    resume = lower.path(normal, {"g19": obj}, None, depth+1, frame.copy())
    unwind = lower.path(exceptional, {"g19": obj}, None, depth+1, frame.copy(), stop=JoinEnd(lower.pc[handler["cleanupPc"]]+1))
    if (not isinstance(unwind, tuple) or len(unwind[0]) != 1 or resume != [*unwind[0], "return;"]):
        raise Gap("normal and exceptional cleanup calls differ")
    return unwind[0][0]
