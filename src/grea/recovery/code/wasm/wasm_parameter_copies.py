"""Prove instruction-exact copies of whole values into a private frame."""


def copy_to_frame(rows, start, size, *, source_offset=0):
    """Return the exclusive end and frame offset of a whole, byte-preserving copy."""
    if not 0 < size <= 256 or start < 0 or start+3 >= len(rows):
        return None
    frame, source = rows[start:start+2]
    if frame[0] != 0x20 or source[0] != 0x20 or frame == source:
        return None
    pos, destination, covered = start, None, set()
    while rows[pos:pos+2] == [frame, source] and pos+3 < len(rows):
        load, store = rows[pos+2:pos+4]
        width = {0x28: 4, 0x29: 8}.get(load[0])
        if not width or load[1] not in (2, 3 if width == 8 else 2):
            return None
        at = load[2]
        end = pos+4
        if width == 4 and store == (0xad,):
            packed = rows[pos+4:pos+11]
            if (len(packed) != 7 or packed[:6] !=
                    [source, (0x28, 2, at+4), (0xad,), (0x42, 32), (0x86,), (0x84,)]):
                return None
            store, width, end = packed[-1], 8, pos+11
        if (store[0] != (0x36 if width == 4 else 0x37)
                or store[1] not in (2, 3 if width == 8 else 2)):
            return None
        at -= source_offset
        bias = store[2]-at
        if bias < 0 or bias % 4 or destination is not None and bias != destination:
            return None
        if at < 0 or at % 4 or at+width > size:
            return None
        lane = set(range(at, at+width))
        if lane & covered:
            return None
        covered.update(lane)
        if len(covered) == size:
            return end, bias
        destination, pos = bias, end
    return None
