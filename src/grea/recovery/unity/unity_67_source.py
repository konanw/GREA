"""Rewrite files built by Unity 6.7 into the formats the pinned readers know, before anything reads them.

UnityPy 1.25.4 and AssetRipper 2.0.0 do not know UnityFS 9, serialized files of format 26 and type trees of format 33.
Their development branches do (UnityPy 1.26.0, not published as a package); once a published version is pinned, this
module and the two layout modules of the kernel can go.

Only the combination Unity 6.7 writes is converted. Newer formats are left as they are, so that the readers refuse them.
"""
import struct

from grea.kernel import unity_serialized_layout, unityfs_layout

SERIALIZED = unity_serialized_layout.NEW
WEB_DATA = b'UnityWebData1.0\0'
LayoutErrors = (unity_serialized_layout.LayoutError, unityfs_layout.LayoutError)


def _bundle(raw):
    return raw[:8] == unityfs_layout.SIGNATURE and raw[8:12] == struct.pack('>I', unityfs_layout.NEW)


def _web_entries(raw):
    """``(offset, size, name)`` of the files in web data, or None when the table does not fit the file."""
    start = len(WEB_DATA)
    if len(raw) < start + 4:
        return None
    head, at, rows = struct.unpack_from('<i', raw, start)[0], start + 4, []
    while at < head:
        if at + 12 > min(head, len(raw)):
            return None
        offset, size, length = struct.unpack_from('<iii', raw, at)
        at += 12 + length
        if length < 0 or at > head or offset < head or size < 0 or offset + size > len(raw):
            return None
        rows.append((offset, size, raw[at - length:at]))
    return rows if at == head else None


def may_need_rewrite(header):
    """Whether a file that starts like this can hold a format this module converts; web data has to be read to know."""
    return header.startswith(WEB_DATA) or needs_rewrite(header)


def needs_rewrite(raw):
    """Whether these bytes hold a format this module converts. Cheap: it only looks at headers."""
    if raw[:len(WEB_DATA)] == WEB_DATA:
        return any(_bundle(raw[o:o + 16]) or unity_serialized_layout.version(raw[o:o + 64]) == unity_serialized_layout.NEW
                   for o, _, _ in _web_entries(raw) or ())
    return _bundle(raw) or unity_serialized_layout.version(raw[:64]) == unity_serialized_layout.NEW


def _web(raw):
    rows = [(name, rewrite(raw[offset:offset + size])) for offset, size, name in _web_entries(raw)]
    head = len(WEB_DATA) + 4 + sum(12 + len(name) for name, _ in rows)
    table, body = bytearray(WEB_DATA + struct.pack('<i', head)), bytearray()
    for name, data in rows:
        table += struct.pack('<iii', head + len(body), len(data), len(name)) + name
        body += data
    return bytes(table + body)


def rewrite(raw):
    """The same files in UnityFS 8 and serialized format 22. Other bytes are returned unchanged.

    Raises one of LayoutErrors when the file is damaged or laid out in a way that was never verified.
    """
    if not needs_rewrite(raw):
        return raw
    raw = bytes(raw)
    if raw.startswith(WEB_DATA):
        return _web(raw)
    if not _bundle(raw):
        return unity_serialized_layout.to_format_22(raw)
    from UnityPy.helpers.CompressionHelper import decompress_lz4, decompress_lzma
    return unityfs_layout.repack(raw, decompress_lz4, decompress_lzma, lambda name, data: rewrite(data))
