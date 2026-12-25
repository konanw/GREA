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
from grea.recovery.laya.classify import Kind
from grea.recovery.laya.config_archive import ConfigArchiveError, entries
from grea.recovery.laya.export import export
from grea.recovery.laya.model import LayaModelError, LayaUnsupported


def _rstr(text):
    raw = text.encode("utf-8")
    return struct.pack("<H", len(raw)) + raw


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
    data_region = strings_blob + vertices + index_bytes
    vb_start, ib_start = len(strings_blob), len(strings_blob) + len(vertices)

    block = struct.pack("<H", 0) + struct.pack("<H", 1) + struct.pack("<h", 1)
    block += struct.pack("<I", vb_start) + struct.pack("<I", vertex_count) + struct.pack("<H", 2)
    block += struct.pack("<I", ib_start) + struct.pack("<I", len(index_bytes))
    if version.endswith("0501"):
        block += struct.pack("<6f", 0, 0, 0, 1, 1, 0)
        block += struct.pack("<H", len(bones)) + b"".join(struct.pack("<H", 3 + i) for i in range(len(bones)))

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

    def test_missing_source_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, receipt = self._run(
                ["source", "export-laya", "--source", str(Path(tmp) / "nope"), "--output", str(Path(tmp) / "out")]
            )
            self.assertEqual(code, 3)
            self.assertEqual(receipt["status"], "blocked")
            self.assertEqual(receipt["error"]["code"], "LAYA_SOURCE")


if __name__ == "__main__":
    unittest.main()
