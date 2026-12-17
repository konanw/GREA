"""Lower IL2CPP SZARRAY element addresses whose index is proven inside the array."""

from dataclasses import dataclass, replace
import re

from .array_records import element_record, record_element
from .components import projected_type_definitions
from .layout import ByReference, Gap, ReferenceVector, VECTOR_TYPES, WIDTH
from .lowering import Value, read_reg, reg_key, storage_width, unsigned

ELEMENTS = 0x20  # Il2CppArray header, bounds pointer and max_length on ARM64.
_SHIFT = re.compile(r"(lsl|sxtw|uxtw)(?: #(\d+))?")


@dataclass(frozen=True)
class ArrayElement:
    array: str
    element: object
    index: str
    check_store: bool = False
    store_pair: tuple[int, str, str] | None = None


@dataclass(frozen=True)
class ArrayData:
    """`array + 0x20`, the first element of a proven-live SZARRAY."""
    array: Value
    element: object


@dataclass(frozen=True)
class PendingElement:
    """No access rights until the original index and array have both been checked."""
    array: Value
    register: str
    index: Value
    extension: str

    def resolve(self, lower, regs):
        array = self.array
        if not array.nonnull and not any(v.nonnull and (v.kind, v.text) == (array.kind, array.text)
                                         for v in regs.values()):
            raise Gap("unproven non-null deferred array")
        now = read_reg(regs, self.register)
        if now != replace(self.index, below=now.below, prior_bounds=now.prior_bounds,
                          ext32=now.ext32, induced_index=now.induced_index):
            raise Gap("changed deferred array index")
        slot = proven_index(lower, array, vector_element(array.kind), self.register, self.extension, regs)
        if not slot:
            raise Gap("unproven deferred array index")
        lower.features.add("deferred-array-address")
        return Value(replace(slot, check_store=not exact_vector(array)), "", 64)


def vector_element(kind):
    """Element kind of a one-dimensional SZARRAY projection, either spelling."""
    if isinstance(kind, ReferenceVector) and kind.rank == 1:
        return kind.element
    if isinstance(kind, str) and kind in VECTOR_TYPES:
        return kind[:-2]
    return None


def element_width(layout, element):
    if layout.is_ref(element):
        return 8
    record = element_record(layout, element)
    return record.size if record else WIDTH.get(layout.scalar(element))


def live_array(regs, register):
    array = regs.get("g" + register[1:]) if re.fullmatch(r"x\d+", register) else None
    element = vector_element(getattr(array, "kind", None))
    if element is None or not array.text or not (array.nonnull or array.receiver):
        return None, None
    return array, element


def exact_vector(array):
    return array.vector_length is not None or array.exact_vector == array.kind


def length_tail(op, args, regs, a, b, width):
    """Track Length - k as a word or in the high word of an otherwise zero X."""
    if width == 64 and op == "add":
        for high, delta in ((a, b), (b, a)):
            if (high.length_tail and high.length_tail[1:] == (0, 32)
                    and delta.immediate and not (delta.immediate & 0xffffffff)):
                return high.length_tail[0], ((1 << 64) - delta.immediate) >> 32, 32
    if (width == 64 and op == "asr" and a.length_tail and a.length_tail[2] == 32
            and b.immediate in (29, 30, 31, 32)):
        return *a.length_tail[:2], 32 - b.immediate
    if op == "sub" and width == 32 and a.length_of and b.immediate:
        return a.length_of, b.immediate, 0
    if (op == "add" and width == 64 and len(args) == 4 and args[2].startswith("x")
            and args[3] in ("lsl #32", "lsl #0x20") and a.immediate and not (a.immediate & 0xffffffff)):
        length = regs.get(reg_key(args[2]))
        if length and length.length_of:
            return length.length_of, ((1 << 64) - a.immediate) >> 32, 32
    return None


