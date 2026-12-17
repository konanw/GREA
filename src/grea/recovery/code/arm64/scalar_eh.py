"""Prove exception propagation at individual standalone ARM64 call sites."""

import struct

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from .layout import Gap
from .player_eh import managed_rethrow_wrapper, plt_name, protected_sites, uleb


def unprotected(elf, entry, size, pc):
    """Require an explicit no-handler row. A hole in the LSDA isn't evidence."""
    return any(not pad and not action and lo <= pc and pc + 4 <= hi
               for lo, hi, pad, action in protected_sites(elf, entry, size, include_empty=True))


def check_escape(lower, pc, reason):
    entry = lower.code[0][0]
    if entry in lower.layout.elf.exception_tables:
        if pc in lower.exception_sites:
            return
        if not unprotected(lower.layout.elf, entry, len(lower.code) * 4, pc):
            raise Gap(reason)
        lower.features.add("unprotected-exception-site")


def unresolved_handlers(elf, rows, candidates):
    """Keep the closure veto unless every potentially throwing edge is accounted for."""
    unresolved = set()
    for row in rows:
        entry, mid = row["rva"], row["methodIndex"]
        if entry not in elf.exception_tables or mid not in candidates:
            continue
        item = candidates[mid]
        bindings = item.call_bindings
        # ClassInit and Object::New record the .cctor dependency on the
        # runtime trigger, not on a separate managed call instruction.
        bound = {b["method"] for b in bindings if "method" in b}
        bound.update(b["initializer"] for b in bindings if "initializer" in b
                     and (b.get("runtime") in ("classInit", "objectNew") or b.get("runtime") == "box" and "boxAllocationPc" in b)
                     and b.get("typeIndex") in item.class_inits
                     and ("exceptionHandler" not in b or b["runtime"] == "classInit"
                          and b["exceptionHandler"].get("kind") == "empty-cleanup-rethrow"))
        if not bindings or not item.calls <= bound:
            unresolved.add(mid)
            continue
        try:
            from .array_store_checks import protected_vector

            arrays = {b["pc"]: b.get("exceptionHandler") for b in bindings if b.get("runtime") == "arrayNew"}
            if not all("exceptionHandler" in b or
                       ("vectorPc" in b and protected_vector(elf, entry, row["byteLength"], b, arrays.get(b["vectorPc"]))) or
                       ("pc" in b and unprotected(elf, entry, row["byteLength"], b["pc"])) for b in bindings):
                unresolved.add(mid)
        except ValueError:
            unresolved.add(mid)
    return unresolved


def wrapper_type(elf, entry, action):
    """LLVM action 1 (Il2CppExceptionWrapper), chained to cleanup 0."""
    if action != 3:
        return None
    addr = elf.exception_tables[entry]
    start = elf.offset(addr, 16)
    delta, pos = uleb(elf.data, start + 2, start + 16)
    end = pos + delta
    length, first = uleb(elf.data, pos + 1, end)
    actions = first + length
    # The second SLEB is relative to itself. 0x7d (-3) selects the cleanup.
    if actions + 4 > end - 8 or elf.data[actions:actions + 4] != b"\0\0\1\x7d":
        return None
    displacement, = struct.unpack_from("<q", elf.data, end - 8)
    if not displacement:
        return None
    rtti = elf.pointer(addr + end - start - 8 + displacement)
    if rtti and elf.name(elf.pointer(rtti + 8)) == "22Il2CppExceptionWrapper":
        return rtti
    return None


