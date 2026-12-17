"""Split bounded immutable MethodSpec tables into independently typed paths."""

from .layout import Gap
from .lowering import Value, reg_key, unsigned
from .scalar_addressing import _INDEXED


def _table_setup(pc, setup):
    """Skip a single forward B over the separately lowered default arm."""
    if setup and setup[0][0] == "b":
        distance = int(setup[0][1][1:], 0) - (pc + 4)
        if distance <= 0 or distance % 4 or distance // 4 >= len(setup):
            return []
        return setup[distance // 4:]
    return setup


def _context_load(dest, setup):
    """The table result must be dereferenced into the hidden argument."""
    live, context = dest, None
    for op, text in setup:
        if op not in ("ldr", "ldp", "mov"):
            return None
        writes = text.split(", ")[:2 if op == "ldp" else 1]
        if context is None and op == "ldr" and text == f"{writes[0]}, [{dest}]" and writes[0].startswith("x"):
            live = context = writes[0]
        elif any(reg_key(reg) == reg_key(live) for reg in writes):
            return None
        if text.endswith("!") or "], " in text and "[sp]" not in text:
            return None
    return context


def _consumer(lower, pos, dest, *, table=False):
    # Only a straight argument setup ending at a shared direct call. Keep
    # the loads, call, return conversion and any writes in the selected arm.
    setup = []
    for call_pc, op, operands in lower.code[pos+1:pos+10]:
        if op in ("bl", "b") and int(operands[1:], 0) not in lower.pc:
            break
        setup.append((op, operands))
    else:
        return None
    context = _context_load(dest, _table_setup(lower.code[pos][0], setup) if table else setup)
    return (call_pc, context) if context else None


def _binding(lower, start, pc, context, slot, spec):
    matches = [b for b in lower.call_bindings[start:] if b.get("pc") == pc]
    if (len(matches) != 1 or matches[0].get("metadataSlot") != slot
            or matches[0].get("contextRegister") != context or matches[0].get("methodSpec") != spec
            or "openBoundary" not in matches[0] or not matches[0].get("metadataGuardFlags")):
        return None
    return matches[0]


def method_table(lower, pos, regs, flags, depth, frame):
    pc, _, text = lower.code[pos]
    match = _INDEXED.fullmatch(text)
    if not match or not getattr(lower.bindings, "open_closure", False):
        return None
    dest, base_reg, index_reg, extension, shift = match.groups()
    if (not dest.startswith("x") or not index_reg.startswith("w") or reg_key(dest) != reg_key(index_reg)
            or extension not in ("sxtw", "uxtw") or shift != "3"):
        return None
    base, index = regs.get(reg_key(base_reg)), regs.get(reg_key(index_reg))
    if (not base or base.kind != "literal-address" or base.address is None or base.address % 8
            or not index or index.width != 32 or index.max_unsigned is None
            or not 0 < index.max_unsigned < 16 or index.immediate is not None or index.choice
            or base.address + 8 * (index.max_unsigned + 1) > 1 << 64):
        return None
    globals_index = lower.global_memory.index
    slots = [globals_index.pointer(base.address + 8 * i) for i in range(index.max_unsigned + 1)]
    if any(slot is None or slot not in frame.initialized for slot in slots):
        return None
    if any(globals_index.direct_slot(slot)[1] != 6 for slot in slots):
        return None
    consumer = _consumer(lower, pos, dest, table=True)
    if not consumer:
        return None
    call_pc, context = consumer
    lines = [f"switch ({unsigned(index, 32)})", "{"]
    for i, slot in enumerate(slots):
        branch = regs.copy()
        branch[reg_key(dest)] = Value("literal-address", "", 64, address=slot)
        start = len(lower.call_bindings)
        body = lower.path(pos + 1, branch, flags, depth + 1, frame.copy())
        binding = _binding(lower, start, call_pc, context, slot, globals_index.direct_slot(slot)[2])
        if not binding:
            raise Gap("unproven indexed MethodSpec consumer")
        binding.update(methodTable=base.address, tableIndex=i, tablePc=pc)
        lines += [f"case {i}u:" if i < len(slots) - 1 else "default:", "{",
                  *("    " + line for line in body), "}"]
    lower.features.add("bounded-relocated-method-table")
    return [*lines, "}"]


def table_site(layout, decoder, row, call, choices):
    """Rebind each guarded table element to the pinned native call site."""
    table, i, pc, slot = (call[k] for k in ("methodTable", "tableIndex", "tablePc", "metadataSlot"))
    if (type(i) is not int or not 0 <= i < 16 or pc % 4 or not row["rva"] <= pc < call["pc"] <= pc + 36
            or layout.globals.pointer(table + 8 * i) != slot
            or not any(slot in row.get("metadataGuards", {}).get(str(flag), ())
                       for flag in call.get("metadataGuardFlags", ()))):
        raise Gap("Unverified MethodSpec table relocation or guard")
    size = call["pc"] - pc
    offset = layout.elf.offset(pc, size, executable=True)
    code = list(decoder.disasm_lite(layout.elf.data[offset:offset+size], pc))
    setup = [ins[2:] for ins in code[1:]]
    if (not code or len(code) * 4 != size or code[0][2] != "ldr" or not (match := _INDEXED.fullmatch(code[0][3]))
            or not match[1].startswith("x") or reg_key(match[1]) != reg_key(match[3])
            or match[4] not in ("sxtw", "uxtw") or match[5] != "3"
            or not call["contextRegister"] or _context_load(match[1], _table_setup(pc, setup)) != call["contextRegister"]):
        raise Gap("Unverified MethodSpec table instruction")
    if setup and setup[0][0] == "b":
        # The ordinary default arm also reaches this shared PC. Merge its
        # verified MethodInfo with each relocated slot via shared-choice.
        return dict(mode="shared", key=call["openBoundary"], target=call["target"],
                    contextRegister=call["contextRegister"], metadataSlot=slot)
    if choices.setdefault(str(slot), call["openBoundary"]) != call["openBoundary"]:
        raise Gap("Conflicting MethodSpec table identity")
    return dict(mode="method-table", target=call["target"], contextRegister=call["contextRegister"],
                tablePc=pc, methodTable=table, bySlot=choices)


def selected_method(lower, pos, regs, flags, depth, frame, test, yes, no):
    """Split two guarded slot addresses before loading the hidden MethodInfo."""
    if (not getattr(lower.bindings, "open_closure", False) or not lower.global_memory
            or pos + 2 >= len(lower.code)):
        raise Gap("unproven conditional MethodSpec context")
    dest = lower.code[pos][2].split(", ")[0]
    consumer = _consumer(lower, pos, dest)
    if not consumer:
        raise Gap("unproven conditional MethodSpec consumer")
    pc, context = consumer
    arms = []
    for value in (yes, no):
        slot = value.address
        if slot is None or slot not in frame.initialized:
            raise Gap("unpublished conditional MethodSpec")
        _, tag, spec = lower.global_memory.index.direct_slot(slot)
        if tag != 6 or value.method_spec != (spec, slot):
            raise Gap("invalid conditional MethodSpec slot")
        branch = regs.copy()
        branch[reg_key(dest)] = value
        start = len(lower.call_bindings)
        body = lower.path(pos + 1, branch, flags, depth + 1, frame.copy())
        if not _binding(lower, start, pc, context, slot, spec):
            raise Gap("unproven conditional MethodSpec binding")
        arms.append(body)
    lower.features.add("conditional-method-spec")
    return [f"if ({test})", "{", *("    " + s for s in arms[0]), "}", *arms[1]]