def proven_index(lower, array, element, register, extension_text, regs):
    """Resolve a checked index with the correct scale and extension."""
    width = element_width(lower.layout, element)
    if not width or width & (width - 1) or not re.fullmatch(r"[wx]\d+", register):
        return None
    raw = regs.get(reg_key(register))
    if raw and raw.length_tail:
        source, distance, packed = raw.length_tail
        # ASR by 32-log2(stride) extracts (Length-k)*stride without
        # losing bits once the same array's length is known to be >= k.
        scale = width.bit_length() - 1
        minimum = array.minimum_length if array.vector_length is None else array.vector_length
        if raw.width == 64 and packed == scale:
            exact = register.startswith("x") and extension_text is None
        elif packed == 32:
            exact = raw.width == 64 and register.startswith("x") and extension_text == f"asr #{32 - scale}"
        else:
            suffix = f" #{scale}" if scale else ""
            exact = (raw.width == 32 and register.startswith("w")
                     and extension_text in ("sxtw" + suffix, "uxtw" + suffix))
        if exact and source == array.text and 0 < distance <= minimum:
            lower.features.add("checked-array-tail")
            return ArrayElement(array.text, element, f"({array.text}).Length - {distance}",
                                check_store=not exact_vector(array), store_pair=array.store_pair)
    shift, extension = 0, None
    if extension_text:
        match = _SHIFT.fullmatch(extension_text)
        if not match:
            return None
        extension, shift = match[1], int(match[2] or "0")
    if shift != width.bit_length() - 1 or (register[0] == "w") != (extension in ("sxtw", "uxtw")):
        return None
    return checked_element(lower, array, element, register, regs)


def checked_element(lower, array, element, register, regs):
    index = read_reg(regs, register)
    if (index.immediate is not None and index.immediate < array.minimum_length
            and index.immediate < 1 << 31):
        return ArrayElement(array.text, element, unsigned(index, 32), check_store=not exact_vector(array))
    previous = index.below != array.text
    if previous and array.text not in index.prior_bounds:
        return None
    # The check compares 32 bits. The address uses the extension of those
    # bits only when the 64-bit register provably is that extension.
    if register[0] == "x" and not (index.ext32 or index.immediate is not None and index.immediate < 1 << 31):
        # SXTW(INT_MIN) - 1 is the sole negative result whose low word
        # looks nonnegative. That word is INT_MAX, never strictly below Length.
        if not index.index_origin or index.index_origin[1] != 1:
            return None
        lower.features.add("checked-predecessor-index")
    # Induction proves bounds, not the runtime element type of a covariant array.
    if previous:
        lower.features.add("multiple-array-bounds")
    return ArrayElement(array.text, element, unsigned(index, 32),
                        check_store=(array.store_pair is not None or previous or index.induced_index
                                     or "loop-data-length" in lower.features or "paired-array-length" in lower.features
                                     or index.index_origin is not None)
                        and not exact_vector(array), store_pair=array.store_pair)


def multiplied_element(lower, args, regs):
    """MADD uses full X operands, one exactly the registered record stride."""
    if len(args) != 4 or not all(re.fullmatch(r"x\d+", arg) for arg in args):
        return None
    from .matrix_elements import linear_index

    _, a, b, base = args
    if index := linear_index(a, b, base, regs):
        return index
    array, element = live_array(regs, base)
    if array is None or not (record := element_record(lower.layout, element)):
        return None
    for scale, index in ((a, b), (b, a)):
        if read_reg(regs, scale).immediate == record.size:
            slot = checked_element(lower, array, element, index, regs)
            if slot:
                lower.features.add("array-record-madd")
                return Value(slot, "", 64)
    raise Gap("unproven array record stride or index")


