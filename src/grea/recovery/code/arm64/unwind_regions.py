"""Follow the managed edge through shared cleanup blocks and nested LSDA rows."""

import re

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from .components import immediate
from .layout import Gap
from .player_eh import protected_sites


def covering_site(rows, pc):
    """A call belongs to one complete aligned interval. Holes never mean escape."""
    return next((row for row in rows if row[0] <= pc and pc + 4 <= row[1]
                 and not any(value % 4 for value in row[:3])), None)


def _context(layout, base, regs):
    if base[0] == "slot":
        return base[1], None
    if base[0] != "saved":
        raise Gap("unproven unwind metadata base")
    value = regs.get("g" + str(base[1]))
    if (not value or value.kind not in ("literal-address", "metadata-slot", "method-spec")
            or not value.address):
        raise Gap("missing unwind metadata register")
    slot, tag, index = layout.globals.direct_slot(value.address)
    if value.kind == "method-spec" and value.method_spec != (index, slot):
        raise Gap("different unwind MethodSpec")
    return (slot, tag, index), base[1]


def _empty_call(layout, target, context, evidence):
    elf = layout.elf
    off, size = elf.extents.get(target, (0, 0))
    if (size != 4 or target in elf.exception_tables or elf.data[off:off+4] != bytes.fromhex("c0035fd6")
            or not context or context[0] != "context"):
        return False
    (_, tag, spec), source = context[1:]
    if tag != 6:
        return False
    method, _, _ = layout.signature_registration.generic_call(spec, target)
    if method["flags"] & 16 or method["parameterCount"] or layout.kind(method["returnTypeIndex"]) != "void":
        return False
    evidence.update(cleanupSlot=context[1][0], cleanupSpec=spec, cleanupTarget=target)
    if source is not None:
        evidence["cleanupRegister"] = source
    return True


def _null_receiver(base, regs):
    if not base or base[0] != "saved":
        return False
    value = regs.get(f"g{base[1]}")
    return (value and value.width == 64 and value.known_null and not value.nonnull
            and not value.defined_low and not value.high_unknown)


def _layer(lower, pad, rtti, registers, regs, decoder):
    """Interpret one selector-1 path. Only a verified RET can run between end and rethrow."""
    from . import scalar_eh

    elf = lower.layout.elf
    evidence = dict(landingPad=pad, handlerRva=pad, wrapperRtti=rtti, kind="empty-cleanup-rethrow")
    stack = {}
    loaded_context = False
    registers.update(x0=("wrapper",), x1=("selector",))
    pc = pad
    stage = "selector"
    seen = set()
    while pc in lower.pc and pc not in seen and len(seen) < 48:
        seen.add(pc)
        _, op, text = lower.code[lower.pc[pc]]
        if op == "mov" and text == "x0, sp":
            registers["x0"] = ("stack",)
            pc += 4
            continue
        if op == "b":
            pc = immediate(text)
            continue
        dst, _, src = text.partition(", ")
        base = registers.get(dst)
        if op == "cmp" and stage == "selector" and dst.startswith("w") and src == "#1":
            if registers.get("x" + dst[1:]) != ("selector",):
                return None
            stage = "compared"
        elif op == "b.ne" and stage == "compared":
            stage = "begin"
        elif op == "mov" and re.fullmatch(r"[wx](?:[0-9]|[12][0-9])", dst):
            if not re.fullmatch(dst[0] + r"(?:[0-9]|[12][0-9]|zr)", src):
                return None
            registers["x" + dst[1:]] = registers.get(src) if dst.startswith("x") else None
        elif op == "adrp" and dst.startswith("x"):
            registers[dst] = ("page", immediate(src))
        elif op in ("str", "ldr", "ldp", "stp") and "[sp" in text:
            match = re.fullmatch(r"(x\d+)(?:, (x\d+))?, \[sp(?:, #(0x[\da-f]+|\d+))?\]", text)
            if (not match or bool(match[2]) != op.endswith("p")
                    or op == "ldp" and match[1] == match[2]):
                return None
            for i, reg in enumerate(filter(None, match.groups()[:2])):
                offset = int(match[3] or "0", 0) + i * 8
                if op.startswith("st"):
                    value = registers.get(reg)
                    if value not in (("selector",), ("wrapper",), ("payload",)):
                        return None
                    stack[offset] = value
                    evidence.setdefault("unwindStores", []).append(offset)
                else:
                    evidence.setdefault("stackReloads", []).append(offset)
                    registers[reg] = stack.get(offset)
        elif op == "ldr" and dst.startswith("x") and (
                match := re.fullmatch(r"\[(x\d+)(?:, #(0x[\da-f]+|\d+))?\]", src)):
            address = registers.get(match[1])
            offset = int(match[2] or "0", 0)
            if address == ("caught",) and not offset and stage == "end":
                registers[dst] = ("payload",)
            elif address and address[0] == "page":
                registers[dst] = ("slot", lower.layout.globals.relocated_slot(address[1] + offset))
            elif address and not offset and dst == "x1" and stage == "cleanup" and not loaded_context:
                registers[dst] = ("context", *_context(lower.layout, address, regs))
                loaded_context = True
            else:
                return None
        elif op == "add" and dst == "x0" and re.fullmatch(r"sp, #(?:0x[\da-f]+|\d+)", src):
            registers[dst] = ("stack",)
        elif op == "cbz" and stage in ("cleanup", "tested") and _null_receiver(base, regs):
            # Only the null predecessor can skip disposal. Recheck the
            # callee-saved input on native landing, before any moves.
            if loaded_context and evidence.get("nullReceiver") != base[1]:
                return None
            evidence["nullReceiver"] = base[1]
            stage = "rethrow"
            pc = immediate(src)
            continue
        elif op in ("cbz", "cbnz") and base == ("payload",) and stage == "rethrow":
            if op == "cbnz":
                pc = immediate(src)
                continue
        elif op == "bl":
            target = immediate(text)
            if stage in ("begin", "end"):
                symbol = "__cxa_" + stage + "_catch"
                if stage == "begin" and registers.get("x0") != ("wrapper",):
                    return None
                if scalar_eh.plt_name(elf, decoder, target) != symbol:
                    return None
                evidence[stage + "Offset"] = pc - pad
                for i in range(19):
                    registers.pop(f"x{i}", None)
                if stage == "begin":
                    registers["x0"] = ("caught",)
                    stage = "end"
                else:
                    stage = "cleanup"
            elif stage == "cleanup" and registers.get("x0") == ("stack",):
                if not _empty_call(lower.layout, target, registers.get("x1") or (), evidence):
                    return None
                stage = "rethrow"
            elif stage == "cleanup" and _null_receiver(registers.get("x0"), regs):
                from .image import RuntimeFunctions
                from .runtime_type_test import type_test_entry

                context = registers.get("x1")
                if (not context or context[0] != "context" or context[1][1] != 1
                        or not type_test_entry(RuntimeFunctions(elf), target)):
                    return None
                # The verified helper returns its null input before class
                # lookup, allocation, COM dispatch or any other call.
                evidence.update(nullTest=target, nullReceiver=registers["x0"][1], cleanupSlot=context[1][0])
                if context[2] is not None:
                    evidence["cleanupRegister"] = context[2]
                for i in range(1, 19):
                    registers.pop(f"x{i}", None)
                stage = "tested"
            elif stage == "rethrow" and registers.get("x0") == ("payload",):
                offset = rtti & 4095
                add = str(offset) if offset < 10 else hex(offset)
                if not scalar_eh.managed_rethrow_wrapper(lower, target, f"x1, #{rtti & ~4095:#x}",
                                                        f"x1, x1, #{add}", require_no_handlers=True):
                    return None
                evidence["rethrowPc"] = pc
                return evidence
            else:
                return None
        else:
            return None
        pc += 4
    return None


