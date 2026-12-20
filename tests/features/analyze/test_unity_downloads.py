"""Unity content that a mini game downloads after start: the download cache, packed WebGL data and moved textures."""

import io
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

import brotli
from jsonschema import Draft202012Validator

from grea.contracts.analysis import DOCUMENT
from grea.features.analyze import texture_files, unity_files, unity_textures
from grea.features.analyze.gameplay import table_sheets
from grea.features.analyze.scan import analyse

from . import samples

UNITY_CODE = 'GameGlobal.unityNamespace={};var c={unityVersion:"2022.3.16f1"};'


def metric(document, id):
    return next(row for row in document["scale"] if row["id"] == id)


def codes(document):
    return {row["code"]: row for row in document["followUps"]}


def write(root, files):
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data.encode() if isinstance(data, str) else data)
    return root


def astc(width, height, block=(8, 8)):
    """An ASTC file of one colour: void-extent blocks of opaque white."""
    blocks = -(-width // block[0]) * -(-height // block[1])
    return (b"\x13\xab\xa1\x5c" + bytes([*block, 1]) + b"".join(size.to_bytes(3, "little") for size in (width, height, 1))
            + (b"\xfc\xfd" + b"\xff" * 14) * blocks)


class Folder(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()

    def tearDown(self):
        self.temporary.cleanup()

    def scan(self, source, *remote):
        document = analyse(source, remote=remote)
        Draft202012Validator(DOCUMENT).validate(document)
        return document


class UnityDownloads(Folder):
    def bundle(self, name, textures, unity="2022.3.16f1"):
        file = samples.serialized([(index + 1, 28, b"\1" * 40, -1) for index in range(textures)], unity=unity, platform=20)
        return samples.unityfs([(f"CAB-{name}", file, 4)], unity=unity)

    def player(self):
        level = samples.serialized([(1, 1, b"\0" * 16, -1)], unity="2022.3.16f1", platform=20)
        return samples.web_data({"data.unity3d": samples.unityfs([("level0", level, 4)], unity="2022.3.16f1")})

    def package(self, **files):
        return write(self.root / "package", {"game.json": "{}", "game.js": UNITY_CODE, **files})

    def test_the_download_cache_is_read_with_the_package(self):
        cache = write(self.root / "__GAME_FILE_CACHE", {
            "0123.webgl.data.unityweb.bin": self.player(), "StreamingAssets/ui_1111.bundle": self.bundle("ui", 5),
            "StreamingAssets/ui_2222.bundle": self.bundle("ui", 3), "StreamingAssets/shop_3333.txt": self.bundle("shop", 2),
            "notes.txt": "no Unity file, and long enough to be looked at by its first bytes"})
        os.utime(cache / "StreamingAssets/ui_1111.bundle", (1, 1))  # an older version of the same bundle
        document = self.scan(self.package(), cache)
        self.assertEqual((document["status"], document["engine"]["version"]), ("ok", "2022.3.16f1"))
        scenes, images = metric(document, "scene"), metric(document, "image")
        self.assertEqual((scenes["count"], images["count"], images["basis"]), (1, 5, "estimate"))
        self.assertIn("只含给出的已下载部分", images["method"])
        self.assertEqual(document["source"]["files"], 2)  # downloaded files are not files of the package
        remote = document["sizes"]["remote"]
        self.assertEqual((remote["files"], remote["bundles"]), (5, 3))
        self.assertIn("读到资源包 3 个", " ".join(document["overview"]))

    def test_without_the_cache_the_report_says_what_to_give(self):
        document = self.scan(self.package())
        self.assertEqual(document["status"], "partial")
        row = next(row for row in document["coverage"] if row["item"] == "Prefab")
        self.assertIn("__GAME_FILE_CACHE", row["need"])

    def test_brotli_data_is_unpacked_and_counted_once(self):
        packed = brotli.compress(self.player())
        code = {"wasm/0123.webgl.wasm.code.unityweb.wasm.br": brotli.compress(b"\0asm" * 40)}
        document = self.scan(self.package(**{"data/0123.webgl.data.unityweb.bin.br": packed}, **code))
        self.assertEqual((metric(document, "scene")["count"], metric(document, "scene")["basis"]), (1, "exact"))
        self.assertFalse({"UNITY_WEBDATA_COMPRESSED", "UNITY_WEBDATA_BROTLI"} & set(codes(document)))
        cache = write(self.root / "cache", {"0123.webgl.data.unityweb.bin": self.player()})
        self.assertEqual(metric(self.scan(self.root / "package", cache), "scene")["count"], 1)  # the same build twice
        self.assertIsNone(unity_files.brotli_data(brotli.compress(b"something else"), 1000))
        self.assertIsNone(unity_files.brotli_data(brotli.compress(self.player()), 10))


class Tuanjie(Folder):
    """Objects without type information, with the fields that Unity's edition for China adds."""

    def texture(self, name, width, height):
        raw = samples.unity_string(name) + struct.pack("<10i", 4, 0, width, height, width * height * 4, 0, 0, 0, 2, 0) + bytes(4)
        raw += struct.pack("<3i", 4, 0, 1)                     # format RGBA32, the field Unity does not have, one mip
        raw += bytes(16) + struct.pack("<2i", 1, 2)            # flags, group name, streaming, priority; image count, dimension
        raw += struct.pack("<2if3i", 1, 1, 0, 1, 1, 1) + struct.pack("<3i", 6, 1, 0)
        raw += struct.pack("<i", width * height * 4) + b"\xff\x00\x00\xff" * (width * height)
        return raw + bytes(16 + 24)                            # no streamed data, and six fields more

    def test_every_texture_gets_the_layout_that_fits_it(self):
        try:
            import UnityPy  # noqa: F401
        except ImportError:
            self.skipTest("UnityPy is not installed")
        from grea.features.analyze import unity_editions
        from grea.recovery.unity.unity_source_formats import load

        def plain(name, tail):
            raw = samples.unity_string(name) + struct.pack("<8i", 4, 0, 8, 4, 128, 0, 4, 1) + bytes(8) + struct.pack("<2i", 1, 2)
            raw += struct.pack("<2if3i", 1, 1, 0, 1, 1, 1) + struct.pack("<3i", 6, 1, 0)
            return raw + struct.pack("<i", 128) + bytes(128) + bytes(16 + tail)

        # One file holds textures as the edition writes them and others that a tool wrote in Unity's own layout.
        file = samples.serialized([(1, 28, plain("own", 0), -1), (2, 28, plain("added", 24), -1)], unity="2021.3.33f1c1", platform=20)
        opened = load(samples.unityfs([("CAB-a", file, 4)], unity="2021.3.33f1c1")).assets[0]
        unity_editions.apply(opened)
        self.assertEqual([opened.objects[id].read_typetree()["m_Name"] for id in (1, 2)], ["own", "added"])

    def test_textures_and_names(self):
        try:
            import UnityPy  # noqa: F401
        except ImportError:
            self.skipTest("UnityPy is not installed")
        from grea.features.analyze import unity_content, unity_editions
        from grea.features.analyze.package_reader import Package
        from grea.features.analyze.scan import Scan
        from grea.recovery.unity.unity_source_formats import load

        window = struct.pack("<3i", 0, 5, 0) + samples.unity_string("ShopWindow") + b"\0\0\x01"  # no components, layer 5
        for version, found in (("2022.3.62t7\n2", ["ui/gem"]), ("2022.3.62f1", [])):
            file = samples.serialized([(1, 28, self.texture("gem", 8, 4), -1), (2, 1, window, -1)], unity=version, platform=20)
            raw = samples.unityfs([("CAB-ui", file, 4)], unity=version)
            opened = load(raw).assets[0]
            unity_editions.apply(opened)
            if found:
                self.assertEqual(opened.objects[2].read_typetree()["m_Name"], "ShopWindow")
            else:
                with self.assertRaises(Exception):
                    opened.objects[2].read_typetree()
            with Package(write(self.root / version[:11], {"ui.bundle": raw})) as package:
                scan = Scan(package)
                scan.inventory()
                scan.unity()
                content = unity_content.read(scan)
                self.assertEqual([name for name, _, _ in content.pictures], found)
                self.assertEqual(content.failures["Texture2D"], 0 if found else 1)
                if found:
                    self.assertEqual(texture_files.open_image(content.pictures[0][1]()).size, (8, 4))


class UnityTextures(unittest.TestCase):
    def test_names_left_by_the_texture_tool(self):
        name = b"atlas%208x8-ui.0a1b2c3d"
        self.assertEqual(unity_textures.stub(bytes([len(name)]) + name), "atlas 8x8-ui.0a1b2c3d")
        marked = name + b"_5###"
        self.assertEqual(unity_textures.stub(bytes([len(marked)]) + marked), "atlas 8x8-ui.0a1b2c3d")
        for data in (b"", b"\x05short", bytes(64), bytes([63]) + b"\xff" * 63):
            self.assertIsNone(unity_textures.stub(data))

    def test_a_texture_without_its_data_is_not_decoded(self):
        try:
            from UnityPy.enums import TextureFormat
            from UnityPy.export import Texture2DConverter
        except ImportError:
            self.skipTest("UnityPy is not installed")
        name = b"atlas.0a1b2c3d"
        data, original = bytes([len(name)]) + name, Texture2DConverter.parse_image_data
        arguments = (64, 32, TextureFormat.ETC_RGB4, (2021, 3, 0, 0), 20)
        with unity_textures.safe_decoding({}), self.assertRaisesRegex(ValueError, "less data"):
            Texture2DConverter.parse_image_data(data, *arguments)  # would read far beyond the data and crash
        with unity_textures.safe_decoding({"atlas.0a1b2c3d": lambda: astc(64, 32)}):
            self.assertEqual(Texture2DConverter.parse_image_data(data, *arguments).size, (64, 32))
        self.assertIs(Texture2DConverter.parse_image_data, original)


class TextureFiles(unittest.TestCase):
    def test_gpu_textures(self):
        if not texture_files.available():
            self.skipTest("texture2ddecoder is not installed")
        ktx = (b"\xabKTX 11\xbb\r\n\x1a\n" + struct.pack("<13I", 0x04030201, 0, 1, 0, 0x93B7, 0x1908, 24, 16, 0, 0, 1, 1, 0)
               + struct.pack("<I", 96) + astc(24, 16)[16:])
        for raw in (astc(24, 16), zlib.compress(astc(24, 16)), ktx, zlib.compress(ktx)):
            image = texture_files.open_image(raw)
            self.assertEqual((image.size, image.getpixel((3, 3))), ((24, 16), (255, 255, 255, 255)))
        for raw in (astc(24, 16)[:40], ktx[:100], b"sB\x13\x00" + bytes(80)):
            with self.assertRaises(ValueError):
                texture_files.open_image(raw)

    def test_ordinary_pictures(self):
        from PIL import Image

        out = io.BytesIO()
        Image.new("RGB", (5, 4)).save(out, "PNG")
        self.assertEqual(texture_files.open_image(out.getvalue()).size, (5, 4))


class Tables(unittest.TestCase):
    def test_empty_rows_do_not_stop_a_table(self):
        self.assertEqual(table_sheets({"a": {}, "b": {}}), [])


if __name__ == "__main__":
    unittest.main()