def element_address(lower, args, regs, pos=None):
    """`add xD, xArray, xIndex, lsl #log2(width)` or `add xD, xArray, #0x20`."""
    if len(args) not in (3, 4) or not args[0].startswith("x"):
        return None
    from .matrix_elements import matrix, matrix_address

    base = regs.get(reg_key(args[1])) if args[1].startswith("x") else None
    if base and matrix(base.kind) and len(args) == 4:
        return matrix_address(base, args[2], args[3], regs)
    if len(args) == 3 and args[2] in ("#0x20", "#32") and args[1].startswith("x"):
        if base and isinstance(base.kind, (ArrayElement, PendingElement)):
            from .scalar_addressing import RebasedAddress

            lower.features.add("split-array-element-address")
            return Value(RebasedAddress(base, ELEMENTS), "", 64)
        if base and base.text and (element := vector_element(base.kind)) is not None:
            # Computing the bias observes no storage. Require the null check
            # on this exact snapshot at the eventual indexed access.
            lower.features.add("array-element-address")
            return Value(ArrayData(base, element), "", 64)
    if base and isinstance(base.kind, ArrayData) and re.fullmatch(r"[wx]\d+", args[2]):
        from .scalar_addressing import RebasedAddress

        data = base.kind
        if data.array.nonnull:
            slot = proven_index(lower, data.array, data.element, args[2], args[3] if len(args) == 4 else None, regs)
            if slot:
                lower.features.add("split-array-element-address")
                return Value(RebasedAddress(Value(slot, "", 64), ELEMENTS), "", 64)
    if (base and base.text and vector_element(base.kind) is not None and len(args) == 4 and pos is not None
            and re.fullmatch(r"[wx]\d+", args[2]) and _SHIFT.fullmatch(args[3])
            and any((op, text) == ("add", f"{args[0]}, {args[0]}, #0x20")
                    for _, op, text in lower.code[pos + 1:pos + 4])):
        # The ADD itself has no observable memory effect. Keep the exact
        # snapshots across a split header add and recheck at the actual use.
        value = read_reg(regs, args[2])
        if (not value.defined_low and value.kind in ("int", "uint", "long", "ulong")
                and (not base.nonnull or not value.below and not value.prior_bounds)):
            return Value(PendingElement(base, args[2], value, args[3]), "", 64)
    array, element = live_array(regs, args[1])
    if array is None:
        return None
    if len(args) == 3 and args[2].startswith("#"):
        from .scalar_addressing import RebasedAddress

        displacement = int(args[2][1:], 0)
        width = element_width(lower.layout, element)
        bound = array.minimum_length if array.vector_length is None else array.vector_length
        if (width and displacement >= ELEMENTS and not (displacement - ELEMENTS) % width
                and displacement < ELEMENTS + bound * width):
            # Keep the snapshot for constant_element to validate the final access.
            lower.features.add("constant-array-address")
            return Value(RebasedAddress(array, displacement), "", 64)
        from .record_cursor import cursor_seed

        return cursor_seed(lower, pos, array, element, displacement)
    if len(args) == 3 and re.fullmatch(r"x\d+", args[2]):
        offset = regs.get(reg_key(args[2]))
        if offset and offset.array_offset:
            from .scalar_addressing import RebasedAddress

            local, stride, bias = offset.array_offset
            for index in regs.values():
                if (index.text == local and index.width == 64 and index.ext32 and index.below == array.text
                        and index.loop_delta == (local, 0) and element_width(lower.layout, element) == stride):
                    slot = ArrayElement(array.text, element, unsigned(index, 32), check_store=not exact_vector(array))
                    lower.features.add("array-offset-induction")
                    address = Value(slot, "", 64)
                    return Value(RebasedAddress(address, bias), "", 64) if bias else address
        if offset and element in ("byte", "sbyte", "bool"):
            from .scalar_addressing import RebasedAddress

            if slot := biased_slot(lower, array, element, args[2], 0, regs):
                return Value(RebasedAddress(Value(slot, "", 64), ELEMENTS), "", 64)
    index = proven_index(lower, array, element, args[2], args[3] if len(args) == 4 else None, regs)
    if index is None:
        return None
    lower.features.add("array-element-address")
    return Value(index, "", 64)


def constant_data_element(lower, op, reg, data, offset, regs, lines):
    if offset >= 0:
        for array in (data.array, *regs.values()):
            if (array.nonnull and array.text == data.array.text and array.kind == data.array.kind
                    and (array.minimum_length or array.vector_length is not None)
                    and constant_element(lower, op, reg, array, ELEMENTS + offset, regs, lines)):
                return
    raise Gap("unproven constant array element index")


