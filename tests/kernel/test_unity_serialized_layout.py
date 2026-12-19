"""Serialized files of Unity 6000.7 rewritten in format 22: self-made files, whole and damaged. No Unity library needed."""
import struct
from pathlib import Path

import pytest

from grea.features.analyze.unity_files import bundle, lz4_block, serialized
from grea.kernel import unity_serialized_layout as layout, unityfs_layout

BUNDLE = Path(__file__).resolve().parents[1] / "fixtures/unity-content/unity-6000.7.bundle"


def content():
    raw = BUNDLE.read_bytes()
    container = bundle(lambda offset, size: raw[offset:offset + size])
    (node,) = [node for node in container.nodes if node.flags & 4]
    return container.node_bytes(node)


FILE = content()
METADATA = 48 + struct.unpack_from(">I", FILE, 20)[0]


def test_objects_and_scripts_stay_the_same():
    before, after = serialized(FILE), serialized(layout.to_format_22(FILE))
    assert (before.format, after.format) == (26, 22)
    assert (after.unity, after.platform, after.type_tree, after.scripts, after.externals) == (
        before.unity, before.platform, before.type_tree, before.scripts, before.externals)
    assert [(row[0], row[1], row[4]) for row in after.objects] == [(row[0], row[1], row[4]) for row in before.objects]
    moved = 0
    for old, new in zip(before.objects, after.objects, strict=True):
        a, b = FILE[old[2]:old[2] + old[3]], layout.to_format_22(FILE)[new[2]:new[2] + new[3]]
        assert a == b or old[1] == 114 and a != b
        moved += a != b
    assert moved == 4  # the three tables with [SerializeReference] fields and the component with one


def test_only_format_26_is_rewritten():
    assert layout.version(FILE) == 26 and layout.version(layout.to_format_22(FILE)) == 22
    assert layout.version(b"UnityFS\0" + bytes(60)) is None and layout.version(b"short") is None
    for found in (22, 23, 25, 27):
        with pytest.raises(layout.LayoutError, match="not serialized file format 26"):
            layout.to_format_22(FILE[:8] + struct.pack(">I", found) + FILE[12:])


def changed(at, data):
    return FILE[:at] + data + FILE[at + len(data):]


def test_what_was_never_verified_is_refused():
    tree = FILE.index(b"mhtt")
    cases = {
        "big-endian": changed(16, b"\1"), "newer type tree": changed(tree + 4, struct.pack("<i", 34)), "magic": changed(tree, b"mhtu"),
        "tree outside the file": changed(tree - 4, bytes(4)), "huge tree": changed(tree - 4, struct.pack("<i", 2**30)),
        "negative tree": changed(tree - 4, struct.pack("<i", -5)), "cut off": FILE[:-40], "longer": FILE + bytes(40),
        "name that is not text": changed(FILE.index(b"m_PreloadTable"), b"\xff"),
    }
    for name, raw in cases.items():
        with pytest.raises(layout.LayoutError):
            layout.to_format_22(raw), name


def test_damaged_metadata_never_loses_objects():
    """A changed byte anywhere in the metadata gives an error or a file with all objects."""
    expected = len(serialized(FILE).objects)
    refused = 0
    for at in range(0, METADATA, 5):
        try:
            result = layout.to_format_22(changed(at, bytes([FILE[at] ^ 0xFF])))
        except layout.LayoutError:
            refused += 1
            continue
        assert len(serialized(result).objects) == expected, at
    assert refused > METADATA // 20


def test_damaged_references_are_refused():
    info = serialized(FILE)
    path, kind, start, size, _ = next(row for row in info.objects if b"Fixture.Deep" in FILE[row[2]:row[2] + row[3]] and row[1] == 114)
    table = FILE.index(b"\3\0\0\0", start + 28)
    for at, value in ((table, 4), (table + 4, 2**30), (table + 8, 2**30), (table + 8, -1)):
        with pytest.raises(layout.LayoutError):
            layout.to_format_22(changed(at, struct.pack("<i", value)))


def test_a_container_is_packed_again_with_other_content():
    raw = BUNDLE.read_bytes()
    unused = lambda data: (_ for _ in ()).throw(AssertionError("no LZMA here"))
    seen = []
    result = unityfs_layout.repack(raw, lambda data, size: lz4_block(bytes(data), size), unused,
                                   lambda name, data: seen.append((name, len(data))) or data + b"more")
    container = bundle(lambda offset, size: result[offset:offset + size])
    assert container.version == 8 and [(node.path, node.size) for node in container.nodes] == [(name, size + 4) for name, size in seen]
    (node,) = [node for node in container.nodes if node.flags & 4]
    assert container.node_bytes(node) == FILE + b"more"
    with pytest.raises(unityfs_layout.LayoutError, match="another length"):
        unityfs_layout.repack(raw, lambda data, size: lz4_block(bytes(data), size)[:-1 if size > 1000 else None], unused, lambda name, data: data)
