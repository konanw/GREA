"""Locate exact CIL byte ranges without loading or rewriting a managed assembly."""
from collections import defaultdict

from grea.kernel.managed_metadata import (
    _Reader, _align4, _blob_heap, _metadata_root, _parse_tables, _pe_layout, _row_reader, _str_heap,
    inspect_managed,
)


def _body_span(reader, locate, rva):
    start = locate(rva, 1)
    flags = reader.data[start] & 3
    if flags == 2:
        header, size, sections = 1, reader.data[start] >> 2, False
    elif flags == 3:
        flags = reader.u16(locate(rva, 12))
        header, size, sections = (flags >> 12) * 4, reader.u32(start + 4), bool(flags & 8)
        if header < 12:
            raise ValueError("Invalid fat CIL header")
    else:
        raise ValueError("Invalid CIL method header")
    code_end = header + size
    end = code_end
    if sections:
        more = True
        while more:
            end = _align4(rva + end) - rva
            section = reader.bytes(locate(rva + end, 4), 4)
            more = bool(section[0] & 0x80)
            length = int.from_bytes(section[1:], 'little') if section[0] & 0x40 else section[1]
            if length < 4:
                raise ValueError("Invalid CIL method data section")
            end += length
    locate(rva, end)
    return start, start + header, start + code_end, start + end, sections


def managed_il_ranges(data, signatures):
    """Resolve (TypeDef full name, MethodDef name, raw signature) to (token, file offset, IL length)."""
    info = inspect_managed(data)
    reader = _Reader(data)
    dirs, cli_rva, cli_size, locate = _pe_layout(reader)
    if cli_size < 72:
        raise ValueError("A complete CLI header is required")
    cli = locate(cli_rva, 72)
    flags = reader.u32(cli + 16)
    if (not flags & 1 or flags & 0x18 or info['publicKeySha256']
            or reader.u64(dirs + 4 * 8) or reader.u64(cli + 32) or reader.u64(cli + 64)):
        raise ValueError("CIL patches require an unsigned IL-only assembly")
    metadata_size = reader.u32(cli + 12)
    metadata = locate(reader.u32(cli + 8), metadata_size)
    streams, tables = _metadata_root(reader, metadata, metadata_size)
    counts, offsets, sizes, heaps, _, end = _parse_tables(reader, tables, streams)
    if counts.get(5):
        raise ValueError("CIL patches do not support the MethodPtr table")

    types = [_row_reader(reader, 2, i, counts, offsets, sizes, heaps, end) for i in range(counts.get(2, 0))]
    methods = [_row_reader(reader, 6, i, counts, offsets, sizes, heaps, end) for i in range(counts.get(6, 0))]
    starts = [row[-1] for row in types] + [len(methods) + 1]
    if starts[0] != 1 or starts != sorted(starts):
        raise ValueError("Invalid TypeDef method ownership")
    names = iter(info['types'])
    wanted = set(signatures)
    matches = defaultdict(list)
    for type_row, first, stop in zip(types, starts, starts[1:]):
        name = _str_heap(reader, streams['#Strings'], type_row[1])
        owner = name if name == '<Module>' else next(names)
        for index in range(first - 1, stop - 1):
            _, _, _, method, blob, _ = methods[index]
            key = (owner, _str_heap(reader, streams['#Strings'], method), _blob_heap(reader, streams['#Blob'], blob))
            if key in wanted:
                matches[key].append(index)

    for owner, name, blob in signatures:
        if len(matches[owner, name, blob]) != 1:
            raise ValueError(f"Expected one method matching signature {owner}::{name} [{blob.hex()}]")

    spans = {}
    for index, (rva, impl, *_) in enumerate(methods):
        if rva:
            if impl & 7:
                raise ValueError("A method RVA does not point to managed CIL")
            spans[index] = _body_span(reader, locate, rva)
    # Some compilers share method bodies. An edit must only affect its selected method.
    ordered = sorted((span[0], span[3], index) for index, span in spans.items())
    maximum_end = -1
    overlapping = set()
    for pos, (start, body_end, index) in enumerate(ordered):
        if start < maximum_end or (pos + 1 < len(ordered) and ordered[pos + 1][0] < body_end):
            overlapping.add(index)
        maximum_end = max(maximum_end, body_end)

    ranges = {}
    for key, (index,) in matches.items():
        if index not in spans:
            raise ValueError(f"Method has no CIL body: {key[0]}::{key[1]}")
        start, code, code_end, body_end, sections = spans[index]
        if (sections or index in overlapping or not code < code_end
                or start < metadata + metadata_size and metadata < body_end
                or start < cli + cli_size and cli < body_end):
            raise ValueError(f"Method requires an independent CIL body without extra sections: {key[0]}::{key[1]}")
        ranges[key] = (0x06000001 + index, code, code_end - code)
    return ranges