def indexed_element(lower, op, dest, base, index_reg, extension_text, regs, lines):
    """`[xData, xIndex, lsl #log2(width)]` where xData is `array + 0x20`."""
    data = base.kind
    if not (data.array.nonnull or data.array.receiver or any(
            v.nonnull and (v.kind, v.text) == (data.array.kind, data.array.text) for v in regs.values())):
        raise Gap("unproven non-null array data base")
    index = proven_index(lower, data.array, data.element, index_reg, extension_text, regs)
    if index is None:
        raise Gap("unproven array element index")
    address = Value(index, "", 64)
    return element_access(lower, op, dest, address, ELEMENTS, regs, lines)


def check_reference_store(layout, element):
    """A sealed reference element admits no more specific runtime array type."""
    if not layout.is_ref(element) or element == "string":
        return
    if isinstance(element, int) and layout.types[element]["flags"] & 0x120 == 0x100:
        return
    raise Gap("unproven covariant array store")


def biased_element(lower, op, dest, base, index_reg, shift, regs, lines):
    """Match [array, counter, lsl #s] to a checked counter - (32 >> s)."""
    element = vector_element(base.kind)
    if (element is None or not base.text or not base.nonnull or not index_reg.startswith("x")
            or index_reg == "xzr" or element_width(lower.layout, element) != 1 << shift
            or storage_width(op, dest) != 1 << shift):
        return False
    slot = biased_slot(lower, base, element, index_reg, shift, regs)
    return slot is not None and element_access(lower, op, dest, Value(slot, "", 64), ELEMENTS, regs, lines)


def biased_slot(lower, base, element, index_reg, shift, regs):
    counter = regs[reg_key(index_reg)]
    for checked in regs.values():
        if checked.index_origin is None or (checked.below != base.text and base.text not in checked.prior_bounds):
            continue
        source, bias = checked.index_origin
        if bias << shift != ELEMENTS or replace(counter, counter_max=source.counter_max) != source:
            continue
        # The source extends a W word. A wrapped subtraction would have a
        # low word above INT_MAX, excluded by the unsigned Length check.
        # A signed extension would not suffice: 0x80000000 - bias can
        # pass the W check even when X denotes a negative address delta.
        if counter.width == 64 and counter.counter_max is None:
            return None
        if counter.width == 32 and counter.high_unknown:
            return None
        if counter.width == 64:
            regs[reg_key(index_reg)] = replace(counter, counter_max=(1 << 31) - 2 + bias)
        slot = ArrayElement(base.text, element, unsigned(checked, 32),
                            check_store=not exact_vector(base), store_pair=base.store_pair)
        lower.features.add("checked-array-header-bias")
        return slot
    return None


def array_lvalue(lower, base, offset):
    """Resolve an exact non-covariant slot at the point of a managed use."""
    from .lowering import ManagedAddress

    if isinstance(base.kind, ArrayElement):
        if offset != ELEMENTS:
            raise Gap("misaligned array element address")
        slot = base.kind
    else:
        element = vector_element(base.kind)
        if element is None:
            return None
        width = element_width(lower.layout, element)
        if not width or not base.nonnull or not base.text or offset < ELEMENTS:
            raise Gap("unproven array element address")
        index, interior = divmod(offset - ELEMENTS, width)
        bound = base.minimum_length if base.vector_length is None else base.vector_length
        if interior or index >= bound:
            raise Gap("unproven constant array element index")
        slot = ArrayElement(base.text, element, f"{index}u")
    if lower.layout.is_ref(slot.element) or slot.element in ("nint", "nuint"):
        raise Gap("unproven array element argument type")
    lower.types.update(projected_type_definitions(slot.element))
    lower.features.add("array-element-byref")
    return Value(ManagedAddress(slot.element, "ref"), f"{slot.array}[(int)({slot.index})]", 64)


def element_argument(value, kind):
    """Only a whole, non-covariant scalar element is an exact managed lvalue."""
    from .scalar_addressing import RebasedAddress

    address = value.kind
    if not (isinstance(kind, ByReference) and isinstance(address, RebasedAddress)
            and address.offset == ELEMENTS and isinstance(address.base.kind, ArrayElement)):
        return None
    slot = address.base.kind
    if slot.element == kind.element and slot.element not in WIDTH:
        return None  # Require address_argument and a checked, non-reference array_lvalue.
    if (slot.element != kind.element or slot.element not in WIDTH
            or slot.element in ("object", "nint", "nuint")):
        raise Gap("unproven array element argument type")
    # System.String is sealed. A string[] cannot have a narrower element type.
    return f"{kind.direction} {slot.array}[(int)({slot.index})]"


