"""v29 element-class equality guarding a read-only scalar unbox."""

from dataclasses import dataclass
import re

from .indirect_dispatch import ObjectClass
from .layout import Gap, WIDTH
from .lowering import Value, clobber_call_registers, reg_key, storage_width
from .open_closure import Boundary
from .runtime_boxing import box_payload
from .runtime_throws import emit_throw, guarded_class, throw_kind
from .scalar_eh import unprotected


@dataclass(frozen=True)
class ScalarInterior:
    scalar: str
    source: str
    array_value: str


def scalar_abi(runtime, target):
    """Pin both +0x40 meanings and the exact interior offset to exports."""
    enum = runtime.api("class_enum_basetype")
    element = runtime.api("class_get_element_class")
    body = runtime.api("object_unbox")
    spans = ((target, 4), (enum, 20), (element, 8), (body, 8))
    elf = runtime.image
    return (runtime.role(target) == "unbox" and not elf.unread_relocations
            and all(addr and addr not in elf.exception_tables and not any(
                p in elf.relocations for p in range(addr - 7, addr + size)) for addr, size in spans)
            and runtime.instructions(target) == (("b", f"#{body:#x}"),)
            and runtime.instructions(body) == (("add", "x0, x0, #0x10"), ("ret", ""))
            and runtime.instructions(element) == (("ldr", "x0, [x0, #0x40]"), ("ret", ""))
            and runtime.instructions(enum) == (
                ("ldr", "x8, [x0, #0x40]"), ("add", "x9, x8, #0x20"), ("cmp", "x8, x0"),
                ("csel", "x0, xzr, x9, eq"), ("ret", "")))


def element_test(source, scalar):
    # An enum's element class is its underlying class. An array's is the
    # declared element itself (do not recursively normalize enum arrays).
    kind = f"({source}).GetType()"
    return (f"({kind}.IsEnum ? global::System.Enum.GetUnderlyingType({kind}) : "
            f"{kind}.IsArray ? {kind}.GetElementType() : {kind}) == typeof({scalar})")


