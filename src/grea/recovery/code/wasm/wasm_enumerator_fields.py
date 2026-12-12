"""Recognize whole enumerator snapshots saved in hoisted fields."""

COPY_TO_ENUMERATOR_FIELD = 0x120


def hoisted_copies(code, frame, fields):
    """Preserve a pair of frame copies and replace the matching four field stores.

    Each pair of low and high word stores must originate in the same 64-bit
    temporary that wrote the corresponding half of the copied frame value.
    The projection leaves collection evaluation and the receiver reload in place.
    """
    members = {at: field for at, field in fields.items() if field.get('enumeratorLayout')}
    if not members:
        return code
    fp = (0x20, frame['local'])

    def transfer(at):
        get, load, save, target, value, store = code[at:at + 6]
        if (get == target == fp and load[:2] == (0x29, 3) and store[:2] == (0x37, 3)
                and save[0] == 0x21 and save[1] != fp[1] and value == (0x20, save[1])):
            if all(offset % 8 == 0 and 0 <= offset <= frame['size'] - 8 for offset in (load[2], store[2])):
                return load[2], store[2], save[1]
        return None

    def projection(at):
        if at + 35 > len(code):
            return None
        first, second = transfer(at), transfer(at + 6)
        reload, load_owner, save_owner = code[at + 12:at + 15]
        if (not first or not second or reload != fp or load_owner[:2] != (0x28, 2)
                or load_owner[2] % 4 or not 0 <= load_owner[2] <= frame['size'] - 4
                or save_owner[0] != 0x21 or len({fp[1], save_owner[1], first[2], second[2]}) != 4):
            return None
        low, high = sorted((first, second))
        if high[0] != low[0] + 8 or high[1] != low[1] + 8 or abs(low[0] - low[1]) < 16:
            return None
        owner = (0x20, save_owner[1])
        start, stop = at + 15, at + 35
        for offset, member in members.items():
            if member['payloadBytes'] != 16:
                continue
            stores = []
            for _, dest, local in (first, second):
                word = offset + dest - low[1]
                get = (0x20, local)
                stores.extend([owner, get, (0xa7,), (0x36, 2, word),
                               owner, get, (0x42, 32), (0x88,), (0xa7,), (0x36, 2, word + 4)])
            if code[start:stop] == stores:
                return stop, [*code[at:start], owner, (COPY_TO_ENUMERATOR_FIELD, low[1], offset)]
        return None

    result = []
    at = 0
    while at < len(code):
        match = projection(at) if code[at] == fp else None
        if match:
            at, replacement = match
            result.extend(replacement)
        else:
            result.append(code[at])
            at += 1
    return result
