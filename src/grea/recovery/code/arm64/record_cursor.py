"""A loop-carried interior address advances by one complete record per trip."""

from dataclasses import dataclass, replace
import re

from .array_records import element_record
from .layout import Gap
from .lowering import Value, reg_key


@dataclass(frozen=True)
class RecordCursor:
    array: str
    element: object
    displacement: int
    stride: int
    local: str = ""
    checked: bool = False
    advanced: bool = False

    def address(self):
        from .array_elements import ArrayElement

        if not self.local or not self.checked or self.advanced:
            raise Gap("unproven array cursor index")
        return Value(ArrayElement(self.array, self.element, self.local), "", 64)


def cursor_seed(lower, pos, array, element, displacement):
    from .array_elements import ELEMENTS

    if pos is None or not any(i in lower.loops for i in range(pos + 1, pos + 5)):
        return None
    record = element_record(lower.layout, element)
    if record and ELEMENTS < displacement < ELEMENTS + record.size:
        return Value(RecordCursor(array.text, element, displacement, record.size), "", 64)
    return None


def bind_cursors(lower, head, carried, inputs, bindings, regs):
    pairs = {}
    for key in carried:
        value = inputs.get(key)
        if not value or not isinstance(value.kind, RecordCursor):
            continue
        op, text = lower.code[head][1:]
        match = re.match(r"(x\d+), ", text)
        if value.kind.local or op != "cmp" or not match:
            raise Gap("unproven array cursor comparison")
        index = reg_key(match[1])
        if (index not in bindings or inputs[index].immediate != 0 or bindings[index].width != 64
                or inputs[index].defined_low or inputs[index].high_unknown):
            raise Gap("unproven array cursor origin")
        local = bindings[index].text
        cursor = replace(value.kind, local=local)
        regs[index] = replace(regs[index], loop_delta=(local, 0))
        regs[key] = replace(value, kind=cursor)
        pairs[key] = index, cursor
    return pairs


def check_cursors(pairs, regs):
    for key, (index, cursor) in pairs.items():
        counter, pointer = regs.get(index), regs.get(key)
        if (not counter or counter.loop_delta != (cursor.local, 1) or not pointer
                or pointer.kind != replace(cursor, checked=True, advanced=True)):
            raise Gap("unproven array cursor step on backedge")
