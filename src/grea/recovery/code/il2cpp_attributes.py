"""Resolve IL2CPP v29 custom attribute types by image and member token."""
import struct

from grea.recovery.code.wasm.il2cpp_images import images


def attribute_count(raw, at, end):
    first = raw[at]
    if first < 0x80:
        return first, at + 1
    if first < 0xc0:
        size, high = 2, first & 0x3f
    elif first < 0xe0:
        size, high = 4, first & 0x1f
    elif first == 0xf0 and at + 5 <= end:
        return struct.unpack_from('<I', raw, at + 1)[0], at + 5
    else:
        raise ValueError('Invalid v29 custom attribute count')
    if at + size > end:
        raise ValueError('Truncated v29 custom attribute count')
    return (high << (8 * (size-1))) | int.from_bytes(raw[at+1:at+size], 'big'), at + size


class AttributeTypes:
    def __init__(self, raw, methods, assembly, names):
        self.raw = raw
        self.methods = methods
        self.assembly = assembly
        self.names = names
        self.attributes = {}
        data, data_size = struct.unpack_from('<II', raw, 8 + 24*8)
        ranges, size = struct.unpack_from('<II', raw, 8 + 25*8)
        if size % 8 or ranges + size > len(raw) or data + data_size > len(raw):
            raise ValueError('Invalid v29 attribute range table')
        for assembly, _, start, count in images(raw, len(names)):
            if count and not (0 <= start and start + count < size // 8):
                raise ValueError('Invalid v29 image attribute range')
            for i in range(start, start + count):
                token, lo, _, hi = struct.unpack_from('<IIII', raw, ranges + 8*i)
                if not 0 <= lo <= hi <= data_size or (assembly, token) in self.attributes:
                    raise ValueError('Ambiguous or invalid v29 attribute data')
                self.attributes[assembly, token] = (data + lo, data + hi)

    def annotations(self, owner, field):
        span = self.attributes.get((self.assembly[owner], int(field['token'], 16)))
        if span is None:
            return set()
        at, end = span
        if at >= end:
            raise ValueError('Empty custom attribute blob')
        count, at = attribute_count(self.raw, at, end)
        if count > 4096 or at + count*4 > end:
            raise ValueError('Attribute constructor list exceeds its blob')
        result = set()
        for (ctor,) in struct.iter_unpack('<i', self.raw[at:at+count*4]):
            if not 0 <= ctor < len(self.methods):
                raise ValueError('Invalid attribute constructor index')
            method = self.methods[ctor]
            if method['name'] != '.ctor':
                raise ValueError('Invalid serialized field attribute constructor')
            index = method['declaringType']
            if index not in self.assembly:
                raise ValueError('Custom attribute constructor lacks an image owner')
            result.add((self.assembly[index], '.'.join(filter(None, self.names[index]))))
        return result
