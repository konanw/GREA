"""Lower register offsets only when their managed or immutable storage is proven."""

from dataclasses import dataclass, replace
import re

from .address_arguments import StackAddress
from .layout import Gap
from .lowering import Value, integer, read_reg, reg_key, reg_width, storage_width, unsigned

_INDEXED = re.compile(r"([wxsd](?:\d+|zr)), \[(x\d+), ([wx](?:\d+|zr))(?:, (lsl|[su]xtw)(?: #(\d+|0x[0-9a-f]+))?)?\]")
_STACK_ADDRESS = re.compile(r"(x\d+), sp(?:, #(0x[0-9a-f]+|\d+))?")


def stack_address(op, text, frame):
    match = _STACK_ADDRESS.fullmatch(text)
    if not match or op == "add" and not match[2] or op == "mov" and match[2]:
        return None
    offset = frame.sp + int(match[2] or "0", 0)
    if not frame.sp <= offset < 0:
        raise Gap("stack address outside private frame")
    return reg_key(match[1]), Value(StackAddress(offset, frame.stack_epoch), "", 64)


def displaced_stack(op, register, pointer, offset, regs, frame):
    if not isinstance(pointer.kind, StackAddress):
        return False
    from .player_blocks_support import scalar_stack_access

    displacement = pointer.kind.offset + offset - frame.sp
    scalar_stack_access(frame, op, f"{register}, [sp, #{displacement}]", regs)
    return True


def refine_unsigned_bound(op, flags, taken, fallthrough):
    # Only an unsigned, full W comparison proves that SXTW is nonnegative.
    if op not in ("b.hi", "b.ls") or flags is None or len(flags) != 3:
        return
    left, right, width = flags
    if width != 32 or right.immediate is None or not 0 <= right.immediate < 128:
        return
    regs = taken if op == "b.ls" else fallthrough
    bound = right.immediate if left.max_unsigned is None else min(left.max_unsigned, right.immediate)
    for key, value in regs.items():
        if value is left:
            regs[key] = replace(value, max_unsigned=bound)


