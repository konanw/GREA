"""Materials and main textures of exported meshes. Every bundle is made in memory and read through the real loader."""
import argparse
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace
from unittest import mock

from jsonschema import Draft202012Validator
from PIL import Image

from grea.contracts.unity_animation import REPORT_DOCUMENT
from grea.features.source import unity_animation_export
from grea.recovery.unity import unity_bundle_set, unity_materials, unity_mesh_source
from grea.recovery.unity.unity_image_files import ImageFiles
from grea.recovery.unity.unity_source_formats import load

from .test_unity_animation import FIXTURES, PREFIX, glb_parts
from .test_unity_mesh_source import MOVES, body
from .unity_bundle_samples import bundle, material, pointer, texture

RED, BLUE = (255, 0, 0, 128), (0, 0, 255, 128)


def renderer(mesh, *materials, path_id=6):
    return "SkinnedMeshRenderer", path_id, {"m_Mesh": mesh, "m_Materials": list(materials)}


def skin(name="Skin", path_id=20, **options):
    return "Texture2D", path_id, texture(name, **options)


def cloth(target=None, path_id=10, name="cloth", **options):
    return "Material", path_id, material(name, [("_MainTex", target or pointer(20))], **options)


class TextureExportTests(unittest.TestCase):
    def export(self, files, check=lambda output: None):
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / "src", Path(tmp) / "out"
            for name, data in files.items():
                (source / name).parent.mkdir(parents=True, exist_ok=True)
                (source / name).write_bytes(data)
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                result, code = unity_animation_export._export(argparse.Namespace(
                    source=str(source), output=str(output), skeleton=None, fps=None))
            self.assertEqual(printed.getvalue(), "")  # the command's own output is JSON
            report = json.loads((output / "unity-animation.json").read_text())
            Draft202012Validator(REPORT_DOCUMENT).validate(report)
            self.add_up(report, len(files), output)
            self.assertEqual(code, 0 if report["status"] == "ok" else 1)
            check(output)
            written = {path.relative_to(output).as_posix(): path for path in output.rglob("*.glb")}
            self.models = {name: glb_parts(path.read_bytes())[0] for name, path in written.items()}
            for name, gltf in self.models.items():  # every picture a model names is there
                for image in gltf.get("images", ()):
                    self.assertTrue((written[name].parent / image["uri"].replace("%20", " ")).is_file(), image)
            return report

    def add_up(self, report, files, output):
        counts, parts = report["counts"], [part for row in report["meshes"] if row["attached"] for part in row["submeshes"]]
        self.assertEqual(counts["inputFiles"], files)
        self.assertEqual(counts["inputFiles"], sum(counts[key] for key in (
            "bundles", "withoutAnimation", "unreadable", "skipped", "notBundles")))
        self.assertEqual(counts["meshesFound"], len(report["meshes"]))
        self.assertEqual(counts["meshesFound"], sum(counts[key] for key in (
            "meshesAttached", "meshesUnused", "meshesOtherSkeleton", "meshesFailed")))
        self.assertEqual([row["attached"] for row in report["meshes"]], [row["reason"] is None for row in report["meshes"]])
        self.assertEqual(counts["submeshes"], len(parts))
        self.assertEqual(counts["submeshes"], counts["submeshesTextured"] + sum(counts[key] for key in unity_mesh_source.REASONS))
        for part in parts:
            self.assertNotEqual(part["texture"] is None, part["reason"] is None)
        pictures = sorted(path.relative_to(output).as_posix() for path in (output / "images").glob("*"))
        self.assertEqual(sorted(row["file"] for row in report["textures"]), pictures)
        self.assertEqual((counts["texturesWritten"], counts["texturesFailed"]), (len(pictures), len(report["failedTextures"])))
        self.assertLessEqual({part["texture"] for part in parts} - {None}, set(pictures))

    def parts(self, report, source="hero.ab"):
        return [part for row in report["meshes"] if row["source"] == source for part in row["submeshes"]]

    def base_colour(self, name="hero.ab.glb", index=0):
        return self.models[name]["materials"][index]["pbrMetallicRoughness"].get("baseColorTexture")

    def test_the_main_texture_of_the_package_is_written_and_bound(self):
        def look(output):
            with Image.open(output / "images/Skin.png") as image:
                self.assertEqual((image.size, image.mode), ((4, 4), "RGBA"))
                self.assertEqual((image.getpixel((0, 0)), image.getpixel((0, 3))), (BLUE, RED))  # top row first

        data = bundle("cab-hero", [*MOVES, body(), renderer(pointer(5), pointer(10)), cloth(), skin()])
        for prefix in (b"", PREFIX):
            with self.subTest(prefix=len(prefix)):
                report = self.export({"hero.ab": prefix + data}, look)
                self.assertEqual((report["status"], report["counts"]["submeshesTextured"]), ("ok", 1))
                gltf = self.models["hero.ab.glb"]
                self.assertEqual(gltf["images"], [{"uri": "images/Skin.png"}])
                self.assertEqual(gltf["meshes"][0]["primitives"][0]["material"], 0)
                self.assertEqual((self.base_colour(), gltf["materials"][0]["name"]), ({"index": 0}, "cloth"))
                self.assertNotIn("alphaMode", gltf["materials"][0])  # its alpha channel holds 128 and means nothing
                self.assertNotIn("extensionsUsed", gltf)

    def test_every_part_of_a_mesh_gets_its_own_material(self):
        objects = [*MOVES, body(parts=5), cloth(), cloth(pointer(21), 11, "belt"), skin(), skin("Belt", 21),
                   ("Material", 12, material("mirror", [("_MainTex", pointer(0)), ("_ReflectTex", pointer(20))])),
                   renderer(pointer(5), pointer(10), pointer(11), pointer(0), pointer(12))]
        report = self.export({"hero.ab": bundle("cab-hero", objects)})
        self.assertEqual([part["texture"] for part in self.parts(report)], ["images/Skin.png", "images/Belt.png", None, None, None])
        self.assertEqual([part["reason"] for part in self.parts(report)],
                         [None, None, "emptyMaterial", "noMainTexture", "emptyMaterial"])
        self.assertEqual(report["status"], "ok")  # that is how the source is made; nothing was lost
        primitives = self.models["hero.ab.glb"]["meshes"][0]["primitives"]
        self.assertEqual([row.get("material") for row in primitives], [0, 1, None, 2, None])
        self.assertIsNone(self.base_colour(index=2))

    def test_references_are_followed_into_the_directory_first_and_then_the_whole_source(self):
        hero = [*MOVES, renderer(pointer(5, 1), pointer(10, 2))]
        files = {"a/hero.ab": bundle("cab-hero", hero, ["cab-mesh", "cab-cloth"]),
                 "b/mesh.ab": PREFIX + bundle("cab-mesh", [body()]),
                 "c/cloth.ab": bundle("cab-cloth", [cloth(pointer(20, 1))], ["cab-skin"]),
                 "d/skin.ab": bundle("cab-skin", [skin()])}
        loads = []
        original = unity_bundle_set.load_members
        with mock.patch.object(unity_bundle_set, "load_members", lambda env, path: loads.append(path.name) or original(env, path)):
            report = self.export(files)
        self.assertEqual(sorted(loads), ["cloth.ab", "hero.ab", "mesh.ab", "skin.ab"])  # indexing decoded none of them
        row, part = report["meshes"][0], self.parts(report, "a/hero.ab")[0]
        self.assertEqual((row["meshSource"], part["materialSource"], part["textureSource"]), ("b/mesh.ab", "c/cloth.ab", "d/skin.ab"))
        self.assertEqual((report["counts"]["meshesFromOtherDirectory"], report["counts"]["texturedFromOtherDirectory"]), (1, 1))
        self.assertEqual((report["status"], report["counts"]["withoutAnimation"], report["ambiguousFiles"]), ("ok", 3, []))
        self.assertEqual(self.models["a/hero.ab.glb"]["images"], [{"uri": "../images/Skin.png"}])

    def test_a_file_that_several_bundles_hold_is_taken_from_the_same_directory_and_reported(self):
        def files(*places):
            hero = bundle("cab-hero", [*MOVES, body(), renderer(pointer(5), pointer(10)), cloth(pointer(20, 1))], ["cab-skin"])
            return {"m/hero.ab": hero, **{place + "/skin.ab": bundle("cab-skin", [skin()]) for place in places}}

        for places, chosen in ((("a", "m", "z"), "m/skin.ab"), (("z", "b"), "b/skin.ab")):
            with self.subTest(places=places):
                report = self.export(files(*places))
                self.assertEqual(self.parts(report, "m/hero.ab")[0]["textureSource"], chosen)
                self.assertEqual(report["ambiguousFiles"], [{"file": "cab-skin", "chosen": chosen, "bundles": len(places)}])

    def test_a_mesh_without_a_renderer_takes_the_materials_of_the_first_variant(self):
        def variant(name):
            return bundle("cab-" + name, [renderer(pointer(5, 1), pointer(10)), cloth(name=name), skin(name)], ["cab-hero"])

        report = self.export({"m/hero.ab": bundle("cab-hero", [*MOVES, body(), body("lonely", 15)]), "m/v2.ab": variant("green"),
                              "m/v1.ab": variant("white"), "a/v0.ab": variant("elsewhere")})
        rows = {row["name"]: row for row in report["meshes"]}
        self.assertEqual((rows["body"]["materialSource"], rows["body"]["variants"]), ("m/v1.ab", 2))
        self.assertEqual(rows["body"]["submeshes"][0]["texture"], "images/white.png")
        self.assertEqual((rows["lonely"]["variants"], rows["lonely"]["submeshes"][0]["reason"]), (0, "noRenderer"))
        self.assertEqual((report["status"], report["counts"]["materialsFromVariant"], report["counts"]["texturesWritten"]), ("ok", 1, 1))

    def test_a_leftover_mesh_is_not_put_on_top_of_the_one_the_package_draws(self):
        drawn = [*MOVES, body(), renderer(pointer(5), pointer(10)), cloth(), skin()]
        broken = "Mesh", 25, dict(body()[2], m_Name="broken", m_SubMeshes=[{"indexCount": 3, "topology": 5}])
        report = self.export({"m/hero.ab": bundle("cab-hero", [*drawn, body("body", 15), broken]),  # equal in name and size
                              "m/v1.ab": bundle("cab-v1", [renderer(pointer(15, 1), pointer(10)), cloth(), skin("old")], ["cab-hero"])})
        self.assertEqual([(row["name"], row["reason"], len(row["submeshes"])) for row in report["meshes"]],
                         [("body", None, 1), ("body", "unused", 0), ("broken", "unused", 0)])
        self.assertEqual(len(self.models["m/hero.ab.glb"]["meshes"]), 1)
        self.assertEqual((report["status"], report["counts"]["meshesUnused"], report["counts"]["noRenderer"]), ("ok", 2, 0))
        self.assertEqual([row["name"] for row in report["textures"]], ["Skin"])  # the variant's was not even read
        self.assertEqual(report["unresolvedMeshes"], [])

    def test_a_mesh_nothing_draws_is_kept_when_what_the_package_draws_does_not_fit(self):
        guest = [*MOVES, body("guest", 5, [7, 8]), renderer(pointer(5), pointer(10)), cloth(), skin(), body("body", 15)]
        report = self.export({"hero.ab": bundle("cab-hero", guest)})
        self.assertEqual({row["name"]: row["reason"] for row in report["meshes"]}, {"guest": "otherSkeleton", "body": None})
        self.assertEqual((len(self.models["hero.ab.glb"]["meshes"]), report["counts"]["noRenderer"], report["textures"]), (1, 1, []))

    def test_a_texture_is_written_once_and_equal_names_do_not_collide(self):
        def hero(name):
            return bundle("cab-" + name, [*MOVES, body(parts=2), renderer(pointer(5), pointer(10), pointer(11)),
                                          cloth(pointer(20, 1)), cloth(pointer(21, 1), 11)], ["cab-skins"])

        saved = []
        original = ImageFiles._save
        with mock.patch.object(ImageFiles, "_save", lambda *args: saved.append(args[2]) or original(*args)):
            report = self.export({"one.ab": hero("one"), "two.ab": hero("two"),
                                  "skins.ab": bundle("cab-skins", [skin("Skin"), skin("sKIN", 21, size=(8, 8))])})
        self.assertEqual(saved, ["skins.ab"] * 2)
        self.assertEqual([(row["file"], row["width"]) for row in report["textures"]], [("images/Skin.png", 4), ("images/sKIN-2.png", 8)])
        for source in ("one.ab", "two.ab"):
            self.assertEqual([part["texture"] for part in self.parts(report, source)], ["images/Skin.png", "images/sKIN-2.png"])

    def test_tiling_blending_and_tint(self):
        objects = [*MOVES, body(parts=3), skin(), renderer(pointer(5), pointer(10), pointer(11), pointer(12)),
                   ("Material", 10, material("tiled", [("_BaseMap", pointer(20), (2, 3, 0.5, 0.25))], queue=2000,
                                             colours=[("_Color", (1, 1, 1, 1)), ("_BaseColor", (1, 0.5, 0, 1))])),
                   cloth(None, 11, "leaf", queue=2450), cloth(None, 12, "glass", queue=3000)]
        report = self.export({"hero.ab": bundle("cab-hero", objects)})
        gltf, parts = self.models["hero.ab.glb"], self.parts(report)
        self.assertEqual([row.get("alphaMode") for row in gltf["materials"]], [None, "MASK", "BLEND"])
        self.assertEqual([part["alphaMode"] for part in parts], ["OPAQUE", "MASK", "BLEND"])
        self.assertEqual((parts[0]["property"], parts[0]["tiling"], parts[0]["tint"]), ("_BaseMap", [2, 3, 0.5, 0.25], [1, 0.5, 0, 1]))
        self.assertNotIn("baseColorFactor", gltf["materials"][0]["pbrMetallicRoughness"])
        self.assertEqual(gltf["extensionsUsed"], ["KHR_texture_transform"])
        self.assertEqual(self.base_colour()["extensions"], {"KHR_texture_transform": {"offset": [0.5, -2.25], "scale": [2, 3]}})
        self.assertNotIn("extensions", self.base_colour(index=1))

    def test_the_shader_decides_when_the_material_leaves_the_queue_open(self):
        shader = "Shader", 30, {"m_ParsedForm": {"m_SubShaders": [{"m_Tags": {"tags": [("QUEUE", "Transparent-5")]}}]}}
        objects = [*MOVES, body(parts=2), skin(), shader, cloth(shader=pointer(30)), cloth(None, 11, "far", shader=pointer(30, 1)),
                   renderer(pointer(5), pointer(10), pointer(11))]
        report = self.export({"hero.ab": bundle("cab-hero", objects, ["cab-builtin"])})
        self.assertEqual([part["alphaMode"] for part in self.parts(report)], ["BLEND", "OPAQUE"])
        self.assertEqual(report["status"], "ok")  # a shader outside the source is normal

    def test_what_cannot_be_read_is_reported_and_the_rest_exports(self):
        stub = bytes([16]) + b"clothes.0a1b2c3d"
        objects = [*MOVES, body(parts=6), skin(), skin("Short", 21, size=(64, 64), number=50, data=b"\0" * 100),
                   skin("Moved", 22, size=(64, 64), number=47, data=stub), skin("Odd", 23, number=99),
                   cloth(), cloth(pointer(21), 11), cloth(pointer(22), 12), cloth(pointer(23), 13), cloth(pointer(9, 1), 14),
                   renderer(pointer(5), *(pointer(i) for i in range(10, 15)), pointer(8, 1))]
        report = self.export({"hero.ab": bundle("cab-hero", objects, ["cab-gone"])})
        self.assertEqual([part["reason"] for part in self.parts(report)],
                         [None, "textureFailed", "textureFailed", "textureFailed", "missingReference", "missingReference"])
        details = [part["detail"] for part in self.parts(report)]
        self.assertIn("100 bytes, its size and format need 1936", details[1])
        self.assertIn("clothes.0a1b2c3d", details[2])
        self.assertIn("format 99", details[3])
        self.assertIn("texture: cab-gone", details[4])
        self.assertIn("material: cab-gone", details[5])
        self.assertEqual([row["name"] for row in report["failedTextures"]], ["Short", "Moved", "Odd"])
        self.assertEqual((report["status"], report["counts"]["clipsExported"], report["counts"]["meshesAttached"]), ("partial", 1, 1))
        self.assertEqual(self.base_colour(), {"index": 0})

    def test_a_picture_that_cannot_be_saved_leaves_no_file(self):
        def broken(image, target, **options):
            Path(target).write_bytes(b"half")
            raise OSError("disk full")

        with mock.patch.object(Image.Image, "save", broken):
            report = self.export({"hero.ab": bundle("cab-hero", [*MOVES, body(), renderer(pointer(5), pointer(10)), cloth(), skin()])})
        self.assertEqual((report["counts"]["textureFailed"], report["textures"]), (1, []))
        self.assertIn("disk full", report["failedTextures"][0]["reason"])


