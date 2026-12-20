"""Find what the field layouts of a WebGL build need, without a declaration dump: metadata tables and registration.

The build keeps ``global-metadata.dat`` in its Player data and the type registration among the data segments of its
WebAssembly module. Both must come from the same build: the registration repeats the number of type definitions.
"""
import struct

from grea.recovery.code.wasm.wasm_metadata import DataImage

MAGIC = 0xfab11baf
PAIRS = 31
METHODS, TYPES = 5, 19
TYPE_BYTES = 88
REGISTRATION_WORDS = 16


def version(raw):
    """The metadata version, or None when the file does not start like IL2CPP metadata."""
    if len(raw) < 8 + PAIRS * 8:
        return None
    magic, number = struct.unpack_from('<II', raw)
    return number if magic == MAGIC else None


def as_v29(raw):
    """The same metadata with the method table of version 29; version 31 only adds a token to every method."""
    number = version(raw)
    if number == 29:
        return raw
    if number != 31:
        raise ValueError('IL2CPP metadata version is not supported: ' + str(number))
    offset, size = struct.unpack_from('<II', raw, 8 + METHODS * 8)
    if size % 36 or offset + size > len(raw):
        raise ValueError('Invalid v31 method table')
    rows = raw[offset:offset + size]
    # nameIndex, declaringType, returnType | returnParameterToken | parameterStart, ...
    table = b''.join(rows[at:at + 12] + rows[at + 16:at + 36] for at in range(0, size, 36))
    result = bytearray(raw)
    result[offset:offset + len(table)] = table
    struct.pack_into('<I', result, 4, 29)
    struct.pack_into('<I', result, 8 + METHODS * 8 + 4, len(table))
    return bytes(result)


def type_count(raw):
    return struct.unpack_from('<II', raw, 8 + TYPES * 8)[1] // TYPE_BYTES


def registration(modules, types):
    """The address of the metadata registration in the data segments of ``modules``, or None when it is not there.

    The registration states the number of type definitions twice, for the field offsets and for the sizes. A number that
    does not match means that the modules belong to another build than the metadata.
    """
    image = DataImage()
    for module in modules:
        image.add(module)
    if not image.ranges:
        return None
    flat = bytes(image._flat()[0])
    pattern, found, at = struct.pack('<I', types), [], 40
    while (at := flat.find(pattern, at)) >= 0:
        if at % 4 == 0 and flat[at + 8:at + 12] == pattern and at - 40 + REGISTRATION_WORDS * 4 <= len(flat):
            words = struct.unpack_from('<16I', flat, at - 40)
            counts, tables = words[0:10:2], words[1:14:2]
            if all(0 < count <= 1_000_000 for count in counts) and all(0 < table < len(flat) and table % 4 == 0 for table in tables):
                found.append(at - 40)
        at += 1
    return found[0] if len(found) == 1 else None
