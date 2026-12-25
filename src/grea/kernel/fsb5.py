"""The outer layout of an FMOD sound bank (``FSB5``): where each one is in a file, and what its sounds are called.

An FMOD Studio ``.bank`` is a RIFF file that holds one ``FSB5`` block or more, a ``.fsb`` is one block. A block starts with
its counts and sizes, then the sample headers, a table of names, and the data. Names are optional. The samples
themselves are decoded by FMOD's own library, not here.
"""
import struct

MAGIC = b"FSB5"
HEADER = {0: 64, 1: 60}  # header size by version
MAX_SOUNDS = 1 << 20


class BankError(ValueError):
    """The block says something about itself that the file does not hold."""


def find_blocks(data):
    """``[(offset, size, number of sounds)]`` of the blocks in ``data``.

    Four bytes of a sound can look like the start of a block, so a match whose header makes no sense is passed over. One that
    does make sense but is cut off raises :class:`BankError`.
    """
    found, at = [], data.find(MAGIC)
    while at >= 0:
        step = len(MAGIC)
        if at + 28 <= len(data):
            version, count, headers, names, size = struct.unpack_from("<5I", data, at + 4)
            if version in HEADER and 0 < count <= MAX_SOUNDS and headers >= 8 * count:
                total = HEADER[version] + headers + names + size
                if at + total > len(data):
                    raise BankError("a sound bank of %d bytes is cut off after %d" % (total, len(data) - at))
                found.append((at, total, count))
                step = total
        at = data.find(MAGIC, at + step)
    return found


def names(block):
    """The name of every sound of one block, or an empty list when the bank was built without them."""
    version, count, headers, size = struct.unpack_from("<4I", block, 4)
    if not size:
        return []
    start = HEADER[version] + headers
    end = start + size
    if 4 * count > size:
        raise BankError("the name table is too small for %d sounds" % count)
    result = []
    for offset in struct.unpack_from("<%dI" % count, block, start):
        stop = block.find(b"\0", start + offset, end)
        if offset < 4 * count or stop < 0:
            raise BankError("a sound name lies outside the name table")
        result.append(block[start + offset:stop].decode("utf-8", "replace"))
    return result
