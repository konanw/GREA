"""LayaAir resource adapter: synthetic-sample checks for the mesh decoder and export.

Every sample here is built from code (a tiny quad mesh, a repaired config archive and
a handful of magic-number headers); no real game data is used.
"""

import contextlib
import io
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.laya import EXPORT_DOCUMENT
from grea.recovery.laya import classify, json_category, parse_model, write_glb
from grea.recovery.laya import baked, prefab
from grea.recovery.scene3d import linalg
from grea.recovery.laya.animation import parse_clip
from grea.recovery.laya.character import baked_animation, resolve as resolve_character
from grea.recovery.laya.classify import Kind
from grea.recovery.laya.config_archive import ConfigArchiveError, entries
from grea.recovery.laya.export import export
from grea.recovery.laya.model import LayaModelError, LayaUnsupported
from grea.recovery.laya.skin import global_joints


def _rstr(text):
    raw = text.encode("utf-8")
    return struct.pack("<H", len(raw)) + raw


def build_skinned_lm(version="LAYAMODEL:0501", *, bones, bone_map, blend_indices, blend_weights):
    """A LAYAMODEL quad with BLENDINDICES/BLENDWEIGHT and one SUBMESH segment.

    The segment carries ``bone_map`` (local bone index -> global ``bones`` index);
    pass ``[1, 2, 3]`` to mimic a baked mesh's placeholder map.
    """
    positions = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
    indices = [0, 1, 2, 0, 2, 3]
    declaration = "POSITION,BLENDWEIGHT,BLENDINDICES"
    strings = ["MESH", "mesh", declaration, "SUBMESH", *bones]
    strings_blob = b"".join(_rstr(s) for s in strings)
    vertices = b"".join(
        struct.pack("<3f", *positions[i]) + struct.pack("<4f", *blend_weights[i])
        + struct.pack("<4B", *blend_indices[i])
        for i in range(4)
    )
    index_bytes = b"".join(struct.pack("<H", i) for i in indices)
    identity = struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
    bind_bytes = identity * len(bones)
    bone_map_bytes = b"".join(struct.pack("<H", b) for b in bone_map)
    data_region = strings_blob + vertices + index_bytes + bind_bytes + bone_map_bytes

    vb_start = len(strings_blob)
    ib_start = vb_start + len(vertices)
    bind_start = ib_start + len(index_bytes)
    bone_map_start = bind_start + len(bind_bytes)

    mesh_block = struct.pack("<H", 0) + struct.pack("<H", 1) + struct.pack("<h", 1)
    mesh_block += struct.pack("<I", vb_start) + struct.pack("<I", 4) + struct.pack("<H", 2)
    mesh_block += struct.pack("<I", ib_start) + struct.pack("<I", len(index_bytes))
    if version.endswith("0501"):
        mesh_block += struct.pack("<6f", 0, 0, 0, 1, 1, 0)
    mesh_block += struct.pack("<H", len(bones)) + b"".join(struct.pack("<H", 4 + i) for i in range(len(bones)))
    mesh_block += struct.pack("<I", bind_start) + struct.pack("<I", len(bind_bytes))

    submesh_block = struct.pack("<H", 3) + b"\x00" * 10 + struct.pack("<H", 1)
    submesh_block += struct.pack("<I", 0) + struct.pack("<I", len(indices))
    submesh_block += struct.pack("<I", bone_map_start) + struct.pack("<I", len(bone_map_bytes))

    header = _rstr(version)
    block_start = len(header) + 8 + 2 + 16 + 6
    data_offset = block_start + len(mesh_block) + len(submesh_block)
    header += struct.pack("<I", data_offset) + struct.pack("<I", len(data_region))
    header += struct.pack("<H", 2)
    header += struct.pack("<I", block_start) + struct.pack("<I", len(mesh_block))
    header += struct.pack("<I", block_start + len(mesh_block)) + struct.pack("<I", len(submesh_block))
    header += struct.pack("<I", 0) + struct.pack("<H", len(strings))
    assert len(header) == block_start
    return header + mesh_block + submesh_block + data_region


def build_lani(node_name="Hips", *, keys_weighted=(True, False), values=((0.0, 0.0, 0.0), (10.0, 0.0, 0.0))):
    """A LAYAANIMATION WEIGHT_05 clip: one localPosition channel with two keys."""
    version = "LAYAANIMATION:WEIGHT_05"
    strings = ["ANIMATIONS", "clip", node_name, node_name, "localPosition"]
    idx = {s: i for i, s in enumerate(strings)}
    times = [0.0, 1.0]
    components = 3
    content = struct.pack("<H", idx["ANIMATIONS"])
    content += struct.pack("<H", len(times)) + b"".join(struct.pack("<f", t) for t in times)
    content += struct.pack("<H", idx["clip"]) + struct.pack("<fbhh", 1.0, 1, 30, 1)
    ch = b"\x00\x00\x00" + struct.pack("<B", 1)                       # prelude + track type (position)
    ch += struct.pack("<H", 1) + struct.pack("<H", idx[node_name])    # path
    ch += struct.pack("<H", idx[node_name])                           # owner
    ch += struct.pack("<H", 1) + struct.pack("<H", idx["localPosition"])  # property
    ch += struct.pack("<H", 2)                                        # key count
    for key, value in enumerate(values):
        ch += struct.pack("<H", key) + struct.pack("<3f", 0, 0, 0) + struct.pack("<3f", 0, 0, 0)
        ch += struct.pack("<3f", *value)
        if keys_weighted[key]:
            ch += struct.pack("<B", 1) + bytes([1]) + b"\x00" * (9 * components - 1)
        else:
            ch += struct.pack("<B", 0)
    content += ch
    strings_blob = b"".join(_rstr(s) for s in strings)
    header = _rstr(version)
    data_offset = len(header) + 16
    header += struct.pack("<I", data_offset) + struct.pack("<I", len(content) + len(strings_blob))
    header += struct.pack("<H", 0) + struct.pack("<I", len(content)) + struct.pack("<H", len(strings))
    assert len(header) == data_offset
    return header + content + strings_blob


