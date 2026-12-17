"""Little-endian slices of proven, non-address scalar spills."""

from dataclasses import replace

from .layout import WIDTH


def fragment(value, offset, size):
    """Extract only defined bits. Never break a managed reference or a saved address."""
    from .lowering import Value, integer, unsigned

    shift = 8 * offset
    mask = (1 << (8 * size)) - 1
    if (not value or value.receiver or value.reference_lane or value.kind not in WIDTH
            or value.kind in ("object", "string", "nint", "nuint") or value.width not in (32, 64)
            or not value.covers(mask << shift)):
        return None
    width = 64 if size == 8 else 32
    if value.immediate is not None:
        return integer((value.immediate >> shift) & mask, width)
    if value.kind in ("float", "double"):
        cast, func = ("uint", "SingleToInt32Bits") if value.kind == "float" else ("ulong", "DoubleToInt64Bits")
        bits = f"({cast})System.BitConverter.{func}({value.text})"
    else:
        bits = unsigned(replace(value, defined_low=0), value.width)
    if shift:
        bits = f"({bits} >> {shift})"
    cast = {1: "byte", 2: "ushort", 4: "uint", 8: "ulong"}[size]
    canonical = (value.boolean_bytes >> shift) & mask
    if not shift and (value.one_bit or value.kind == "bool"):
        canonical |= 1
    kind = "ulong" if width == 64 else "uint"
    return Value(kind, f"({kind})({cast})({bits})", width, boolean_bytes=canonical,
                 one_bit=size == 1 and bool(canonical & 1))


def preserved_slots(slots, start, end):
    """Retain disjoint spills and defined portions outside a private write."""
    result = {}
    for (pos, width), value in slots.items():
        if pos + width <= start or end <= pos:
            result[pos, width] = value
        elif width <= 8 and value is not None:
            for at, stop in ((pos, min(start, pos + width)), (max(end, pos), pos + width)):
                while at < stop:
                    for n in (4, 2, 1):
                        if at + n <= stop and (part := fragment(value, at - pos, n)) is not None:
                            result[at, n] = part
                            at += n
                            break
                    else:
                        at += 1
    return result


def assembled_member(slots, start, size):
    """Join adjacent subranges, including a member straddling two unaligned stores."""
    from .lowering import Value, integer

    kind = "ulong" if size == 8 else "uint"
    at, end = start, start + size
    pieces = []
    while at < end:
        slot = next(((p, n) for p, n in slots if p <= at < p + n), None)
        if not slot or slot[1] > 8:
            return None
        n = next(n for n in (8, 4, 2, 1) if at + n <= min(end, sum(slot)))
        part = fragment(slots[slot], at - slot[0], n)
        if part is None:
            return None
        pieces.append((part, 8 * (at - start)))
        at += n
    if len(pieces) == 1:
        return pieces[0][0]
    width = 64 if size == 8 else 32
    if all(v.immediate is not None for v, _ in pieces):
        return integer(sum(v.immediate << shift for v, shift in pieces), width)
    text = " | ".join(f"(({kind})({v.text}) << {shift})" for v, shift in pieces)
    return Value(kind, f"({text})", width)
