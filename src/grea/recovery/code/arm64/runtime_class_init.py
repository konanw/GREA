"""Prove the IL2CPP class-initialization edge for standalone static storage."""

from .layout import Gap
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
    if (method["flags"] & 0x1C10 != 0x1810 or method["parameterCount"]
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
    if target != api and (len(code) != 1 or runtime.destination(code[0], "b") != api):
        return False
    # Identify the readiness check used by the v29 helper, independent of
    # function RVAs or the rest of the native locking implementation.
    head = runtime.instructions(api, 4096)
    return (len(head) >= 15 and head[5:7] == (("mov", "x22, x0"), ("ldr", "w8, [x22, #0xe0]!"))
            and head[7] == ("cbz", f"w8, #{api + 0x38:#x}") and head[13] == ("ret", ""))


def class_guard(lower, pos, args, regs, initialized):
    if not args[0].startswith("w"):
        return None
    flag = regs.get(reg_key(args[0]))
    if flag is None or flag.kind != "metadata-class-ready":
        return None
    end = lower.target(args[-1], pos)
    block = lower.code[pos + 1:end]
    if len(block) == 1:
        call, = block
        source = "x0"
    elif len(block) == 2 and block[0][1] == "mov" and block[0][2].startswith("x0, x"):
        source = block[0][2].split(", ")[1]
        call = block[1]
    else:
        raise Gap("unproven native class initialization guard")
    klass = read_reg(regs, source)
    target = int(call[2][1:], 0) if call[1] == "bl" else None
    if (klass.kind != "metadata-class" or flag.address != klass.address or flag.literal_slot != klass.literal_slot
            or target is None or target in lower.targets or lower.bindings is None
            or not is_init_wrapper(lower.bindings.runtime, target)
            or not scalar_exception_escapes(lower.layout.elf, lower.code, end - 1)):
        raise Gap("unproven native class initialization guard")
    owner = klass.address
    ctor = class_initializer(lower.layout, owner)
    # A separate managed guard for a nontrivial initializer would have to
    # preserve failure publication and reentrant reads of partial storage.
    if ctor is not None:
        rva = lower.layout.method_address(ctor)
        if rva not in lower.noops or lower.targets.get(rva) != ctor:
            raise Gap("static field requires managed class initialization")
    clobber_call_registers(regs)
    regs.pop("g30", None)
    lower.features.add("trivial-class-initialization")
    lower.call_bindings.append(dict(pc=call[0], target=target, runtime="classInit",
                                    typeIndex=owner, metadataSlot=klass.literal_slot))
    return end, initialized | {ready_key(owner)}