class PlatformTests(unittest.TestCase):
    """What Windows paths would change, checked on every platform."""

    NAMES = ["m/hero.ab", "m/V2.ab", "m/v1.ab", "m-2/b.ab", "M/z.ab", "a.ab", "m/sub/v0.ab"]
    ROOTS = PurePosixPath("/src"), PureWindowsPath("C:\\src")

    def test_files_are_named_and_ordered_alike(self):
        expected = sorted(self.NAMES, key=lambda name: PurePosixPath(name).parts)
        for root in self.ROOTS:
            with self.subTest(type(root).__name__):
                named = unity_animation_export._named([root / name for name in self.NAMES], root)
                self.assertEqual([name for _, name in named], expected)
                self.assertEqual([path for path, _ in named], [root / name for name in expected])

    def test_the_same_bundle_is_chosen(self):
        for root in self.ROOTS:
            with self.subTest(type(root).__name__):
                bundles = unity_bundle_set.BundleSet([])
                bundles.paths = {name: root / name for name in ("m/hero.ab", "m/v2.ab", "m/V3.ab", "a/v0.ab", "b/only.ab")}
                bundles._names = lambda path: ["CAB-skin"] if path.name.lower().startswith("v") else ["cab-" + path.stem]
                self.assertEqual(bundles.neighbours("m/hero.ab"), ["m/V3.ab", "m/v2.ab"])
                self.assertEqual(bundles.find("cab-skin", "m/hero.ab"), "m/V3.ab")  # the directory comes before the name
                self.assertEqual(bundles.find("cab-skin", "b/only.ab"), "a/v0.ab")
                self.assertEqual(bundles.find("cab-only", "m/hero.ab"), "b/only.ab")
                self.assertTrue(bundles.same_directory("m/hero.ab", "m/v2.ab"))
                self.assertFalse(bundles.same_directory("m/hero.ab", "a/v0.ab"))


