"""Read the narrow-index CODEPHPY v1 metadata layout without loading its images."""
import hashlib
import struct
import uuid

from grea.kernel.managed_metadata import (
    MAX_INPUT, _Reader, _blob_heap, _guid_heap, _metadata_root, _parse_tables, _row_reader, _str_heap,
)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def code_span(reader, offset, limit):
    first = reader.bytes(offset, 1, limit)[0]
    if first & 3 == 2:
        start, length = offset + 1, first >> 2
    else:
        flags = reader.u16(offset, limit)
        words = flags >> 12
        check(flags & 3 == 3 and words >= 3, 'Invalid packed IL method header')
        start, length = offset + 4 * words, reader.u32(offset + 4, limit)
    check(length > 0, 'Empty packed IL body')
    reader.check(start, length, limit)
    return start, length


def packed_metadata(data):
    reader = _Reader(data)
    check(20 <= len(data) <= MAX_INPUT and data[:8] == b'CODEPHPY' and reader.u32(8) == 1,
          'Unsupported packed metadata signature or version')
    size = reader.u32(16)
    root = len(data) - size
    check(root >= 20 and size >= 32, 'Invalid trailing metadata size')
    version_len = reader.u32(root)
    check(0 < version_len <= 256 and version_len % 4 == 0, 'Invalid packed runtime version length')
    version = reader.bytes(root + 4, version_len)
    header = root + 4 + version_len
    check(version.rstrip(b'\0').startswith(b'v') and version.endswith(b'\0') and
          reader.bytes(header, 14) == b'\0BSJB\0\0\0\0\0\1\0\1\0', 'Unsupported packed metadata header')
    # Normalize the two header field orders so the bounded ECMA-335 heap/table readers can be reused.
    block = bytearray(data[root:])
    block[:header-root+16] = struct.pack('<4sHHII', b'BSJB', 1, 1, 0, version_len) + version + struct.pack(
        '<HH', 0, reader.u16(header+14))
    normalized = _Reader(block)
    streams, tables = _metadata_root(normalized, 0, size)
    check(set(streams) == {'#~', '#Strings', '#US', '#GUID', '#Blob'}, 'Unsupported packed metadata streams')
    ordered = sorted(streams.values())
    check(all(end <= following for (_, end), (following, _) in zip(ordered, ordered[1:])) and ordered[-1][1] == size,
          'Packed metadata streams overlap or end early')
    start, end = tables
    h = normalized.bytes(start, 24, end)
    check(h[0] == 2 and h[17:] == b'\0\1\0\0\0\0\0', 'Unsupported packed table header')
    block[start:start+24] = struct.pack('<I4B', 0, 2, 0, 0, 1) + h[9:17] + h[1:9]
    counts, offsets, sizes, heaps, _, end = _parse_tables(normalized, tables, streams)
    check(counts.get(0) == counts.get(32) == 1 and counts.get(2, 0) > 0 and
          all(counts.get(t, 0) < 65535 for t in (2, 4, 6, 8)) and
          sizes.get(2) == 14 and (not counts.get(6) or sizes.get(6) == 14) and sizes[32] == 22,
          'Unsupported packed table widths or missing identity')
    stop = max(offsets[t] + sizes[t]*n for t, n in counts.items() if n)
    check(0 <= end-stop <= 3 and not any(block[stop:end]), 'Packed table lengths differ')
    def string(index):
        return _str_heap(normalized, streams['#Strings'], index)
    module = _row_reader(normalized, 0, 0, counts, offsets, sizes, heaps, end)
    module_name = string(module[1])
    assembly = string(normalized.u16(offsets[32], end))
    check(assembly and module_name.casefold() == (assembly + '.dll').casefold(), 'Packed module/assembly identity differs')
    mvid = uuid.UUID(bytes_le=bytes(_guid_heap(normalized, streams['#GUID'], module[2])))
    check(mvid.int != 0, 'Invalid packed module MVID')
    types, methods = [], []
    spans = {}
    unique_il_bytes = 0
    total = counts.get(6, 0)
    for index in range(counts[2]):
        row = struct.unpack_from('<HIHHHH', block, offsets[2] + sizes[2]*index)
        field, flags, first_method, extends, name, namespace = row
        types.append(dict(token=0x02000001+index, name=string(name), namespace=string(namespace), firstMethod=first_method))
        check(types[-1]['name'] and 1 <= field <= counts.get(4, 0)+1, 'Invalid packed type definition')
    bounds = [t['firstMethod'] for t in types] + [total + 1]
    check(types[0]['name'] == '<Module>' and bounds[0] == 1 and bounds == sorted(bounds), 'Invalid packed method ranges')
    for t, following in zip(types, bounds[1:]):
        for index in range(t['firstMethod']-1, following-1):
            sig, flags, param, offset, name, impl = struct.unpack_from('<HHHIHH', block, offsets[6]+sizes[6]*index)
            item = dict(token=0x06000001+index, typeToken=t['token'], name=string(name))
            check(item['name'] and _blob_heap(normalized, streams['#Blob'], sig) and
                  1 <= param <= counts.get(8, 0)+1, 'Invalid packed method definition')
            if offset:
                check(20 <= offset < root, 'Packed method offset outside code region')
                if offset not in spans:
                    start, length = code_span(reader, offset, root)
                    unique_il_bytes += length
                    check(unique_il_bytes <= root, 'Packed IL ranges exceed the code region')
                    spans[offset] = dict(offset=start, bytes=length,
                                         sha256=hashlib.sha256(memoryview(data)[start:start+length]).hexdigest())
                item['il'] = spans[offset]
            methods.append(item)
    ordered_spans = sorted(spans.items())
    check(all(span['offset'] + span['bytes'] <= next_offset
              for (_, span), (next_offset, _) in zip(ordered_spans, ordered_spans[1:])),
          'Overlapping packed method bodies')
    return dict(format='packed-cli-v1', name=assembly, module=module_name, mvid=str(mvid),
                metadataOffset=root, metadataBytes=size, typeDefinitions=len(types)-1, methodDefinitions=total,
                ilBodies=sum('il' in row for row in methods), types=types, methods=methods)
