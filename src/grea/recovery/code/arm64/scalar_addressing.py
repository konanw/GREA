"""Lower register offsets only when their managed or immutable storage is proven."""

from dataclasses import dataclass, replace
import re

from .address_arguments import StackAddress
from .record_cursor import RecordCursor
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
    if op not in ("b.hi", "b.ls", "b.hs", "b.cs", "b.lo", "b.cc") or flags is None or len(flags) != 3:
        return
    left, right, width = flags
    if width != 32 or right.immediate is None or left.defined_low:
        return
    maximum = right.immediate - (op not in ("b.hi", "b.ls"))
    if not 0 <= maximum < 128:
        return
    regs = taken if op in ("b.ls", "b.lo", "b.cc") else fallthrough
    for key, value in regs.items():
        # CMP W may consume a fresh low-word view of LDRSW. A small
        # unsigned upper bound makes sign and zero extension identical.
        if value is left or (value.ext32 and value.width == 64 and value.kind in ("long", "ulong")
                             and key.startswith("g") and read_reg(regs, "w" + key[1:]) == left):
            bound = maximum if value.max_unsigned is None else min(value.max_unsigned, maximum)
            regs[key] = replace(value, max_unsigned=bound)


def _checked_index(value, array, **facts):
    """Keep independent checks on the same index, e.g. a two-array copy."""
    prior = value.prior_bounds
    if value.below and value.below != array:
        prior = prior | {value.below}
    return replace(value, below=array, prior_bounds=prior, **facts)