def indexed_memory(lower, op, text, regs, lines, frame, loop):
    match = _INDEXED.fullmatch(text)
    if not match:
        return False
    dest, base_reg, index_reg, extension, shift_text = match.groups()
    size = storage_width(op, dest)
    shift = int(shift_text or "0", 0)
    if shift not in (0, size.bit_length() - 1) or (
            (index_reg[0] == "w") != (extension in ("sxtw", "uxtw"))):
        raise Gap("unsupported indexed memory extension")
    base, index = read_reg(regs, base_reg), read_reg(regs, index_reg)

    def displacement(bits):
        width = reg_width(index_reg)
        # Native addition is modulo 2**64. Keep only the bounded, nonwrapping
        # cases supported by the typed address proofs.
        if (extension == "sxtw" or width == 64) and bits >= 1 << (width - 1):
            bits -= 1 << width
        return bits << shift

    if index.immediate is not None:
        lower.memory(op, f"{dest}, [{base_reg}, #{displacement(index.immediate)}]",
                     regs, lines, frame=frame, base_value=base, loop=loop)
        lower.features.add("constant-register-offset")
        return True
    if index.choice and op in ("ldr", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrsw"):
        predicate, first, second = index.choice
        paths = []
        for bits in (first, second):
            arm_regs, arm_lines = regs.copy(), []
            lower.memory(op, f"{dest}, [{base_reg}, #{displacement(bits)}]",
                         arm_regs, arm_lines, frame=frame.copy(), base_value=base, loop=loop)
            paths.append((arm_regs[reg_key(dest)], arm_lines))
        (yes, yes_lines), (no, no_lines) = paths
        if (yes.kind != no.kind or yes.width != no.width or not yes.text or not no.text
                or yes.address is not None or no.address is not None or yes.literal_slot is not None
                or no.literal_slot is not None or yes.defined_low or no.defined_low):
            raise Gap("unproven conditional indexed load")
        lower.locals += 1
        local = f"{lower.local_prefix}{lower.locals}"
        lines += [f"{lower.layout.type_name(yes.kind)} {local};", f"if ({predicate})", "{",
                  *("    " + line for line in yes_lines), f"    {local} = {yes.text};", "}", "else", "{",
                  *("    " + line for line in no_lines), f"    {local} = {no.text};", "}"]
        regs[reg_key(dest)] = Value(yes.kind, local, yes.width)
        lower.features.add("conditional-register-offset")
        return True
    if (op != "ldr" or base.kind != "literal-address" or base.address is None
            or index.max_unsigned is None or index_reg[0] != "w" or shift != size.bit_length() - 1
            or base.address % size or base.address + (index.max_unsigned + 1) * size > 1 << 64):
        return False
    image = lower.layout.elf
    read = getattr(image, "scalar_data", image.constant)
    words = [read(base.address + i * size, size) for i in range(index.max_unsigned + 1)]
    index_bits = unsigned(index, 32)
    if len(words) > 1 and len(index_bits) > 30:
        lower.locals += 1
        name = f"{lower.local_prefix}{lower.locals}"
        lines.append(f"var {name} = {index_bits};")
        index_bits = name
    if None in words:
        slots = string_slot_table(lower, base, index_bits, dest, len(words), frame) if size == 8 else None
        if slots is None:
            raise Gap("indexed table contains unproven immutable scalar data")
        regs[reg_key(dest)] = slots
        return True
    width = reg_width(dest)
    expression = select_indexed(index_bits, [integer(word, width).text for word in words])
    val = Value("uint" if width == 32 else "ulong", expression, width)
    if dest[0] in "sd":
        from .player_blocks_support import scalar_field_bitcast

        val = scalar_field_bitcast(lower, val, size, True)
    regs[reg_key(dest)] = lower.local_if_long(val, lines)
    lower.features.add("bounded-immutable-indexed-load")
    return True


_WRITEBACK = re.compile(
    r"([wxsd](?:\d+|zr)), \[(x\d+)(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]"
    r"(!|, #(-?(?:0x[0-9a-f]+|\d+)))"
)


@dataclass(frozen=True)
class RebasedAddress:
    base: Value
    offset: int


def rebase(base, offset):
    if isinstance(base.kind, RebasedAddress):
        offset += base.kind.offset
        base = base.kind.base
    return base, offset


def writeback_memory(lower, op, text, regs, lines, frame, loop):
    match = _WRITEBACK.fullmatch(text)
    if not match:
        return False
    reg, register, disp, update, post = match.groups()
    pre = update == "!"
    if pre != (disp is not None) or reg_key(reg) == reg_key(register):
        raise Gap("unproven memory writeback")
    base, offset = rebase(read_reg(regs, register), 0)
    if not (base.receiver or lower.layout.is_ref(base.kind) or isinstance(base.kind, StackAddress)):
        raise Gap("unproven memory writeback base")
    delta = int(disp if pre else post, 0)
    lower.memory(op, f"{reg}, [{register}, #{offset + (delta if pre else 0)}]",
                 regs, lines, frame=frame, loop=loop, base_value=base)
    regs[reg_key(register)] = Value(RebasedAddress(base, offset + delta), "", 64)
    lower.features.add("typed-memory-writeback")
    return True


@dataclass(frozen=True)
class IndexedStringSlot:
    addresses: tuple[int, ...]


def string_slot_table(lower, base, index, dest, count, frame):
    globals_index = lower.global_memory.index if lower.global_memory is not None else None
    if not globals_index or not dest.startswith("x"):
        return None
    slots = tuple(globals_index.pointer(base.address + 8 * i) for i in range(count))
    if any(slot not in frame.initialized for slot in slots):
        return None
    if any(globals_index.direct_slot(slot)[1] != 5 for slot in slots):
        return None
    return Value(IndexedStringSlot(slots), index, 64)


def select_string_slot(lower, op, reg, slot, offset, regs, lines):
    if op != "ldr" or not reg.startswith("x") or offset:
        raise Gap("unproven indexed string slot consumer")
    values = [lower.global_memory.slot_value(address).text for address in slot.kind.addresses]
    expression = select_indexed(slot.text, values)
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"var {name} = {expression};")
    # Unique within the method. A comparison against another literal needs
    # identity evidence for every possible slot, even when contents match.
    regs[reg_key(reg)] = Value("string", name, 64, literal_slot=-lower.locals)
    lower.features.add("bounded-relocated-string-table")


def select_indexed(index, words):
    cases = (f"({index}) == {i}u ? {word} : " for i, word in enumerate(words[:-1]))
    return "(" + "".join(cases) + words[-1] + ")"
