"""Bound the exceptional successor before using the ordinary scalar lowerer."""

import re

from .components import immediate
from .layout import Gap
from .scalar_catch import saved_frame


def rethrows_original(lower, at, saved, rtti, *, outer_site=None):
    from .scalar_eh import managed_rethrow_wrapper, unprotected

    code = lower.code
    if at + 1 >= len(code) or code[at][1:] != ("mov", "x0, " + saved):
        return False
    pc, op, text = code[at + 1]
    if op != "bl" or outer_site is None and not unprotected(lower.layout.elf, code[0][0], len(code) * 4, pc):
        return False
    offset = rtti & 4095
    add = str(offset) if offset < 10 else hex(offset)
    return managed_rethrow_wrapper(lower, immediate(text), f"x1, #{rtti & ~4095:#x}", f"x1, x1, #{add}",
                                   require_no_handlers=True)


def filter_rethrow(lower, pos, at, saved, rtti, decoder):
    """A disjoint terminal edge has no live values joining the other catch."""
    from .scalar_eh import plt_name

    code = lower.code
    payload = code[at][2].split(", ")[0]
    end, op, target = code[at + 1]
    if (code[at - 1][1] not in ("b", "ret") or not saved_frame(lower, pos, payload)
            or code[at][1:] != ("ldr", f"{payload}, [{saved}]")
            or op != "bl" or plt_name(lower.layout.elf, decoder, immediate(target)) != "__cxa_end_catch"
            or not rethrows_original(lower, at + 2, payload, rtti)):
        return None
    return dict(saved=int(payload[1:]), endCatch=end, rethrowPc=code[at + 3][0])


def continuation(lower, pos, start, miss, saved, rtti):
    """Check every exit, including any shared suffix outside the landing pad.

    Only the saved payload can supply the verified rethrow thunk or an
    explicit object argument. A wrapper is never a managed object.
    """
    from .scalar_eh import unprotected

    code = lower.code
    restores = saved_frame(lower, pos, saved)
    if not restores:
        return None
    payload = code[start][1:] == ("ldr", f"{saved}, [{saved}]")
    end = start + int(payload)
    if end + 1 >= miss or code[end][1] != "bl":
        return None
    evidence = dict(continuation=code[end + 1][0])
    pending = [(end + 1, 0)]
    visited = set()
    while pending:
        at, restored = pending.pop()
        if not 0 <= at < len(code) or at == miss or len(visited) >= 32:
            return None
        if (at, restored) in visited:
            continue
        visited.add((at, restored))
        pc, op, text = code[at]
        if payload and not restored and rethrows_original(lower, at, saved, rtti):
            if "rethrowPc" in evidence:
                return None
            evidence["rethrowPc"] = pc + 4
            continue
        if (payload and not restored and (op, text) == ("mov", "x0, " + saved)
                and "payloadCall" not in evidence and at + 1 < len(code)):
            call = at + 1
            if code[call][1:] == ("mov", "x1, xzr"):
                call += 1
            if call >= len(code) or code[call][1] != "bl":
                return None
            target = lower.targets.get(immediate(code[call][2]))
            if (not target or not target["flags"] & 16 or target["name"] in (".ctor", ".cctor")
                    or [k for k, _ in lower.layout.parameters(target, lower.layout.signature_kind)] != ["object"]):
                return None
            evidence.update(payloadCall=code[call][0], payloadMethod=target["index"])
            # Traverse the BL itself so the same unprotected-site check applies.
            pending.append((call, restored))
            continue
        if op == "ret" and not text and restored == len(restores):
            continue
        if op == "b":
            target = immediate(text)
            if target in lower.pc:
                pending.append((lower.pc[target], restored))
            elif (restored != len(restores) or target not in lower.targets
                  or not unprotected(lower.layout.elf, code[0][0], len(code) * 4, pc)):
                return None
            continue
        if restored < len(restores) and (op, text) == restores[restored]:
            restored += 1
        elif op in ("bl", "blr"):
            if restored or not unprotected(lower.layout.elf, code[0][0], len(code) * 4, pc):
                return None
        elif op in ("cbz", "cbnz", "tbz", "tbnz"):
            target = lower.pc.get(immediate(text.rsplit(", ", 1)[-1]))
            if target is None or target <= at:
                return None
            pending.append((target, restored))
        elif (op not in ("mov", "and", "ldr", "ldrb", "ldp", "str", "strb")
              or "sp" in text or "!" in text or "], " in text
              or payload and re.search(rf"\b[wx]{saved[1:]}\b", text)):
            return None
        pending.append((at + 1, restored))
    return end, evidence


def matched_path(lower, handler, regs, frame, depth, payload=None):
    # A throwing BL supplies no result, flags, volatile registers, or new
    # definite-assignment facts. Only expose a proven payload, never the wrapper.
    saved = {key: value for key, value in regs.items()
             if key.startswith("g") and key[1:].isdigit() and 19 <= int(key[1:]) <= 29}
    saved.pop("g" + str(handler["saved"]), None)
    if payload:
        from .lowering import Value

        saved["g" + str(handler.get("payloadRegister", handler["saved"]))] = Value("object", payload, 64, nonnull=True)
    exceptional = frame.copy()
    exceptional.switch_bound = None
    original = lower.throw_exits
    previous = getattr(lower, "caught_object", None)
    lower.caught_object = payload
    lower.throw_exits = {}
    try:
        if "rethrowPc" in handler:
            lower.throw_exits[lower.pc[handler["rethrowPc"]] - 1] = "throw;"
        first = len(lower.call_bindings)
        body = lower.path(lower.pc[handler["continuation"]], saved, None, depth + 1, exceptional)
        if "payloadCall" in handler and not any(b["pc"] == handler["payloadCall"]
                               and b.get("method") == handler["payloadMethod"] and not b.get("unusedArguments")
                               for b in lower.call_bindings[first:]):
            raise Gap("caught object requires a bound MethodDef argument")
        if not body and not getattr(lower, "blockers", None):
            raise Gap("unproven catch continuation")
        return body
    finally:
        lower.throw_exits = original
        lower.caught_object = previous
