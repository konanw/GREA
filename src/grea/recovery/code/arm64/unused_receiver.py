"""Direct instance calls where the registered native body never observes x0."""

import re

from .layout import Gap
from .open_closure import Boundary


# Only instructions with explicit GPR operands. In particular, no call,
# indirect exit, partial definition (movk), or implicit register pair.
_DEFINE = {"mov", "movn", "movz", "adr", "adrp", "add", "sub", "and", "orr", "eor", "mul",
           "lsl", "lsr", "asr", "sxtw", "cset", "csel", "ldr", "ldrb", "ldrh", "ldrsw", "ldur"}
_PRESERVE = {"nop", "cmp", "cmn", "tst", "stp", "str", "strb", "strh", "ldp", "movk", "fmov"}
_X0 = re.compile(r"\b[wx]0\b")


def overwritten_before_read(code, entry):
    """Prove all pre-definition paths terminate at an unconditional full write."""
    pending, seen = [0], set()
    while pending:
        i = pending.pop()
        if i in seen:
            continue
        if not 0 <= i < len(code):
            return False
        seen.add(i)
        op, operands = code[i]
        dest, _, sources = operands.partition(", ")
        if op in _DEFINE and dest in ("x0", "w0") and not _X0.search(sources):
            continue
        if _X0.search(operands):
            return False
        if op in ("b", "cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
            label = operands.split(", ")[-1]
            if not label.startswith("#"):
                return False
            delta = int(label[1:], 0) - entry
            if delta % 4 or delta // 4 <= i:
                return False
            pending.append(delta // 4)
            if op == "b":
                continue
        elif op not in _DEFINE and op not in _PRESERVE:
            return False
        pending.append(i + 1)
    return True


def proven_entry(layout, method, address, runtime):
    owner = method["declaringType"]
    if (method["flags"] & 0x450 or method["name"] in (".ctor", ".cctor")
            or method["genericContainerIndex"] >= 0 or layout.types[owner]["genericContainerIndex"] >= 0
            or not layout.is_ref(owner) or layout.types[owner]["flags"] & 0x20
            or address in layout.elf.exception_tables or layout.method_address(method) != address):
        return False
    layout.elf.offset(address, 4, executable=True)
    code = runtime.instructions(address, limit=4096)
    return overwritten_before_read(code, address)


def emit_unused_receiver(lower, target, pc, address, regs, lines, frame):
    if not proven_entry(lower.layout, target, address, lower.receivers.runtime):
        # A stale x0 of a different type is as unusable as a missing
        # receiver. The ordinary default-argument proof follows nested calls,
        # implicit return registers and landing pads, and is replayed by the host.
        from .unused_arguments import emit_without_receiver

        value = regs.get("g0")
        if value is None or value.kind == target["declaringType"]:
            return False
        return emit_without_receiver(lower, target, pc, address, regs, frame, lines, True, stale=True)
    if lower.receiver_forms.setdefault(pc, "unused") != "unused":
        raise Gap("mixed direct receiver forms at one call site")
    from .scalar_eh import check_escape

    check_escape(lower, pc, "receiver-free call has a native exception landing pad")
    boundary = Boundary(target["index"], without_receiver=True)
    result = lower.signature_kind(target["returnTypeIndex"])
    params = tuple((kind, f"arg{i}") for i, (kind, _) in enumerate(
        lower.layout.parameters(target, lower.signature_kind)))
    unused = []
    args = lower.call_arguments(params, regs, 1, frame=frame, lines=lines, entry=address, unused=unused)
    call = f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join(args)})"
    lower.call_result(result, call, regs, lines)
    lower.open_specs[boundary] = result, params
    lower.call_bindings.append(dict(pc=pc, target=address, method=target["index"],
                                    dispatch="open-without-receiver", openBoundary=boundary.key))
    if unused:
        # This static boundary omits the receiver from its parameter list.
        lower.call_bindings[-1]["unusedArguments"] = [i - 1 for i in unused]
        lower.features.add("unused-call-argument")
    lower.features.add("unused-call-receiver")
    return True
