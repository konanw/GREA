"""Lower an unsigned bounded index into a read-only AArch64 jump table."""

from dataclasses import dataclass, replace
import re

from .layout import Gap
from .scalar_control_flow import cannot_reenter
from .lowering import Value, read_reg, reg_key, unsigned


@dataclass(frozen=True)
class TableIndex:
    selector: Value
    width: int
    maximum: int


@dataclass(frozen=True)
class TableDelta:
    index: TableIndex
    entries: tuple
    entry_width: int


@dataclass(frozen=True)
class TableBranch:
    base: int
    delta: TableDelta


def upper_bound(flags):
    if flags is not None and len(flags) == 3:
        selector, constant, width = flags
        if (selector.kind in ("byte", "sbyte", "short", "ushort", "char", "int", "uint", "long", "ulong") and not selector.defined_low
                and constant.immediate is not None and 0 <= constant.immediate <= 511):
            return TableIndex(replace(selector, high_unknown=False, max_unsigned=None, word_max=None), width, constant.immediate)
    return None


def masked_index(args, bound):
    """Canonicalize an X mask that depends only on W, preserving zero extension."""
    if (bound.width == 32 and len(args) == 3 and args[0].startswith("x")
            and args[1].startswith("x") and args[2].startswith("#")):
        mask = int(args[2][1:], 0)
        words = ["w" + name[1:] for name in args[:2]]
        if mask == 0xffffffff:
            return "mov", words
        if 0 < mask < 0xffffffff:
            return "and", [*words, args[2]]
    return "and", args


def load_delta(elf, op, text, regs, bound):
    if bound is None or op not in ("ldrb", "ldrh"):
        return False
    match = re.fullmatch(r"(w\d+), \[(x\d+), ([wx]\d+)(?:, (uxtw(?: #1)?|lsl #1))?\]", text)
    if match is None:
        return False
    dest, base, index, extension = match.groups()
    entry_width = 1 if op == "ldrb" else 2
    if index.startswith("w"):
        if extension != ("uxtw" if entry_width == 1 else "uxtw #1"):
            return False
    elif extension != (None if entry_width == 1 else "lsl #1"):
        return False
    table = read_reg(regs, base)
    if table.kind != "literal-address" or table.address is None:
        return False
    if index.startswith("x") and bound.width == 32:
        original = regs.get(reg_key(index))
        if original is None or original.width != 32 or original.high_unknown:
            raise Gap("jump table index upper bits are unproven")
        index = "w" + index[1:]
    if (bound.width != (32 if index.startswith("w") else 64)
            or replace(read_reg(regs, index), high_unknown=False, max_unsigned=None, word_max=None) != bound.selector):
        raise Gap("jump table index differs from the bounded value")
    entries = tuple(elf.scalar_data(table.address + i * entry_width, entry_width)
                    for i in range(bound.maximum + 1))
    if None in entries:
        raise Gap("jump table includes non-immutable data")
    regs[reg_key(dest)] = Value(TableDelta(bound, entries, entry_width), "", 32)
    return True


def add_delta(op, args, regs):
    if op != "add" or len(args) != 4 or args[3] not in ("lsl #2", "sxtw #2", "uxtw #2"):
        return False
    dest, base, offset, extend = args
    delta = regs.get(reg_key(offset))
    if delta is None or not isinstance(delta.kind, TableDelta):
        return False
    target = read_reg(regs, base)
    if (not dest.startswith("x") or not base.startswith("x") or target.kind != "literal-address"
            or target.address is None or offset[0] != ("x" if extend.startswith("lsl") else "w")):
        raise Gap("unproven relative jump table base")
    regs[reg_key(dest)] = Value(TableBranch(target.address, delta.kind), "", 64)
    return True


def emit_switch(lowerer, pos, register, regs, flags, depth, frame, *, scope=None):
    value = regs.get(reg_key(register))
    if value is None or not isinstance(value.kind, TableBranch) or not register.startswith("x"):
        return None
    branch = value.kind
    delta = branch.delta
    cases = {}
    for index, entry in enumerate(delta.entries):
        destination = lowerer.pc.get(branch.base + 4 * entry)
        if scope is not None and (destination is None or not pos < destination <= scope.latch
                                  or any(pos < head <= destination for head in lowerer.loops)):
            raise Gap("jump table does not target a forward instruction")
        if destination is None or (destination <= pos and not cannot_reenter(
                lowerer.code, lowerer.pc, destination, pos)):
            raise Gap("jump table does not target a forward instruction")
        cases.setdefault(destination, []).append(index)
    lowerer.features.add(f"relative-switch-{delta.entry_width * 8}")
    width = delta.index.width
    lines = [f"switch ({unsigned(delta.index.selector, width)})", "{"]
    suffix = "u" if width == 32 else "UL"
    for destination, indices in cases.items():
        lines.extend(f"    case {index}{suffix}:" for index in indices)
        body = lowerer.path(destination, regs.copy(), flags, depth + 1, frame.copy(), stop=scope)
        lines.extend("        " + line for line in body)
    lines.extend(["    default: throw new System.InvalidOperationException();", "}"])
    return lines
