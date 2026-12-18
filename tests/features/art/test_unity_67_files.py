"""Reading Unity 6000.7 files for the art gate: self-made bundles built by Unity 6000.7.1f1, whole and damaged."""

import json
import struct
import threading
from pathlib import Path

import pytest
from PIL import Image

from grea.contracts.art import BLOCK, REVIEW
from grea.features.art import inventory, library
from grea.features.build import release_art, unity_67_files
from grea.kernel import image_fingerprint as marks, unityfs_layout
from grea.kernel.io import write_json
from grea.recovery.unity import unity_source_formats

from .samples import draw, put
from .test_release_art import gate, hashes, web_build

pytest.importorskip("UnityPy")
FOLDER = Path(__file__).resolve().parents[2] / "fixtures/unity-6000.7"
BUNDLES = {"type trees": FOLDER / "pictures.bundle", "no type trees": FOLDER / "pictures-no-type-trees.bundle"}
PICTURES = {"plain": (32, 32), "astc": (48, 48), "small": (96, 80), "Atlas/one": (40, 40), "Atlas/two": (40, 40)}


def lz4(data, size):
    from UnityPy.helpers.CompressionHelper import decompress_lz4

    return decompress_lz4(data, size)


def content(raw):
    """(container, decoded bytes of its one serialized file)."""
    found = unityfs_layout.parse(raw, lz4)
    data = b"".join(lz4(raw[found.data + offset:found.data + offset + packed], size) if flags & 63 else raw[found.data + offset:found.data + offset + packed]
                    for size, packed, flags, offset in found.blocks)
    (name, offset, size), = found.nodes
    return name, data[offset:offset + size]


def packed(name, data):
    """A format 9 container that holds ``data`` uncompressed."""
    info = bytes(16) + struct.pack(">i", 1) + struct.pack(">IIHq", len(data), len(data), 64, 0) + struct.pack(">i", 1)
    info += struct.pack(">qqI", 0, len(data), 4) + name.encode() + b"\0"
    head = b"UnityFS\0" + struct.pack(">I", 9) + b"5.x.x\0" + b"6000.7.1f1\0"
    start = (len(head) + 35) // 16 * 16
    at = (start + len(info) + 15) // 16 * 16
    return (head + struct.pack(">qIII", at + len(data), len(info), len(info), 0x240)).ljust(start, b"\0") + info.ljust(at - start, b"\0") + data


def refused(raw):
    try:
        unity_67_files.open_file(raw)
    except Exception:
        return True
    return False


def names(env):
    return sorted((obj.type.name, obj.read().m_Name) for obj in env.objects if obj.type.name in ("Texture2D", "Sprite", "SpriteAtlas"))


@pytest.mark.parametrize("bundle", BUNDLES)
def test_every_picture_is_read_and_looks_like_its_source(bundle):
    raw = BUNDLES[bundle].read_bytes()
    env = unity_67_files.open_file(raw)
    assert [title for kind, title in names(env) if kind == "Sprite"] == ["astc", "one", "plain", "small", "two"]
    seen = {obj.read().m_Name: obj.read().image for obj in env.objects if obj.type.name == "Texture2D"}
    assert {title: image.size for title, image in seen.items() if not title.startswith("sactx")} == {"plain": (32, 32), "astc": (48, 48), "small": (64, 53)}
    for title in ("plain", "astc", "small"):
        (score, _), = marks.Index([("art", marks.take(draw("fixture " + title, PICTURES[title])), ())]).best(marks.take(seen[title]))
        assert score > BLOCK, title
    # The same container with its content stored uncompressed opens just the same.
    assert names(unity_67_files.open_file(packed(*content(raw)))) == names(env)


