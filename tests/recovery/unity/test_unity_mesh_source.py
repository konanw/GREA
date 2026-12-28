"""Skinned meshes of a package: how they are read, matched to the rig and written.

Every input is built from code. ``ExportTests`` runs the whole command on self-made bundles that hold a rig, a clip,
a mesh, a renderer and a material, so reading, decoding and references between bundles are exercised for real.
"""
import argparse
import json
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.unity_animation import REPORT_DOCUMENT
from grea.features.source import unity_animation_export
from grea.features.source.unity_animation_export import _mesh_provider

from .test_unity_animation import RIG, clip, glb_parts, transform_binding
from .unity_bundle_samples import bundle, pointer, skinned_mesh


def _identity():
    return {"e%d%d" % (r, c): (1.0 if r == c else 0.0) for r in range(4) for c in range(4)}


def _decoded(bones=2):
    return dict(vertices=[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], normals=[], uvs=[],
                submeshes=[[(0, 1, 2)]], bone_indices=[(0, 0, 0, 0)] * 3,
                bone_weights=[(1.0, 0.0, 0.0, 0.0)] * 3, vertex_count=3)


def _part(material, **known):
    return dict(dict(material=material, texture=None, alphaMode="OPAQUE", tiling=None), **known)


def _spec(name, hashes, *parts):
    return dict(name=name, decoded=_decoded(), bind_poses=[_identity() for _ in hashes], bone_name_hashes=list(hashes),
                source="pkg.ab", renderer_source="pkg.ab", variants=0, parts=lambda: list(parts))


INDEX = {0: 1, 100: 2}  # a two-bone rig: path hash -> glTF node


class MeshProviderTests(unittest.TestCase):
    def test_two_meshes_merge_materials_with_offset_slots(self):
        raw = {"pkg.ab": dict(meshes=[_spec("m0", [0, 100], _part("red")), _spec("m1", [0, 100], _part("blue"))],
                              unresolved=[])}
        entries, materials, rows, unresolved = _mesh_provider(raw.get)("pkg.ab", INDEX)
        self.assertEqual(len(entries), 2)
        self.assertEqual(materials, [("red", None, None, None, None), ("blue", None, None, None, None)])
        # Each mesh's one sub-mesh points at its own material: the second is offset into the merged list.
        self.assertEqual(entries[0]["primitives"][0][2], 0)
        self.assertEqual(entries[1]["primitives"][0][2], 1)
        self.assertTrue(all(row["attached"] for row in rows))
        self.assertEqual(unresolved, [])

    def test_foreign_mesh_is_reported_but_not_attached(self):
        foreign = dict(_spec("foreign", [7, 8]), parts=lambda: self.fail("a mesh that is left off must not cost a texture"))
        raw = {"pkg.ab": dict(meshes=[_spec("ok", [0, 100], _part("a")), foreign], unresolved=[])}
        entries, materials, rows, _ = _mesh_provider(raw.get)("pkg.ab", INDEX)
        self.assertEqual(len(entries), 1)
        attached = {row["name"]: row["attached"] for row in rows}
        self.assertEqual(attached, {"ok": True, "foreign": False})
        self.assertEqual(rows[1]["matchedBones"], 0)

    def test_the_texture_path_starts_at_the_glb(self):
        part = _part("skin", texture="images/a b#1.png", alphaMode="MASK", alphaCutoff=0.3, tiling=(2, 4, 0.5, 0.25))
        raw = {name: dict(meshes=[_spec("m", [0, 100], part)], unresolved=[]) for name in ("top.ab", "one/two/deep.ab")}
        found = {name: _mesh_provider(raw.get)(name, INDEX)[1][0] for name in raw}
        transform = (0.5, 1 - 4 - 0.25, 2, 4)
        self.assertEqual(found["top.ab"], ("skin", "images/a%20b%231.png", "MASK", transform, 0.3))
        self.assertEqual(found["one/two/deep.ab"], ("skin", "../../images/a%20b%231.png", "MASK", transform, 0.3))

    def test_unresolved_meshes_pass_through(self):
        raw = {"pkg.ab": dict(meshes=[], unresolved=["KeyError: external mesh"])}
        entries, _, rows, unresolved = _mesh_provider(raw.get)("pkg.ab", INDEX)
        self.assertEqual((entries, rows), ([], []))
        self.assertEqual(unresolved, [dict(source="pkg.ab", reason="KeyError: external mesh")])

    def test_a_package_with_no_meshes_yields_nothing(self):
        self.assertEqual(_mesh_provider({}.get)("absent.ab", INDEX), ([], [], [], []))


HASHES = [0, 100]
WALK = clip("walk", [transform_binding(100, 1)], constant=[2.0, 0.0, 0.0], stop=0.0)
MOVES = [("Avatar", 1, RIG), ("AnimationClip", 2, WALK)]


def body(name="body", path_id=5, hashes=HASHES, **options):
    return "Mesh", path_id, skinned_mesh(name, hashes, **options)


def renderer(mesh, path_id=6, material=None):
    return "SkinnedMeshRenderer", path_id, {"m_Mesh": mesh, "m_Materials": [material] if material else []}