def matching_indices(code, head, latch, carried, regs):
    """A checked W and a separate extended X can denote the same loop index."""
    pairs = {}
    compared = {reg_key(text.split(", ")[0]) for _, op, text in code[head:latch]
                if op == "cmp" and text.startswith("w")}
    for _, op, text in code[head:latch]:
        if op != "sxtw" or not re.fullmatch(r"x\d+, w\d+", text):
            continue
        x, w = map(reg_key, text.split(", "))
        if x not in carried or w not in carried or w not in compared:
            continue
        a, b = regs.get(x), regs.get(w)
        if (a and b and a.width == 64 and b.width == 32 and a.immediate == b.immediate == 0
                and not a.high_unknown and not a.defined_low and not b.defined_low):
            pairs[x] = w
    return pairs


def check_matching_indices(pairs, regs):
    for x, w in pairs.items():
        wide, word = regs.get(x), regs.get(w)
        if (not wide or not word or wide.width != 64 or word.width != 32 or not wide.ext32
                or wide.extended_word != unsigned(word, 32)):
            raise Gap("unproven paired array index on backedge")


def guarded_data_read(code, head, latch, register, value, regs):
    """Candidate for a reloaded X length. The normal latch check must prove it."""
    if latch - head < 3 or code[head][1] != "cmp" or code[head + 1][1] not in ("b.hs", "b.cs"):
        return False
    cmp = re.fullmatch(rf"w(\d+), w{register[1:]}", code[head][2])
    _, op, text = code[head + 2]
    if not cmp or op != "ldr":
        return False
    load = re.fullmatch(rf"[wxsd]\d+, \[(x\d+), x{cmp[1]}(?:, lsl #\d+)?\]", text)
    data = regs.get(reg_key(load[1])) if load else None
    return bool(data and isinstance(data.kind, ArrayData) and data.kind.array.text == value.length_of)


def successor_pairs(code, head, latch, carried, regs):
    """Candidate X index and W successor. Every actual backedge must reprove the pair."""
    body = code[head:latch]
    pairs = {}
    decremented = {args.split(", ")[1] for _, op, args in body
                   if op == "sub" and re.fullmatch(r"w\d+, w\d+, #1", args)}
    for _, op, text in body:
        if op != "sxtw" or not re.fullmatch(r"x\d+, w\d+", text):
            continue
        x, w = text.split(", ")
        index, successor = reg_key(x), reg_key(w)
        if index not in carried or successor not in carried:
            continue
        first, second = regs.get(index), regs.get(successor)
        if (first and second and first.width == 64 and first.immediate == 0
                and second.width == 32 and second.immediate == 1
                and w in decremented):
            pairs[index] = successor
    return pairs


def check_successors(pairs, regs):
    for index, successor in pairs.items():
        x, w = regs.get(index), regs.get(successor)
        if not x or not w or not x.extended_word or w.word_delta != (x.extended_word, 1):
            raise Gap("unproven array index successor on backedge")


def unequal_latch_bound(code, head, latch, register, initial, regs):
    """Seed i < Length at zero. The unequal backedge must independently prove it."""
    if code[latch][1] != "b.ne" or initial.width != 32 or initial.immediate != 0:
        return None
    for _, op, text in reversed(code[head:latch]):
        if op == "cmp":
            match = re.fullmatch(rf"w(\d+), w{register[1:]}", text)
            length = regs.get("g" + match[1]) if match else None
            return length.length_of if length and length.positive_length else None
    return None