def build_offset_lani(renderer_name, x_values, y_values, *, fps=1, duration=1.0):
    """A baked clip: two scalar channels ``simpleAnimatorOffset.x/.y`` on the renderer.

    Each per-frame value locates that frame inside the baked texture; there is no
    skeletal channel (SimpleSkinnedMeshRenderer stores the motion in the texture).
    """
    version = "LAYAANIMATION:WEIGHT_05"
    strings = ["ANIMATIONS", "bake", renderer_name, "simpleAnimatorOffset", "x", "y"]
    idx = {s: i for i, s in enumerate(strings)}
    times = [0.0, duration]
    content = struct.pack("<H", idx["ANIMATIONS"])
    content += struct.pack("<H", len(times)) + b"".join(struct.pack("<f", t) for t in times)
    content += struct.pack("<H", idx["bake"]) + struct.pack("<fbhh", duration, 0, fps, 2)
    for axis, values in (("x", x_values), ("y", y_values)):
        ch = b"\x00\x00\x00" + struct.pack("<B", 0)                   # prelude + scalar track type
        ch += struct.pack("<H", 1) + struct.pack("<H", idx[renderer_name])        # path
        ch += struct.pack("<H", idx[renderer_name])                               # owner
        ch += struct.pack("<H", 2) + struct.pack("<H", idx["simpleAnimatorOffset"]) + struct.pack("<H", idx[axis])
        ch += struct.pack("<H", len(times))                                       # key count
        for key in range(len(times)):
            ch += struct.pack("<H", key) + struct.pack("<3f", 0.0, 0.0, values[key])
            ch += struct.pack("<B", 0)                                            # unweighted
        content += ch
    strings_blob = b"".join(_rstr(s) for s in strings)
    header = _rstr(version)
    data_offset = len(header) + 16
    header += struct.pack("<I", data_offset) + struct.pack("<I", len(content) + len(strings_blob))
    header += struct.pack("<H", 0) + struct.pack("<I", len(content)) + struct.pack("<H", len(strings))
    assert len(header) == data_offset
    return header + content + strings_blob


def build_float_ktx(matrices, internal_format=0x8814):
    """A float KTX storing each 4x4 matrix as four RGBA columns (one frame)."""
    pixels = []
    for matrix in matrices:
        for column in range(4):
            pixels.append((matrix[column], matrix[4 + column], matrix[8 + column], matrix[12 + column]))
    width = len(matrices) * 4
    header = b"\xabKTX 11\xbb\r\n\x1a\n" + struct.pack("<I", 0x04030201)
    for value in (0x1406, 4, 0x1908, internal_format, 0x1908, width, 1, 0, 0, 1, 1, 0):
        header += struct.pack("<I", value)
    image = b"".join(struct.pack("<4f", *pixel) for pixel in pixels)
    return header + struct.pack("<I", len(image)) + image


def build_lm(version="LAYAMODEL:0501", *, bones=("bone0",), vertex_count=4):
    """Build a minimal, valid LAYAMODEL quad (4 vertices, 2 triangles)."""
    positions = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
    normals = [(0, 0, 1)] * 4
    # Deliberately top/bottom asymmetric and exactly representable in float32,
    # so a round-trip through the .glb must reproduce them unchanged (no V flip).
    uvs = [(0.0, 0.25), (1.0, 0.5), (1.0, 0.75), (0.0, 0.125)]
    indices = [0, 1, 2, 0, 2, 3]
    strings = ["MESH", "quad", "POSITION,NORMAL,UV", *bones]
    strings_blob = b"".join(_rstr(s) for s in strings)
    vertices = b"".join(
        struct.pack("<3f", *positions[i]) + struct.pack("<3f", *normals[i]) + struct.pack("<2f", *uvs[i])
        for i in range(4)
    )
    index_bytes = b"".join(struct.pack("<H", i) for i in indices)
    identity = struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
    bind_bytes = identity * len(bones)
    data_region = strings_blob + vertices + index_bytes + bind_bytes
    vb_start, ib_start = len(strings_blob), len(strings_blob) + len(vertices)
    bind_start = ib_start + len(index_bytes)

    block = struct.pack("<H", 0) + struct.pack("<H", 1) + struct.pack("<h", 1)
    block += struct.pack("<I", vb_start) + struct.pack("<I", vertex_count) + struct.pack("<H", 2)
    block += struct.pack("<I", ib_start) + struct.pack("<I", len(index_bytes))
    if version.endswith("0501"):
        block += struct.pack("<6f", 0, 0, 0, 1, 1, 0)
    block += struct.pack("<H", len(bones)) + b"".join(struct.pack("<H", 3 + i) for i in range(len(bones)))
    block += struct.pack("<I", bind_start) + struct.pack("<I", len(bind_bytes))

    header = _rstr(version)
    block_start = len(header) + 8 + 2 + 8 + 6
    data_offset = block_start + len(block)
    header += struct.pack("<I", data_offset) + struct.pack("<I", len(data_region))
    header += struct.pack("<H", 1)
    header += struct.pack("<I", block_start) + struct.pack("<I", len(block))
    header += struct.pack("<I", 0) + struct.pack("<H", len(strings))
    assert len(header) == block_start
    return header + block + data_region


