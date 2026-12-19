"""Rewrite a Unity serialized file of format 26 in the format 22 layout, for readers that do not know format 26.

Unity 6000.5 put a content hash and a size before every type tree (format 23). Unity 6.7 (format 26, type tree format
33) also stores a nested type that several types share only once, after the reference types, and refers to it by hash.
Format 22 has neither, so every shared type is put back where it is used.

One kind of object data changed as well: scripts with ``[SerializeReference]`` fields. The referenced values moved from the
end of the object to the place before its first own field, their types are listed once instead of with every value, and the
type tree only marks the place. Those objects are written the old way too. All other object data, the object identities and
the script and external references are not changed. Files without type trees have no such mark; there the data stays as it is.

The input is untrusted: every count, size and offset is checked before it is used, anything that was not seen in files
made by Unity is refused, and nothing is guessed. No Unity library is needed.
"""

import struct
from dataclasses import dataclass

OLD, NEW, TYPE_TREE = 22, 26, 33
MAGIC = b"mhtt"
SHARED = 32               # flag of a node whose children are stored as a shared type
COMMON = 0x80000000       # flag of a name that is an offset into Unity's built-in string table
REFERENCED = 16           # flag of the node in front of which the values of [SerializeReference] fields are stored
MONO_BEHAVIOUR = 114
HEADER = struct.Struct(">IIII?3xIqqq")
NODE = struct.Struct("<hBBIIiiiQ")
OBJECT = struct.Struct("<qqIi")
REFERENCE = struct.Struct("<qiI")
NEW_REFERENCES, OLD_REFERENCES = 3, 2
DATA_START = 4096         # Unity starts the objects here, or at the next multiple of 16 after longer metadata
NODES = 4_000_000         # nodes of all type trees of one file once the shared types are back in place
SCRIPT_HEAD = (12, 1, 12, -1)  # sizes of m_GameObject, m_Enabled, m_Script and m_Name, the fields of every script
_TEXT = ((b"Array", b"Array", -1, 1, 0x4001), (b"int", b"size", 4, 0, 0), (b"char", b"data", 1, 0, 0))
# The field the old layout adds for the referenced values: level, then type, name, size, flags, meta flags.
REGISTRY = (
    (1, b"ManagedReferencesRegistry", b"references", -1, 4, 0x8001), (2, b"int", b"version", 4, 0, 0),
    (2, b"vector", b"RefIds", -1, 0, 0x8000), (3, b"Array", b"Array", -1, 1, 0xC000), (4, b"int", b"size", 4, 0, 0),
    (4, b"ReferencedObject", b"data", -1, 0, 0x8000), (5, b"SInt64", b"rid", 8, 0, 0),
    (5, b"ReferencedManagedType", b"type", -1, 0, 0x208000),
    *((level, *row) for name in (b"class", b"ns", b"asm")
      for level, row in zip((6, 7, 8, 8), ((b"string", name, -1, 0, 0x8000), *_TEXT), strict=True)),
    (5, b"ReferencedObjectData", b"data", 0, 0, 0),
)


class LayoutError(ValueError):
    """The file is damaged, or not laid out the way this module has verified."""


def _require(condition, reason):
    if not condition:
        raise LayoutError(reason)


@dataclass(frozen=True)
class Tree:
    nodes: tuple       # NODE tuples
    strings: bytes
    shared: tuple      # hashes the nodes with the SHARED flag refer to by position