class ImageFileTests(unittest.TestCase):
    def test_pixels_inside_the_file_and_in_a_stream_file_next_to_it(self):
        """Built games keep most pixels in a second file of the bundle; the committed fixtures have both kinds."""
        streamed = set()
        for fixture in ("unity-6000.7/pictures", "unity-content/unity-6000.6", "unity-interface/typed"):
            readers = [reader for reader in load((FIXTURES / (fixture + ".bundle")).read_bytes()).objects
                       if reader.type.name == "Texture2D"]
            with self.subTest(fixture), tempfile.TemporaryDirectory() as tmp:
                images = ImageFiles(tmp)
                for reader in readers:
                    texture_object = reader.read()
                    streamed.add(bool(texture_object.m_StreamData.path))
                    with Image.open(Path(tmp) / images.write(reader, "a")) as found:
                        self.assertEqual(found.convert("RGBA").tobytes(), texture_object.image.convert("RGBA").tobytes())
                self.assertEqual((len(images.written), images.failed), (len(readers), []))
        self.assertEqual(streamed, {True, False})

    def test_an_astc_texture(self):
        from UnityPy.export.Texture2DConverter import image_to_texture2d

        data, number = image_to_texture2d(Image.new("RGBA", (10, 7), (200, 40, 90, 255)), 50)
        reader, = load(bundle("cab-a", [skin(size=(10, 7), number=int(number), data=data)])).objects
        with tempfile.TemporaryDirectory() as tmp:
            with Image.open(Path(tmp) / ImageFiles(tmp).write(reader, "a")) as image:
                self.assertEqual(image.size, (10, 7))
                for found, given in zip(image.convert("RGBA").getpixel((5, 3)), (200, 40, 90, 255), strict=True):
                    self.assertAlmostEqual(found, given, delta=4)

    def test_file_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            images = ImageFiles(tmp)
            names = ["a/b\\c:d", "", "con", "x" * 90, "Straße", "STRASSE", " .hidden. "]
            objects = [skin(name, 20 + i) for i, name in enumerate(names)]
            files = [images.write(reader, "a") for reader in load(bundle("cab-a", objects)).objects]
            self.assertEqual(files, ["images/%s.png" % name for name in (
                "a_b_c_d", "texture", "_con", "x" * 60, "Straße", "STRASSE-2", "hidden")])


