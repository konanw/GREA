"""Zero-based ordinal addressing of registered two-dimensional scalar arrays."""

from dataclasses import dataclass

from .layout import Gap, ReferenceVector, WIDTH
from .lowering import Value, read_reg, reg_key, reg_width, storage_width, unsigned


@dataclass(frozen=True)
class Bounds:
    array: str


@dataclass(frozen=True)
class LinearIndex:
    array: str
    row: str
    column: str


@dataclass(frozen=True)
class MatrixElement:
    index: LinearIndex
    element: str


def matrix(kind):
    # projected_signature_kind rejects explicit sizes and lower bounds.
    return (isinstance(kind, ReferenceVector) and kind.rank == 2
            and kind.element in ("int", "uint", "long", "ulong", "float", "double"))


def dimension(array, axis):
    return f"({array}).GetLength({axis})"


def matrix_memory(lower, op, reg, base, offset, regs, lines):
    kind = base.kind
    if matrix(kind):
        if not (base.nonnull and base.text and op == "ldr" and offset == 16 and reg.startswith("x")):
            raise Gap("unproven matrix bounds pointer")
        regs[reg_key(reg)] = Value(Bounds(base.text), "", 64)
    elif isinstance(kind, Bounds):
        if op != "ldr" or reg[0] not in "wx" or offset not in (0, 16):
            raise Gap("unsupported matrix bounds access")
        axis, width = offset // 16, reg_width(reg)
        expression = dimension(kind.array, axis)
        lower.locals += 1
        name = f"{lower.local_prefix}{lower.locals}"
        lines.append(f"int {name} = {expression};")
        regs[reg_key(reg)] = Value("int" if width == 32 else "ulong",
                                   name if width == 32 else f"(ulong){name}", width,
                                   length_of=expression, ext32=width == 64,
                                   matrix_columns=kind.array if axis == 1 and width == 64 else None)
    elif isinstance(kind, MatrixElement):
        if (op not in ("ldr", "ldrsw", "str") or offset != 32 or reg[0] not in "wxsd"
                or storage_width(op, reg) != WIDTH[kind.element]):
            raise Gap("unsupported matrix element displacement or width")
        index, array = kind.index, kind.index.array
        # Native coordinates are checked ordinals. Do not assume a CLR
        # array's runtime lower bounds from the absence of metadata bounds.
        target = (f"({array})[({array}).GetLowerBound(0) + (int)({index.row}), "
                  f"({array}).GetLowerBound(1) + (int)({index.column})]")
        lower.access_storage(op, reg, kind.element, target, regs, lines)
        lower.features.add("checked-matrix-element")
    else:
        return False
    return True


def linear_index(a, b, c, regs):
    """Keep the two checked ordinals, never turn the linear offset into an integer."""
    for stride, row in ((a, b), (b, a)):
        columns = regs.get(reg_key(stride))
        if not columns or not columns.matrix_columns:
            continue
        array = columns.matrix_columns
        i, j = read_reg(regs, row), read_reg(regs, c)
        if (i.ext32 and j.ext32 and i.below == dimension(array, 0) and j.below == dimension(array, 1)):
            return Value(LinearIndex(array, unsigned(i, 32), unsigned(j, 32)), "", 64)
    return None


def matrix_address(array, register, shift, regs):
    index = regs.get(reg_key(register))
    if (not array.nonnull or not array.text or not register.startswith("x")
            or not index or not isinstance(index.kind, LinearIndex) or index.kind.array != array.text
            or shift != f"lsl #{WIDTH[array.kind.element].bit_length() - 1}"):
        raise Gap("unproven matrix index, shape or stride")
    return Value(MatrixElement(index.kind, array.kind.element), "", 64)