def refine_array_bound(op, flags, taken, fallthrough):
    """Record `index < array.Length` after a matching unsigned bounds check."""
    if flags is None or len(flags) != 3:
        return
    left, right, width = flags
    if width == 32 and op in ("b.eq", "b.ne") and not left.length_of and not right.length_of:
        from .array_indices import equal_words

        equal_words(left, right, taken if op == "b.eq" else fallthrough)
    if width == 64 and op in ("b.ge", "b.lt") and left.index_origin:
        from .array_indices import limit_biased_counter

        limit_biased_counter(left, right, taken if op == "b.lt" else fallthrough)
    if op in ("b.eq", "b.ne") and left.length_of and right.at_most_length == left.length_of:
        # A unit step from an in-bounds index can reach, but cannot skip,
        # Length. Only the unequal edge has a strict bound.
        unequal = fallthrough if op == "b.eq" else taken
        for key, value in unequal.items():
            if value.at_most_length == left.length_of and read_reg(unequal, ("w" if width == 32 else "x") + key[1:]) == right:
                unequal[key] = _checked_index(value, left.length_of, induced_index=op == "b.ne" or value.induced_index)
        return
    if width == 64:
        # CMP Xindex, Wlength, UXTW proves the full index fits the low
        # word on the in-bounds edge, even for a 64-bit loop counter.
        if right.length_of and right.ext32 and op in ("b.hs", "b.cs", "b.lo", "b.cc"):
            regs = fallthrough if op in ("b.hs", "b.cs") else taken
            for key, value in regs.items():
                if (isinstance(value.kind, RecordCursor) and value.kind.local
                        and left.loop_delta == (value.kind.local, 0) and right.length_of == value.kind.array):
                    regs[key] = replace(value, kind=replace(value.kind, checked=True))
                if not key.startswith("g") or value.high_unknown or value.kind not in ("int", "uint", "long", "ulong"):
                    continue
                if value is left or read_reg({key: value}, "x" + key[1:]) == left:
                    regs[key] = _checked_index(value, right.length_of, ext32=True)
        return
    if width != 32:
        return
    left, right, _ = flags
    if left.length_of and right.immediate == 1 and op == "b.lt":
        for key, value in fallthrough.items():
            if value is left or (value.length_of == left.length_of and value.width == 64):
                fallthrough[key] = replace(value, positive_length=True)
        return
    if op == "b.lt" and right.length_of and left.at_most_length == right.length_of:
        # Both words are nonnegative, so signed less-than is strict unsigned less-than.
        index, array, regs = left, right.length_of, taken
    elif right.length_of and op in ("b.hs", "b.cs", "b.lo", "b.cc"):
        index, array, regs = left, right.length_of, fallthrough if op in ("b.hs", "b.cs") else taken
    elif left.length_of and op in ("b.ls", "b.hi"):
        index, array, regs = right, left.length_of, fallthrough if op == "b.ls" else taken
    else:
        return
    # A loaded narrow scalar is a full W value. Incoming narrow
    # arguments with unspecified bits never establish such a comparison.
    kinds = ("int", "uint", "long", "ulong", "byte", "sbyte", "short", "ushort", "char", "bool")
    if index.defined_low or index.kind not in kinds:
        return
    for key, value in list(regs.items()):
        if not key.startswith("g") or value.kind not in kinds or value.defined_low:
            continue
        # A W operand of a 64-bit value is a fresh truncation view.
        try:
            view = value if value.width == 32 else read_reg({key: value}, "w" + key[1:])
        except Gap:
            continue
        # MOV W copies the compared word exactly, even if the source's X
        # high half was unspecified. Never transfer the extension proof.
        if (value is index or replace(view, high_unknown=index.high_unknown) == index
                or value.extended_word is not None and value.extended_word == unsigned(index, 32)):
            regs[key] = _checked_index(value, array, induced_index=(
                value.induced_index or bool(index.length_of) or index.kind not in ("int", "uint", "long", "ulong")))
        elif (value.word_delta is not None and value.word_delta == index.word_delta
              or value.equal_word is not None and value.equal_word == unsigned(index, 32)):
            regs[key] = _checked_index(value, array, induced_index=True)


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
    from .array_elements import ArrayData, biased_element, indexed_element

    if isinstance(base.kind, ArrayData):
        suffix = f"{extension} #{shift}" if extension else None
        return indexed_element(lower, op, dest, base, index_reg, suffix, regs, lines)
    if biased_element(lower, op, dest, base, index_reg, shift, regs, lines):
        return True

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
    maximum = regs[reg_key(index_reg)].max_unsigned  # X reads of W writes create fresh views.
    if maximum is None and index_reg.startswith("w") and index.kind == "bool" and not (index.defined_low or index.high_unknown):
        maximum = 1
    if (op != "ldr" or base.kind != "literal-address" or base.address is None
            or maximum is None or index_reg[0] == "x" and not index.ext32 or shift != size.bit_length() - 1
            or base.address % size or base.address + (maximum + 1) * size > 1 << 64):
        return False
    image = lower.layout.elf
    read = getattr(image, "scalar_data", image.constant)
    words = [read(base.address + i * size, size) for i in range(maximum + 1)]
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
    from .array_elements import ArrayElement

    base, offset = rebase(read_reg(regs, register), 0)
    if isinstance(base.kind, RecordCursor):
        if pre or offset or int(post, 0) != base.kind.stride:
            raise Gap("unproven array cursor stride")
        lower.memory(op, f"{reg}, [{register}]", regs, lines, frame=frame, loop=loop, base_value=base)
        regs[reg_key(register)] = replace(base, kind=replace(base.kind, advanced=True))
        lower.features.add("array-record-cursor")
        return True
    if not (base.receiver or lower.layout.is_ref(base.kind) or isinstance(base.kind, StackAddress)
            or pre and isinstance(base.kind, ArrayElement)
            or pre and base.kind == "static-storage" and lower.global_memory is not None):
        raise Gap("unproven memory writeback base")
    if loop and isinstance(base.kind, ArrayElement):
        base = replace(base, kind=replace(base.kind, check_store=True))
    delta = int(disp if pre else post, 0)
    lower.memory(op, f"{reg}, [{register}, #{offset + (delta if pre else 0)}]",
                 regs, lines, frame=frame, loop=loop, base_value=base)
    regs[reg_key(register)] = Value(RebasedAddress(base, offset + delta), "", 64)
    lower.features.add("typed-memory-writeback")
    return True