def transparent_cleanup(lower, site, rtti, regs, *, region=False):
    """The only managed path reads the non-null exception, calls RET and rethrows it."""
    from .components import immediate

    elf = lower.layout.elf
    entry = lower.code[0][0]
    pad = site[2]
    start = lower.pc[pad]
    if lower.code[start][1] == "b":
        pad = immediate(lower.code[start][2])
        if pad not in lower.pc:
            return None
        start = lower.pc[pad]
    ops = [(op, text) for _, op, text in lower.code[start:start + 28]]
    if len(ops) < 8:
        return None
    evidence = dict(landingPad=site[2], wrapperRtti=rtti, kind="empty-cleanup-rethrow", handlerRva=pad)
    if (ops[0] == ("cmp", "w1, #1") and ops[1][0] == "b.ne"
            and ops[3] == ("ldr", "x20, [x0]") and ops[5][0] == "cbz"
            and ops[5][1].startswith("x20, #")):
        # A non-null managed payload always falls through to the rethrow.
        evidence["beginOffset"] = 8
        pending, rethrow_index = "x20", 7
    elif (len(ops) >= 18 and ops[:2] == [("cmp", "w1, #1"), ("mov", "x21, x0")]
            and ops[2] == ("b.ne", f"#{pad + 60:#x}") and ops[3] == ("mov", "x0, x21")
            and ops[5] == ("ldr", "x20, [x0]")
            and ops[7:10] == [("mov", "w1, #1"), ("mov", "x0, x19"), ("mov", "x2, xzr")]
            and ops[10][0] == "bl" and ops[11] == ("cbnz", f"x20, #{pad + 68:#x}")):
        # The one-argument overload is transparent only for an exact,
        # uniquely registered void RET. W1 is not a MethodInfo here.
        cleanup = immediate(ops[10][1])
        if cleanup not in lower.noops or cleanup in elf.exception_tables:
            return None
        method = lower.targets[cleanup]
        if method["flags"] & 16 or tuple(k for k, _ in lower.layout.parameters(
                method, lower.layout.signature_kind)) != ("bool",):
            return None
        evidence["cleanupTarget"] = cleanup
        rethrow_index = 18
        pending = "x20"
    elif (len(ops) >= 11 and ops[:2] == [("cmp", "w1, #1"), ("mov", "x21, x0")]
            and ops[2] == ("b.ne", f"#{pad + 56:#x}") and ops[3] == ("mov", "x0, x21")
            and ops[5] == ("ldr", "x20, [x0]") and ops[7:9] == [("mov", "x0, x19"), ("mov", "x1, xzr")]
            and ops[9][0] == "bl" and ops[10] == ("cbnz", f"x20, #{pad + 64:#x}")):
        cleanup = immediate(ops[9][1])
        if cleanup not in lower.noops:
            if not getattr(lower, "receivers", None) or not (chain := lower.receivers.noop_path(cleanup)):
                return None
            evidence["cleanupChain"] = list(chain)
        rethrow_index = 17
        pending = "x20"
    else:
        from .scalar_cleanup import shared_cleanup

        shared = shared_cleanup(lower, ops, regs, region=region)
        if not shared:
            return None
        branch, pending, details = shared
        evidence.update(details)
        # The managed exception is non-null. Follow exactly that successor.
        if ops[branch][0] == "cbnz":
            destination = immediate(ops[branch][1].split(", ")[1])
            if destination not in lower.pc:
                return None
            rethrow_index = lower.pc[destination] - start + 1
        else:
            rethrow_index = branch + 2
    # A non-null payload may reach the shared rethrow via a direct jump.
    reload_at = start + rethrow_index - 1
    if 0 <= reload_at < len(lower.code) and lower.code[reload_at][1] == "b":
        destination = immediate(lower.code[reload_at][2])
        if destination not in lower.pc:
            return None
        rethrow_index = lower.pc[destination] - start + 1
    reload = ("mov", "x0, " + pending)
    if "payloadSpill" in evidence:
        reload = ("ldr", "x0, [sp, #8]" if evidence["payloadSpill"] else "x0, [sp]")
    if (not 0 < start + rethrow_index < len(lower.code)
            or lower.code[start + rethrow_index - 1][1:] != reload
            or lower.code[start + rethrow_index][1] != "bl"):
        return None
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    begin = evidence.get("beginOffset", 16) // 4
    end = evidence["endOffset"] // 4 if "endOffset" in evidence else begin + 2
    for i, symbol in ((begin, "__cxa_begin_catch"), (end, "__cxa_end_catch")):
        if ops[i][0] != "bl" or plt_name(elf, decoder, immediate(ops[i][1])) != symbol:
            return None
    rethrow = immediate(lower.code[start + rethrow_index][2])
    evidence["rethrowPc"] = pad + 4 * rethrow_index
    if not unprotected(elf, entry, len(lower.code) * 4, evidence["rethrowPc"]):
        return None
    offset = rtti & 4095
    add = str(offset) if offset < 10 else hex(offset)
    if managed_rethrow_wrapper(lower, rethrow, f"x1, #{rtti & ~4095:#x}", f"x1, x1, #{add}",
                               require_no_handlers=True):
        return evidence
    return None


