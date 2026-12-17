"""Prove the IL2CPP class-initialization edge for standalone static storage."""

from .layout import ClosedReference, Gap
from .lowering import clobber_call_registers, read_reg, reg_key
from .player_eh import scalar_exception_escapes
from .runtime_allocations import declared_methods


def class_initializer(layout, owner):
    methods = [m for m in declared_methods(layout, owner) if m["name"] == ".cctor"]
    if not methods:
        return None
    if len(methods) != 1:
        raise Gap("class has no unique registered initializer")
    method, = methods
    if (method["declaringType"] != owner or method["flags"] & 0x1C10 != 0x1810 or method["parameterCount"]
            or method["genericContainerIndex"] >= 0 or layout.kind(method["returnTypeIndex"]) != "void"):
        raise Gap("unproven registered class initializer signature")
    return method


def ready_key(owner):
    return ("class-initialized", owner)


def owns_initializer(lower, owner):
    if lower.owner != owner or lower.method["name"] != ".cctor":
        return False
    return class_initializer(lower.layout, owner) == lower.method


def is_init_wrapper(runtime, target):
    api = runtime.api("runtime_class_init")
    if api is None or api not in runtime.image.extents:
        return False
    code = runtime.instructions(target)
    if (len(code) == 4 and target not in runtime.image.exception_tables
            and code[:3] == (("ldr", "w8, [x0, #0xe0]"), ("cbz", f"w8, #{target + 12:#x}"), ("ret", ""))):
        target = runtime.destination(code[3], "b")
        if target is None or target in runtime.image.exception_tables:
            return False
        code = runtime.instructions(target)
    if target != api and (len(code) != 1 or runtime.destination(code[0], "b") != api):
        return False
    # Identify the readiness check used by the v29 helper, independent of
    # function RVAs or the rest of the native locking implementation.
    head = runtime.instructions(api, 4096)
    return (len(head) >= 15 and head[5:7] == (("mov", "x22, x0"), ("ldr", "w8, [x22, #0xe0]!"))
            and head[7] == ("cbz", f"w8, #{api + 0x38:#x}") and head[13] == ("ret", ""))


def trivial_initializer(lower, ctor):
    rva = lower.layout.method_address(ctor)
    return rva in lower.noops and lower.targets.get(rva) == ctor


def run_initializer(lower, owner, ctor, lines):
    """Preserve the native trigger. Linking selects a recovered holder or host initialization."""
    lines.append(f"{lower.layout.type_name(owner)}.GreaClassInit.Run();")
    lower.class_inits.add(owner)
    lower.types.add(owner)
    lower.dependencies.add(ctor["index"])
    lower.features.add("managed-class-initialization")


def cannot_reenter_initializer(lower, owner):
    """A successful guard can still be recursive while the .cctor is running."""
    ctor = class_initializer(lower.layout, owner)
    if ctor is None:
        return not lower.layout.bits[owner] & 8
    address = lower.layout.method_address(ctor)
    if lower.targets.get(address) != ctor or owns_initializer(lower, owner):
        return False
    runtime = lower.global_memory.runtime
    code = runtime.body(address, 4096)
    if not code or code[-1] != ("ret", "") or any(op == "ret" and text for op, text in code):
        return False
    calls = {int(text[1:], 0) for op, text in code if op == "bl"}
    if len(calls) > 1:
        return False
    helper = next(iter(calls), None)
    if helper is not None and (helper in lower.targets or not runtime.entry(helper)):
        return False
    return lower.layout.signature_registration.nonreentrant_initializer(ctor["index"], helper)


