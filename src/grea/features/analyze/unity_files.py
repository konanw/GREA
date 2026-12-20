"""Count Unity objects from file headers, without UnityPy: UnityFS containers, serialized files and IL2CPP metadata.

The object table of a serialized file names every object's class and size, which is enough to count textures,
clips, meshes and the like and to add up their bytes. Script classes come from MonoScript objects and AssetBundle
paths from the AssetBundle object, both read with their stable leading fields only. Object contents are not read.
Formats 9 to 23 (Unity 5 to 6000.6) and 26 (6.7) of serialized files and UnityFS 6 to 9 are supported; others raise
ValueError.

Scope, decided by the maintainer: this reader stays limited to containers, serialized file headers and object tables,
plus the leading fields of MonoScript, AssetBundle and ResourceManager that it reads today. Do not extend it to read
object contents (texts, Prefab hierarchies, type trees and the like). Such work uses UnityPy through
``grea.recovery.unity.unity_source_formats`` and the managed environment (``grea.features.unitypy_commands``).
"""

import lzma
import re
import struct
from dataclasses import dataclass, field

# Persistent class ids of the objects an analysis counts.
CLASSES = {1: "GameObject", 4: "Transform", 21: "Material", 28: "Texture2D", 43: "Mesh", 48: "Shader", 49: "TextAsset",
           74: "AnimationClip", 83: "AudioClip", 84: "RenderTexture", 89: "Cubemap", 90: "Avatar",
           91: "AnimatorController", 95: "Animator", 114: "MonoBehaviour", 115: "MonoScript", 117: "Texture3D",
           128: "Font", 129: "PlayerSettings", 137: "SkinnedMeshRenderer", 141: "BuildSettings", 142: "AssetBundle",
           147: "ResourceManager", 152: "MovieTexture", 156: "TerrainData", 187: "Texture2DArray", 198: "ParticleSystem",
           199: "ParticleSystemRenderer", 213: "Sprite", 221: "AnimatorOverrideController", 224: "RectTransform",
           241: "AudioMixer", 328: "VideoClip", 329: "VideoPlayer", 687078895: "SpriteAtlas", 1953259897: "TerrainLayer"}
MAX_METADATA = 256 * 1024 * 1024


WEB_DATA = (b"UnityWebData1.0\0", b"TuanjieWebData1.0\0")  # Tuanjie is Unity's edition for China


WEB_CODE = re.compile(r"(?i)\.(wasm|framework|loader|symbols)\b")  # the other files of a WebGL build


def brotli_data(raw, limit, heads=WEB_DATA):
    """Brotli-compressed data that starts like WebGL data, or with ``heads``; None when it does not or outgrows ``limit``."""
    import brotli

    decoder, out, size = brotli.Decompressor(), [], 0
    try:
        chunk = decoder.process(raw, output_buffer_limit=1 << 24)
        while chunk or not decoder.is_finished():
            if not size and not chunk.startswith(heads):
                return None
            out.append(chunk)
            size += len(chunk)
            if size > limit or not chunk:
                return None
            chunk = decoder.process(b"", output_buffer_limit=1 << 24)
    except brotli.error:
        return None
    return b"".join(out) or None


def web_data(data):
    """[(name, bytes)] of the files in a WebGL data file, or None when it is none."""
    signature = next((item for item in WEB_DATA if data.startswith(item)), None)
    if signature is None:
        return None
    at = len(signature)
    header = struct.unpack_from("<I", data, at)[0]
    at, rows = at + 4, []
    while at < header:
        offset, size, length = struct.unpack_from("<III", data, at)
        rows.append((data[at + 12:at + 12 + length].decode("utf-8", errors="replace"), data[offset:offset + size]))
        at += 12 + length
    return rows


def version_line(text):
    """A Unity version without what some editors append after a line break, such as "2022.3.62t7\\n2"."""
    return text.split("\n", 1)[0].strip()


