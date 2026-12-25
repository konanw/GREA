"""Rewrite a UnityFS format 9 container as format 8, for readers that only know format 8.

Format 9 (Unity 6.7) changed the container alone: every block names its place in the file and starts on a 16-byte
boundary. ``to_format_8`` keeps the blocks, their compression and what they hold, so it moves bytes and decodes none.
``repack`` also lets the caller replace the files inside, and writes them uncompressed. ``file_names`` lists the files
inside a container of any known format.
The input is untrusted: every count, size and offset is checked against the file before it is used, anything that was not
seen in files made by Unity is refused, and nothing is guessed. No Unity library is needed; the caller brings the LZ4
decoder for the block table.
"""

import struct
from dataclasses import dataclass

SIGNATURE = b"UnityFS\0"
OLD, NEW = 8, 9
TABLE_BYTES = 64 * 1024**2  # block tables are a few KiB; this bounds what a false size can ask for
CONTENT_BYTES = 8 * 1024**3
BLOCK_BYTES = 1024**3  # of one uncompressed block that repack writes; the size field has 32 bits
COMPRESSION, COMBINED, AT_END, PADDED = 0x3F, 0x40, 0x80, 0x200
NONE, LZMA, LZ4, LZ4HC = range(4)
HEADER = struct.Struct(">qIII")
OLD_BLOCK, BLOCK, NODE = struct.Struct(">IIH"), struct.Struct(">IIHq"), struct.Struct(">qqI")


class LayoutError(ValueError):
    """The container is damaged, or not laid out the way this module has verified."""


@dataclass(frozen=True)
class Container:
    start: int       # of the header fields after the two version strings
    revision: str
    flags: int
    table: bytes     # the decoded block table
    blocks: tuple    # (uncompressed size, compressed size, flags, offset from the data)
    nodes: tuple     # (name, offset, size) of the files inside, in the decoded content
    data: int        # where the blocks start


def _aligned(value):
    return (value + 15) // 16 * 16


def _require(condition, reason):
    if not condition:
        raise LayoutError(reason)


def _string(raw, start, limit):
    end = raw.find(b"\0", start, start + limit)
    _require(end >= 0, "a name does not end")
    return raw[start:end], end + 1


def parse(raw, lz4):
    """The checked layout of a format 9 container. ``lz4(data, size)`` decodes one LZ4 block."""
    _require(raw[:8] == SIGNATURE and len(raw) >= 12, "not a UnityFS container")
    _require(struct.unpack_from(">I", raw, 8)[0] == NEW, f"not UnityFS format {NEW}")
    _, at = _string(raw, 12, 64)
    revision, start = _string(raw, at, 64)
    _require(start + HEADER.size <= len(raw), "the header is cut off")
    size, packed, unpacked, flags = HEADER.unpack_from(raw, start)
    _require(size == len(raw), "the recorded size is not the size of the file")
    _require(flags & ~COMPRESSION == COMBINED | PADDED, f"unknown container flags {flags:#x}")
    at = _aligned(start + HEADER.size)
    _require(0 < unpacked <= TABLE_BYTES and at + packed <= len(raw), "the block table does not fit")
    table = raw[at:at + packed]
    if flags & COMPRESSION in (LZ4, LZ4HC):
        try:
            table = lz4(table, unpacked)
        except Exception as error:  # whatever the caller's decoder raises for damaged data
            raise LayoutError("the block table cannot be decoded") from error
    else:
        _require(flags & COMPRESSION == NONE, "unknown compression of the block table")
    _require(len(table) == unpacked, "the block table has another length than recorded")
    data = _aligned(at + packed)
    blocks, content, at = _blocks(raw, table, data)
    return Container(start, revision.decode("ascii", "replace"), flags, table, blocks, _nodes(table, at, content), data)