class _Reader:
    def __init__(self, raw, at, end):
        self.raw, self.at, self.end = raw, at, end

    def take(self, size):
        _require(0 <= size <= self.end - self.at, "the data is cut off")
        self.at += size
        return self.raw[self.at - size:self.at]

    def number(self, kind="i"):
        return struct.unpack("<" + kind, self.take(struct.calcsize("<" + kind)))[0]

    def count(self, smallest):
        value = self.number()
        _require(0 <= value <= (self.end - self.at) // smallest, "a count does not fit the data")
        return value

    def text(self):
        end = self.raw.find(b"\0", self.at, self.end)
        _require(end >= 0, "a name does not end")
        return self.take(end + 1 - self.at)

    def string(self):
        """A string of object data, with its length and the padding behind it."""
        start = self.at
        self.take(self.count(1))
        self.align()
        return self.raw[start:self.at]

    def align(self):
        _require(not any(self.take(-self.at % 4)), "there is data in the padding")


def version(raw):
    """The serialized file format in a plain header, or None when the bytes are not one."""
    if len(raw) < HEADER.size:
        return None
    metadata, size, found, data, big, *_ = HEADER.unpack_from(raw)
    return found if found >= OLD and not (metadata or size or data) else None


def _tree(reader):
    """One ``hash, size, type tree`` record. The tree is None when Unity kept it outside the file."""
    identity, size = reader.take(16), reader.number("I")
    if not size:
        return identity, None
    record = _Reader(reader.raw, reader.at, reader.at + len(reader.take(size)))
    _require(record.take(4) == MAGIC and record.number() == TYPE_TREE, f"not type tree format {TYPE_TREE}")
    count, length = record.number(), record.number()
    _require(0 < count <= size // NODE.size and 0 <= length <= size, "a type tree does not fit its record")
    nodes = tuple(NODE.iter_unpack(record.take(count * NODE.size)))
    strings = record.take(length)
    _require(not strings or strings.endswith(b"\0"), "the names of a type tree do not end")
    try:
        strings.decode("utf-8")  # the native code of UnityPy 1.25.4 crashes the process on anything else
    except UnicodeDecodeError as error:
        raise LayoutError("a name in a type tree is not text") from error
    shared = tuple(record.take(16) for _ in range(record.count(16)))
    _require(record.at == record.end, "there is data after a type tree")
    for position, (_, level, _, kind, name, *_rest) in enumerate(nodes):
        _require(level == 0 if not position else 0 < level <= nodes[position - 1][1] + 1, "a type tree has a broken hierarchy")
        _require(all(value & COMMON or value < length for value in (kind, name)), "a name lies outside its type tree")
    return identity, Tree(nodes, strings, shared)


class _Shared:
    """Types written once for the whole file, and the trees with them back in place."""

    def __init__(self, trees):
        self.trees, self.used, self.total = trees, set(), 0

    def expand(self, tree, script, reference_type=False):
        """``(blob, referenced)``: the format 22 blob of a tree, ``node count, names length, nodes, names``, and whether
        the objects of this type store the values of ``[SerializeReference]`` fields in front of their own fields.

        A referenced type with such fields is marked too, but what it refers to is stored with the script's values."""
        nodes, names, offsets, fields, marked = [], bytearray(), {}, [], []

        def text(value):
            if value not in offsets:
                offsets[value] = len(names)
                names.extend(value)
            return offsets[value]

        def name(strings, value):
            if value & COMMON:
                return value
            return text(strings[value:strings.index(b"\0", value) + 1])

        def add(tree, base, above, skip):
            for position, (revision, level, flags, kind, label, size, _, meta, reference) in enumerate(tree.nodes[skip:], skip):
                following = tree.nodes[position + 1][1] if position + 1 < len(tree.nodes) else 0
                if flags & SHARED:
                    _require(reference < len(tree.shared) and following <= level, "a shared type is referred to the wrong way")
                    identity, reference = tree.shared[reference], 0
                    _require(identity in self.trees and identity not in above, "a shared type is missing or contains itself")
                if base + level == 1:
                    fields.append(size)
                if flags & REFERENCED:
                    _require(base + level == 1 and not marked and (reference_type or script and tuple(fields[:-1]) == SCRIPT_HEAD),
                             "referenced values are stored at a place that was never verified")
                    marked.append(len(nodes))
                self.total += 1
                _require(self.total <= NODES and base + level < 256, "the type trees are larger than supported")
                nodes.append(NODE.pack(revision, base + level, flags & ~(SHARED | REFERENCED), name(tree.strings, kind),
                                       name(tree.strings, label), size, len(nodes), meta, reference))
                if flags & SHARED:
                    self.used.add(identity)
                    add(self.trees[identity], base + level, (*above, identity), 1)

        add(tree, 0, (), 0)
        if marked:
            nodes += [NODE.pack(1, level, flags, text(kind + b"\0"), text(label + b"\0"), size, len(nodes) + position, meta, 0)
                      for position, (level, kind, label, size, flags, meta) in enumerate(REGISTRY)]
        return struct.pack("<ii", len(nodes), len(names)) + b"".join(nodes) + bytes(names), bool(marked and not reference_type)


def _old_references(raw):
    """One script object with the values of its ``[SerializeReference]`` fields at the end, every value with its type."""
    reader = _Reader(raw, 0, len(raw))
    reader.take(28)  # m_GameObject, m_Enabled and m_Script
    reader.string()
    start = reader.at
    _require(reader.number() == NEW_REFERENCES, "referenced values have an unknown layout")
    size = reader.number("I")
    values = _Reader(raw, reader.at, reader.at + len(reader.take(size)))
    types = [b"".join(values.string() for _ in range(3)) for _ in range(values.count(12))]
    rows = [REFERENCE.unpack(values.take(REFERENCE.size)) for _ in range(values.count(REFERENCE.size))]
    result = []
    for identity, kind, length in rows:
        _require(-1 <= kind < len(types) and (kind >= 0 or not length), "a referenced value has no type")
        result.append((identity, types[kind] if kind >= 0 else bytes(12), values.take(length)))
        _require(not length % 4, "a referenced value is not aligned")
    _require(values.at == values.end, "there is data after the referenced values")
    result.sort(key=lambda row: row[0])  # the order of the old layout
    return b"".join((raw[:start], raw[reader.at:], struct.pack("<ii", OLD_REFERENCES, len(result)),
                     *(struct.pack("<q", identity) + kind + value for identity, kind, value in result)))


def _types(reader, trees, reference):
    """``(bytes before the type tree, the tree, bytes after it)`` of every type."""
    result = []
    for _ in range(reader.count(23)):
        start = reader.at
        kind, _, script = reader.number(), reader.take(1), reader.number("h")
        if script >= 0 if reference else kind == MONO_BEHAVIOUR:
            reader.take(16)
        reader.take(16)
        head, tree, start = reader.raw[start:reader.at], None, reader.at
        if trees:
            _, tree = _tree(reader)
            _require(tree is not None, "a type tree is stored outside the file")
            start = reader.at
            if reference:
                for _ in range(3):
                    reader.text()
            else:
                reader.take(4 * reader.count(4))
        result.append((head, tree, reader.raw[start:reader.at]))
    return result


def _check_objects(objects, size, types):
    """Objects lie one after the other up to the end of the file, so a damaged table cannot hide any of them."""
    end = 0
    for start, length, kind in sorted(row[1:] for row in OBJECT.iter_unpack(objects)):
        _require(end <= start < end + 16 and 0 <= kind < types, "the objects do not follow each other")
        end = start + length
    _require(end <= size < end + 16, "objects are missing or lie outside the file")


def _move_references(raw, data, objects, moved):
    """``(object table, object data)`` with the objects of the ``moved`` types in the old layout."""
    if not moved:
        return objects, raw[data:]
    rows, body = list(OBJECT.iter_unpack(objects)), bytearray()
    for position in sorted(range(len(rows)), key=lambda index: rows[index][1]):
        identity, start, length, kind = rows[position]
        value = raw[data + start:data + start + length]
        if kind in moved:
            value = _old_references(value)
        body += bytes(-len(body) % 16)
        rows[position] = identity, len(body), len(value), kind
        body += value
    return b"".join(OBJECT.pack(*row) for row in rows), bytes(body)


def to_format_22(raw):
    """The same serialized file with format 22 metadata. Raises LayoutError for everything not verified."""
    raw = bytes(raw)
    _require(version(raw) == NEW, f"not serialized file format {NEW}")
    *_, big, metadata, size, data, unknown = HEADER.unpack_from(raw)
    _require(not big, "big-endian files are not verified")
    _require(size == len(raw) and HEADER.size + metadata <= data <= size, "the header does not fit the file")
    reader = _Reader(raw, HEADER.size, HEADER.size + metadata)
    revision, platform, trees = reader.text(), reader.take(4), reader.take(1)
    _require(trees in (b"\0", b"\1"), "the header does not say whether there are type trees")
    trees = trees == b"\1"
    types = _types(reader, trees, False)
    count = reader.count(OBJECT.size)
    reader.align()
    objects = reader.take(count * OBJECT.size)
    _check_objects(objects, size - data, len(types))
    scripts = []
    for _ in range(reader.count(12)):
        index = reader.take(4)
        reader.align()
        scripts.append(index + reader.take(8))
    start = reader.at
    for _ in range(reader.count(22)):
        reader.text(), reader.take(20), reader.text()
    externals = reader.raw[start:reader.at]
    references = _types(reader, trees, True)
    records = [_tree(reader) for _ in range(reader.count(20))]
    shared = _Shared(dict(records))
    _require(len(shared.trees) == len(records) and all(shared.trees.values()), "a shared type is repeated or empty")
    user = reader.text()
    _require(reader.at == reader.end, "there is data after the metadata")

    out = bytearray(HEADER.size)

    def align():
        out.extend(bytes(-len(out) % 4))

    def write_types(rows, reference_types):
        moved = set()
        out.extend(struct.pack("<i", len(rows)))
        for position, (head, tree, tail) in enumerate(rows):
            script = struct.unpack_from("<i", head)[0] == MONO_BEHAVIOUR
            blob, referenced = shared.expand(tree, script, reference_types) if tree is not None else (b"", False)
            if referenced:
                moved.add(position)
            out.extend(head + blob + tail)
        return moved

    out += revision + platform + (b"\1" if trees else b"\0")
    moved = write_types(types, False)
    objects, body = _move_references(raw, data, objects, moved)
    out += struct.pack("<i", count)
    if count:
        align()
    out += objects + struct.pack("<i", len(scripts))
    for row in scripts:
        out += row[:4]
        align()
        out += row[4:]
    out += externals
    write_types(references, True)
    _require(shared.used == set(shared.trees), "a shared type is not used")
    out += user
    used = len(out) - HEADER.size
    start = max(DATA_START, -(-len(out) // 16) * 16)
    out += bytes(start - len(out)) + body
    HEADER.pack_into(out, 0, 0, 0, OLD, 0, False, used, len(out), start, unknown)
    return bytes(out)