class Reader:
    def __init__(self, data, at=0, big=False):
        self.data, self.at, self.order = data, at, ">" if big else "<"

    def unpack(self, fmt):
        value = struct.unpack_from(self.order + fmt, self.data, self.at)
        self.at += struct.calcsize(self.order + fmt)
        return value

    def u8(self):
        return self.unpack("B")[0]

    def i16(self):
        return self.unpack("h")[0]

    def i32(self):
        return self.unpack("i")[0]

    def u32(self):
        return self.unpack("I")[0]

    def i64(self):
        return self.unpack("q")[0]

    def cstring(self, limit=4096):
        end = self.data.index(b"\0", self.at, self.at + limit)
        value = self.data[self.at:end].decode("utf-8", errors="replace")
        self.at = end + 1
        return value

    def align(self, size=4):
        self.at = (self.at + size - 1) // size * size

    def skip(self, count):
        if count < 0 or self.at + count > len(self.data):
            raise ValueError("field out of range")
        self.at += count

    def string(self, limit=4096):
        """A length-prefixed, 4-aligned string of an object's data."""
        length = self.i32()
        if not 0 <= length <= limit or self.at + length > len(self.data):
            raise ValueError("string length out of range")
        value = self.data[self.at:self.at + length].decode("utf-8", errors="replace")
        self.at += length
        self.align()
        return value


# -- compression ----------------------------------------------------------------------------------------------------


def lz4_block(source, size):
    """Decompress one LZ4 block to exactly ``size`` bytes."""
    out, at, end = bytearray(), 0, len(source)
    while at < end:
        token = source[at]
        at += 1
        literal = token >> 4
        if literal == 15:
            while True:
                extra = source[at]
                at += 1
                literal += extra
                if extra != 255:
                    break
        out += source[at:at + literal]
        at += literal
        if at >= end:
            break
        offset = source[at] | source[at + 1] << 8
        at += 2
        if not offset or offset > len(out):
            raise ValueError("invalid LZ4 match offset")
        length = token & 15
        if length == 15:
            while True:
                extra = source[at]
                at += 1
                length += extra
                if extra != 255:
                    break
        length += 4
        start = len(out) - offset
        if length <= offset:
            out += out[start:start + length]
        else:
            for index in range(length):
                out.append(out[start + index])
    if len(out) != size:
        raise ValueError("LZ4 block size mismatch")
    return bytes(out)