class ExportTests(unittest.TestCase):
    def export(self, files):
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / "src", Path(tmp) / "out"
            for name, data in files.items():
                (source / name).parent.mkdir(parents=True, exist_ok=True)
                (source / name).write_bytes(data)
            _, code = unity_animation_export._export(argparse.Namespace(
                source=str(source), output=str(output), skeleton=None, fps=None))
            report = json.loads((output / "unity-animation.json").read_text())
            Draft202012Validator(REPORT_DOCUMENT).validate(report)
            counts = report["counts"]
            self.assertEqual(counts["inputFiles"], len(files))
            self.assertEqual(counts["inputFiles"], sum(counts[key] for key in (
                "bundles", "withoutAnimation", "unreadable", "skipped", "notBundles")))
            written = {path.relative_to(output).as_posix(): glb_parts(path.read_bytes())[0] for path in output.rglob("*.glb")}
            return report, code, written

    def assert_skinned(self, gltf, meshes=1):
        self.assertEqual((len(gltf["meshes"]), len(gltf["skins"]), len(gltf["animations"])), (meshes, meshes, 1))
        paths = [gltf["nodes"][node]["extras"]["path"] for node in gltf["skins"][0]["joints"]]
        self.assertEqual(paths, ["", "root/child"])

    def test_a_mesh_in_the_package_is_attached_with_or_without_a_prefix(self):
        data = bundle("cab-hero", [*MOVES, body(), renderer(pointer(5), material=pointer(7)), ("Material", 7, {"m_Name": "skin"})])
        report, code, written = self.export({"bare.ab": data, "prefixed.ab": bytes(range(1, 41)) + data})
        self.assertEqual((report["status"], code, report["counts"]["meshesAttached"]), ("ok", 0, 2))
        for name in ("bare.ab.glb", "prefixed.ab.glb"):
            self.assert_skinned(written[name])
            self.assertEqual(written[name]["materials"][0]["name"], "skin")

    def test_a_mesh_without_a_renderer_is_attached_once(self):
        report, _, written = self.export({"hero.ab": bundle("cab-hero", [*MOVES, body()])})
        self.assertEqual((report["status"], report["counts"]["meshesFound"]), ("ok", 1))
        self.assert_skinned(written["hero.ab.glb"])

    def test_a_mesh_from_a_package_without_animation_is_attached_and_the_files_still_add_up(self):
        for prefix in (b"", bytes(range(1, 41))):
            with self.subTest(prefix=len(prefix)):
                report, code, written = self.export({
                    "hero.ab": prefix + bundle("cab-hero", [*MOVES, renderer(pointer(5, 1), material=pointer(7, 1))], ["cab-parts"]),
                    "parts.ab": prefix + bundle("cab-parts", [body(), ("Material", 7, {"m_Name": "cloth"})]),
                    "other.ab": bundle("cab-other", [("Material", 7, {"m_Name": "unused"})])})
                self.assertEqual((report["status"], code), ("ok", 0))
                self.assertEqual((report["counts"]["bundles"], report["counts"]["withoutAnimation"]), (1, 2))
                self.assertEqual(set(written), {"hero.ab.glb"})
                self.assert_skinned(written["hero.ab.glb"])
                self.assertEqual(written["hero.ab.glb"]["materials"][0]["name"], "cloth")

    def test_one_bad_mesh_is_reported_and_everything_else_exports(self):
        report, code, written = self.export({
            "hero.ab": bundle("cab-hero", [
                *MOVES, body(), renderer(pointer(5)),
                body("no-poses", 15, poses=1), body("no-such-bone", 25, bone=9), renderer(pointer(5, 1), 26),
                renderer(pointer(15), 28), renderer(pointer(25), 29),
                ("SkinnedMeshRenderer", 27, {})], ["cab-missing"]),
            "second.ab": bundle("cab-second", [*MOVES, body()])})
        self.assertEqual((report["status"], code, report["failures"]), ("partial", 1, []))
        self.assertEqual((report["counts"]["clipsExported"], report["counts"]["meshesAttached"]), (2, 2))
        reasons = sorted(row["reason"] for row in report["unresolvedMeshes"])
        self.assertEqual(len(reasons), 3)
        for reason, text in zip(reasons, ("cab-missing", "no-poses: ", "no-such-bone: ")):
            self.assertIn(text, reason)
        self.assertEqual({row["source"] for row in report["unresolvedMeshes"]}, {"hero.ab"})
        self.assert_skinned(written["hero.ab.glb"])
        self.assert_skinned(written["second.ab.glb"])

    def test_a_damaged_package_does_not_stop_the_others(self):
        damaged = bytearray(bundle("cab-bad", [*MOVES, body()]))
        middle = len(damaged) // 2
        damaged[middle:middle + 64] = b"\xff" * 64
        report, code, written = self.export({"bad.ab": bytes(damaged), "hero.ab": bundle("cab-hero", [*MOVES, body()])})
        self.assertEqual((report["status"], code, [row["source"] for row in report["failures"]]), ("partial", 1, ["bad.ab"]))
        self.assert_skinned(written["hero.ab.glb"])

    def test_another_characters_mesh_is_left_off(self):
        report, code, written = self.export({"hero.ab": bundle("cab-hero", [*MOVES, body(), body("guest", 15, [7, 8])])})
        self.assertEqual({row["name"]: row["attached"] for row in report["meshes"]}, {"body": True, "guest": False})
        self.assertEqual((report["status"], code), ("ok", 0))
        self.assert_skinned(written["hero.ab.glb"])


if __name__ == "__main__":
    unittest.main()