def plain(value):
    """Nested dicts as the objects the reader returns."""
    return SimpleNamespace(**{key: plain(item) if isinstance(item, dict) else item for key, item in value.items()})


class MaterialRuleTests(unittest.TestCase):
    def material(self, *, queue=-1, floats=(), ints=(), tags=()):
        return plain({"m_CustomRenderQueue": queue, "stringTagMap": list(tags),
                      "m_SavedProperties": {"m_Floats": list(floats), "m_Ints": list(ints)}})

    def test_alpha_mode(self):
        cases = [
            (dict(queue=2000), None, None), (dict(queue=2449), None, None), (dict(queue=2450), None, "MASK"),
            (dict(queue=2500), None, "MASK"), (dict(queue=2501), None, "BLEND"), (dict(), None, None),
            (dict(floats=[("_Surface", 1.0)]), None, "BLEND"), (dict(floats=[("_AlphaClip", 1.0)]), None, "MASK"),
            (dict(ints=[("_AlphaClip", 1)]), None, "MASK"), (dict(floats=[("_Surface", 0.0), ("_AlphaClip", 0.0)]), None, None),
            (dict(tags=[("RenderType", "TransparentCutout")]), None, "MASK"),
            (dict(), (3000, "transparent"), "BLEND"), (dict(), (2450, ""), "MASK"), (dict(), (None, "transparentcutout"), "MASK"),
            (dict(queue=2000), (3000, "transparent"), None),  # the material's own queue replaces the shader's
        ]
        for given, shader, expected in cases:
            with self.subTest(given=given, shader=shader):
                self.assertEqual(unity_materials.alpha_mode(self.material(**given), lambda shader=shader: shader), expected)

    def test_main_texture_order(self):
        def properties(*entries):
            return SimpleNamespace(m_TexEnvs=[(name, SimpleNamespace(m_Texture=target)) for name, target in entries])

        self.assertEqual(unity_materials.main_texture(properties(("_BaseMap", 2), ("_MainTex", 1)))[0], "_MainTex")
        self.assertEqual(unity_materials.main_texture(properties(("_MainTex", None), ("_BaseMap", 2)))[0], "_BaseMap")
        self.assertIsNone(unity_materials.main_texture(properties(("_BumpMap", 1), ("_RefractTex", 2))))

    def test_the_transform_reaches_the_same_texel_as_unity(self):
        for tiled in ((2, 3, 0.5, 0.25), (1, 1, 0, 0.5), (-1, 0.5, 1, 0)):
            offset_u, offset_v, scale_u, scale_v = unity_materials.texture_transform(tiled)
            for u, v in ((0, 0), (0.25, 0.75), (1, 1)):
                unity = (u * tiled[0] + tiled[2], v * tiled[1] + tiled[3])
                exported = (u * scale_u + offset_u, (1 - v) * scale_v + offset_v)
                self.assertAlmostEqual(exported[0], unity[0])
                self.assertAlmostEqual(exported[1], 1 - unity[1])

    def test_values_that_are_no_numbers_are_left_out(self):
        entry = plain({"m_Scale": {"x": float("nan"), "y": 1}, "m_Offset": {"x": 0, "y": 0}})
        self.assertIsNone(unity_materials.tiling(entry))


if __name__ == "__main__":
    unittest.main()
