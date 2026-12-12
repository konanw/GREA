"""Read Unity's v23 inline TypeTree envelope with the fixed read-only provider."""
import importlib
import struct
from threading import RLock


_reader_lock = RLock()


def read_tree(reader, version, parse):
    if version < 23:
        return parse(reader, version)
    if version != 23:
        raise ValueError('Unsupported serialized TypeTree envelope version')
    header = reader.read(20)
    if len(header) != 20:
        raise ValueError('Truncated TypeTree content hash or size')
    size, = struct.unpack_from(reader.endian + 'I', header, 16)
    if size == 0:
        raise ValueError('TypeTree is stored in an external archive')
    start = reader.Position
    if not 16 <= size <= min(128 * 1024**2, reader.Length - start):
        raise ValueError('Invalid inline TypeTree size')
    magic, stamp, nodes, strings = struct.unpack(reader.endian + '4I', reader.read(16))
    if (magic, stamp) != (0x7474686D, 23) or not 0 < nodes <= 1_000_000 or size != 16 + nodes * 32 + strings:
        raise ValueError('Inline TypeTree format or node bounds differ')
    reader.Position = start + 8
    result = parse(reader, version)
    if reader.Position != start + size:
        raise ValueError('Inline TypeTree decoder consumed a different extent')
    return result


def read_bundle(raw):
    """Limit the reader substitution to one load in the isolated inspection worker."""
    import UnityPy
    module = importlib.import_module('UnityPy.files.SerializedFile')
    with _reader_lock:
        node = module.TypeTreeNode

        class ReadOnlyNodes:
            parse = staticmethod(node.parse)

            @staticmethod
            def parse_blob(reader, version):
                return read_tree(reader, version, node.parse_blob)

        module.TypeTreeNode = ReadOnlyNodes
        try:
            return UnityPy.load(raw)
        finally:
            module.TypeTreeNode = node