def region_handler(lower, site, rtti, regs, normal):
    """Recheck both outgoing cleanup calls independently of loop-carried values."""
    proof = transparent_cleanup(lower, site, rtti, regs, region=True)
    if not proof or "cleanupOffset" not in proof:
        return None
    start = proof["handlerRva"]
    cleanup = start + proof["cleanupOffset"]
    if (normal not in lower.pc or normal == cleanup
            or lower.code[lower.pc[normal]][1:] != lower.code[lower.pc[cleanup]][1:]
            or not all(unprotected(lower.layout.elf, lower.code[0][0], len(lower.code)*4, pc)
                       for pc in (normal, cleanup))):
        return None
    return dict(proof, kind="stack-finally", begin=start+proof["beginOffset"], cleanups=[normal, cleanup])


def call_supported(lower, pos, regs=None):
    elf = lower.layout.elf
    entry = lower.code[0][0]
    if entry not in getattr(elf, "exception_tables", ()):
        return True
    pc = lower.code[pos][0]
    if not hasattr(lower, "_protected_sites"):
        lower._protected_sites = protected_sites(elf, entry, len(lower.code) * 4)
    site = next((s for s in lower._protected_sites if s[0] < pc + 4 and pc < s[1]), None)
    if site is None:
        return True
    if (lower.code[pos][1] not in ("bl", "blr") or any(x % 4 for x in site[:3])
            or not site[0] <= pc < site[1] or site[2] not in lower.pc):
        return False
    try:
        if lower.code[lower.pc[site[2]]][1] not in ("cmp", "mov", "b", "str", "adrp"):
            return False
        rtti = wrapper_type(elf, entry, site[3])
        interface = getattr(lower, "interface_region", None)
        if interface and pc in interface.handlers:
            from .interface_regions import interface_handler

            handler = interface.handlers[pc]
            if not rtti or handler != interface_handler(lower, site, rtti):
                return False
            lower.exception_sites[pc] = handler
            return True
        region = getattr(lower, "cleanup_region", None)
        if region is not None and pc in region.handlers:
            handler = region.handlers[pc]
            if (not rtti or lower.exception_sites.get(pc, handler) != handler
                    or handler != region_handler(lower, site, rtti, regs, region.normal)):
                return False
            lower.exception_sites[pc] = handler
            return True
        if rtti and (cleanup := transparent_cleanup(lower, site, rtti, regs)):
            lower.features.add("empty-cleanup-rethrow")
            if "cleanupSpec" in cleanup:
                lower.features.add("empty-shared-cleanup")
            if lower.exception_sites.get(pc, cleanup) != cleanup:
                return False
            lower.exception_sites[pc] = cleanup
            return True
        if not rtti:
            return False
        from .scalar_finally import field_cleanup, monitor_region, tail_cleanup

        handler = catch_return(lower, pos, site, rtti) or field_cleanup(lower, pos, site, rtti)
        if not handler:
            handler = tail_cleanup(lower, pos, site, rtti)
        if not handler:
            from .unwind_regions import shared_unwind

            if cleanup := shared_unwind(lower, site, rtti, regs):
                if lower.exception_sites.get(pc, cleanup) != cleanup:
                    return False
                lower.exception_sites[pc] = cleanup
                lower.features.add("empty-cleanup-rethrow")
                lower.features.add("null-guarded-cleanup" if "nullReceiver" in cleanup else "empty-shared-cleanup")
                if cleanup["outerCleanups"]:
                    lower.features.add("nested-empty-cleanup")
                return True
        if not handler:
            handler = monitor_region(lower, pos, site, rtti)
            if handler and handler["enter"] not in (pc, getattr(lower, "active_monitor", None)):
                return False
    except ValueError:
        return False
    if handler is None:
        return False
    if not lower.static and not lower.layout.is_ref(lower.owner):
        raise Gap("catch return requires a proven reference or static receiver")
    lower.exception_sites[pc] = handler
    lower.features.add(handler["kind"])
    return True


