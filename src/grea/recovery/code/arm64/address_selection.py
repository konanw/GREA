"""Preserve managed lvalues and immutable slot identities across CSEL."""

from dataclasses import dataclass
import re

from .layout import Gap
from .lowering import ManagedAddress, Value, read_reg, reg_key, unsigned


@dataclass(frozen=True)
class StringTableAddress:
    base: Value
    index: Value
    count: int | None = None
    empty: Value | None = None


def table_address(args, regs):
    """Defer any read until the table index and the selected arm are proven."""
    if len(args) not in (3, 4) or not all(re.fullmatch(r"x\d+", arg) for arg in args[:2]):
        return None
    base = regs.get(reg_key(args[1]))
    if not base:
        return None
    if (len(args) == 4 and args[3] in ("sxtw #3", "uxtw #3") and re.fullmatch(r"w\d+", args[2])
            and base.kind == "literal-address" and base.address is not None and not base.address % 8):
        index = read_reg(regs, args[2])
        if index.kind in ("int", "uint") and not index.defined_low:
            return Value(StringTableAddress(base, index), "", 64)
    if len(args) == 3 and args[2] in ("#0xb8", "#184") and base.kind == "framework-string-class":
        from .scalar_addressing import RebasedAddress

        return Value(RebasedAddress(base, 0xb8), "", 64)
    return None


def select_address(lower, yes, no, test, lines, flags, condition):
    from .scalar_addressing import RebasedAddress

    if isinstance(yes.kind, StringTableAddress) and isinstance(no.kind, RebasedAddress):
        table = yes.kind
        if (table.count is not None or no.kind.base.kind != "framework-string-class" or no.kind.offset != 0xb8
                or condition not in ("lo", "cc") or not flags or len(flags) != 3 or flags[2] != 32
                or flags[0] != table.index or flags[1].immediate is None or not 1 <= flags[1].immediate <= 128):
            raise Gap("unproven conditional string table index")
        return Value(StringTableAddress(table.base, table.index, flags[1].immediate, no.kind.base), "", 64)

    if not all(isinstance(v.kind, (ManagedAddress, RebasedAddress)) for v in (yes, no)):
        return None
    from .address_arguments import field_address

    def lvalue(value):
        address = value.kind
        if isinstance(address, RebasedAddress):
            return field_address(lower, address.base, address.offset)
        return value

    yes, no = lvalue(yes), lvalue(no)
    if yes.kind.mode != "ref" or no.kind.mode != "ref" or yes.kind.element != no.kind.element:
        raise Gap("incompatible conditional managed addresses")
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"ref var {name} = ref ({test} ? ref {yes.text} : ref {no.text});")
    lower.features.add("conditional-managed-address")
    # Neither containing object is now known. Keep only the exact referent.
    return Value(ManagedAddress(yes.kind.element, "ref"), name, 64)


def read_table_address(lower, table, op, reg, offset, frame):
    from .scalar_addressing import string_slot_table

    count = table.count
    if count is None and table.index.max_unsigned is not None:
        count = table.index.max_unsigned + 1
    if (op != "ldr" or not reg.startswith("x") or offset or count is None
            or table.base.address + 8 * count > 1 << 64):
        raise Gap("unproven bounded string table load")
    slots = string_slot_table(lower, table.base, unsigned(table.index, 32), reg, count, frame)
    if not slots:
        raise Gap("unproven relocated string table entries")
    if table.empty is not None:
        if table.empty.literal_slot not in frame.initialized:
            raise Gap("unpublished empty string class")
        # The second LDR reads either a published literal or String.Empty.
        # The class operand has already passed empty_string_field().
        from .scalar_addressing import IndexedStringSlot

        slots = Value(IndexedStringSlot(slots.kind.addresses, empty_default=True), slots.text, 64)
    return slots