def headless_config_zip(members):
    """A ZIP of config JSON stored with its leading 'P' (0x50) dropped, as LayaAir does."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, document in members.items():
            archive.writestr(name, document if isinstance(document, str) else json.dumps(document))
    raw = buffer.getvalue()
    assert raw[:1] == b"\x50"
    return raw[1:]


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 56
SHADER = b"Shader3D" + b"\x00" * 56
GLSL = b"#ifndef X\n" + b"// include\n" * 5
MP3 = b"ID3\x04\x00" + b"\x00" * 59
FGUI = b"FGUI" + struct.pack(">I", 3) + b"\x00" * 56


class ModelDecoderTests(unittest.TestCase):
    def test_decodes_quad_geometry_bounds_and_bones(self):
        mesh = parse_model(build_lm(bones=("root", "spine")))
        self.assertEqual((mesh["name"], mesh["vertexCount"], mesh["triangleCount"]), ("quad", 4, 2))
        self.assertEqual(mesh["declaration"], "POSITION,NORMAL,UV")
        self.assertEqual(mesh["stride"], 32)
        self.assertEqual(mesh["positions"][1], (1.0, 0.0, 0.0))
        self.assertEqual(mesh["indices"], [0, 1, 2, 0, 2, 3])
        self.assertEqual(mesh["bounds"], {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 0.0]})
        self.assertEqual(mesh["bones"], ["root", "spine"])

    def test_version_05_has_no_bounds(self):
        mesh = parse_model(build_lm(version="LAYAMODEL:05", bones=()))
        self.assertIsNone(mesh["bounds"])
        self.assertEqual(mesh["vertexCount"], 4)

    def test_compressed_variant_is_reported_unsupported(self):
        with self.assertRaises(LayaUnsupported):
            parse_model(build_lm(version="LAYAMODEL:COMPRESSION_0501"))

    def test_truncated_buffer_is_a_model_error_not_a_crash(self):
        with self.assertRaises(LayaModelError):
            parse_model(build_lm()[:20])

    def test_non_model_bytes_rejected(self):
        with self.assertRaises(LayaModelError):
            parse_model(_rstr("NOTLAYA") + b"\x00" * 16)


class GlbWriterTests(unittest.TestCase):
    def setUp(self):
        self.mesh = parse_model(build_lm())
        self.glb = write_glb(self.mesh)

    def test_glb_container_structure(self):
        magic, version, length = struct.unpack_from("<III", self.glb, 0)
        self.assertEqual(magic, 0x46546C67)
        self.assertEqual(version, 2)
        self.assertEqual(length, len(self.glb))
        json_len, json_tag = struct.unpack_from("<II", self.glb, 12)
        self.assertEqual(json_tag, 0x4E4F534A)
        document = json.loads(self.glb[20 : 20 + json_len])
        self.assertEqual(len(document["accessors"]), 4)
        primitive = document["meshes"][0]["primitives"][0]
        self.assertEqual(set(primitive["attributes"]), {"POSITION", "NORMAL", "TEXCOORD_0"})
        self.assertEqual(document["accessors"][0]["min"], [0.0, 0.0, 0.0])
        self.assertEqual(document["accessors"][0]["max"], [1.0, 1.0, 0.0])
        bin_len, bin_tag = struct.unpack_from("<II", self.glb, 20 + json_len)
        self.assertEqual(bin_tag, 0x004E4942)
        self.assertEqual(document["buffers"][0]["byteLength"], bin_len)

    def test_texcoord_is_written_without_v_flip(self):
        json_len = struct.unpack_from("<I", self.glb, 12)[0]
        document = json.loads(self.glb[20 : 20 + json_len])
        body_start = 20 + json_len + 8
        uv_accessor = document["accessors"][document["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"]]
        view = document["bufferViews"][uv_accessor["bufferView"]]
        at = body_start + view["byteOffset"]
        written = [struct.unpack_from("<2f", self.glb, at + i * 8) for i in range(4)]
        # The .glb must carry the source UVs verbatim, asymmetric V included.
        self.assertEqual(written, [(0.0, 0.25), (1.0, 0.5), (1.0, 0.75), (0.0, 0.125)])


class ClassifyTests(unittest.TestCase):
    def test_magic_numbers(self):
        self.assertEqual(classify(PNG), Kind.PNG)
        self.assertEqual(classify(b"\xff\xd8\xff\xe0" + b"\x00" * 60), Kind.JPG)
        self.assertEqual(classify(b"\xabKTX 11\xbb\r\n\x1a\n" + b"\x00" * 48), Kind.KTX)
        self.assertEqual(classify(b"\x4b\x03\x04\x14" + b"\x00" * 60), Kind.CONFIG_ARCHIVE)
        self.assertEqual(classify(MP3), Kind.MP3)
        self.assertEqual(classify(FGUI), Kind.INTERFACE)
        self.assertEqual(classify(SHADER), Kind.SHADER)
        self.assertEqual(classify(GLSL), Kind.GLSL)
        self.assertEqual(classify(build_lm()), Kind.MODEL)
        self.assertEqual(classify(_rstr("LAYAANIMATION:04") + b"\x00" * 8), Kind.ANIMATION)
        self.assertEqual(classify(b'{"version":"LAYAMATERIAL"}'), Kind.JSON)
        self.assertEqual(classify(b"[[1,2],[3,4]]"), Kind.JSON_LIST)
        self.assertEqual(classify(b"\x01\x02\x03\x04\x05\x06"), Kind.OTHER)

    def test_json_categories(self):
        self.assertEqual(json_category({"version": "LAYAMATERIAL:04"}), "materials")
        self.assertEqual(json_category({"version": "LAYASCENE:0301"}), "scenes")
        self.assertEqual(json_category({"version": "LAYAANIMATOR:01"}), "animations")
        self.assertEqual(json_category({"child": []}), "scenes")
        self.assertEqual(json_category([1, 2, 3]), "config")
        self.assertEqual(json_category({"items": 1}), "config")


class ConfigArchiveTests(unittest.TestCase):
    def test_repaired_archive_yields_parsed_json(self):
        raw = headless_config_zip({"levels.json": {"stage": 1}, "notes.txt": "not json {["})
        found = {name: (document, body) for name, body, document in entries(raw)}
        self.assertEqual(found["levels.json"][0], {"stage": 1})
        self.assertIsNone(found["notes.txt"][0])

    def test_garbage_is_a_config_archive_error(self):
        with self.assertRaises(ConfigArchiveError):
            list(entries(b"\x4b\x03\x04\x14not a real zip"))


class ExportTests(unittest.TestCase):
    def _source(self, root):
        root.mkdir(parents=True)
        (root / "hash0001").write_bytes(build_lm())
        (root / "hash0002").write_bytes(PNG)
        (root / "hash0003").write_bytes(headless_config_zip({"a.json": {"k": 1}, "b.json": [1, 2]}))
        (root / "hash0004").write_bytes(b'{"version":"LAYAMATERIAL:04","props":{"textures":[{"path":"tex/a.png"}]}}')
        (root / "hash0005").write_bytes(b'{"version":"LAYASCENE:0301","child":[]}')
        (root / "hash0006").write_bytes(SHADER)
        (root / "hash0007").write_bytes(b"\x07\x08\x09\x0a\x0b\x0c")
        (root / "hash0008").write_bytes(build_lm(version="LAYAMODEL:COMPRESSION_0501"))

    def test_full_export_tree_counts_and_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            self._source(root)
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            self.assertEqual(document["contract"], "grea-recovery-laya-export/1")
            self.assertEqual(document["status"], "partial")  # the compressed mesh is unsupported
            self.assertEqual(document["counts"]["files"], 8)
            self.assertEqual(document["counts"]["models"], 1)
            self.assertEqual(document["counts"]["images"], 1)
            self.assertEqual(document["counts"]["materials"], 1)
            self.assertEqual(document["counts"]["scenes"], 1)
            self.assertEqual(document["counts"]["shaders"], 1)
            self.assertEqual(document["counts"]["config"], 1)
            self.assertEqual(document["counts"]["unsupported"], 1)

            self.assertTrue((output / "models").glob("*.glb"))
            glb = next((output / "models").glob("*.glb")).read_bytes()
            self.assertEqual(glb[:4], b"glTF")
            self.assertEqual(document["models"][0]["vertices"], 4)
            archive_dir = output / "config" / "hash0003"
            self.assertEqual(json.loads((archive_dir / "a.json").read_text()), {"k": 1})
            material = json.loads(next((output / "materials").glob("*.json")).read_text())
            self.assertEqual(material["props"]["textures"][0]["path"], "tex/a.png")

            lines = (output / "index.jsonl").read_text().splitlines()
            self.assertEqual(len(lines), 8)
            for line in lines:
                json.loads(line)

    def test_same_named_files_in_different_directories_both_survive(self):
        # LayaAir caches hold many hash-named files; the reference tool flattened
        # them by basename and silently overwrote collisions. The adapter must keep
        # every input and record each one in the index.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            (root / "a").mkdir(parents=True)
            (root / "b").mkdir(parents=True)
            (root / "a" / "pic.bin").write_bytes(PNG)
            (root / "b" / "pic.bin").write_bytes(PNG)   # same name, different directory
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            self.assertEqual(document["counts"]["images"], 2)
            self.assertEqual(document["failures"], [])
            written = sorted(p.name for p in (output / "images").iterdir())
            self.assertEqual(len(written), 2)
            index = [json.loads(line) for line in (output / "index.jsonl").read_text().splitlines()]
            self.assertEqual(sorted(row["source"] for row in index), ["a/pic.bin", "b/pic.bin"])
            self.assertEqual(len({row["name"] for row in index}), 2)

    def test_output_names_are_deduplicated_case_insensitively(self):
        # On a case-insensitive filesystem "Pic.png" and "pic.png" are one file, so
        # names must be reserved case-insensitively even when the sources differ by case.
        from grea.recovery.laya.export import _Output

        with tempfile.TemporaryDirectory() as tmp:
            sink = _Output(Path(tmp))
            _target, first = sink.path("images", "Pic.png")
            _target, second = sink.path("images", "pic.png")
            self.assertEqual(first, "Pic.png")
            self.assertNotEqual(second.casefold(), first.casefold())

    def test_clean_cache_is_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            root.mkdir()
            (root / "mesh").write_bytes(build_lm())
            (root / "pic").write_bytes(PNG)
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)
            self.assertEqual(document["status"], "ok")
            self.assertEqual(document["failures"], [])
            self.assertEqual(document["unsupported"], [])


class CommandTests(unittest.TestCase):
    def _run(self, argv):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = route(argv)
        return code, json.loads(stream.getvalue())

    def test_export_laya_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            root.mkdir()
            (root / "mesh").write_bytes(build_lm())
            (root / "cfg").write_bytes(headless_config_zip({"c.json": {"v": 1}}))
            output = Path(tmp) / "out"
            code, receipt = self._run(["source", "export-laya", "--source", str(root), "--output", str(output)])
            self.assertEqual((code, receipt["status"]), (0, "ok"))
            data = receipt["result"]
            self.assertEqual(data["counts"]["models"], 1)
            self.assertTrue(Path(data["report"]).is_file())
            manifest = json.loads(Path(data["report"]).read_text())
            self.assertEqual(manifest["contract"], "grea-recovery-laya-export/1")

    def test_ktx_only_cache_is_ok_with_exit_zero(self):
        # KTX textures are copied as-is and listed in ktxTextures; they are not a
        # decode failure, so a cache that holds only KTX (float/baked and compressed)
        # reconciles to status ok and the command exits 0.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            root.mkdir()
            identity = linalg.compose((0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
            (root / "bake.ktx").write_bytes(build_float_ktx([identity]))  # float KTX, no PNG twin
            compressed = b"\xabKTX 11\xbb\r\n\x1a\n" + struct.pack("<I", 0x04030201)
            for value in (0, 0, 0, 0x8D64, 0, 4, 4, 0, 0, 1, 1, 0):  # ETC2, not a float KTX
                compressed += struct.pack("<I", value)
            compressed += struct.pack("<I", 0) + b"\x00" * 8
            (root / "atlas.ktx").write_bytes(compressed)  # compressed KTX, no PNG twin
            output = Path(tmp) / "out"
            code, receipt = self._run(["source", "export-laya", "--source", str(root), "--output", str(output)])
            self.assertEqual((code, receipt["status"]), (0, "ok"))
            document = json.loads(Path(receipt["result"]["report"]).read_text())
            self.assertEqual(document["status"], "ok")
            self.assertEqual(document["reconciliation"]["failed"], 0)
            self.assertEqual(document["unsupported"], [])
            self.assertEqual({t["name"] for t in document["ktxTextures"]}, {"bake.ktx", "atlas.ktx"})

    def test_one_bad_prefab_does_not_void_the_export(self):
        # A single prefab that throws any exception is recorded in failures and the run
        # goes on: the other character still exports, and index.jsonl and the
        # laya-export.json report are written regardless.
        from unittest import mock
        from grea.recovery.laya import export as export_mod
        blend_indices = [(0, 1, 0, 0), (1, 0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0)]
        blend_weights = [(0.5, 0.5, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            root.mkdir()
            (root / "mesh.lm").write_bytes(build_skinned_lm(
                bones=("Hips", "Spine"), bone_map=[0, 1],
                blend_indices=blend_indices, blend_weights=blend_weights))
            (root / "tex.png").write_bytes(PNG)
            (root / "mat.lmat").write_text(json.dumps(
                {"version": "LAYAMATERIAL:04", "props": {"renderQueue": 2000,
                 "textures": [{"name": "u_AlbedoTexture", "path": "tex.png"}]}}))
            for ident, name in (("boom", "Boom"), ("good", "Good")):
                (root / f"{ident}.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
                    "_$id": "root", "name": name, "_$child": [
                        {"_$id": "hips", "name": "Hips", "_$child": [{"_$id": "spine", "name": "Spine"}]},
                        {"_$id": "meshnode", "name": "Mesh", "_$comp": [
                            {"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                            {"_$type": "SkinnedMeshRenderer", "sharedMaterials": [{"_$uuid": "mat.lmat"}],
                             "_bones": [{"_$ref": "hips"}, {"_$ref": "spine"}]}]}]}}))
            output = Path(tmp) / "out"
            real_build = export_mod.scene3d.build_glb

            def flaky(resolved):
                if resolved["name"] == "boom":  # character name is the prefab file stem
                    raise RuntimeError("synthetic build failure")
                return real_build(resolved)

            with mock.patch.object(export_mod.scene3d, "build_glb", flaky):
                code, receipt = self._run(["source", "export-laya", "--source", str(root), "--output", str(output)])

            self.assertEqual(code, 1)  # partial: one prefab failed
            report = Path(receipt["result"]["report"])
            self.assertTrue(report.is_file())          # laya-export.json always written
            self.assertTrue((output / "index.jsonl").is_file())  # index always written
            document = json.loads(report.read_text())
            self.assertEqual(document["status"], "partial")
            sources = {c["source"] for c in document["characters"]}
            self.assertIn("good.lh", sources)          # the good character still exported
            self.assertNotIn("boom.lh", sources)
            boom = next(f for f in document["failures"] if f["source"] == "boom.lh")
            self.assertIn("RuntimeError", boom["error"])
            good = next(c for c in document["characters"] if c["source"] == "good.lh")
            self.assertTrue((output / "characters" / good["name"]).is_file())

    def test_missing_source_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, receipt = self._run(
                ["source", "export-laya", "--source", str(Path(tmp) / "nope"), "--output", str(Path(tmp) / "out")]
            )
            self.assertEqual(code, 3)
            self.assertEqual(receipt["status"], "blocked")
            self.assertEqual(receipt["error"]["code"], "LAYA_SOURCE")


class SkinningTests(unittest.TestCase):
    def test_submesh_bone_map_remaps_local_indices_to_global(self):
        blend_indices = [(0, 1, 0, 0), (1, 0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0)]
        blend_weights = [(0.5, 0.5, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0)]
        mesh = parse_model(build_skinned_lm(
            bones=("root", "spine", "arm"), bone_map=[2, 0],
            blend_indices=blend_indices, blend_weights=blend_weights))
        self.assertEqual(mesh["submeshes"], [[(0, 6, [2, 0])]])
        joints, weights = global_joints(mesh, baked=False)
        # local 0 -> global 2, local 1 -> global 0 (the segment's bone map).
        self.assertEqual(joints[0][:2], (2, 0))
        self.assertEqual(joints[1][0], 0)
        self.assertAlmostEqual(sum(weights[0]), 1.0)

    def test_baked_placeholder_map_is_not_remapped(self):
        blend_indices = [(0, 1, 0, 0), (1, 0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0)]
        blend_weights = [(0.5, 0.5, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0)]
        mesh = parse_model(build_skinned_lm(
            bones=("a", "b", "c", "d"), bone_map=[1, 2, 3],
            blend_indices=blend_indices, blend_weights=blend_weights))
        joints, _weights = global_joints(mesh, baked=True)
        # Baked meshes already hold global indices; the [1,2,3] map must be ignored.
        self.assertEqual(joints[0][:2], (0, 1))


class AnimationTests(unittest.TestCase):
    def test_weight_05_keys_with_and_without_weights(self):
        clip = parse_clip(build_lani(keys_weighted=(True, False)))
        self.assertEqual((clip["name"], clip["fps"], clip["loop"]), ("clip", 30, True))
        self.assertEqual(clip["weightedKeys"], 1)
        track = clip["tracks"][0]
        self.assertEqual(track["path"], ["Hips"])
        self.assertEqual(track["property"], "localPosition")
        self.assertEqual(track["values"], [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0)])

    def test_hermite_interpolates_and_infinite_tangent_steps(self):
        track = parse_clip(build_lani())["tracks"][0]
        sampled = linalg.hermite_sample(
            track["times"], track["values"], track["inTangents"], track["outTangents"], [0.0, 0.5, 1.0])
        self.assertAlmostEqual(sampled[1][0], 5.0)
        step = linalg.hermite_sample(
            [0.0, 1.0], [(0.0,), (10.0,)], [(0.0,), (float("inf"),)], [(float("inf"),), (0.0,)], [0.5])
        self.assertEqual(step[0][0], 0.0)


class BakedAnimationTests(unittest.TestCase):
    def test_round_trips_through_a_non_identity_inverse_bind(self):
        # The joint transform is textureMatrix x inverse(inverseBind); the stored
        # inverse-bind is column-major. A rotated, translated (non-identity) bind is
        # what exposes a missing transpose or a wrong matrix order.
        translation = (1.0, 2.0, 3.0)
        rotation = linalg.euler_zxy_to_quat((0.0, 90.0, 0.0))
        joint_matrix = linalg.compose(translation, rotation, (1.0, 1.0, 1.0))
        inverse_bind_row = linalg.compose((2.0, -1.0, 0.5), linalg.euler_zxy_to_quat((30.0, 0.0, 0.0)), (1, 1, 1))
        stored_column_major = linalg.mat4_transpose(inverse_bind_row)
        texture_matrix = linalg.mat4_mul(joint_matrix, inverse_bind_row)

        ktx = build_float_ktx([texture_matrix])
        clip, invalid = baked_animation(ktx, inverse_bind=[stored_column_major], joints=[0], frames=[(0.0, 0)])
        self.assertEqual(invalid, 0)
        recovered = {channel["path"]: channel["values"][0] for channel in clip["channels"]}
        for got, want in zip(recovered["translation"], translation):
            self.assertAlmostEqual(got, want, places=4)
        aligned = linalg.quat_align(rotation, recovered["rotation"])
        for got, want in zip(aligned, rotation):
            self.assertAlmostEqual(got, want, places=4)

    def test_nan_matrix_falls_back_to_identity_and_is_counted(self):
        stored = linalg.compose((5.0, 0.0, 0.0), (0, 0, 0, 1), (1, 1, 1))
        broken = (float("nan"),) + stored[1:]
        ktx = build_float_ktx([broken])
        identity = linalg.compose((0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        _clip, invalid = baked_animation(ktx, inverse_bind=[identity], joints=[0], frames=[(0.0, 0)])
        self.assertEqual(invalid, 1)


class PrefabTests(unittest.TestCase):
    def test_reference_override_and_null_vector_defaults(self):
        base = {"_$id": "b0", "name": "Base", "_$child": [{"_$id": "inner", "name": "Inner"}]}
        ctx = prefab.Context(load_json={"base.lh": base}.get, by={"base.lh": "base.lh"})
        doc = {
            "_$id": "root", "name": "Root", "_$prefab": "base.lh",
            "_$child": [{"_$override": "inner", "name": "InnerOverridden",
                         "transform": {"localPosition": {"x": 1.0, "y": None, "z": 3.0}}}],
        }
        ids = {}
        prefab.build(doc, "top.lh", ids, ctx)
        inner = ids["root/inner"]
        self.assertEqual(inner.name, "InnerOverridden")
        self.assertEqual(inner.translation, [1.0, 0.0, 3.0])  # the null Y takes the 0 default

    def test_material_binds_its_main_texture(self):
        material = {"props": {"textures": [{"name": "u_AlbedoTexture", "path": "t.png"}], "renderQueue": 2000}}
        ctx = prefab.Context(load_json={"m.lmat": material}.get, by={"m.lmat": "m.lmat", "t.png": "t.png"})
        info = ctx.material("m.lmat")
        self.assertEqual(info["textureSource"], "t.png")
        self.assertIsNone(info["alpha"])
        self.assertFalse(info["effect"])

    def test_effect_material_is_flagged_for_exclusion(self):
        material = {"props": {"type": "Effect", "renderQueue": 3500,
                              "textures": [{"name": "u_AlbedoTexture", "path": "glow.png"}]}}
        ctx = prefab.Context(load_json={"fx.lmat": material}.get, by={"fx.lmat": "fx.lmat", "glow.png": "glow.png"})
        info = ctx.material("fx.lmat")
        self.assertTrue(info["effect"])
        self.assertEqual(info["alpha"], "BLEND")


class CharacterExportTests(unittest.TestCase):
    def _cache(self, root):
        root.mkdir(parents=True)
        blend_indices = [(0, 1, 0, 0), (1, 0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0)]
        blend_weights = [(0.5, 0.5, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0)]
        (root / "mesh.lm").write_bytes(build_skinned_lm(
            bones=("Hips", "Spine"), bone_map=[0, 1],
            blend_indices=blend_indices, blend_weights=blend_weights))
        (root / "tex.png").write_bytes(PNG)
        (root / "mat.lmat").write_text(json.dumps(
            {"version": "LAYAMATERIAL:04",
             "props": {"textures": [{"name": "u_AlbedoTexture", "path": "tex.png"}], "renderQueue": 2000}}))
        (root / "clip.lani").write_bytes(build_lani("Hips"))
        (root / "char.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
            "_$id": "root", "name": "Character",
            "_$comp": [{"_$type": "Animator", "controllerLayers": [{"states": [
                {"name": "idle", "clip": {"_$uuid": "clip.lani"}, "_isLooping": True}]}]}],
            "_$child": [
                {"_$id": "hips", "name": "Hips", "_$child": [{"_$id": "spine", "name": "Spine"}]},
                {"_$id": "meshnode", "name": "Mesh", "_$comp": [
                    {"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                    {"_$type": "SkinnedMeshRenderer", "sharedMaterials": [{"_$uuid": "mat.lmat"}],
                     "_bones": [{"_$ref": "hips"}, {"_$ref": "spine"}]}]},
            ]}}))

    def test_prefab_becomes_a_skinned_textured_animated_glb(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            self._cache(root)
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            self.assertTrue(document["reconciliation"]["balanced"])
            self.assertEqual(document["counts"]["characters"], 1)
            char = document["characters"][0]
            self.assertEqual((char["skinned"], char["clips"], char["textures"]), (1, 1, 1))

            glb = next((output / "characters").glob("*.glb")).read_bytes()
            self.assertEqual(glb[:4], b"glTF")
            json_len = struct.unpack_from("<I", glb, 12)[0]
            gltf = json.loads(glb[20:20 + json_len])
            self.assertIn("skins", gltf)
            self.assertIn("animations", gltf)
            primitive = gltf["meshes"][0]["primitives"][0]
            self.assertIn("JOINTS_0", primitive["attributes"])
            self.assertIn("WEIGHTS_0", primitive["attributes"])
            self.assertIn("material", primitive)
            self.assertIsNotNone(
                gltf["materials"][0]["pbrMetallicRoughness"].get("baseColorTexture"))

    def test_reconciliation_accounts_for_a_skipped_duplicate_ktx(self):
        # A compressed KTX duplicating a PNG of the same stem is skipped, not failed,
        # and still balances input == exported + skipped + failed.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            root.mkdir()
            (root / "tex.png").write_bytes(PNG)
            ktx = b"\xabKTX 11\xbb\r\n\x1a\n" + struct.pack("<I", 0x04030201)
            for value in (0, 0, 0, 0x8D64, 0, 4, 4, 0, 0, 1, 1, 0):  # ETC2 (not a float KTX)
                ktx += struct.pack("<I", value)
            ktx += struct.pack("<I", 0) + b"\x00" * 8
            (root / "tex.ktx").write_bytes(ktx)
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            self.assertEqual(document["reconciliation"]["skipped"], 1)
            self.assertTrue(document["reconciliation"]["balanced"])
            self.assertEqual(document["skipped"][0]["source"], "tex.ktx")

    def _baked_cache(self, root):
        root.mkdir(parents=True)
        blend_indices = [(0, 1, 0, 0), (1, 0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0)]
        blend_weights = [(0.5, 0.5, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0)]
        # Baked meshes carry global bone indices and a [1,2,3] placeholder submesh map.
        (root / "mesh.lm").write_bytes(build_skinned_lm(
            bones=("Bone0", "Bone1"), bone_map=[1, 2, 3],
            blend_indices=blend_indices, blend_weights=blend_weights))
        # Two frames x two bones; frame 1 sits at pixel offset 8 (= bones*4).
        identity = linalg.compose((0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        frame0 = [identity, identity]
        frame1 = [linalg.compose((3.0, 0.0, 0.0), (0, 0, 0, 1), (1, 1, 1)),
                  linalg.compose((0.0, 4.0, 0.0), (0, 0, 0, 1), (1, 1, 1))]
        (root / "bake.ktx").write_bytes(build_float_ktx(frame0 + frame1))
        (root / "clip.lani").write_bytes(build_offset_lani("Mesh", [0.0, 8.0], [0.0, 0.0], fps=1, duration=1.0))
        (root / "char.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
            "_$id": "root", "name": "Fighter",
            "_$comp": [{"_$type": "Animator", "controllerLayers": [{"states": [
                {"name": "attack", "clip": {"_$uuid": "clip.lani"}, "_isLooping": False}]}]}],
            "_$child": [
                {"_$id": "meshnode", "name": "Mesh", "_$comp": [
                    {"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                    {"_$type": "SimpleSkinnedMeshRenderer", "sharedMaterials": [],
                     "simpleAnimatorTexture": {"_$uuid": "bake.ktx"}}]},
            ]}}))

    def test_baked_prefab_recovers_skin_and_texture_animation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            self._baked_cache(root)
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            char = document["characters"][0]
            self.assertEqual((char["baked"], char["skinned"]), (1, 1))
            self.assertEqual(char["clips"], 1)             # the baked clip produced channels
            self.assertEqual(char["clipsWithoutChannels"], 0)
            self.assertEqual(char["bakedInvalidFrames"], 0)

            glb = next((output / "characters").glob("*.glb")).read_bytes()
            json_len = struct.unpack_from("<I", glb, 12)[0]
            gltf = json.loads(glb[20:20 + json_len])
            self.assertIn("skins", gltf)
            self.assertIn("animations", gltf)
            # Two synthesised joints, each with translation/rotation/scale channels.
            channels = gltf["animations"][0]["channels"]
            self.assertGreaterEqual(len(channels), 6)
            self.assertTrue(any(c["target"]["path"] == "translation" for c in channels))
            # glTF requires animation input (time) accessors to carry min/max.
            for sampler in gltf["animations"][0]["samplers"]:
                self.assertIn("max", gltf["accessors"][sampler["input"]])
                self.assertIn("min", gltf["accessors"][sampler["input"]])

            # Recover bone0's translation from the glb and check frame 1 == (3, 0, 0).
            body = 20 + json_len + 8
            translations = [c for c in channels if c["target"]["path"] == "translation"]
            found = False
            for channel in translations:
                sampler = gltf["animations"][0]["samplers"][channel["sampler"]]
                accessor = gltf["accessors"][sampler["output"]]
                view = gltf["bufferViews"][accessor["bufferView"]]
                at = body + view.get("byteOffset", 0)
                frame1 = struct.unpack_from("<3f", glb, at + 1 * 12)
                if all(abs(a - b) < 1e-4 for a, b in zip(frame1, (3.0, 0.0, 0.0))):
                    found = True
            self.assertTrue(found, "bone0 frame-1 translation (3,0,0) not recovered")

    def _nested_cache(self, root):
        """An outer prefab that only nests an inner prefab which carries the skin."""
        root.mkdir(parents=True)
        blend_indices = [(0, 1, 0, 0), (1, 0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0)]
        blend_weights = [(0.5, 0.5, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0)]
        (root / "mesh.lm").write_bytes(build_skinned_lm(
            bones=("Hips", "Spine"), bone_map=[0, 1],
            blend_indices=blend_indices, blend_weights=blend_weights))
        (root / "inner.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
            "_$id": "iroot", "name": "InnerRoot", "_$child": [
                {"_$id": "ihips", "name": "Hips", "_$child": [{"_$id": "ispine", "name": "Spine"}]},
                {"_$id": "imesh", "name": "Mesh", "_$comp": [
                    {"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                    {"_$type": "SkinnedMeshRenderer", "sharedMaterials": [],
                     "_bones": [{"_$ref": "ihips"}, {"_$ref": "ispine"}]}]}]}}))
        (root / "outer.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
            "_$id": "oroot", "name": "Outer",
            "_$child": [{"_$id": "slot", "_$prefab": "inner.lh"}]}}))

    def test_nested_prefab_keeps_its_skin(self):
        # The inner renderer's _bones ids live in the inner prefab's scope; the outer
        # document renamed them, so a global lookup used to miss and drop the skin.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            self._nested_cache(root)
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            outer = next(c for c in document["characters"] if c["source"] == "outer.lh")
            self.assertEqual(outer["skinned"], 1)
            self.assertEqual(outer["skinsDropped"], [])
            self.assertEqual(outer["jointFallbacks"], [])
            glb = (output / "characters" / outer["name"]).read_bytes()
            json_len = struct.unpack_from("<I", glb, 12)[0]
            gltf = json.loads(glb[20:20 + json_len])
            self.assertIn("skins", gltf)
            self.assertEqual(len(gltf["skins"][0]["joints"]), 2)
            self.assertIn("JOINTS_0", gltf["meshes"][0]["primitives"][0]["attributes"])

    def _degraded_cache(self, root):
        """A skinned mesh with a null / unresolvable bone, plus a missing nested prefab."""
        root.mkdir(parents=True)
        blend_indices = [(0, 1, 0, 0), (1, 0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0)]
        blend_weights = [(0.5, 0.5, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0)]
        (root / "mesh.lm").write_bytes(build_skinned_lm(
            bones=("Hips", "Spine"), bone_map=[0, 1],
            blend_indices=blend_indices, blend_weights=blend_weights))
        (root / "char.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
            "_$id": "root", "name": "Degraded", "_$child": [
                {"_$id": "meshnode", "name": "Mesh", "_$comp": [
                    {"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                    {"_$type": "SkinnedMeshRenderer", "sharedMaterials": [],
                     "_bones": [None, {"_$ref": "ghost"}]}]},
                {"_$id": "slot", "_$prefab": "ghost.lh"}]}}))

    def test_missing_bones_and_prefab_are_reported_not_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            self._degraded_cache(root)
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            self.assertEqual(document["status"], "partial")
            char = next(c for c in document["characters"] if c["source"] == "char.lh")
            # Skin is kept (both bones pinned to the root), not dropped, and counted.
            self.assertEqual(char["skinned"], 1)
            self.assertEqual(char["skinsDropped"], [])
            self.assertEqual(char["jointFallbacks"][0]["count"], 2)
            self.assertEqual(char["jointFallbacks"][0]["prefab"], "char.lh")
            # The unresolved nested prefab is recorded rather than silently skipped.
            self.assertTrue(any(entry["what"] == "prefab" for entry in char["missing"]))

    _EFFECT_MAT = {"version": "LAYAMATERIAL:04", "props": {
        "type": "Effect", "renderQueue": 3000,
        "textures": [{"name": "u_AlbedoTexture", "path": "tex.png"}]}}
    _PLAIN_MAT = {"version": "LAYAMATERIAL:04", "props": {
        "renderQueue": 2000, "textures": [{"name": "u_AlbedoTexture", "path": "tex.png"}]}}

    def _one_skinned_mesh(self, root):
        root.mkdir(parents=True)
        blend_indices = [(0, 1, 0, 0), (1, 0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0)]
        blend_weights = [(0.5, 0.5, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0), (1.0, 0, 0, 0)]
        (root / "mesh.lm").write_bytes(build_skinned_lm(
            bones=("Hips", "Spine"), bone_map=[0, 1],
            blend_indices=blend_indices, blend_weights=blend_weights))
        (root / "tex.png").write_bytes(PNG)

    def test_effect_only_body_keeps_its_texture(self):
        # With no ordinary mesh present, an all-effect mesh is the body: keep its texture.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            self._one_skinned_mesh(root)
            (root / "fx.lmat").write_text(json.dumps(self._EFFECT_MAT))
            (root / "char.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
                "_$id": "root", "name": "Glowbody", "_$child": [
                    {"_$id": "hips", "name": "Hips", "_$child": [{"_$id": "spine", "name": "Spine"}]},
                    {"_$id": "meshnode", "name": "Mesh", "_$comp": [
                        {"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                        {"_$type": "SkinnedMeshRenderer", "sharedMaterials": [{"_$uuid": "fx.lmat"}],
                         "_bones": [{"_$ref": "hips"}, {"_$ref": "spine"}]}]}]}}))
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            char = next(c for c in document["characters"] if c["source"] == "char.lh")
            self.assertEqual(char["meshes"], 1)
            self.assertEqual(char["effectMeshesSkipped"], 0)
            self.assertEqual(char["textures"], 1)
            self.assertEqual(char["primitivesWithoutTexture"], 0)
            glb = (output / "characters" / char["name"]).read_bytes()
            json_len = struct.unpack_from("<I", glb, 12)[0]
            gltf = json.loads(glb[20:20 + json_len])
            self.assertIsNotNone(gltf["materials"][0]["pbrMetallicRoughness"].get("baseColorTexture"))

    def test_effect_plane_is_skipped_and_counted_beside_an_ordinary_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            self._one_skinned_mesh(root)
            (root / "mat.lmat").write_text(json.dumps(self._PLAIN_MAT))
            (root / "fx.lmat").write_text(json.dumps(self._EFFECT_MAT))
            (root / "char.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
                "_$id": "root", "name": "BodyPlusGlow", "_$child": [
                    {"_$id": "hips", "name": "Hips", "_$child": [{"_$id": "spine", "name": "Spine"}]},
                    {"_$id": "body", "name": "Body", "_$comp": [
                        {"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                        {"_$type": "SkinnedMeshRenderer", "sharedMaterials": [{"_$uuid": "mat.lmat"}],
                         "_bones": [{"_$ref": "hips"}, {"_$ref": "spine"}]}]},
                    {"_$id": "glow", "name": "Glow", "_$comp": [
                        {"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                        {"_$type": "MeshRenderer", "sharedMaterials": [{"_$uuid": "fx.lmat"}]}]}]}}))
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            char = next(c for c in document["characters"] if c["source"] == "char.lh")
            self.assertEqual(char["meshes"], 1)             # only the body survives
            self.assertEqual(char["effectMeshesSkipped"], 1)  # the glow plane, counted not silent
            self.assertEqual(char["skinsDropped"], [])      # the skipped plane is not a dropped skin
            self.assertEqual(char["textures"], 1)
            self.assertEqual(char["primitivesWithoutTexture"], 0)

    def test_split_submesh_segments_share_one_material(self):
        # A submesh split for the bone-palette limit must keep one material across its
        # segments; a second submesh (here an untextured effect) keeps its own material.
        from grea.recovery.laya.character import _emit_mesh
        record = {
            "entry": {"name": "m", "positions": [], "normals": [], "uvs": [],
                      "indices": list(range(9))},
            "blocks": [[(0, 3), (3, 3)], [(6, 3)]],  # submesh 0 split into two; submesh 1 single
            "specs": [("body", "../images/body.png", None), ("fx", None, "BLEND")],
            "effect_only": False, "skinned": False, "baked": False,
            "jointFallback": None, "skinDropped": None,
        }
        meshes, materials, material_index = [], [], {}
        summary = {"meshes": 0, "skinned": 0, "baked": 0, "textures": 0,
                   "primitivesWithoutTexture": 0, "jointFallbacks": [], "skinsDropped": []}
        _emit_mesh(record, meshes, materials, material_index, summary)

        self.assertEqual([material for _s, _l, material in meshes[0]["primitives"]], [0, 0, 1])
        self.assertEqual(materials[0][1], "../images/body.png")  # body keeps its texture
        self.assertIsNone(materials[1][1])                       # the effect submesh keeps its own material
        self.assertEqual(summary["textures"], 1)
        self.assertEqual(summary["primitivesWithoutTexture"], 1)  # only the untextured fx segment

    def test_same_named_clips_from_two_animators_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            root.mkdir(parents=True)
            (root / "a.lani").write_bytes(build_lani("Hips"))
            (root / "b.lani").write_bytes(build_lani("Weapon"))
            (root / "char.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
                "_$id": "root", "name": "TwoRigs", "_$comp": [
                    {"_$type": "Animator", "controllerLayers": [{"states": [
                        {"name": "idle", "clip": {"_$uuid": "a.lani"}}]}]},
                    {"_$type": "Animator", "controllerLayers": [{"states": [
                        {"name": "idle", "clip": {"_$uuid": "b.lani"}}]}]}],
                "_$child": [{"_$id": "hips", "name": "Hips"}, {"_$id": "weapon", "name": "Weapon"}]}}))
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            char = next(c for c in document["characters"] if c["source"] == "char.lh")
            self.assertEqual(char["clipsReferenced"], 2)
            self.assertEqual(char["clipIssues"], [])  # different targets, so no conflict
            glb = (output / "characters" / char["name"]).read_bytes()
            json_len = struct.unpack_from("<I", glb, 12)[0]
            gltf = json.loads(glb[20:20 + json_len])
            self.assertEqual(len(gltf["animations"]), 1)          # merged into one "idle"
            self.assertEqual(len(gltf["animations"][0]["channels"]), 2)  # both rigs' channels kept

    def test_list_bone_ref_into_a_nested_prefab_resolves(self):
        # A _bones[]._$ref may be a list ["slot", "innerId"] naming the path into a
        # nested prefab. It must be joined into the "slot/innerId" scope key (not used
        # as a dict key, which crashes with "unhashable type: list").
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            self._one_skinned_mesh(root)
            (root / "skeleton.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
                "_$id": "sroot", "name": "Skeleton", "_$child": [
                    {"_$id": "ihips", "name": "Hips", "_$child": [{"_$id": "ispine", "name": "Spine"}]}]}}))
            (root / "char.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
                "_$id": "root", "name": "ListRef", "_$child": [
                    {"_$id": "slot", "_$prefab": "skeleton.lh"},
                    {"_$id": "meshnode", "name": "Mesh", "_$comp": [
                        {"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                        {"_$type": "SkinnedMeshRenderer", "sharedMaterials": [],
                         "_bones": [{"_$ref": ["slot", "ihips"]}, {"_$ref": ["slot", "ispine"]}]}]}]}}))
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            self.assertEqual([f for f in document["failures"] if f["source"] == "char.lh"], [])
            char = next(c for c in document["characters"] if c["source"] == "char.lh")
            self.assertEqual(char["skinned"], 1)
            self.assertEqual(char["jointFallbacks"], [])  # both bones resolved through the list path
            glb = (output / "characters" / char["name"]).read_bytes()
            json_len = struct.unpack_from("<I", glb, 12)[0]
            gltf = json.loads(glb[20:20 + json_len])
            self.assertIn("JOINTS_0", gltf["meshes"][0]["primitives"][0]["attributes"])

    def test_hidden_meshes_are_skipped_and_counted_beside_a_visible_body(self):
        # A mesh is hidden when it or any ancestor is inactive, or its renderer is
        # disabled. With a visible body present, hidden spares (gear, spare effects)
        # are dropped and counted, not drawn as stray geometry.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            self._one_skinned_mesh(root)
            (root / "mat.lmat").write_text(json.dumps(self._PLAIN_MAT))
            mesh_comp = [{"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                         {"_$type": "SkinnedMeshRenderer", "sharedMaterials": [{"_$uuid": "mat.lmat"}],
                          "_bones": [{"_$ref": "hips"}, {"_$ref": "spine"}]}]
            disabled_comp = [{"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                             {"_$type": "SkinnedMeshRenderer", "enabled": False,
                              "sharedMaterials": [{"_$uuid": "mat.lmat"}],
                              "_bones": [{"_$ref": "hips"}, {"_$ref": "spine"}]}]
            (root / "char.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
                "_$id": "root", "name": "BodyPlusHidden", "_$child": [
                    {"_$id": "hips", "name": "Hips", "_$child": [{"_$id": "spine", "name": "Spine"}]},
                    {"_$id": "body", "name": "Body", "_$comp": mesh_comp},
                    {"_$id": "gear", "name": "Gear", "active": False, "_$child": [
                        {"_$id": "spare", "name": "Spare", "_$comp": mesh_comp}]},  # hidden by ancestor
                    {"_$id": "off", "name": "Off", "_$comp": disabled_comp}]}}))  # hidden by renderer
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            char = next(c for c in document["characters"] if c["source"] == "char.lh")
            self.assertEqual(char["meshes"], 1)              # only the visible body
            self.assertEqual(char["hiddenMeshesSkipped"], 2)  # the inactive-ancestor spare and the disabled one
            self.assertEqual(char["effectMeshesSkipped"], 0)
            self.assertEqual(char["skinsDropped"], [])

    def test_body_hidden_by_default_is_kept(self):
        # Some characters' body is inactive by default and switched on by code. With no
        # other visible mesh, the hidden mesh is the body and must be kept, not dropped.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            self._one_skinned_mesh(root)
            (root / "mat.lmat").write_text(json.dumps(self._PLAIN_MAT))
            (root / "char.lh").write_text(json.dumps({"version": "LAYAHIERARCHY:12", "data": {
                "_$id": "root", "name": "HiddenBody", "_$child": [
                    {"_$id": "hips", "name": "Hips", "_$child": [{"_$id": "spine", "name": "Spine"}]},
                    {"_$id": "body", "name": "Body", "active": False, "_$comp": [
                        {"_$type": "MeshFilter", "sharedMesh": {"_$uuid": "mesh.lm"}},
                        {"_$type": "SkinnedMeshRenderer", "sharedMaterials": [{"_$uuid": "mat.lmat"}],
                         "_bones": [{"_$ref": "hips"}, {"_$ref": "spine"}]}]}]}}))
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)

            Draft202012Validator(EXPORT_DOCUMENT).validate(document)
            char = next(c for c in document["characters"] if c["source"] == "char.lh")
            self.assertEqual(char["meshes"], 1)              # the hidden body is kept
            self.assertEqual(char["hiddenMeshesSkipped"], 0)
            self.assertEqual(char["textures"], 1)
            self.assertEqual(char["primitivesWithoutTexture"], 0)

    def test_float_ktx_is_kept_not_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            root.mkdir()
            (root / "bake.png").write_bytes(PNG)
            identity = linalg.compose((0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
            (root / "bake.ktx").write_bytes(build_float_ktx([identity]))  # float KTX, same stem
            output = Path(tmp) / "out"
            output.mkdir()
            document = export(root, output)
            self.assertEqual(document["reconciliation"]["skipped"], 0)
            self.assertEqual(document["counts"]["images"], 2)


if __name__ == "__main__":
    unittest.main()
