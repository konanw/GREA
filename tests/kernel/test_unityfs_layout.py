"""The block table rewrite of UnityFS format 9, on containers written here. No Unity library takes part."""
import struct

import pytest

from grea.kernel import unityfs_layout as layout

FILES = {"CAB-1": bytes(range(256)) * 3, "CAB-1.resS": b"pixels" * 50}


def container(files=None, cut=300, *, version=9, revision=b"6000.7.1f1", flags=0x240, table=None, size=None, tail=b""):
    """A container with uncompressed blocks of ``cut`` bytes. ``table`` may replace or change the block table."""
    files = FILES if files is None else files
    content, nodes = b"", b""
    for name, raw in files.items():
        nodes += struct.pack(">qqI", len(content), len(raw), 4) + name.encode() + b"\0"
        content += raw
    blocks, body = [], b""
    for at in range(0, len(content), cut):
        body += bytes(-len(body) % 16)
        blocks.append((len(content[at:at + cut]), len(content[at:at + cut]), 0x40, len(body)))
        body += content[at:at + cut]
    info = bytes(16) + struct.pack(">i", len(blocks)) + b"".join(struct.pack(">IIHq", *block) for block in blocks) + struct.pack(">i", len(files)) + nodes
    info = table(info) if table else info
    head = b"UnityFS\0" + struct.pack(">I", version) + b"5.x.x\0" + revision + b"\0"
    start = (len(head) + 20 + 15) // 16 * 16
    data = (start + len(info) + 15) // 16 * 16
    total = data + len(body) + len(tail)
    head += struct.pack(">qIII", total if size is None else size, len(info), len(info), flags)
    return head.ljust(start, b"\0") + info + bytes(data - start - len(info)) + body + tail


def unused(data, size):
    raise AssertionError("nothing here is compressed")


def read_format_8(raw):
    """{name: bytes} of a rewritten container, read by the rules of format 8."""
    assert struct.unpack_from(">I", raw, 8)[0] == 8
    at = raw.index(b"\0", raw.index(b"\0", 12) + 1) + 1
    size, packed, unpacked, flags = struct.unpack_from(">qIII", raw, at)
    assert size == len(raw) and packed == unpacked and flags == 0x240
    start = (at + 20 + 15) // 16 * 16
    info, data = raw[start:start + packed], (start + packed + 15) // 16 * 16
    count = struct.unpack_from(">i", info, 16)[0]
    blocks = [struct.unpack_from(">IIH", info, 20 + 10 * index) for index in range(count)]
    assert data + sum(block[1] for block in blocks) == len(raw)
    at, files = 20 + 10 * count, {}
    for _ in range(struct.unpack_from(">i", info, at)[0]):
        offset, length, _ = struct.unpack_from(">qqI", info, at + 4)
        end = info.index(b"\0", at + 24)
        files[info[at + 24:end].decode()] = raw[data + offset:data + offset + length]
        at = end + 1 - 4
    return files


@pytest.mark.parametrize("cut", [300, 64, 1, 5000])
def test_the_files_inside_stay_the_same(cut):
    raw = container(cut=cut)
    assert read_format_8(layout.to_format_8(raw, unused)) == FILES
    found = layout.parse(raw, unused)
    assert found.revision == "6000.7.1f1" and [node[0] for node in found.nodes] == list(FILES)


def test_a_compressed_block_table_is_decoded_by_the_caller():
    raw = container()
    at = raw.index(b"\0", 18) + 1
    size, packed, unpacked, flags = struct.unpack_from(">qIII", raw, at)
    flagged = raw[:at] + struct.pack(">qIII", size, packed, unpacked, flags | 3) + raw[at + 20:]
    assert read_format_8(layout.to_format_8(flagged, lambda data, length: bytes(data))) == FILES
    for wrong in (lambda data, length: bytes(data)[:-1], lambda data, length: 1 / 0):
        with pytest.raises(layout.LayoutError):
            layout.to_format_8(flagged, wrong)


def patched(at, form, value):
    return lambda info: info[:at] + struct.pack(form, value) + info[at + struct.calcsize(form):]


BLOCKS = (len(b"".join(FILES.values())) + 299) // 300
NODES = 20 + 18 * BLOCKS
DAMAGED = {
    "other version": dict(version=10), "older version": dict(version=8), "recorded size": dict(size=12), "unknown flags": dict(flags=0x2C0), "no padding flag": dict(flags=0x40),
    "lzma table": dict(flags=0x241), "data at the end": dict(tail=bytes(32)),
    "no blocks": dict(table=patched(16, ">i", 0)), "negative block count": dict(table=patched(16, ">i", -1)), "huge block count": dict(table=patched(16, ">i", 2**31 - 1)),
    "one block fewer": dict(table=patched(16, ">i", BLOCKS - 1)), "block size": dict(table=patched(24, ">I", 299)), "huge block": dict(table=patched(24, ">I", 2**32 - 1)),
    "empty block": dict(table=patched(20, ">I", 0)), "block flags": dict(table=patched(28, ">H", 0x80)), "block compression": dict(table=patched(28, ">H", 5)),
    "block offset": dict(table=patched(30 + 18, ">q", 320)), "negative offset": dict(table=patched(30, ">q", -16)), "offset beyond the file": dict(table=patched(30 + 18, ">q", 2**62)),
    "no files": dict(table=patched(NODES, ">i", 0)), "negative file count": dict(table=patched(NODES, ">i", -1)), "huge file count": dict(table=patched(NODES, ">i", 2**31 - 1)),
    "file offset": dict(table=patched(NODES + 4, ">q", -1)), "file size": dict(table=patched(NODES + 12, ">q", 2**40)), "second file missing": dict(table=patched(NODES, ">i", 1)),
    "name without end": dict(table=lambda info: info[:-1] + b"x"), "table cut off": dict(table=lambda info: info[:22]), "nothing but a hash": dict(table=lambda info: info[:16]),
}


@pytest.mark.parametrize("name", DAMAGED)
def test_what_does_not_fit_is_refused(name):
    with pytest.raises(layout.LayoutError):
        layout.to_format_8(container(**DAMAGED[name]), unused)


def test_a_file_cut_off_anywhere_is_refused():
    raw = container()
    for length in range(len(raw)):
        with pytest.raises(layout.LayoutError):
            layout.to_format_8(raw[:length], unused)


def test_a_false_table_size_asks_for_no_memory():
    raw = container()
    at = raw.index(b"\0", 18) + 1
    size, packed, _, flags = struct.unpack_from(">qIII", raw, at)
    with pytest.raises(layout.LayoutError, match="does not fit"):
        layout.to_format_8(raw[:at] + struct.pack(">qIII", size, packed, 2**32 - 1, flags | 3) + raw[at + 20:], unused)