def paired_offsets(code, head, latch, carried, regs):
    """Propose synchronized X counters. The lowered edges must prove the steps."""
    candidates = {key for key in carried if key.startswith("g") and (v := regs.get(key))
                  and v.immediate in (0, ELEMENTS) and not v.high_unknown and not v.defined_low}
    if len(candidates) < 2:
        return {}
    steps, used = {}, set()
    for _, op, text in code[head:latch]:
        if op not in ("add", "sub"):
            continue
        match = re.fullmatch(r"(x\d+), \1, #(0x[0-9a-f]+|\d+)", text)
        if match:
            steps[reg_key(match[1])] = int(match[2], 0) * (1 if op == "add" else -1)
        elif op == "add" and (match := re.fullmatch(r"x\d+, x\d+, (x\d+)", text)):
            used.add(reg_key(match[1]))
    indices = [k for k in candidates if regs[k].immediate == 0 and regs[k].width == 64
               and abs(steps.get(k, 0)) == 1]
    if len(indices) != 1:
        return {}
    index = indices[0]
    return {k: (index, steps[k] * steps[index], regs[k].immediate) for k in candidates & used - {index}
            if k in steps and steps[k] * steps[index] > 0}


def check_offsets(offsets, bindings, regs):
    """Verify the affine relation on every backedge, including early continues."""
    for key, (index, stride, _) in offsets.items():
        a, b = regs.get(index), regs.get(key)
        if (not a or not b or not a.loop_delta or a.loop_delta[0] != bindings[index].text
                or b.loop_delta != (bindings[key].text, a.loop_delta[1] * stride)):
            raise Gap("unproven array offset on backedge")


def biased_counter(code, head, latch, register, initial, *, widen=False):
    """Select a W initializer for X induction. The actual latch must prove the bound."""
    if (initial.width != 32 or initial.high_unknown or initial.immediate is None
            or not widen and initial.immediate not in (4, 8, 16, 32)):
        return False
    reg = "x" + register[1:]
    return (any(op == "sub" and args.split(", ")[1:2] == [reg] for _, op, args in code[head:latch])
            and any((op, args) == ("add", f"{reg}, {reg}, #1") for _, op, args in code[head:latch]))


def equality_limit(code, head, latch, register, initial, regs):
    """Zero starts at most Length. Equality must exit before the first access."""
    if (initial.immediate != 0 or initial.width not in (32, 64) or latch - head < 3
            or code[head][1] != "cmp"):
        return None
    if (latch - head >= 5 and code[head + 1][1] == "b.ge" and code[head + 2][1] == "cmp"):
        head += 2  # a separate signed early exit can precede equality
    if code[head + 1][1] != "b.eq":
        return None
    match = re.fullmatch(rf"(?P<bank>[wx])(\d+), (?P=bank){register[1:]}", code[head][2])
    if match and (initial.width == 64 or match["bank"] == "w"):
        length = regs.get("g" + match[2])
        if length is not None:
            return length.length_of
    return None


def element_access(lower, op, reg, address, offset, regs, lines):
    element = address.kind
    if op.startswith("st") and element.check_store and lower.layout.is_ref(element.element):
        value = read_reg(regs, reg)
        if (value.immediate != 0 and not value.known_null
                and (not element.store_pair or value.store_pair != element.store_pair
                     or element.store_pair[1:] != (element.array, value.text))):
            from .list_storage import list_vector

            snapshot = getattr(lower, "list_snapshots", {}).get(element.array)
            if snapshot and snapshot[1] == ReferenceVector(element.element) and list_vector(lower, *snapshot):
                lower.features.add("list-backing-vector")
            else:
                check_reference_store(lower.layout, element.element)
    lower.types.update(projected_type_definitions(element.element))
    if not record_element(lower, op, reg, element, offset - ELEMENTS, regs, lines):
        if offset != ELEMENTS:
            return False
        lower.access_storage(op, reg, element.element, f"{element.array}[(int)({element.index})]", regs, lines)
    lower.features.add("array-element-write" if op.startswith("st") else "array-element-read")
    return True