def _blocks(raw, table, data):
    _require(len(table) >= 24, "the block table is cut off")
    count = struct.unpack_from(">i", table, 16)[0]
    _require(0 < count <= (len(table) - 24) // BLOCK.size, "the number of blocks does not fit the table")
    blocks = tuple(BLOCK.iter_unpack(table[20:20 + count * BLOCK.size]))
    content = expected = 0
    for unpacked, packed, flags, offset in blocks:
        _require(offset == _aligned(expected), "a block does not follow the one before it")
        expected, content = offset + packed, content + unpacked
        _require(flags & ~(COMPRESSION | COMBINED) == 0 and flags & COMPRESSION <= LZ4HC, f"unknown block flags {flags:#x}")
        _require(unpacked > 0 and packed > 0 and data + expected <= len(raw), "a block lies outside the file")
        _require(flags & COMPRESSION != NONE or unpacked == packed, "an uncompressed block has two sizes")
        _require(content <= CONTENT_BYTES, "the content is larger than supported")
    _require(len(raw) in (data + expected, _aligned(data + expected)), "there is data after the last block")
    return blocks, content, 20 + count * BLOCK.size


def _nodes(table, at, content):
    _require(at + 4 <= len(table), "the file list is cut off")
    count = struct.unpack_from(">i", table, at)[0]
    at += 4
    _require(0 < count <= (len(table) - at) // (NODE.size + 1), "the number of files does not fit the table")
    nodes = []
    for _ in range(count):
        _require(at + NODE.size < len(table), "the file list is cut off")
        offset, size, _ = NODE.unpack_from(table, at)
        _require(offset >= 0 and size >= 0 and offset + size <= content, "a file lies outside the content")
        name, at = _string(table, at + NODE.size, 4096)
        nodes.append((name.decode("utf-8", "replace"), offset, size))
    _require(at == len(table), "there is data after the file list")
    return tuple(nodes)


def to_format_8(raw, lz4):
    """The same container with a format 8 block table. Raises LayoutError for everything not verified."""
    found = parse(raw, lz4)
    blocks_end = 20 + len(found.blocks) * BLOCK.size
    table = found.table[:20] + b"".join(OLD_BLOCK.pack(*block[:3]) for block in found.blocks) + found.table[blocks_end:]
    start = _aligned(found.start + HEADER.size)
    data = _aligned(start + len(table))
    body = b"".join(raw[found.data + offset:found.data + offset + packed] for _, packed, _, offset in found.blocks)
    head = raw[:8] + struct.pack(">I", OLD) + raw[12:found.start]
    head += HEADER.pack(data + len(body), len(table), len(table), found.flags & ~COMPRESSION)
    result = b"".join((head.ljust(start, b"\0"), table.ljust(data - start, b"\0"), body))
    _require(len(result) == data + sum(block[1] for block in found.blocks), "the rewritten container has the wrong length")
    return result


def repack(raw, lz4, lzma, convert):
    """A format 8 container of ``convert(name, content)`` for every file inside, not compressed.

    ``lzma(data)`` decodes one LZMA block. Offsets change, names and order do not.
    """
    found = parse(raw, lz4)
    content = bytearray()
    for unpacked, packed, flags, offset in found.blocks:
        block = raw[found.data + offset:found.data + offset + packed]
        kind = flags & COMPRESSION
        if kind != NONE:
            try:
                block = lzma(block) if kind == LZMA else lz4(block, unpacked)
            except Exception as error:  # whatever the caller's decoder raises for damaged data
                raise LayoutError("a block cannot be decoded") from error
        _require(len(block) == unpacked, "a block has another length than recorded")
        content += block
    flags_of = _node_flags(found.table, len(found.blocks))
    body, nodes = bytearray(), []
    for (name, offset, size), (encoded, flags) in zip(found.nodes, flags_of, strict=True):
        body += bytes(-len(body) % 16)
        data = convert(name, bytes(content[offset:offset + size]))
        nodes.append(NODE.pack(len(body), len(data), flags) + encoded + b"\0")
        body += data
    _require(0 < len(body) <= CONTENT_BYTES, "the content is larger than supported")
    sizes = [min(BLOCK_BYTES, len(body) - at) for at in range(0, len(body), BLOCK_BYTES)]
    table = (found.table[:16] + struct.pack(">i", len(sizes)) + b"".join(OLD_BLOCK.pack(size, size, NONE) for size in sizes)
             + struct.pack(">i", len(nodes)) + b"".join(nodes))
    start = _aligned(found.start + HEADER.size)
    data = _aligned(start + len(table))
    head = raw[:8] + struct.pack(">I", OLD) + raw[12:found.start]
    head += HEADER.pack(data + len(body), len(table), len(table), COMBINED | PADDED)
    return b"".join((head.ljust(start, b"\0"), table.ljust(data - start, b"\0"), body))


def file_names(stream, start, lz4, lzma):
    """The names of the files in the container at ``start`` of a seekable stream, for formats 6 to 9.

    Reads the header and the block table and no content, so a whole directory of packages can be indexed quickly.
    Raises LayoutError for a container it cannot read, an encrypted one for example.
    """
    size = stream.seek(0, 2) - start
    stream.seek(start)
    head = stream.read(256)
    _require(head[:8] == SIGNATURE and len(head) >= 12, "not a UnityFS container")
    number = struct.unpack_from(">I", head, 8)[0]
    _require(6 <= number <= NEW, f"not a known UnityFS format: {number}")
    _, at = _string(head, 12, 64)
    _, at = _string(head, at, 64)
    _require(at + HEADER.size <= len(head), "the header is cut off")
    recorded, packed, unpacked, flags = HEADER.unpack_from(head, at)
    at += HEADER.size
    _require(recorded == size, "the recorded size is not the size of the file")
    _require(0 < unpacked <= TABLE_BYTES and 0 < packed <= size - at, "the block table does not fit")
    if flags & AT_END:
        places = [size - packed]
    else:  # format 6 of some 2019.4 versions is aligned as well, and does not say so
        places = [_aligned(at)] if number > 6 else [at, _aligned(at)]
    for place in places:
        stream.seek(start + place)
        try:
            return _table_names(stream.read(packed), unpacked, flags & COMPRESSION, BLOCK if number == NEW else OLD_BLOCK, lz4, lzma)
        except LayoutError as error:
            failure = error
    raise failure


def _table_names(table, unpacked, kind, block, lz4, lzma):
    _require(kind <= LZ4HC, "unknown compression of the block table")
    if kind != NONE:
        try:
            table = lzma(table) if kind == LZMA else lz4(table, unpacked)
        except Exception as error:  # whatever the caller's decoder raises for damaged data
            raise LayoutError("the block table cannot be decoded") from error
    _require(len(table) == unpacked and len(table) >= 24, "the block table has another length than recorded")
    count = struct.unpack_from(">i", table, 16)[0]
    _require(0 < count <= (len(table) - 24) // block.size, "the number of blocks does not fit the table")
    at = 20 + count * block.size
    content = sum(row[0] for row in block.iter_unpack(table[20:at]))
    return [name for name, _, _ in _nodes(table, at, content)]


def _node_flags(table, blocks):
    """``(encoded name, flags)`` of the files, in order; ``parse`` has checked the table."""
    at, result = 24 + blocks * BLOCK.size, []
    while at < len(table):
        flags = NODE.unpack_from(table, at)[2]
        name, at = _string(table, at + NODE.size, 4096)
        result.append((name, flags))
    return result
