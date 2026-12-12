"""Remove the private two-level frame indirection around an IL2CPP iterator finally call."""

ITERATOR_CLEANUP = 0x10D


def rewrite(code, frame, bind):
    """Keep the state dispatch and post-call stores. Return the input for every other shape."""
    fp, this = (0x20, frame['local']), (0x20, 0)
    if fp == this or len(code) < 30 or code[:2] != [fp, this] or code[2][:2] != (0x36, 2):
        return code, None
    saved = code[2][2]
    starts = [i for i in range(3, len(code)-27) if code[i:i+4] == [fp, fp, (0x41, saved), (0x6a,)]]
    if len(starts) != 1:
        return code, None
    start, = starts
    inner = code[start:]
    if (inner[4][:2] != (0x36, 2) or inner[7][:2] != (0x36, 2)
            or inner[11][:2] != (0x36, 2) or inner[20][0] != 0x10):
        return code, None
    pointer, flag, context = inner[4][2], inner[7][2], inner[11][2]
    offsets = (saved, pointer, flag, context)
    if len(set(offsets)) != 4 or any(at < 0 or at % 4 or at+4 > frame['size'] for at in offsets):
        return code, None
    fn = inner[20][1]
    prefix = [fp, fp, (0x41, saved), (0x6a,), (0x36, 2, pointer),
              fp, (0x41, 0), (0x36, 2, flag),
              fp, fp, (0x28, 2, pointer), (0x36, 2, context),
              fp, (0x41, context), (0x6a,), (0x21, 0),
              this, (0x28, 2, 0), (0x28, 2, 0), this, (0x10, fn),
              fp, (0x28, 2, flag), (0x21, 0), this, (0x04,), this]
    if inner[:len(prefix)] != prefix:
        return code, None
    pos = len(prefix)
    # Only the hidden ABI argument could have published a pointer into this frame.
    # Its entry value is proved unread by bind(). The flag therefore stays zero.
    if inner[pos][0] == 0x10:
        pos += 1
    elif inner[pos][0] == 0x41 and len(inner) > pos+1 and inner[pos+1][0] == 0x11:
        pos += 2
    else:
        return code, None
    if inner[pos:pos+2] != [(0x00,), (0x0b,)]:
        return code, None
    pos += 2
    if inner[pos:pos+3] == [fp, (0x28, 2, saved), (0x21, 0)]:
        pos += 3
    elif any(row != (0x0b,) for row in inner[pos:]):
        return code, None

    # No other frame address may escape, and the managed receiver is never reassigned.
    before = code[3:start]
    if fp in before:
        return code, None
    tail = inner[pos:]
    after = []
    i = 0
    while i < len(tail):
        if tail[i] == fp:
            if tail[i+1:i+2] != [(0x28, 2, saved)]:
                return code, None
            after.append(this)
            i += 2
        else:
            after.append(tail[i])
            i += 1
    if any(row in ((0x21, 0), (0x22, 0)) for row in before+after):
        return code, None
    target = bind(fn)
    if not target:
        return code, None
    return before + [(ITERATOR_CLEANUP,)] + after, dict(target, frameOffsets=list(offsets))