def shared_unwind(lower, site, rtti, regs):
    """Prove up to four consecutive transparent handlers, preserving saved-register provenance."""
    code = lower.code
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    saved = {f"x{i}": ("saved", i) for i in range(19, 30)}
    layers = []
    rows = None
    for _ in range(4):
        if not site or site[3] != 3 or not site[2] or any(site[2] == s["landingPad"] for s in layers):
            return None
        layer = _layer(lower, site[2], rtti, saved, regs or {}, decoder)
        if not layer:
            return None
        layers.append(layer)
        if rows is None:
            rows = protected_sites(lower.layout.elf, code[0][0], len(code)*4, include_empty=True)
        site = covering_site(rows, layer["rethrowPc"])
        if site and site[2:] == (0, 0):
            return dict(layers[0], outerCleanups=layers[1:])
        # The next wrapper is fresh. Neither the old wrapper nor its address
        # may stand in for the next layer's payload.
        saved = {k: v for k, v in saved.items() if 19 <= int(k[1:]) <= 29 and v and v[0] in ("slot", "saved")}
    return None


def selector_taken(regs, flags, op, args):
    """Resolve a cleanup exit only from a fully defined integer on this path."""
    from .lowering import read_reg

    def bits(value, width):
        if (value.kind in ("uint", "ulong") and value.width == width and value.immediate is not None
                and not value.defined_low and not value.high_unknown and not value.aggregate_mask):
            return value.immediate & ((1 << width) - 1)
        return None

    if op in ("b.eq", "b.ne") and flags and len(flags) == 3:
        left, right, width = flags
        a, b = bits(left, width), bits(right, width)
        if a is not None and b is not None:
            return (a == b) == (op == "b.eq")
    elif op in ("cbz", "cbnz", "tbz", "tbnz") and re.fullmatch(r"[wx](19|2[0-9])", args[0]):
        width = 32 if args[0][0] == "w" else 64
        value = regs.get("g" + args[0][1:])
        if value is None or bits(value, value.width) is None:
            return None
        number = bits(read_reg(regs, args[0]), width)
        if number is not None:
            if op in ("tbz", "tbnz"):
                bit = immediate(args[1])
                if not 0 <= bit < width:
                    return None
                number &= 1 << bit
            return (number == 0) == (op in ("cbz", "tbz"))
    return None
