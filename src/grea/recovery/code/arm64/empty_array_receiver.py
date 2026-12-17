"""Prove the inlined v29 Array.Empty<T> context, guards and singleton storage."""

from dataclasses import dataclass
import re

from .array_elements import vector_element
from .closed_statics import initializer_body
from .components import projected_type_definitions
from .layout import Gap, ReferenceVector
from .lowering import Value, clobber_call_registers, reg_key
from .player_calls import method_type
from .player_eh import scalar_exception_escapes
from .rgctx_guards import LIMIT, guards
from .runtime_class_init import class_initializer, is_init_wrapper


@dataclass(frozen=True)
class EmptyArrayClass:
    array: Value
    storage: bool = False


def read_empty(base, op, register, offset):
    """Only the static area and its sole readonly field can be read."""
    if op != "ldr" or not re.fullmatch(r"x\d+", register) or offset != (0 if base.storage else 0xb8):
        raise Gap("unproven empty array class member access")
    return base.array if base.storage else Value(EmptyArrayClass(base.array, True), "", 64)


def setup_helper(runtime, address):
    """The setup wrapper either returns the input class or raises its GC-handle exception."""
    assign = runtime.instructions(runtime.api("class_is_assignable_from"), 8192)
    throw = runtime.instructions(runtime.api("raise_exception"))
    handle = runtime.api("gchandle_get_target")
    if len(assign) < 17 or len(throw) != 3 or not handle:
        return False
    setup = runtime.destination(assign[14], "bl")
    if (not setup or assign[13:17] != (("mov", "x0, x19"), ("bl", f"#{setup:#x}"),
                                      ("mov", "x0, x20"), ("bl", f"#{setup:#x}"))
            or runtime.instructions(setup, 512)[3:4] != (("ldrb", "w8, [x0, #0x132]"),)
            or throw[:2] != (("str", "x30, [sp, #-0x10]!"), ("mov", "x1, xzr"))
            or not runtime.destination(throw[2], "bl")):
        return False
    return runtime.instructions(address) == (
        ("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x19, x0"), ("bl", f"#{setup:#x}"),
        ("ldr", "w0, [x19, #0xd8]"), ("cbnz", f"w0, #{address + 32:#x}"), ("mov", "x0, x19"),
        ("ldp", "x19, x30, [sp], #0x10"), ("ret", ""), ("bl", f"#{handle:#x}"),
        ("mov", "x1, xzr"), throw[2])


def empty_initializer(runtime, entry, setup, *, array_first=True):
    """Check all paths, including the final tail setup after the single static write."""
    body = runtime.instructions(entry, 168)
    if len(body) != 42 or entry in runtime.image.exception_tables:
        return False
    allocate = runtime.destination(body[13], "bl")
    if not allocate or runtime.role(allocate) != "arrayNew":
        return False
    call = ("bl", f"#{setup:#x}")
    restore = (("ldp", "x19, x30, [sp, #0x10]"), ("ldr", "x20, [sp], #0x20"))

    def ready(index):
        return ("ldrb", "w8, [x0, #0x132]"), ("tbnz", f"w8, #0, #{entry + 4 * index:#x}")

    array_load, holder_load = ("ldr", "x0, [x8]"), ("ldr", "x0, [x8, #8]")
    if not array_first:
        array_load, holder_load = holder_load, array_load
    holder = (("ldr", "x8, [x0, #0xc0]"), holder_load)
    return body == (
        ("str", "x20, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]"), ("mov", "x19, x0"),
        ("ldr", "x0, [x0, #0x20]"), *ready(7), call, ("ldr", "x8, [x0, #0xc0]"),
        array_load, *ready(12), call, ("mov", "w1, wzr"), body[13],
        ("ldr", "x8, [x19, #0x20]"), ("mov", "x20, x0"), ("ldrb", "w9, [x8, #0x132]"),
        ("tbnz", f"w9, #0, #{entry + 84:#x}"), ("mov", "x0, x8"), call, ("mov", "x8, x0"),
        ("ldr", "x8, [x8, #0xc0]"), holder[1], *ready(26), call,
        ("ldr", "x8, [x0, #0xb8]"), ("str", "x20, [x8]"), ("ldr", "x0, [x19, #0x20]"),
        *ready(32), call, *holder, *ready(39), *restore, ("b", f"#{setup:#x}"), *restore, ("ret", ""))