def native_handlers(layout, cases, selected):
    from .corpus import call_targets
    from .nonnull import ReceiverEvidence
    from .player_calls import ScalarCallBindings

    handlers = {}
    receivers = None
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    for mid in sorted({mid for root in selected for mid in cases.reachable(root)}):
        row = cases.rows[mid]
        for binding in row.get("callBindings", ()):
            if "exceptionHandler" in binding:
                if receivers is None:
                    targets, noops = call_targets(layout, layout.elf)
                    receivers = ReceiverEvidence(ScalarCallBindings(layout), targets, noops, None)
                handler = boundary_handler(layout, row, binding, decoder, receivers)
                if "outerCatch" in handler:
                    outer = handler.pop("outerCatch")
                    rethrow = handler["helpers"]["matchedRethrow"]
                    if handlers.setdefault(rethrow, outer) != outer:
                        raise Gap("Ambiguous nested rethrow landing pad")
                if handlers.setdefault(binding["pc"], handler) != handler:
                    raise Gap("Ambiguous native landing pad")
    return handlers


def boundary_handler(layout, row, binding, decoder, receivers):
    """Rebind the LSDA and machine code before installing native runtime hooks."""
    from types import SimpleNamespace

    elf = layout.elf
    entry = row["rva"]
    off, size = elf.extents[entry]
    code = [(a, op, text) for a, _, op, text in decoder.disasm_lite(elf.data[off:off + size], entry)]
    indices = {pc: i for i, (pc, _, _) in enumerate(code)}
    probe = SimpleNamespace(code=code, layout=layout, pc=indices, noops=receivers.noops, receivers=receivers,
                            targets=receivers.targets, exception_sites={}, features=set())
    pc = binding["pc"]
    method = layout.methods[row["methodIndex"]]
    probe.static = bool(method["flags"] & 16)
    probe.owner = method["declaringType"]
    probe.result = layout.signature_kind(method["returnTypeIndex"])
    probe.params = layout.parameters(method, layout.signature_kind)
    evidence = binding["exceptionHandler"]
    regs = {}
    for layer in (evidence, *evidence.get("outerCleanups", ())):
        if "cleanupRegister" in layer:
            regs["g" + str(layer["cleanupRegister"])] = SimpleNamespace(
                kind="literal-address", address=layer["cleanupSlot"], known_null=False, width=64)
        if "nullReceiver" in layer:
            regs["g" + str(layer["nullReceiver"])] = SimpleNamespace(
                width=64, known_null=True, nonnull=False, defined_low=0, high_unknown=False, kind="object")
    probe.active_monitor = evidence.get("enter")
    if evidence["kind"] == "interface-finally":
        probe.interface_region = SimpleNamespace(handlers={pc: evidence})
    if evidence["kind"] == "stack-finally":
        probe.cleanup_region = SimpleNamespace(handlers={pc: evidence}, normal=evidence["cleanups"][0])
    if (len(code) * 4 != size or pc not in indices or not call_supported(probe, indices[pc], regs)
            or probe.exception_sites.get(pc) != binding["exceptionHandler"]):
        raise Gap("Boundary exception handler differs from its native call site")
    handler = probe.exception_sites[pc]
    pad = handler["landingPad"]
    if handler["kind"] == "stack-finally":
        return dict(landingPad=pad, cleanups=handler["cleanups"], saved=handler["saved"], stackFinally=True,
                    cleanupRegister=handler.get("cleanupRegister"), cleanupSlot=handler["cleanupSlot"],
                    helpers=dict(begin=handler["begin"], end=handler["begin"]+8, matchedRethrow=handler["rethrowPc"]))
    if "cleanups" in handler:
        outer = {}
        if "outerCatch" in handler:
            outer["outerCatch"] = catch_hooks(handler["outerCatch"])
        return dict(landingPad=pad, cleanups=handler["cleanups"], saved=handler["saved"], **outer,
                    helpers=dict(begin=handler["begin"], end=handler["begin"]+8, matchedRethrow=handler["rethrowPc"]))
    if handler["kind"] == "catch-return":
        if "allocation" in handler and handler["allocation"] != binding.get("runtime"):
            raise Gap("Protected allocation differs from the native entry")
        if "sharedTarget" in handler:
            check_shared_handler(layout, handler, binding, pc)
        return catch_hooks(handler)
    result = _empty_hooks(handler)
    if handler.get("outerCleanups"):
        result["outerCleanups"] = [_empty_hooks(layer) for layer in handler["outerCleanups"]]
    return result


