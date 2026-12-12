"""Unity IL2CPP v29 image ownership, independent of filenames."""
import struct


def images(raw, type_count):
    """Yield the verified assembly name, owned TypeDefs and custom-attribute range."""
    strings, size = struct.unpack_from('<II', raw, 8 + 2 * 8)
    images, length = struct.unpack_from('<II', raw, 8 + 20 * 8)
    assemblies, assembly_bytes = struct.unpack_from('<II', raw, 8 + 21 * 8)
    if length % 40 or assembly_bytes % 64:
        raise ValueError('Invalid v29 image or assembly table size')
    covered = set()
    for at in range(images, images + length, 40):
        _, assembly_index, start, count = struct.unpack_from('<IiiI', raw, at)
        if not 0 <= assembly_index < assembly_bytes // 64 or (count and (start < 0 or start + count > type_count)):
            raise ValueError('Invalid v29 assembly index or image type range')
        definition = assemblies + 64 * assembly_index
        image_index, token = struct.unpack_from('<iI', raw, definition)
        if image_index != (at - images) // 40 or token >> 24 != 0x20:
            raise ValueError('v29 image and assembly definitions disagree')
        name = struct.unpack_from('<I', raw, definition + 16)[0]
        if name >= size:
            raise ValueError('Invalid v29 assembly name')
        end = raw.find(b'\0', strings + name, strings + size)
        if end < 0:
            raise ValueError('Unterminated v29 assembly name')
        assembly = raw[strings + name:end].decode()
        indices = range(start, start + count)
        for index in indices:
            if index in covered:
                raise ValueError('Overlapping v29 image type ranges')
            covered.add(index)
        attr_start, attr_count = struct.unpack_from('<iI', raw, at + 32)
        yield assembly, indices, attr_start, attr_count