def resolve(layout, runtime, slot, spec, setup, init):
    reg = layout.signature_registration
    if layout.globals.direct_slot(slot) != (slot, 6, spec):
        raise Gap("unbound empty array MethodSpec")
    mid, owner_args, method_args = reg.specification(spec)
    method = layout.methods[mid]
    owner = method["declaringType"]
    if (owner_args != -1 or method_args < 0 or method["parameterCount"] or method["name"] != "Empty"
            or method["flags"] & 0x457 != 0x16 or method["genericContainerIndex"] < 0
            or layout.assembly[owner] != "mscorlib" or layout.names[owner] != ("System", "Array")):
        raise Gap("unproven empty array method identity")
    args = reg.instance_arguments(method_args)
    tag, closed = reg.method_operand(method, args, 0)
    result = reg.generic_type(method["returnTypeIndex"], None, lambda i: method_type(layout, method, args, i, reg))
    if (len(args) != 1 or tag != "class" or reg.empty_array_element(closed) != args[0]
            or vector_element(result) != args[0] or reg.context_operand(closed, 0) != ("class", result)
            or reg.context_operand(closed, 1) != ("class", closed)):
        raise Gap("unproven empty array class context")
    ctor = class_initializer(layout, closed.definition)
    if not ctor or not setup_helper(runtime, setup) or not is_init_wrapper(runtime, init):
        raise Gap("unproven empty array class initialization")
    entry = initializer_body(layout, closed, ctor)["rva"]
    elf = layout.elf
    if (not empty_initializer(runtime, entry, setup) or setup in elf.exception_tables
            or elf.unread_relocations or any(p in elf.relocations for start in (setup, init, entry)
                                            for p in range(start - 7, start + elf.extents[start][1]))):
        raise Gap("unproven empty array class initialization")
    return result


def inline_empty(lower, pos, regs, frame, lines, *, limit=None, loop=False):
    stop = pos + LIMIT if limit is None else min(pos + LIMIT, limit)
    code = lower.code[pos:stop]
    match = guards(code)
    if not match:
        return None
    value = regs.get(reg_key(match.source))
    if (not value or value.kind != "method-spec" or not value.method_spec or value.address is not None
            or value.width != 64 or value.defined_low or value.high_unknown):
        return None
    spec, slot = value.method_spec
    if (value.literal_slot != slot or slot not in frame.initialized
            or not lower.global_memory.method_spec_guards.get(slot)
            or any(not scalar_exception_escapes(lower.layout.elf, lower.code, pos + i) for i in match.calls)):
        return None
    setup, init = (int(code[i][2][1:], 0) for i in match.calls[:2])
    if setup in lower.targets or init in lower.targets:
        return None
    result = resolve(lower.layout, lower.bindings.runtime, slot, spec, setup, init)
    if match.snapshot:
        lower.memory(*match.snapshot, regs, lines, frame=frame, loop=loop)
    element = vector_element(result)
    lower.types.update(projected_type_definitions(result))
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"var {name} = global::System.Array.Empty<{lower.layout.type_name(element)}>();")
    clobber_call_registers(regs)
    regs.pop("g30", None)
    for register, address, operands in match.pages:
        regs[reg_key(register)] = Value("literal-address", "", 64, address=address)
        lower.memory("ldr", operands, regs, lines, frame=frame)
    array = Value(result, name, 64, nonnull=True, vector_length=0)
    regs["g0"] = Value(EmptyArrayClass(array), "", 64)
    lower.features.add("framework-empty-array")
    lower.call_bindings.append(dict(runtime="emptyArray", pc=code[0][0], metadataSlot=slot,
                                    emptySpec=spec, setup=setup, initializer=init))
    return pos + match.length


def bind_fixture(heap, row, binding, guarded):
    from .image import RuntimeFunctions

    pc, slot = binding["pc"], binding["metadataSlot"]
    if slot not in guarded or pc < row["rva"] or pc % 4:
        raise Gap("Missing guarded empty array context")
    size = min(4 * LIMIT, row["rva"] + row["byteLength"] - pc)
    elf = heap.layout.elf
    if size <= 0:
        raise Gap("Invalid empty array guard range")
    start = elf.offset(pc, size, executable=True)
    code = [(at, op, text) for at, _, op, text in heap.decoder.disasm_lite(elf.data[start:start + size], pc)]
    if any(op == "b" for _, op, _ in code) and row.get("displacedLoads"):
        from .corpus import call_targets

        targets, _ = call_targets(heap.layout, elf)
        restored = elf.restore_displaced_loads(code, targets, heap.decoder)
        if any(load not in row["displacedLoads"] for load in restored):
            raise Gap("Unbound displaced load in empty array guard")
    match = guards(code)
    if not match or [int(code[i][2][1:], 0) for i in match.calls[:2]] != [binding["setup"], binding["initializer"]]:
        raise Gap("Empty array guards differ from native code")
    result = resolve(heap.layout, RuntimeFunctions(elf), slot, binding["emptySpec"], binding["setup"], binding["initializer"])
    kind = ReferenceVector(vector_element(result))
    heap.type(kind)
    entry = dict(emptyArray=heap.name(kind))
    if heap.slots.setdefault(str(slot), entry) != entry:
        raise Gap("Conflicting empty array context")