@dataclass(frozen=True)
class IndexedStringSlot:
    addresses: tuple[int, ...]
    empty_default: bool = False


def conditional_reference(lower, yes, no, test, frame, lines, pos, flags=None):
    """Select references without inventing a pointer value or a literal identity."""
    if lower.global_memory and lower.global_memory.checking_startup:
        selected = lower.select_static(yes, no, test, frame, lines)
        if selected is not None:
            return selected
    from .address_selection import select_address

    selected = select_address(lower, yes, no, test, lines, flags, lower.code[pos][2].split(", ")[-1])
    if selected is not None:
        return selected
    if (isinstance(yes.kind, IndexedStringSlot) and no.kind == "literal-address"
            or isinstance(no.kind, IndexedStringSlot) and yes.kind == "literal-address"):
        slots, extra = (yes, no) if isinstance(yes.kind, IndexedStringSlot) else (no, yes)
        addresses = slots.kind.addresses
        if (not slots.kind.empty_default and len(addresses) < 16
                and lower.global_memory and all(addr in frame.initialized and
                    lower.global_memory.index.direct_slot(addr)[1] == 5 for addr in (*addresses, extra.address))):
            index = f"{len(addresses)}u"
            left, right = (slots.text, index) if slots is yes else (index, slots.text)
            return Value(IndexedStringSlot((*addresses, extra.address)), f"({test} ? {left} : {right})", 64)
        raise Gap("unproven conditional string slots")
    if yes.kind == no.kind == "literal-address":
        slots = yes.address, no.address
        if lower.global_memory and lower.code[pos][2].startswith("x0, "):
            pending = lower.global_memory.selected_string(pos, slots, test, lines)
            if pending is not None:
                return pending
        if (lower.global_memory is None or not all(slot in frame.initialized for slot in slots)
                or any(lower.global_memory.index.direct_slot(slot)[1] != 5 for slot in slots)):
            raise Gap("unproven conditional string slots")
        lower.features.add("conditional-string-slot")
        return Value(IndexedStringSlot(slots), f"({test} ? 0u : 1u)", 64)
    if yes.immediate == no.immediate == 0:
        # Both full X operands are zero, including a path-local null arm.
        return integer(0, 64)
    if yes.immediate == 0 or no.immediate == 0:
        ref = no if yes.immediate == 0 else yes
        if not lower.layout.is_ref(ref.kind):
            return None
        if not ref.text:
            raise Gap("unproven conditional reference")
        left, right = ("null", ref.text) if yes.immediate == 0 else (ref.text, "null")
        kind = ref.kind
    elif yes.kind == no.kind == "string" and (yes.literal_slot is not None or no.literal_slot is not None):
        left, right, kind = yes.text, no.text, "string"
    elif (yes.text and no.text and lower.layout.is_ref(yes.kind) and lower.layout.is_ref(no.kind)
          and all(v.width == 64 and not v.high_unknown and not v.defined_low and v.literal_slot is None
                  for v in (yes, no))):
        from .loop_values import common_class

        kind = yes.kind if yes.kind == no.kind else common_class(lower.layout, yes.kind, no.kind)
        if kind is None:
            return None
        left, right = lower.convert(yes, kind), lower.convert(no, kind)
    else:
        from .loop_values import suggest_reference

        suggest_reference(lower, yes, no.kind)
        suggest_reference(lower, no, yes.kind)
        return None
    expression = f"({test} ? {left} : {right})"
    if yes.literal_slot is None and no.literal_slot is None:
        return Value(kind, expression, 64)
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"var {name} = {expression};")
    lower.features.add("conditional-string-literal")
    return Value(kind, name, 64, literal_slot=-lower.locals)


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
    if slot.kind.empty_default:
        values.append("global::System.String.Empty")
        lower.features.add("framework-string-empty")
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