def refine_constant_bound(op, args, flags, taken, fallthrough):
    """Carry a checked minimum length only to aliases of the tested SZARRAY snapshot."""
    if op in ("cbz", "cbnz") and args[0].startswith("w"):
        length = read_reg(fallthrough, args[0])
        if not length.length_of:
            return
        regs, minimum = (fallthrough if op == "cbz" else taken), 1
    elif flags and len(flags) == 3 and flags[2] == 32:
        length, limit, _ = flags
        if not length.length_of or limit.immediate is None:
            return
        if op in ("b.lt", "b.ge", "b.le", "b.gt") and limit.immediate < 1 << 31:
            # SZARRAY lengths are nonnegative signed words.
            regs = fallthrough if op in ("b.lt", "b.le") else taken
            minimum = limit.immediate + (op in ("b.le", "b.gt"))
        elif op in ("b.ls", "b.hi"):
            regs, minimum = (fallthrough if op == "b.ls" else taken), limit.immediate + 1
        elif op in ("b.lo", "b.cc", "b.hs", "b.cs"):
            regs, minimum = (fallthrough if op in ("b.lo", "b.cc") else taken), limit.immediate
        elif op in ("b.eq", "b.ne"):
            # After excluding exactly the current lower bound, the minimum
            # rises by one. Excluding an arbitrary other length proves less.
            regs, minimum = (fallthrough if op == "b.eq" else taken), limit.immediate + 1
        else:
            return
    else:
        return
    for key, value in regs.items():
        if value.text != length.length_of or not value.nonnull or vector_element(value.kind) is None:
            continue
        if op in ("b.eq", "b.ne") and minimum > value.minimum_length + 1:
            # A later check may exclude shorter lengths in reverse order.
            regs[key] = replace(value, excluded_length=minimum - 1)
        elif minimum > value.minimum_length:
            regs[key] = replace(value, minimum_length=minimum + (minimum == value.excluded_length))


@dataclass(frozen=True)
class ByteElement:
    offset: int
    kind: str
    size: int = 1

    def access(self, base):
        return f"{base}[{self.offset}]"


def constant_element(lower, op, reg, array, offset, regs, lines):
    """Constant slot within a known allocation or a path-specific length bound."""
    element = vector_element(array.kind)
    if element is None or not array.text or offset < ELEMENTS:
        return False
    if array.vector_length is None and not array.minimum_length:
        return False
    width = element_width(lower.layout, element)
    if width is None:
        return False
    index, interior = divmod(offset - ELEMENTS, width)
    if interior and not element_record(lower.layout, element):
        return False
    if array.vector_length is None:
        if index >= array.minimum_length:
            raise Gap("unproven constant array element index")
        if op.startswith("st") and not exact_vector(array) and not array.store_pair:
            check_reference_store(lower.layout, element)
        lower.features.add("checked-constant-array-index")
    elif index >= array.vector_length:
        raise Gap("array element access outside its allocated length")
    if element in ("byte", "bool") and reg[0] in "wxsd" and op in ("ldr", "ldur", "ldrh", "str", "stur", "strh"):
        from .player_aggregates import transfer_record_words

        size = storage_width(op, reg)
        bound = array.minimum_length if array.vector_length is None else array.vector_length
        if index + size > bound:
            raise Gap("unproven constant array element index")
        leaves = [ByteElement(i, element) for i in range(index, index + size)]
        transfer_record_words(lower, op, reg, array.text, index, size, leaves, regs, lines)
        lower.features.update(("packed-array-elements", "array-element-write" if op.startswith("st") else "array-element-read"))
        return True
    address = Value(ArrayElement(array.text, element, f"{index}u", check_store=not exact_vector(array),
                                 store_pair=array.store_pair), "", 64)
    return element_access(lower, op, reg, address, ELEMENTS + interior, regs, lines)


def counted_array_bound(code, head, latch, regs, register, initial):
    """Induct on a zero-based X counter with a signed W length test at the latch."""
    if initial.width != 64 or initial.immediate != 0 or latch - head < 3 or code[latch][1] != "b.lt":
        return None
    number = register[1:]
    # The actual signed edge must prove that the very same incremented
    # value is at most Length. Intervening instructions may overwrite NZCV.
    for _, op, args in reversed(code[head:latch]):
        if op == "cmp":
            match = re.fullmatch(rf"w{number}, w(\d+)", args)
            length = regs.get("g" + match[1]) if match else None
            if (length and length.positive_length and length.length_of
                    and any((ins, text) == ("add", f"x{number}, x{number}, #1")
                            for _, ins, text in code[head:latch])):
                return length.length_of
            break
    return None
