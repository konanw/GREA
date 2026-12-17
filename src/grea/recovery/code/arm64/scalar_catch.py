"""Prove the exceptional exit independently of normal scalar control flow."""

from .components import immediate
from .layout import Gap


# Fixed AAPCS64 frames with the link register at SP(entry) - 8.
def fixed_frames():
    for highest in range(19, 30):
        pairs = ["x19, x30"]
        for i in range(20, highest + 1, 2):
            pairs.append(f"x{i+1}, x{i}" if i < highest else f"x{i}")
        saves, restores = [], []
        for at, registers in enumerate(reversed(pairs)):
            store, load = ("stp", "ldp") if "," in registers else ("str", "ldr")
            size = 16 * len(pairs)
            operand = f"{registers}, [sp, #{16 * at:#x}]"
            saves.append((store, operand if at else f"{registers}, [sp, #-{size:#x}]!"))
            restores.insert(0, (load, operand if at else f"{registers}, [sp], #{size:#x}"))
        yield saves, restores, highest


_FRAMES = tuple(fixed_frames())


def saved_frame(lower, pos, saved):
    for saves, restores, highest in _FRAMES:
        if (pos >= len(saves) and saved in {f"x{i}" for i in range(19, highest + 1)}
                and [i[1:] for i in lower.code[:len(saves)]] == saves):
            return restores
    from .scalar_catch_paths import local_frame

    return local_frame(lower.code, pos, saved)


def catch_exit(lower, pos, start, miss, saved):
    """Follow the matched successor through a constant return or shared epilogue."""
    code = lower.code
    restores = saved_frame(lower, pos, saved)
    if not restores:
        return None
    result = lower.result
    tail = [i[1:] for i in code[start:miss]]
    if result == "void" and tail[:-1] == restores and tail[-1][0] == "b":
        return "return;", miss - 1, True
    if not tail or tail[0][0] != "bl":
        return None
    # A successful return is independent of all registers killed by unwinding.
    # Track only explicitly materialized constants, forgetting restored registers.
    index = start + 1
    restored = 0
    values = {}
    for _ in range(9):
        if not 0 <= index < len(code):
            break
        _, op, arg = code[index]
        if restored < len(restores) and (op, arg) == restores[restored]:
            for reg in arg.split(", [sp")[0].split(", "):
                values.pop(reg[1:], None)
            restored += 1
        elif op == "b":
            index = lower.pc.get(immediate(arg), -1)
            continue
        elif op == "mov":
            dst, _, src = arg.partition(", ")
            if dst not in ("w0", "x0", "w19", "w20", "w21"):
                break
            if dst not in ("w0", "x0") and not any(
                    "x" + dst[1:] in text for _, text in restores[restored:]):
                break
            if src in ("wzr", "xzr", "#0", "#1", "#-1"):
                values[dst[1:]] = 0 if src.endswith("zr") else immediate(src)
            elif dst == "w0" and src in ("w19", "w20", "w21") and src[1:] in values:
                values["0"] = values[src[1:]]
            else:
                break
        elif (op, arg) == ("and", "w0, w0, #1") and "0" in values:
            values["0"] &= 1
        elif (op, arg) == ("ret", "") and restored == len(restores):
            value = values.get("0")
            if result == "void":
                return "return;", start, False
            if result == "bool" and value in (0, 1):
                return ("return true;" if value else "return false;"), start, False
            if result == "int" and value is not None:
                return f"return {value};", start, False
            if value == 0 and lower.layout.is_ref(result):
                return "return null;", start, False
            break
        else:
            break
        index += 1
    return None