def _empty_hooks(handler):
    pad = handler["landingPad"]
    begin = handler["handlerRva"] + handler.get("beginOffset", 16)
    end = handler["handlerRva"] + handler["endOffset"] if "endOffset" in handler else begin + 8
    result = dict(landingPad=pad, cleanupRegister=handler.get("cleanupRegister"), cleanupSlot=handler.get("cleanupSlot"),
                  helpers=dict(begin=begin, end=end, rethrow=handler["rethrowPc"]))
    if "nullReceiver" in handler:
        result["nullReceiver"] = handler["nullReceiver"]
    return result


def catch_hooks(handler):
    pad = handler["landingPad"]
    start = handler["handlerRva"]
    filters = handler.get("filters", [handler])
    helpers = dict(begin=start+16, end=handler["endCatch"], mismatch=handler["mismatch"])
    checks = []
    for i, item in enumerate(filters):
        resolve = start + 32 + i * 28
        helpers[f"resolve{i}"] = resolve
        helpers[f"assign{i}"] = resolve + 12
        checks.append(dict(resolve=resolve, assign=resolve + 12, catchType=item["catchType"], slot=item["typeSlot"]))
    if edge := handler.get("filterRethrow"):
        helpers.update(filterEnd=edge["endCatch"], filterThrow=edge["rethrowPc"])
    if "rethrowPc" in handler:
        helpers["matchedRethrow"] = handler["rethrowPc"]
    return dict(landingPad=pad, checks=checks, tail=handler["tail"], saved=handler["saved"],
                filterSaved=edge["saved"] if edge else None, helpers=helpers, payloadCall=handler.get("payloadCall"),
                payloadRegister=handler.get("payloadRegister"))


def check_shared_handler(layout, handler, binding, pc):
    spec = binding.get("methodSpec")
    if (binding.get("pc") != pc or spec is None or binding.get("target") != handler["sharedTarget"]
            or not binding.get("contextRegister") or binding.get("openBoundary") != f"MethodSpec_{spec}"):
        raise Gap("protected shared call lacks a registered open MethodSpec")
    method, _, _ = layout.signature_registration.generic_call(spec, handler["sharedTarget"])
    if binding.get("method") != method["index"]:
        raise Gap("protected shared call differs from registered MethodSpec")


