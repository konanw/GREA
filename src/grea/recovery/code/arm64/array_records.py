"""Typed SZARRAY record strides and interior accesses."""

from .closed_values import byref_like, closed_value
from .layout import Gap
from .lowering import ManagedAddress, Value, storage_width
from .player_aggregates import record_storage, use_record


def element_record(layout, element):
    if not (closed_value(layout, element) or isinstance(element, int) and layout.bits[element] & 3 == 1):
        return None
    if byref_like(layout, element):
        raise Gap("stack-only array element")
    if isinstance(element, int):
        try:
            if layout.payload(element):
                return None  # Preserve the existing scalar wrapper projection.
        except Gap:
            pass
    record = layout.value_record(element)
    if not record.register_layout:
        raise Gap("unproven array record alignment")
    return record


def record_element(lower, op, reg, slot, offset, regs, lines):
    record = element_record(lower.layout, slot.element)
    if record is None:
        return False
    width = 16 if reg.startswith("q") else storage_width(op, reg)
    if not 0 <= offset <= record.size - width:
        raise Gap("array record access crosses element boundary")
    # A managed alias, never a value copy: stores must reach the original
    # element. Each instruction consumes the address at its own native PC.
    lower.locals += 1
    name = f"{lower.local_prefix}{lower.locals}"
    lines.append(f"ref var {name} = ref {slot.array}[(int)({slot.index})];")
    use_record(lower, record)
    receiver = Value(ManagedAddress(slot.element, "ref"), name, 64)
    record_storage(lower, op, reg, receiver, offset, regs, lines, set())
    lower.features.add("array-record-element")
    return True