def class_guard(lower, pos, args, regs, initialized, lines=None, *, frame=None, recent=None, depth=0, stop=None):
    if not args[0].startswith("w"):
        return None
    flag = regs.get(reg_key(args[0]))
    if flag is None or flag.kind not in ("metadata-class-ready", "metadata-class-recheck"):
        return None
    end = lower.target(args[-1], pos)
    from .class_guard_paths import metadata_continuation, preserved_moves, reverse_guard, transparent_guard
    from .class_reloads import interleaved_storage, saved_loads, shared_init_call

    reverse = lower.code[pos][1] == "cbz"

    def split():
        from .class_guard_join import split_guard

        if recent and getattr(lower.bindings, "open_closure", False):
            return split_guard(lower, pos, end, regs, frame, lines, flag, recent, depth, stop)
        return None

    shared = None if reverse else shared_init_call(lower, pos, end)
    retest = None
    retest_feature = "class-guard-metadata-retest"
    if reverse:
        retest = metadata_continuation(lower, pos, end, regs, initialized, flag)
        if not retest and (joined := split()):
            return joined
        if not retest:
            from .class_guard_paths import storage_continuation

            retest_feature = "class-guard-storage-continuation"
            retest = storage_continuation(lower, pos, end, regs, initialized, flag)
        block = [lower.code[end]] if retest else reverse_guard(lower, pos, end)
        end = pos + 1
        lower.features.add("reverse-class-guard")
    else:
        block = shared or lower.code[pos + 1:end]
    # A short cold arm may jump across a different predecessor of the
    # same join. Never consume instructions belonging to that predecessor.
    for i, (_, op, text) in enumerate(block[:5]):
        if not reverse and op == "b" and text == args[-1]:
            block = block[:i]
            break
    reload = storage = restored = None
    moves = preserved_moves(block, regs)
    if moves:
        call, common = moves
        block = [call]
    recheck = False
    first = 2 if block and block[0][1] == "mov" else 1
    # A fresh readiness load after proven completion makes this whole
    # cold edge unreachable, including the second null check or pair load.
    tail = [op for _, op, _ in block[first:]]
    if (tail in (["ldr", "ldr", "ldr", "cbz"], ["ldr", "ldr", "ldp"])
            and flag.kind == "metadata-class-recheck" and ready_key(flag.address) in initialized
            and cannot_reenter_initializer(lower, flag.address)):
        recheck = True
        block = block[:first]
    if len(block) >= 3 and block[-2][1] == block[-1][1] == "ldr":
        from .class_reloads import restored_classes

        restored = restored_classes(lower, block[first:], regs, initialized, flag)
        if not restored:
            restored = interleaved_storage(lower, block[first:], regs, initialized)
        if restored:
            block = block[:first]
        elif (flag.kind == "metadata-class-recheck" and ready_key(flag.address) in initialized
              and all(op == "ldr" for _, op, _ in block[first:])
              and isinstance(flag.address, int) and cannot_reenter_initializer(lower, flag.address)):
            recheck = True
            block = block[:first]
    if (not restored and not recheck and len(block) > first and block[-1][1] == "ldr"
            and (block[first - 1][1] == "str" or not block[-1][2].startswith("x") or "[sp" in block[-1][2])):
        saved = saved_loads(lower, block, first, regs, initialized, frame)
        if saved:
            call, restored = saved
            block = [*block[:first - 1], call]
            lower.features.add("class-guard-saved-loads")
    if not (restored or recheck) and block and block[-1][1] == "ldr":
        from .global_lowering import ADDRESS

        if len(block) >= 3 and block[-2][1] == "ldr":
            storage = ADDRESS.fullmatch(block[-1][2])
            if storage is None or int(storage[3] or "0", 0) != 0xb8:
                if not reverse and (joined := split()):
                    return joined
                raise Gap("unproven class guard static storage addressing")
            block = block[:-1]
        reload = ADDRESS.fullmatch(block[-1][2])
        if reload is None:
            if not reverse and (joined := split()):
                return joined
            raise Gap("unproven class guard reload addressing")
        block = block[:-1]
    if len(block) == 1:
        call, = block
        source = "x0"
    elif len(block) == 2 and block[0][1] == "mov" and block[0][2].startswith("x0, x"):
        source = block[0][2].split(", ")[1]
        call = block[1]
    else:
        if not reverse and (joined := split()):
            return joined
        raise Gap("unproven native class initialization guard")
    klass = read_reg(regs, source)
    tail_call = reverse and call[1] == "b"
    target = int(call[2][1:], 0) if call[1] == "bl" or tail_call else None
    if (klass.kind not in ("metadata-class", "scalar-init-class")
            or flag.address != klass.address or flag.literal_slot != klass.literal_slot
            or target is None or target in lower.targets or lower.bindings is None
            or not is_init_wrapper(lower.bindings.runtime, target)):
        raise Gap("unproven native class initialization guard")
    escapes = scalar_exception_escapes(lower.layout.elf, lower.code, lower.pc[call[0]])
    if (not escapes and not reverse and not moves and not restored and not reload and not recheck
            and flag.kind == "metadata-class-recheck" and isinstance(klass.address, int)
            and ready_key((klass.address, klass.literal_slot)) in initialized
            and cannot_reenter_initializer(lower, klass.address)):
        # A protected call on an unreachable cold edge cannot raise.
        lower.features.add("completed-class-recheck")
        return end, initialized
    if not (escapes or not moves and transparent_guard(lower, call, regs, frame)):
        raise Gap("unproven native class initialization guard")
    if lower.global_memory.startup_ready(klass.address):
        # The eager walk completed before this method could be called.
        return end, initialized | {ready_key(klass.address)}
    if recheck:
        # Only this fresh, fully completed test can make the cold
        # reloads unreachable. Keep the hot register snapshots intact.
        lower.features.add("completed-class-recheck")
        return end, initialized
    if reload:
        # The cold path restores a caller-saved class register from the
        # initialized slot. Only retain it if the hot edge agrees exactly.
        dest, base, offset = reload.groups()
        pointer = regs.get(reg_key(base))
        if (not 19 <= int(base[1:]) <= 29 or pointer is None
                or pointer.kind not in ("literal-address", "metadata-slot")
                or pointer.address + int(offset or "0", 0) != klass.literal_slot
                or klass.literal_slot not in initialized or regs.get(reg_key(dest)) != klass):
            raise Gap("unproven class guard reload identity")
        if storage:
            from .lowering import Value

            static = Value("static-storage", "", 64, address=klass.address, literal_slot=klass.literal_slot)
            if storage[2] != dest or regs.get(reg_key(storage[1])) != static:
                raise Gap("unproven class guard static storage identity")
    binding = emit_class_init(lower, call[0], target, klass, regs, lines)
    if shared:
        lower.features.add("shared-class-init-call")
    if moves:
        regs.clear()
        regs.update(common)
        lower.features.add("class-guard-preserved-moves")
    if not tail_call:
        regs.pop("g30", None)
    if retest:
        end, predicate = retest
        regs.update(predicate)
        lower.features.add(retest_feature)
    if restored:
        regs.update(restored)
        lower.features.add("class-guard-slot-reloads")
    if reload:
        regs[reg_key(dest)] = klass
        lower.features.add("class-guard-reload")
        if storage:
            regs[reg_key(storage[1])] = static
            lower.features.add("class-guard-static-reload")
    lower.call_bindings.append(binding)
    identity = (klass.address, klass.literal_slot) if isinstance(klass.address, ClosedReference) else klass.address
    return end, initialized | {ready_key(identity), ready_key((klass.address, klass.literal_slot))}