def _decompress(kind, raw, size):
    if kind == 0:
        return raw
    if kind in (2, 3):
        return lz4_block(raw, size)
    if kind == 1:
        properties, dictionary = raw[0], struct.unpack_from("<I", raw, 1)[0]
        filters = [dict(id=lzma.FILTER_LZMA1, dict_size=dictionary, lc=properties % 9, lp=properties // 9 % 5,
                        pb=properties // 45)]
        return lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=filters).decompress(raw[5:], size)
    raise ValueError(f"unsupported compression {kind}")


# -- UnityFS --------------------------------------------------------------------------------------------------------


@dataclass
class Node:
    path: str
    offset: int
    size: int
    flags: int


@dataclass
class Bundle:
    """A UnityFS container read from a seekable ``read(offset, size)``."""

    version: int
    unity: str
    compression: str
    nodes: list
    blocks: list = field(repr=False)
    data_offset: int = 0
    reader: object = field(default=None, repr=False)

    def node_bytes(self, node, size=None):
        """Bytes of one node, at most ``size`` from its start; only the blocks that hold them are decompressed."""
        want = node.size if size is None else min(size, node.size)
        start, end, out, position, at = node.offset, node.offset + want, bytearray(), 0, self.data_offset
        for usize, csize, flags, *placed in self.blocks:
            if position >= end:
                break
            if placed:  # format 9 names the place of every block
                at = self.data_offset + placed[0]
            if position + usize > start:
                block = _decompress(flags & 0x3F, self.reader(at, csize), usize)
                out += block[max(0, start - position):end - position]
            position += usize
            at += csize
        return bytes(out)


COMPRESSION = {0: "none", 1: "lzma", 2: "lz4", 3: "lz4hc"}


def bundle_version(head):
    """The Unity version in the first bytes of a UnityFS container, which stays readable when its contents are not."""
    if not head.startswith(b"UnityFS\0"):
        return None
    r = Reader(head, 12, big=True)
    try:
        r.cstring()
        version = version_line(r.cstring())
    except ValueError:
        return None
    return version if re.match(r"[1-9]\d*\.\d+\.\d", version) else None


def bundle(read):
    """Open a UnityFS container. ``read(offset, size)`` returns bytes of the container."""
    head = read(0, 256)
    if not head.startswith(b"UnityFS\0"):
        raise ValueError("not a UnityFS container")
    r = Reader(head, 8, big=True)
    version = r.u32()
    if not 6 <= version <= 9:
        raise ValueError(f"unsupported UnityFS format {version}")
    r.cstring()
    unity = version_line(r.cstring())
    size = r.i64()
    compressed, uncompressed, flags = r.u32(), r.u32(), r.u32()
    if version >= 7:
        r.align(16)
    at_end = flags & 0x80  # Player data (data.unity3d) keeps its block info behind the blocks
    info = read(size - compressed if at_end else r.at, compressed)
    if len(info) != compressed:
        raise ValueError("the container is cut short")
    info = _decompress(flags & 0x3F, info, uncompressed)
    data_offset = r.at + (0 if at_end else compressed)
    if flags & 0x200:
        data_offset = (data_offset + 15) // 16 * 16
    b = Reader(info, 16, big=True)
    blocks = [b.unpack("IIHq" if version >= 9 else "IIH") for _ in range(b.i32())]
    nodes = []
    for _ in range(b.i32()):
        offset, size, node_flags = b.unpack("qqI")
        nodes.append(Node(b.cstring(), offset, size, node_flags))
    kinds = {COMPRESSION.get(block[2] & 0x3F, "other") for block in blocks}
    return Bundle(version, unity, "/".join(sorted(kinds)) or "none", nodes, blocks, data_offset, read)


# -- serialized files -----------------------------------------------------------------------------------------------


@dataclass
class Serialized:
    format: int
    unity: str
    platform: int
    type_tree: bool
    objects: list          # (pathID, classID, byteStart, byteSize, scriptIndex)
    scripts: list          # (fileIndex, pathID) per script type index
    externals: list        # file names
    data_offset: int


def serialized_size(head):
    """(metadata end, file size) from the first 48 bytes, to read only what is needed."""
    r = Reader(head, 0, big=True)
    metadata, size, version, offset = r.unpack("IIII")
    if version >= 22:
        r.skip(4)
        metadata, size, offset = r.u32(), r.i64(), r.i64()
        return 48 + metadata, size
    return max(offset, 20 + metadata), size


def serialized(data):
    """Parse the metadata of one serialized file."""
    r = Reader(data, 0, big=True)
    metadata, size, version, offset = r.unpack("IIII")
    if not 9 <= version <= 23 and version != 26:
        raise ValueError(f"unsupported serialized format {version}")
    big = r.u8() != 0
    r.skip(3)
    if version >= 22:
        metadata, size, offset = r.u32(), r.i64(), r.i64()
        r.skip(8)
    if metadata > MAX_METADATA:
        raise ValueError("metadata too large")
    r.order = ">" if big else "<"
    unity = version_line(r.cstring())
    platform = r.i32()
    type_tree = r.u8() != 0
    types = []
    for _ in range(r.i32()):
        types.append(_type(r, version, type_tree, False))
    if 7 <= version < 14:
        r.i32()
    objects = []
    for _ in range(r.i32()):
        if version >= 14:
            r.align()
            path_id = r.i64()
        else:
            path_id = r.i32()
        start = r.i64() if version >= 22 else r.u32()
        byte_size = r.u32()
        type_index = r.i32()
        class_id, script = (types[type_index] if version >= 17 and 0 <= type_index < len(types) else (type_index, -1))
        if version < 17:
            class_id = r.unpack("H")[0]
        if version < 11:
            r.unpack("H")
        if 11 <= version < 17:
            script = r.i16()
        if version in (15, 16):
            r.u8()
        objects.append((path_id, class_id, offset + start, byte_size, script))
    scripts = []
    if version >= 11:
        for _ in range(r.i32()):
            index = r.i32()
            if version >= 14:
                r.align()
                scripts.append((index, r.i64()))
            else:
                scripts.append((index, r.i32()))
    externals = []
    for _ in range(r.i32()):
        if version >= 6:
            r.cstring()
        if version >= 5:
            r.skip(16)
            r.i32()
        externals.append(r.cstring())
    return Serialized(version, unity, platform, type_tree, objects, scripts, externals, offset)


def _type(r, version, type_tree, reference):
    class_id = r.i32()
    if version >= 16:
        r.u8()
    script = r.i16() if version >= 17 else -1
    if version >= 13:
        if (version < 16 and class_id < 0) or (version >= 16 and class_id == 114):
            r.skip(16)
        r.skip(16)
    if type_tree:
        if version >= 23:
            r.skip(16)  # content hash of the type tree
            r.skip(r.u32())  # the tree itself; 0 when it is stored outside the file
        elif version >= 12 or version == 10:
            nodes, strings = r.i32(), r.i32()
            if not 0 <= nodes <= 1_000_000 or not 0 <= strings <= 64 * 1024 * 1024:
                raise ValueError("type tree out of range")
            r.skip(nodes * (32 if version >= 19 else 24) + strings)
        else:
            raise ValueError("old type trees are not supported")
        if version >= 21:
            if reference:
                r.cstring(), r.cstring(), r.cstring()
            else:
                r.skip(4 * r.i32())
    return class_id, script


def mono_script(data):
    """(class name, namespace, assembly) of one MonoScript object."""
    r = Reader(data)
    r.string()
    r.i32()
    r.skip(16)
    return r.string(), r.string(), r.string()


def asset_bundle_paths(data):
    """Container paths of one AssetBundle object, with the (fileIndex, pathID) of each asset."""
    r = Reader(data)
    r.string()
    count = r.i32()
    if not 0 <= count <= 10_000_000:
        raise ValueError("preload table out of range")
    r.skip(12 * count)
    paths = []
    for _ in range(r.i32()):
        name = r.string()
        r.skip(8)
        paths.append((name, r.i32(), r.i64()))
    return paths


def resource_paths(data):
    """Paths of the Resources folder from the ResourceManager object, with each asset's (fileIndex, pathID)."""
    r = Reader(data)
    paths = []
    for _ in range(r.i32()):
        name = r.string()
        paths.append((name, r.i32(), r.i64()))
    return paths


# -- IL2CPP metadata ------------------------------------------------------------------------------------------------

METADATA_MAGIC = 0xFAB11BAF
# Table positions of the metadata versions GREA has seen: 24 to 32 (Tuanjie 2022.3.62) and, with a count for every table, 108 (Unity 6000.6)
# and 112 (6.7), which has one more table before the methods and another one before the images.
STRING_LITERALS, STRINGS = 0, 2
METHODS, TYPES, ASSEMBLIES = 5, 19, 21
COUNTED = {108: (5, 19, 22), 112: (6, 20, 24)}


def il2cpp_metadata(raw):
    """Counts from global-metadata.dat: version, types, methods, string literals, assemblies and identifier names.

    Newer layouts store an entry count with every table; older ones are counted by entry size, which is checked
    against the metadata tokens of the rows. ``exact`` tells which counts were verified. In a version newer than those
    GREA has seen, only the string literals are counted."""
    if len(raw) < 64:
        raise ValueError("metadata too short")
    magic, version = struct.unpack_from("<Ii", raw)
    if magic != METADATA_MAGIC:
        raise ValueError("metadata magic missing; the file may be encrypted or moved")
    first = struct.unpack_from("<I", raw, 8)[0]
    tables, counted = [], (first - 8) % 12 == 0 and _counted(raw, first)
    step = 12 if counted else 8
    for at in range(8, first, step):
        values = struct.unpack_from("<III" if counted else "<II", raw, at)
        tables.append(values if counted else (*values, None))
    methods, types, assemblies = COUNTED.get(max(version, 108), (None,) * 3) if counted else (METHODS, TYPES, ASSEMBLIES)
    if len(tables) <= (assemblies or ASSEMBLIES):
        raise ValueError("metadata header too short")
    result = dict(version=version, bytes=len(raw), counted=counted)

    def count(index, sizes, token, location):
        if index is None:  # a newer layout: the tables may have moved
            return None, False
        offset, size, rows = tables[index]
        if rows is not None:
            return rows, True
        for entry in sizes:
            if size % entry == 0 and size and _tokens(raw, offset, size // entry, entry, token):
                return size // entry, True
        # Version 32 packs its rows to the byte; the running numbers of the tokens tell their size.
        for entry in range(sizes.start // 2, sizes.stop):
            if size and size % entry == 0 and _running_tokens(raw, offset, size // entry, entry, token):
                return size // entry, True
        return None, False

    result["types"], exact_types = count(types, range(80, 132, 4), 0x02, "types")
    result["methods"], exact_methods = count(methods, range(24, 52, 4), 0x06, "methods")
    offset, size, rows = tables[STRING_LITERALS]
    result["stringLiterals"] = rows if rows is not None else (size // 8 if size % 8 == 0 else None)
    offset, size, rows = tables[assemblies] if assemblies else (0, 1, None)
    result["assemblies"] = rows if rows is not None else (size // 64 if size % 64 == 0 else None)
    offset, size, _ = tables[STRINGS]
    names = raw[offset:offset + size].split(b"\0")
    result["names"] = [name.decode("utf-8", errors="replace") for name in names if name]
    result["exact"] = dict(types=exact_types, methods=exact_methods, stringLiterals=counted or version <= 32)
    return result


def _counted(raw, first):
    previous = first
    for at in range(8, first, 12):
        offset, size, rows = struct.unpack_from("<III", raw, at)
        if offset < previous or offset + size > len(raw) or (rows and size % rows and size // rows > 4096):
            return False
        previous = offset
    return True


def _tokens(raw, offset, rows, entry, token):
    if rows < 1:
        return False
    sample = range(0, rows, max(1, rows // 64))
    for field in range(0, entry, 4):
        if all(struct.unpack_from("<I", raw, offset + index * entry + field)[0] >> 24 == token for index in sample):
            return True
    return False


def _running_tokens(raw, offset, rows, entry, token):
    """Whether rows of this size hold a token that counts up from row to row, at whatever byte it starts."""
    if rows < 32:
        return False
    sample = range(0, rows - 1, max(1, rows // 128))
    for field in range(entry - 3):
        steps = 0
        for index in sample:
            at = offset + index * entry + field
            value, following = struct.unpack_from("<I", raw, at)[0], struct.unpack_from("<I", raw, at + entry)[0]
            if value >> 24 != token:
                break
            steps += following - value == 1
        else:
            if steps >= 0.5 * len(sample):
                return True
    return False


# -- .NET assemblies ------------------------------------------------------------------------------------------------


def dotnet_tables(raw):
    """(TypeDef rows, MethodDef rows, identifier names) of a managed DLL."""
    if raw[:2] != b"MZ":
        raise ValueError("not a PE file")
    pe = struct.unpack_from("<I", raw, 0x3C)[0]
    if raw[pe:pe + 4] != b"PE\0\0":
        raise ValueError("not a PE file")
    sections, optional = struct.unpack_from("<HxxxxxxxxxxxxH", raw, pe + 6)
    magic = struct.unpack_from("<H", raw, pe + 24)[0]
    directories = pe + 24 + (96 if magic == 0x10B else 112)
    clr_rva = struct.unpack_from("<I", raw, directories + 14 * 8)[0]
    table = pe + 24 + optional

    def offset(rva):
        for index in range(sections):
            at = table + 40 * index
            size, address, raw_size, raw_at = struct.unpack_from("<IIII", raw, at + 8)
            if address <= rva < address + max(size, raw_size):
                return rva - address + raw_at
        raise ValueError("address outside the sections")
    clr = offset(clr_rva)
    root = offset(struct.unpack_from("<I", raw, clr + 8)[0])
    if raw[root:root + 4] != b"BSJB":
        raise ValueError("no CLI metadata")
    length = struct.unpack_from("<I", raw, root + 12)[0]
    count_at = root + 16 + length + 2
    streams, at = {}, count_at + 2
    for _ in range(struct.unpack_from("<H", raw, count_at)[0]):
        stream_offset, stream_size = struct.unpack_from("<II", raw, at)
        end = raw.index(b"\0", at + 8)
        streams[raw[at + 8:end].decode("ascii")] = (root + stream_offset, stream_size)
        at = at + 8 + ((end - (at + 8)) // 4 + 1) * 4
    tables_at = streams.get("#~", streams.get("#-"))[0]
    valid = struct.unpack_from("<Q", raw, tables_at + 8)[0]
    rows, at = {}, tables_at + 24
    for bit in range(64):
        if valid >> bit & 1:
            rows[bit] = struct.unpack_from("<I", raw, at)[0]
            at += 4
    names = []
    if "#Strings" in streams:
        start, size = streams["#Strings"]
        names = [name.decode("utf-8", errors="replace") for name in raw[start:start + size].split(b"\0") if name]
    return rows.get(2, 0), rows.get(6, 0), names