def wrap_call(lower, pc, lines, first, unwind, depth):
    """Wrap only this call. Return the skipped instruction count, or None for a terminal path."""
    handler = lower.exception_sites.get(pc)
    if handler and handler["kind"] == "empty-cleanup-rethrow":
        from .scalar_cleanup import check_spills

        check_spills(handler, unwind[1])
    if not handler or handler["kind"] not in ("catch-return", "field-finally", "tail-finally"):
        return 0
    regs, frame = unwind
    link = frame.slots.get((-8, 8))
    restores = saved_frame(lower, lower.pc[pc], "x" + str(handler["saved"]))
    # Unknown incoming saved GPRs occupy explicit, opaque slots. An
    # overwritten or split save cannot prove the callee-saved ABI.
    size = (immediate(restores[-1][1].split(", ")[-1]) if restores and restores[-1][0] == "add"
            else 16 * len(restores or ()))
    if (not restores or frame.sp != -size or frame.stack_epoch != 1
            or not link or link.kind != "link"
            or any(frame.slots.get((-16*(i+1) + j*8, 8), False) is not None
                   for i, (op, _) in enumerate(restores) if op != "add"
                   for j in range(2 if op == "ldp" else 1)
                   if -16*(i+1) + j*8 != -8)):
        raise Gap("typed catch requires an intact saved frame")
    allocation = handler.get("allocation")
    if allocation:
        site = lower.call_bindings[-1] if lower.call_bindings else {}
        if (site.get("pc") != pc or site.get("runtime") != allocation
                or site.keys() & {"initializer", "classInitBoundary", "hostConstructor", "delegateCtorPc"}):
            raise Gap("protected allocation requires a single bound runtime trigger")
    suffix = "];" if allocation == "arrayNew" else ");"
    if len(lines) != first + 1 or not lines[-1].endswith(suffix):
        raise Gap("typed catch requires a single projected call")
    if "sharedTarget" in handler:
        from .scalar_eh import check_shared_handler

        check_shared_handler(lower.layout, handler, lower.call_bindings[-1] if lower.call_bindings else {}, pc)
    statement = lines.pop()
    if statement.startswith("var "):
        name, kind = lower.call_local
        prefix = f"var {name} = "
        if not statement.startswith(prefix):
            raise Gap("typed catch requires a bound call result")
        lines.append(f"{lower.layout.type_name(kind)} {name};")
        statement = statement.removeprefix("var ")
    if handler["kind"] == "tail-finally":
        from .scalar_finally import finish_tail

        cleanup = finish_tail(lower, handler, regs, frame, depth)
        lines.extend(["try", "{", "    " + statement, "}", "finally", "{", "    " + cleanup, "}", "return;"])
        return None
    if handler["kind"] == "field-finally":
        obj = regs.get("g19")
        if not obj or not (obj.receiver or obj.nonnull) or not lower.layout.is_ref(obj.kind):
            raise Gap("unproven cleanup field receiver")
        reset = []
        _, op, text = lower.code[lower.pc[pc] + 1]
        lower.memory(op, text, regs, reset, frame=frame)
        if len(reset) != 1:
            raise Gap("unproven cleanup field store")
        region = ["try", "{", "    " + statement, "}", "finally", "{", "    " + reset[0], "}"]
        if outer := handler.get("outerCatch"):
            region = ["try", "{", *("    " + line for line in region), "}",
                      f"catch (global::{outer['catchType']})", "{", "    " + outer["statement"], "}"]
            lower.features.add("nested-finally-catch")
        lines.extend(region)
        return 1
    name = None
    filters = handler.get("filters")
    if filters or "payloadCall" in handler or "payloadRegister" in handler:
        lower.locals += 1
        name = f"{lower.local_prefix}{lower.locals}"
    clause = f"catch (global::{handler['catchType']}{' ' + name if name else ''})"
    if filters:
        tests = [f"{name} is global::{item['catchType']}" for item in filters]
        condition = f"!({tests[0]}) && {tests[1]}" if "filterRethrow" in handler else " || ".join(tests)
        clause = f"catch (global::System.Exception {name}) when ({condition})"
    if "continuation" in handler:
        from .scalar_handler_paths import matched_path

        body = matched_path(lower, handler, regs, frame, depth, name if "payloadCall" in handler or "payloadRegister" in handler else None)
    else:
        body = [handler["statement"]]
    suffix = ["}", clause, "{", *("    " + line for line in body), "}"]
    if "statement" in handler and not filters:
        # Every exceptional edge returns a constant or void. There are no
        # live registers to merge; only declarations may cross the try.
        key = handler["handlerRva"], clause, handler["statement"]
        previous = getattr(lower, "last_catch", None)
        if (previous and previous[0] is lines and previous[1:3] == (first, key)
                and lines[first-len(suffix):first] == suffix):
            opening = previous[3]
            declarations = lines[first:]
            del lines[first:]
            lines[opening:opening] = declarations
            lines.insert(-len(suffix), "    " + statement)
            lower.last_catch = lines, len(lines), key, opening + len(declarations)
            lower.features.add("shared-catch-region")
            return 0
        lower.last_catch = lines, len(lines) + 3 + len(suffix), key, len(lines)
    lines.extend(["try", "{", "    " + statement, *suffix])
    return 0