def catch_return(lower, pos, site, rtti, *, rethrow=False):
    """Bind ordered filters, with at most one separate immediate rethrow."""
    from .components import encoded_slot, field_offset, immediate
    from .image import RuntimeFunctions
    from .layout import ByReference
    from .scalar_catch import catch_exit

    pc, op, text = lower.code[pos]
    if not pos:
        return None
    terminal = shared = allocation = None
    if op == "bl" and not rethrow:
        address = immediate(text)
        target = lower.targets.get(address)
        if address not in lower.targets:
            terminal = RuntimeFunctions(lower.layout.elf).role(address)
            if terminal in ("arrayNew", "objectNew"):
                allocation, terminal = terminal, None
            elif terminal not in ("NullReferenceException", "IndexOutOfRangeException"):
                if terminal is not None or address not in getattr(lower.layout.signature_registration, "bodies", ()):
                    return None
                # The actual context and ABI are bound by SharedCalls.emit.
                # Require the same registered MethodSpec when rechecking the ledger.
                shared = address
        elif not target or target["name"] in (".ctor", ".cctor"):
            return None
    if any(isinstance(k, ByReference) for k, _ in lower.params):
        return None
    layout, elf = lower.layout, lower.layout.elf
    pad = site[2]
    if lower.code[lower.pc[pad]][1] == "b":
        pad = immediate(lower.code[lower.pc[pad]][2])
    if pad not in lower.pc or pad <= pc + 4 and not (terminal and pad == pc + 4):
        return None
    start = lower.pc[pad]
    ops = [(op, arg) for _, op, arg in lower.code[start:]]
    if len(ops) < 27:
        return None
    saved = ops[5][1].split(", ")[0]
    save = ("mov", saved + ", x0")
    compare = ("cmp", "w1, #1")
    if (ops[:2] not in ([compare, save], [save, compare])
            or ops[3] != ("mov", "x0, " + saved) or ops[5] != save):
        return None
    runtime = RuntimeFunctions(elf)
    api = runtime.api("class_is_assignable_from")
    filters = []
    for offset in range(6, 34, 7):
        group = ops[offset:offset + 7]
        if (len(group) != 7 or [op for op, _ in group[:3]] != ["adrp", "ldr", "bl"]
                or group[3:5] != [("ldr", f"x8, [{saved}]"), ("ldr", "x1, [x8]")]
                or group[5][0] != "bl" or group[6][0] not in ("tbz", "tbnz")):
            return None
        slot, tag, index = encoded_slot(layout, group[0][1], group[1][1], "x0")
        got = immediate(group[0][1].split(", ")[1]) + field_offset(group[1][1], "x0")[1]
        assign = immediate(group[5][1])
        if (tag != 1 or layout.globals.relocated_slot(got) != (slot, tag, index)
                or 1 not in layout.globals.runtime.entry(immediate(group[2][1]))
                or api is None or assign in elf.exception_tables
                or assign != api and runtime.instructions(assign) != (("b", f"#{api:#x}"),)):
            return None
        caught = catch_type(layout, index)
        if not caught:
            return None
        filters.append(dict(catchType=caught, typeSlot=slot))
        if group[6][0] == "tbz":
            break
    else:
        return None
    match = offset + 7
    miss = immediate(group[6][1].split(", ")[-1])
    mismatch = (miss - pad) // 4
    if (miss not in lower.pc or mismatch <= match or len(ops) < mismatch + 13
            or group[6][1] != f"w0, #0, #{miss:#x}"):
        return None
    tail = ops[mismatch:]
    details = dict(filters=filters) if len(filters) > 1 else {}
    if allocation:
        details["allocation"] = allocation
    if shared is not None:
        details["sharedTarget"] = shared
    if terminal:
        details["runtimeThrow"] = terminal
    limit = start + mismatch
    if any(ops[i] != ("tbnz", f"w0, #0, #{pad + match * 4:#x}") for i in range(12, match - 1, 7)):
        from .scalar_handler_paths import filter_rethrow

        limit -= 4
        if (len(filters) != 2 or limit <= start + match or ops[12] != ("tbnz", f"w0, #0, #{miss-16:#x}")
                or not (edge := filter_rethrow(lower, pos, limit, saved, rtti, runtime.decoder))):
            return None
        details["filterRethrow"] = edge
    exit_proof = catch_exit(lower, pos, start + match, limit, saved)
    if exit_proof:
        statement, end_index, tail_call = exit_proof
        details["statement"] = statement
    else:
        from .scalar_catch_paths import extended_path
        from .scalar_handler_paths import continuation

        proof = (continuation(lower, pos, start + match, limit, saved, rtti)
                 or extended_path(lower, pos, start + match, limit, saved))
        if not proof:
            return None
        end_index, path = proof
        tail_call = False
        details.update(path)
    # A filter miss must rethrow the original object under the very same RTTI.
    if (tail[0] != ("mov", "w0, #8") or tail[2:4] != [("ldr", f"x8, [{saved}]"), ("str", "x8, [x0]")]
            or tail[4][0] != "adrp" or not tail[4][1].startswith("x1, #")
            or tail[5][0] != "add" or not tail[5][1].startswith("x1, x1, #")
            or immediate(tail[4][1][4:]) + immediate(tail[5][1][8:]) != rtti
            or tail[6] != ("mov", "x2, xzr")):
        return None
    cleanup = next((landing for lo, hi, landing, action in lower._protected_sites
                    if lo <= miss + 28 and miss + 32 <= hi and not action), None)
    if (cleanup not in lower.pc or cleanup < miss + 32 or cleanup + 12 not in lower.pc
            or ops[2] != ("b.ne", f"#{cleanup + 8:#x}")):
        return None
    unwind = ops[(cleanup - pad) // 4:]
    if unwind[0] != save or unwind[2] != ops[3]:
        return None
    if plt_name(elf, runtime.decoder, immediate(lower.code[end_index][2])) != "__cxa_end_catch":
        return None
    for ins, name in ((ops[4], "__cxa_begin_catch"), (tail[1], "__cxa_allocate_exception"),
                      (tail[7], "__cxa_throw"), (unwind[1], "__cxa_end_catch"), (unwind[3], "_Unwind_Resume")):
        if ins[0] != "bl" or plt_name(elf, runtime.decoder, immediate(ins[1])) != name:
            return None
    return dict(kind="catch-return", landingPad=site[2], handlerRva=pad, wrapperRtti=rtti, **filters[0],
                tail=tail_call, endCatch=lower.code[end_index][0], mismatch=miss, saved=int(saved[1:]), **details)


def catch_type(layout, index):
    kind = layout.kind(index)
    if kind == "object":
        return "System.Exception"
    chain = []
    while isinstance(kind, int) and len(chain) < 5:
        entry = layout.types[kind]
        if not layout.is_ref(kind) or entry["flags"] & 0x20 or entry["parentTypeIndex"] < 0:
            return None
        chain.append((layout.assembly[kind], ".".join(layout.names[kind])))
        kind = layout.kind(entry["parentTypeIndex"])
    if not chain or kind != "object":
        return None
    root = [("mscorlib", "System.Exception")]
    system = [("mscorlib", "System.SystemException"), *root]
    if chain[1:] == system and chain[0] in (
            ("mscorlib", "System.NullReferenceException"),
            ("mscorlib", "System.IndexOutOfRangeException"),
            ("mscorlib", "System.InvalidOperationException"),
            ("mscorlib", "System.Security.SecurityException"),
            ("mscorlib", "System.Security.Cryptography.CryptographicException"),
            ("mscorlib", "System.UnauthorizedAccessException")):
        return chain[0][1]
    if chain in (root, [("mscorlib", "System.IO.IOException"), *system],
                 [("mscorlib", "System.ObjectDisposedException"), ("mscorlib", "System.InvalidOperationException"),
                  *system],
                 [("System", "System.Net.Sockets.SocketException"), ("System", "System.ComponentModel.Win32Exception"),
                  ("mscorlib", "System.Runtime.InteropServices.ExternalException"), *system]):
        return chain[0][1]
    return None