def test_only_the_verified_combination_is_accepted():
    raw = BUNDLES["type trees"].read_bytes()
    assert unity_67_files.supported(unity_source_formats.container_facts(raw))
    for version, revision in ((9, "6000.8.0f1"), (9, "6000.6.2f1"), (10, "6000.7.1f1"), (8, "6000.7.1f1"), (9, "0.0.0"), (9, None)):
        assert not unity_67_files.supported(dict(bundleFormat=version, unityRevision=revision)), (version, revision)
    name, data = content(raw)
    tree = data.index(b"mhtt")
    revision = data.index(b"6000.7.1f1")
    changed = {
        "newer serialized format": data[:8] + struct.pack(">I", 27) + data[12:], "older serialized format": data[:8] + struct.pack(">I", 23) + data[12:],
        "newer type tree": data[:tree + 4] + struct.pack("<i", 34) + data[tree + 8:], "other magic": data[:tree] + b"mhtu" + data[tree + 4:],
        "other Unity": data[:revision] + b"6000.8.1f1" + data[revision + 10:],
        "type tree beyond the file": data[:tree - 4] + struct.pack("<i", 2**30) + data[tree:], "negative type tree": data[:tree - 4] + struct.pack("<i", -5) + data[tree:],
        "type tree one byte short": data[:tree - 4] + struct.pack("<i", struct.unpack_from("<i", data, tree - 4)[0] - 1) + data[tree:],
        "cut off": data[:-200], "longer": data + bytes(64), "not a serialized file": b"\0" * len(data),
    }
    assert not refused(packed(name, data))
    assert [reason for reason, value in changed.items() if not refused(packed(name, value))] == []
    with pytest.raises(unity_67_files.UnverifiedFile, match="not a serialized file"):
        unity_67_files.open_file(packed(name, b"just some text, long enough to be looked at " * 20))


def test_missing_objects_are_noticed():
    """A damaged object list would otherwise open without an error and simply show fewer pictures."""
    name, data = content(BUNDLES["no type trees"].read_bytes())
    env = unity_67_files.open_file(packed(name, data))
    count = len(env.objects)
    first = next(iter(env.objects))
    entry = struct.pack("<q", first.path_id) + struct.pack("<q", first.byte_start - first.assets_file.header.data_offset)
    at = data.index(entry)
    while struct.unpack_from("<i", data, at - 4)[0] != count:  # the list is aligned after its count
        at -= 1
    for wrong in (0, -1, count - 1):
        assert refused(packed(name, data[:at - 4] + struct.pack("<i", wrong) + data[at:])), wrong


@pytest.mark.parametrize("bundle", BUNDLES)
def test_damage_to_headers_and_tables_gives_an_error_or_the_same_pictures(bundle):
    raw = BUNDLES[bundle].read_bytes()
    found = unityfs_layout.parse(raw, lz4)
    expected = names(unity_67_files.open_file(raw))
    for at in range(8, found.data):
        for value in (raw[at] ^ 0xFF, raw[at] ^ 1):
            try:
                env = unity_67_files.open_file(raw[:at] + bytes([value]) + raw[at + 1:])
            except Exception:
                continue
            assert names(env) == expected, at
    name, data = content(raw)
    metadata = 48 + struct.unpack_from(">I", data, 20)[0]
    for at in range(0, metadata, 7 if bundle == "type trees" else 1):
        try:
            env = unity_67_files.open_file(packed(name, data[:at] + bytes([data[at] ^ 0xFF]) + data[at + 1:]))
            found = names(env)
        except Exception:
            continue
        # No object gets lost. One whose class number itself was changed is there as something else.
        assert len(found) == len(expected) or {obj.type.name for obj in env.objects} - {"AssetBundle", "Texture2D", "Sprite", "SpriteAtlas"}, at


def test_unitypy_reads_other_files_with_its_own_function_before_during_and_after(monkeypatch):
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode

    original = TypeTreeNode.__dict__["parse_blob"]
    older = (FOLDER.parent / "unity-6000.6/fixture.bundle").read_bytes()
    seen = {}

    def elsewhere():
        env = unity_source_formats.load(older)
        seen["trees"] = [kind.node is not None for file in unity_source_formats._members(env.file) for kind in file.types]

    parse = unityfs_layout.to_format_8
    with unity_67_files._type_trees_skipped():
        assert TypeTreeNode.__dict__["parse_blob"] is not original
        thread = threading.Thread(target=elsewhere)
        thread.start()
        thread.join()
    assert seen["trees"] and all(seen["trees"])
    assert TypeTreeNode.__dict__["parse_blob"] is original
    monkeypatch.setattr(unityfs_layout, "to_format_8", lambda raw, decode: parse(raw, decode)[:-100])
    with pytest.raises(Exception):
        unity_67_files.open_file(BUNDLES["type trees"].read_bytes())
    assert TypeTreeNode.__dict__["parse_blob"] is original
    # Recovery and analysis keep refusing these files.
    with pytest.raises(unity_source_formats.UnsupportedUnitySource):
        unity_source_formats.load(BUNDLES["type trees"].read_bytes())