def inline_unbox(lower, pos, regs, frame, lines, end, scope):
    block = lower.code[pos:pos + 10]
    if (len(block) < 5 or [op for _, op, _ in block[:4]] != ["ldr", "ldr", "cmp", "b.ne"]
            or not getattr(lower.bindings, "open_closure", False)):
        return None
    first = re.fullmatch(r"(x(?:[2-9]|1[0-7])), \[(x\d+), #0x40\]", block[0][2])
    second = re.fullmatch(r"(x(?:[2-9]|1[0-7])), \[x1, #0x40\]", block[1][2])
    if (not first or not second or first[1] == second[1]
            or block[2][2] != f"{first[1]}, {second[1]}"):
        return None
    cls = regs.get(reg_key(first[2]))
    miss = lower.pc.get(int(block[3][2][1:], 0))
    if miss is None:
        return None
    # Both arms may reload X0 from the same saved reference. The two
    # element loads have already overwritten their destination registers.
    move = None
    if lower.code[miss][1] == "mov":
        move = re.fullmatch(r"x0, (x\d+)", lower.code[miss][2])
        if not move or move[1] in (first[1], second[1]):
            return None
        miss += 1
    if miss >= len(lower.code) or lower.code[miss][1] != "bl":
        return None
    source = reg_key(move[1]) if move else "g0"
    obj, context = regs.get(source), regs.get("g1")
    if (not cls or not isinstance(cls.kind, ObjectClass) or cls.width != 64 or cls.defined_low
            or cls.high_unknown or not obj or obj.kind != "object" or not obj.text or not obj.nonnull or obj.known_null
            or obj.width != 64 or obj.defined_low or obj.high_unknown or cls.kind != ObjectClass("object", obj.text)
            or not guarded_class(lower, context, frame, identity_only=True) or context.high_unknown):
        return None
    slot = context.literal_slot
    _, _, index = lower.layout.globals.direct_slot(slot)
    kind, scalar = box_payload(lower.layout, index, identity_only=True)
    if kind != scalar and not lower.layout.bits[kind] & 2:
        raise Gap("unproven scalar unbox element class")
    bad_pc, _, bad = lower.code[miss]
    bad = int(bad[1:], 0)
    # Replay independent register loads in the success arm at their original
    # positions. No other control transfer or X0 replacement may intervene.
    at = 4
    while at < len(block) and block[at][1] in ("adrp", "ldr"):
        if not re.fullmatch(r"[xw](?:[1-9]|1\d|2[0-8]), (?:#0x[\da-f]+|\[x\d+(?:, #(?:0x[\da-f]+|\d+))?\])",
                            block[at][2]):
            return None
        at += 1
    loads = block[4:at]
    if move:
        if (at >= len(block) or block[at][1:] != ("mov", move[0])
                or any(reg_key(text.split(", ")[0]) == source for _, _, text in loads)):
            return None
        at += 1
    after = pos + at + 1
    if (at == len(block) or block[at][1] != "bl" or isinstance(end, int) and after > end
            or scope and (after > scope.latch or any(pos < i < after for i in scope.early_latches))
            or any(i in lower.loops for i in range(pos + 1, after))):
        return None
    pc, _, operand = block[at]
    target = int(operand[1:], 0)
    runtime = lower.bindings.runtime
    if (bad in lower.targets or target in lower.targets or not scalar_abi(runtime, target)
            or throw_kind(runtime, bad) != "InvalidCastException"
            or lower.code[0][0] in runtime.image.exception_tables and not unprotected(
                runtime.image, lower.code[0][0], 4 * len(lower.code), pc)):
        raise Gap("unproven scalar unbox helper or failure path")

    failure = []
    emit_throw(lower, bad_pc, bad, "InvalidCastException", dict(regs, g0=obj), failure, frame)
    lines.append(f"if (!({element_test(obj.text, scalar)})) {failure[0]}")
    for dest in (first[1], second[1]):
        regs.pop(reg_key(dest), None)
    for _, op, args in loads:
        if op == "adrp":
            dest, imm = args.split(", ")
            regs[reg_key(dest)] = Value("literal-address", "", 64, address=int(imm[1:], 0))
        else:
            lower.memory(op, args, regs, lines, frame=frame, loop=scope is not None)

    # A matching array is NOT a boxed scalar. Its +16 word is VM-owned.
    # Keep a typed host boundary for this case, never a numeric address.
    boundary = Boundary(lower.method["index"], array_payload=index)
    lower.open_specs[boundary] = scalar, (("object", "arg0"),)
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"{scalar} {name} = {obj.text} is global::System.Array ? "
                 f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({obj.text}) : default;")
    lower.features.add("scalar-unbox")
    lower.call_bindings.append(dict(pc=pc, target=target, runtime="unbox", metadataSlot=slot,
                                    signatureTypeIndex=index, payload=scalar, arrayPayloadBoundary=boundary.key))
    clobber_call_registers(regs)
    regs.pop("g30", None)
    regs["g0"] = Value(ScalarInterior(scalar, obj.text, name), "", 64)
    return after


def read_scalar(lower, alias, op, reg, offset, regs, lines):
    if (offset or op not in ("ldr", "ldur", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw")
            or reg.startswith("q") or storage_width(op, reg) != WIDTH[alias.scalar]):
        raise Gap("unproven scalar unbox payload access")
    source = alias.source
    target = f"({source} is global::System.Array ? {alias.array_value} : ({alias.scalar})({source}))"
    lower.access_storage(op, reg, alias.scalar, target, regs, lines)


def bind_payload(layout, runtime, row, binding):
    index = binding["signatureTypeIndex"]
    slot = binding["metadataSlot"]
    kind, scalar = box_payload(layout, index, identity_only=True)
    boundary = Boundary(row["methodIndex"], array_payload=index)
    if (binding["runtime"] != "unbox" or "scalar-unbox" not in row.get("features", ())
            or not any(slot in group for group in row.get("metadataGuards", {}).values())
            or layout.globals.direct_slot(slot) != (slot, 1, index)
            or kind != scalar and not layout.bits[kind] & 2
            or binding["payload"] != scalar or binding["arrayPayloadBoundary"] != boundary.key
            or not scalar_abi(runtime, binding["target"])):
        raise Gap("Unverified scalar unbox boundary")
    return boundary.key, scalar


def scalar_fixture(layout, entry, bits):
    """Allow only the canonical primitive type, not an arbitrary value record."""
    from .behavior_references import CLR

    index = entry["boxedScalar"]
    if type(index) is not int or not 0 <= index < layout.type_count:
        raise ValueError("Invalid scalar box descriptor")
    kind, scalar = box_payload(layout, index, identity_only=True)
    if kind != scalar or scalar not in CLR:
        raise Gap("Scalar box fixture requires a canonical primitive")
    return dict(boxedScalar=scalar, heapType=scalar, type="System." + CLR[scalar],
                bits=bits(entry["bits"], scalar), fields={})