def emit_class_init(lower, pc, target, klass, regs, lines):
    owner = klass.address
    if isinstance(owner, ClosedReference):
        from .closed_statics import emit_closed_init

        binding = emit_closed_init(lower, pc, target, klass, lines)
        clobber_call_registers(regs)
        return binding
    ctor = class_initializer(lower.layout, owner)
    binding = dict(pc=pc, target=target, runtime="classInit", typeIndex=owner, metadataSlot=klass.literal_slot)
    if klass.kind == "scalar-init-class":
        lower.features.add("scalar-class-initialization")
    if ctor is not None and not trivial_initializer(lower, ctor):
        if lines is None or not isinstance(owner, int) or lower.layout.types[owner]["genericContainerIndex"] >= 0:
            raise Gap("static field requires managed class initialization")
        run_initializer(lower, owner, ctor, lines)
        binding["initializer"] = ctor["index"]
    else:
        lower.features.add("trivial-class-initialization")
    clobber_call_registers(regs)
    return binding


def direct_class_init(lower, pc, target, regs, frame, lines):
    """The caller can delegate the entire readiness test to the runtime."""
    from .scalar_eh import check_escape

    klass = regs.get("g0")
    if (klass is None or klass.kind != "metadata-class" or not isinstance(klass.address, int)
            or not is_init_wrapper(lower.bindings.runtime, target)):
        return False
    resolved = klass.literal_slot not in frame.initialized
    if resolved and (klass.direct_result_pc != pc - 4 or not any(
            b.get("runtime") == "resolveMetadata" and b["pc"] == pc - 4 and b["metadataSlot"] == klass.literal_slot
            for b in lower.call_bindings)):
        return False
    check_escape(lower, pc, "class initialization has a native exception landing pad")
    if lower.global_memory.startup_ready(klass.address):
        binding = dict(pc=pc, target=target, runtime="classInit", typeIndex=klass.address,
                       metadataSlot=klass.literal_slot, eager=True)
        clobber_call_registers(regs)
    else:
        binding = emit_class_init(lower, pc, target, klass, regs, lines)
    if resolved:
        binding["resolverPc"] = pc - 4
    lower.call_bindings.append(binding)
    frame.initialized |= {ready_key(klass.address)}
    lower.features.add("direct-class-initialization")
    return True