# -- the gate ------------------------------------------------------------------------------------------------------


@pytest.fixture
def originals(tmp_path):
    pictures = {name: draw("fixture " + name, size) for name, size in PICTURES.items()}
    for name, image in pictures.items():
        put(tmp_path / "Original", f"Assets/Fixture/{name}.png", image)
    (tmp_path / "list").mkdir(), (tmp_path / "library").mkdir()
    write_json(tmp_path / "list/inventory.json", inventory.inventory(tmp_path / "Original"))
    library.create(tmp_path / "list", tmp_path / "library")
    return pictures


@pytest.mark.parametrize("place", ["player", "remote"])
def test_originals_are_found_by_the_pictures_alone(place, originals, tmp_path, capsys):
    raw = BUNDLES["no type trees" if place == "player" else "type trees"].read_bytes()
    build = web_build(tmp_path / "build", raw if place == "player" else b"", {}, remote={} if place == "player" else {"ServerData/art": raw})
    report, code = gate(capsys, tmp_path, build)
    assert (code, report["verdict"], report["review"], report["notChecked"]) == (1, "residue", [], [])
    found = {row["originalPaths"][0]: row for row in report["residue"]}
    assert sorted(found) == sorted(f"Assets/Fixture/{name}.png" for name in PICTURES)
    start = "Build/player.data/data.unity3d/CAB-" if place == "player" else "ServerData/art/CAB-"
    for name in PICTURES:
        row = found[f"Assets/Fixture/{name}.png"]
        assert "file" not in row["foundBy"] and all(spot["file"].startswith(start) for spot in row["places"])
        assert any(spot.get("loadPath") == f"assets/fixture/{name.lower()}.png" for spot in row["places"]), row
        assert [spot["atlas"] for spot in row["places"] if "atlas" in spot] == (["Pack"] if "Atlas" in name else [])


def test_the_same_build_is_clean_for_a_library_of_other_pictures(tmp_path, capsys):
    for name, size in PICTURES.items():
        put(tmp_path / "Original", f"Assets/Other/{name}.png", draw("another " + name, size))
    (tmp_path / "list").mkdir(), (tmp_path / "library").mkdir()
    write_json(tmp_path / "list/inventory.json", inventory.inventory(tmp_path / "Original"))
    library.create(tmp_path / "list", tmp_path / "library")
    build = web_build(tmp_path / "build", BUNDLES["no type trees"].read_bytes(), {}, remote={"ServerData/art": BUNDLES["type trees"].read_bytes()})
    report, code = gate(capsys, tmp_path, build)
    assert (code, report["verdict"], report["notChecked"]) == (0, "clean", []) and report["checked"]["textures"] == 8 and report["checked"]["sprites"] == 4


def test_damaged_and_newer_files_are_not_checked(originals, tmp_path, capsys):
    raw = BUNDLES["type trees"].read_bytes()
    name, data = content(raw)
    tree = data.index(b"mhtt")
    cases = {"cut": raw[:-500], "table": raw[:80] + bytes(8) + raw[88:], "serialized": packed(name, data[:8] + struct.pack(">I", 27) + data[12:]),
             "tree": packed(name, data[:tree + 4] + struct.pack("<i", 34) + data[tree + 8:]),
             "container": raw[:8] + struct.pack(">I", 10) + raw[12:], "unity": raw.replace(b"6000.7.1f1", b"6000.8.1f1", 1)}
    for title, value in cases.items():
        for place in ("player", "remote"):
            build = web_build(tmp_path / f"{title} {place}", value if place == "player" else b"", {}, remote={} if place == "player" else {"ServerData/art": value})
            report, code = gate(capsys, tmp_path, build)
            assert (code, report["verdict"], len(report["notChecked"])) == (3, "not_checked", 1), (title, place, report)


def test_a_picture_whose_pixels_are_cut_off_is_not_checked(originals, tmp_path, capsys, monkeypatch):
    from UnityPy.classes import Texture2D

    whole = Texture2D.get_image_data
    monkeypatch.setattr(Texture2D, "get_image_data", lambda self: whole(self)[:100])
    report, code = gate(capsys, tmp_path, web_build(tmp_path / "build", BUNDLES["no type trees"].read_bytes(), {}))
    assert code == 3 and report["residue"] == [] and len(report["notChecked"]) >= 4
