"""Move a load of a selected constant address to the addresses it selects from.

`cond ? "a" : "b"` over two literals compiles to a `select` of their two metadata addresses followed by one
load. The typed lowering reads a metadata address where it is loaded, so the load is given to each constant:

    A; B; cond; select; load            ->      A; load; B; load; cond; select
    (a select operand can itself be such a select)

Only a load whose address operand is a tree of selects with constant leaves is rewritten; the conditions are
kept as they are and still evaluated once.
"""

BINARY = {0x6a, 0x6b, 0x6c, 0x71, 0x72, 0x73, 0x74, 0x75, 0x76, *range(0x46, 0x50)}
UNARY = {0x45}
LOADS = set(range(0x28, 0x36))


def _start(rows, end):
    """Index of the first row of the pure expression whose last row is rows[end]; None when it is not pure."""
    if end < 0:
        return None
    op = rows[end][0]
    if op in (0x41, 0x20):
        return end
    operands = 3 if op == 0x1b and len(rows[end]) == 1 else 2 if op in BINARY else 1 if op in UNARY or op in LOADS else None
    if operands is None:
        return None
    at = end
    for _ in range(operands):
        at = _start(rows, at - 1)
        if at is None:
            return None
    return at


def _addresses(rows, start, end, load):
    """The address expression rows[start..end] with the load applied to every constant leaf, or None."""
    if start == end:
        return [rows[start], load] if rows[start][0] == 0x41 else None
    if rows[end] != (0x1b,):
        return None
    condition = _start(rows, end - 1)
    second = _start(rows, condition - 1) if condition else None
    if second is None or _start(rows, second - 1) != start:
        return None
    left = _addresses(rows, start, second - 1, load)
    right = _addresses(rows, second, condition - 1, load)
    if left is None or right is None:
        return None
    return left + right + rows[condition:end] + [(0x1b,)]


def distribute(code):
    """Return (code, number of rewritten loads)."""
    rows = list(code)
    edits, covered = {}, -1
    for end, row in enumerate(rows):
        if row[0] != 0x28 or len(row) != 3 or end == 0 or rows[end - 1] != (0x1b,):
            continue
        start = _start(rows, end - 1)
        replacement = _addresses(rows, start, end - 1, row) if start is not None and start > covered else None
        if replacement:
            edits[start] = (end, replacement)
            covered = end
    if not edits:
        return code, 0
    out, at = [], 0
    while at < len(rows):
        if at in edits:
            end, replacement = edits[at]
            out.extend(tuple(list(r)) for r in replacement)
            at = end + 1
        else:
            out.append(rows[at])
            at += 1
    return out, len(edits)