def projected_statics(layout, item, owner, index):
    """Only expose fields already proven by static_memory on the guarded path."""
    fields = {f for f in item.fields if f.static and f.owner == owner}
    if not fields:
        return True
    accesses = item.static_fields
    for field in fields:
        slots = {slot for slot, fid, offset in accesses if (fid, offset) == (field.index, field.offset)}
        if not slots or any(layout.globals.direct_slot(slot) != (slot, 1, index) for slot in slots):
            return False
        if field != layout.globals.static_field(owner, field.offset, initialization_proven=True, read=True):
            return False
    return True


def bind_missing_initializers(layout, candidates):
    """Keep recovered holders and bind only proven runtime edges to the host."""
    from .open_closure import Boundary

    blocked = {}
    changed = True
    while changed:
        changed = False
        for mid, item in list(candidates.items()):
            for owner in sorted(item.class_inits):
                ctor = class_initializer(layout, owner)["index"]
                if ctor in candidates:
                    continue
                index = layout.types[owner]["byvalTypeIndex"]
                sites = [b for b in item.call_bindings if b.get("initializer") == ctor]
                # The host must share the projected fields. A raw .cctor
                # invocation cannot be replaced by a once-only trigger.
                if (not sites or layout.bits[owner] & 2
                        or not projected_statics(layout, item, owner, index)
                        or any(b.get("method") == ctor for b in item.call_bindings)
                        or any(b["runtime"] not in ("classInit", "objectNew", "box") or b["typeIndex"] != owner
                               or layout.globals.direct_slot(b["metadataSlot"]) != (b["metadataSlot"], 1, index)
                               for b in sites)):
                    blocked[mid] = ctor
                    del candidates[mid]
                    changed = True
                    break
                boundary = Boundary(ctor, class_init=index)
                item.open_specs[boundary] = ("void", ())
                item.features.add("open-class-initialization")
                item.class_inits -= {owner}
                item.calls.remove(ctor)
                for site in sites:
                    del site["initializer"]
                    site.update(signatureTypeIndex=index, classInitBoundary=boundary.key)
    return blocked
