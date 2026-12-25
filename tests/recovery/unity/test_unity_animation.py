"""Unity/Tuanjie skeletal animation export: self-made-sample checks.

Every sample is built from code as plain type-tree dicts (a two-bone rig and tiny clips covering streamed,
dense and constant curves); no real resource package is read. The checks cover the curve sampling, the
quaternion handling and coordinate conversion, the glTF channels, and the report behaviours.
"""
import json
import math
import struct
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.unity_animation import REPORT_DOCUMENT
from grea.recovery.unity import unity_animation as anim
from grea.recovery.unity import unity_mesh


def words(*chunks):
    raw = b"".join(chunks)
    return list(struct.unpack("<%dI" % (len(raw) // 4), raw))


def streamed_bytes(frames):
    """frames: [(time, [(curve_index, c0, c1, c2, c3), ...])] -> u32 word list of a streamed clip."""
    out = b""
    for time, keys in frames:
        out += struct.pack("<fi", time, len(keys))
        for index, c0, c1, c2, c3 in keys:
            out += struct.pack("<i4f", index, c0, c1, c2, c3)
    return words(out)


def clip(name, bindings, *, streamed=None, streamed_count=0, dense=None, dense_count=0, dense_rate=1,
         dense_begin=0.0, constant=None, start=0.0, stop=1.0, rate=1, loop=0):
    return {
        "m_Name": name, "m_SampleRate": rate,
        "m_ClipBindingConstant": {"genericBindings": bindings},
        "m_MuscleClip": {"m_StartTime": start, "m_StopTime": stop, "m_LoopTime": loop, "m_Clip": {"data": {
            "m_StreamedClip": {"data": streamed or [], "curveCount": streamed_count},
            "m_DenseClip": {"m_CurveCount": dense_count, "m_SampleRate": dense_rate,
                            "m_BeginTime": dense_begin, "m_SampleArray": dense or []},
            "m_ConstantClip": {"data": constant or []}}}}}


def transform_binding(path_hash, attribute):
    return {"typeID": 4, "attribute": attribute, "path": path_hash}


def avatar(bones):
    """bones: [(hash, parent, path, t, q, s)] -> an Avatar type tree with the real field layering.

    An Avatar's outermost fields are ``m_Name``, ``m_AvatarSize``, ``m_Avatar`` and ``m_TOS``. Only the
    skeleton and default pose live under ``m_Avatar``; ``m_TOS`` is its sibling, not nested inside it.
    """
    return {
        "m_Name": "",
        "m_AvatarSize": 0,
        "m_Avatar": {
            "m_AvatarSkeleton": {"m_ID": [b[0] for b in bones],
                                 "m_Node": [{"m_ParentId": b[1]} for b in bones]},
            "m_DefaultPose": {"m_X": [{"t": dict(zip("xyz", b[3])), "q": dict(zip("xyzw", b[4])),
                                       "s": dict(zip("xyz", b[5]))} for b in bones]},
        },
        "m_TOS": [[b[0], b[2]] for b in bones],
    }


RIG = avatar([(0, -1, "", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1)),
              (100, 0, "root/child", (1, 0, 0), (0, 0, 0, 1), (1, 1, 1))])
SKELETON = anim.read_skeleton(RIG)


def glb_parts(glb):
    length = struct.unpack_from("<I", glb, 12)[0]
    document = json.loads(glb[20:20 + length])
    return document, glb[20 + length + 8:]


def accessor(document, binary, index):
    acc = document["accessors"][index]
    view = document["bufferViews"][acc["bufferView"]]
    size = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[acc["type"]]
    data = binary[view["byteOffset"]:view["byteOffset"] + view["byteLength"]]
    return [struct.unpack_from("<%df" % size, data, i * 4 * size) for i in range(acc["count"])]


class SampleTests(unittest.TestCase):
    def test_constant_curve(self):
        sampled = anim.sample_clip(clip("c", [transform_binding(100, 1)], constant=[1.0, 2.0, 3.0], stop=0.0))
        self.assertEqual(sampled["transforms"][100]["translation"], [[1.0, 2.0, 3.0]])

    def test_streamed_cubic_and_infinite_first_frame(self):
        # Two curves: one flat held from the -inf boundary frame, one cubic value = dt (c2=1).
        data = streamed_bytes([(-3.4e38, [(0, 0.0, 0.0, 0.0, 7.0), (1, 0.0, 0.0, 0.0, 0.0)]),
                               (0.0, [(1, 0.0, 0.0, 1.0, 0.0)])])
        sampled = anim.sample_clip(clip("s", [transform_binding(100, 1)], streamed=data, streamed_count=2,
                                        constant=[0.0], stop=2.0, rate=1))
        pos = sampled["transforms"][100]["translation"]
        self.assertEqual(pos[0][0], 7.0)          # flat curve from the infinite boundary frame
        self.assertEqual([round(p[1], 3) for p in pos], [0.0, 1.0, 2.0])  # cubic value == elapsed seconds
        self.assertEqual([p[2] for p in pos], [0.0, 0.0, 0.0])            # third curve is the constant 0

    def test_dense_linear_interpolation(self):
        sampled = anim.sample_clip(clip("d", [transform_binding(100, 1)], dense_count=3,
                                        dense=[0, 0, 0, 2, 4, 6], dense_rate=1, stop=1.0, rate=1))
        self.assertEqual(sampled["transforms"][100]["translation"], [[0.0, 0.0, 0.0], [2.0, 4.0, 6.0]])

    def test_curve_count_mismatch_raises(self):
        with self.assertRaises(anim.AnimationError):
            anim.sample_clip(clip("bad", [transform_binding(100, 1)], constant=[1.0, 2.0], stop=0.0))

    def test_euler_binding_becomes_a_unit_quaternion(self):
        sampled = anim.sample_clip(clip("e", [transform_binding(100, 4)], constant=[0.0, 0.0, 90.0], stop=0.0))
        q = sampled["transforms"][100]["rotation"][0]
        self.assertAlmostEqual(math.sqrt(sum(c * c for c in q)), 1.0, places=6)
        self.assertAlmostEqual(q[2], math.sin(math.pi / 4), places=5)
        self.assertAlmostEqual(q[3], math.cos(math.pi / 4), places=5)

    def test_rotation_is_normalized_and_deviation_reported(self):
        sampled = anim.sample_clip(clip("r", [transform_binding(100, 2)], constant=[0.0, 0.0, 0.0, 2.0], stop=0.0))
        self.assertEqual(sampled["transforms"][100]["rotation"][0], [0.0, 0.0, 0.0, 1.0])
        self.assertAlmostEqual(sampled["maxQuaternionDeviation"], 1.0, places=6)

    def test_non_transform_curves_are_counted_not_bound(self):
        sampled = anim.sample_clip(clip("o", [transform_binding(100, 1), {"typeID": 0, "attribute": 0, "path": 5}],
                                        constant=[1.0, 2.0, 3.0, 9.0], stop=0.0))
        self.assertEqual(sampled["other"], 1)
        self.assertNotIn(5, sampled["transforms"])


class DocumentTests(unittest.TestCase):
    def test_translation_and_rotation_are_converted_to_gltf(self):
        c = clip("mov", [transform_binding(100, 1)], dense_count=3, dense=[0, 0, 0, 2, 3, 4], dense_rate=1, stop=1.0)
        document, rows = anim.build_document("rig", SKELETON, [c])
        gltf, binary = glb_parts(anim.build_glb(document))
        sampler = gltf["animations"][0]["samplers"][0]
        self.assertEqual(accessor(gltf, binary, sampler["output"])[-1], (-2.0, 3.0, 4.0))  # X negated

        q = [0, 0, math.sin(math.pi / 4), math.cos(math.pi / 4)]
        c = clip("rot", [transform_binding(100, 2)], dense_count=4, dense=[0, 0, 0, 1, *q], dense_rate=1, stop=1.0)
        document, rows = anim.build_document("rig", SKELETON, [c])
        gltf, binary = glb_parts(anim.build_glb(document))
        out = accessor(gltf, binary, gltf["animations"][0]["samplers"][0]["output"])[-1]
        self.assertAlmostEqual(out[2], -math.sin(math.pi / 4), places=5)  # y,z negated
        self.assertAlmostEqual(out[3], math.cos(math.pi / 4), places=5)

    def test_rest_pose_channel_is_dropped_and_constant_keeps_one_key(self):
        rest = clip("rest", [transform_binding(100, 1)], constant=[1.0, 0.0, 0.0], stop=0.0)  # == child rest
        self.assertEqual(anim.build_document("rig", SKELETON, [rest])[1][0]["channels"], 0)
        still = clip("still", [transform_binding(100, 1)], constant=[5.0, 0.0, 0.0], stop=0.0)
        document, rows = anim.build_document("rig", SKELETON, [still])
        gltf, binary = glb_parts(anim.build_glb(document))
        sampler = gltf["animations"][0]["samplers"][0]
        self.assertEqual(accessor(gltf, binary, sampler["input"]), [(0.0,)])
        self.assertEqual(accessor(gltf, binary, sampler["output"]), [(-5.0, 0.0, 0.0)])
        self.assertEqual(rows[0]["moving"], 0)

    def test_unbound_path_is_reported(self):
        c = clip("u", [transform_binding(999, 1)], constant=[1.0, 2.0, 3.0], stop=0.0)
        rows = anim.build_document("rig", SKELETON, [c])[1]
        self.assertEqual((rows[0]["unbound"], rows[0]["channels"]), (1, 0))

    def test_node_hierarchy_and_glb_header(self):
        gltf, _ = glb_parts(anim.build_glb(anim.build_document("rig", SKELETON, [])[0]))
        self.assertEqual(len(gltf["nodes"]), 3)  # a root plus the two bones
        root = gltf["scenes"][0]["nodes"][0]
        self.assertEqual(len(gltf["nodes"][root]["children"]), 1)

    def test_large_displacement_is_preserved_not_clamped(self):
        c = clip("far", [transform_binding(100, 1)], constant=[500.0, 0.0, 0.0], stop=0.0)
        document = anim.build_document("rig", SKELETON, [c])[0]
        gltf, binary = glb_parts(anim.build_glb(document))
        self.assertEqual(accessor(gltf, binary, gltf["animations"][0]["samplers"][0]["output"])[0], (-500.0, 0.0, 0.0))


class ExportBundlesTests(unittest.TestCase):
    def _own(self, name="hero.ab"):
        c = clip("walk", [transform_binding(100, 1)], dense_count=3, dense=[0, 0, 0, 2, 0, 0], dense_rate=1, stop=1.0)
        return (name, [("Avatar", RIG), ("AnimationClip", c)])

    def test_own_skeleton_export_writes_glb_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = anim.export_bundles([self._own()], Path(tmp))
            self.assertEqual((report["status"], report["counts"]["clipsFound"], report["counts"]["clipsExported"]), ("ok", 1, 1))
            glb = Path(tmp) / "hero.ab.glb"
            self.assertTrue(glb.is_file())
            gltf, _ = glb_parts(glb.read_bytes())
            self.assertEqual(len(gltf["animations"]), 1)
            Draft202012Validator(REPORT_DOCUMENT).validate(report)

    def test_external_skeleton_parameter(self):
        c = clip("idle", [transform_binding(100, 2)], dense_count=4, dense=[0, 0, 0, 1, 0, 0, 1, 0], dense_rate=1, stop=1.0)
        with tempfile.TemporaryDirectory() as tmp:
            report = anim.export_bundles([("anim/only.ab", [("AnimationClip", c)])], Path(tmp),
                                         skeleton=[("Avatar", RIG)])
            self.assertEqual((report["status"], report["counts"]["clipsExported"]), ("ok", 1))
            self.assertTrue((Path(tmp) / "anim/only.ab.glb").is_file())

    def test_package_with_clips_but_no_skeleton_is_reported(self):
        c = clip("orphan", [transform_binding(100, 1)], constant=[1.0, 2.0, 3.0], stop=0.0)
        with tempfile.TemporaryDirectory() as tmp:
            report = anim.export_bundles([("shared/clips.ab", [("AnimationClip", c)])], Path(tmp))
            self.assertEqual(report["status"], "partial")
            self.assertEqual((report["counts"]["clipsFound"], report["counts"]["clipsExported"]), (1, 0))
            self.assertEqual(report["packagesWithoutSkeleton"][0]["source"], "shared/clips.ab")
            self.assertEqual(report["packagesWithoutSkeleton"][0]["clips"], ["orphan"])

    def test_a_bad_clip_is_isolated_and_the_good_ones_still_export(self):
        good = clip("good", [transform_binding(100, 1)], dense_count=3, dense=[0, 0, 0, 1, 0, 0], dense_rate=1, stop=1.0)
        bad = clip("bad", [transform_binding(100, 1)], constant=[1.0, 2.0], stop=0.0)  # 2 curves for a 3-curve binding
        with tempfile.TemporaryDirectory() as tmp:
            report = anim.export_bundles([("mix.ab", [("Avatar", RIG), ("AnimationClip", good), ("AnimationClip", bad)])], Path(tmp))
            self.assertEqual(report["status"], "partial")
            self.assertEqual(report["counts"]["failed"], 1)
            self.assertEqual(report["failures"][0]["name"], "bad")
            gltf, _ = glb_parts((Path(tmp) / "mix.ab.glb").read_bytes())
            self.assertEqual([a["name"] for a in gltf["animations"]], ["good"])
            Draft202012Validator(REPORT_DOCUMENT).validate(report)

    def test_empty_clip_is_reported_without_channels(self):
        rest = clip("rest", [transform_binding(100, 1)], constant=[1.0, 0.0, 0.0], stop=0.0)  # equals the rest pose
        with tempfile.TemporaryDirectory() as tmp:
            report = anim.export_bundles([self._own(), ("still.ab", [("Avatar", RIG), ("AnimationClip", rest)])], Path(tmp))
            self.assertIn("still.ab:rest", report["clipsWithoutChannels"])

    def test_tos_is_a_top_level_sibling_of_m_avatar(self):
        # The real Avatar layering: m_TOS sits beside m_Avatar, not inside it. read_skeleton must read it
        # from the top level; a sample that nests m_TOS under m_Avatar is what hid an earlier crash.
        self.assertIn("m_TOS", RIG)
        self.assertNotIn("m_TOS", RIG["m_Avatar"])
        self.assertEqual(RIG["m_Avatar"].keys(), {"m_AvatarSkeleton", "m_DefaultPose"})
        self.assertEqual(SKELETON[1]["path"], "root/child")

    def test_a_bad_package_is_isolated_and_the_run_continues(self):
        # A package whose Avatar is malformed raises inside read_skeleton; that must be caught per package,
        # counted as a failure, and must not stop the following package from exporting.
        broken = {"m_TOS": [], "m_Avatar": {}}  # no m_AvatarSkeleton -> KeyError in read_skeleton
        c = clip("idle", [transform_binding(100, 1)], dense_count=3, dense=[0, 0, 0, 1, 0, 0], dense_rate=1, stop=1.0)
        good = clip("walk", [transform_binding(100, 1)], dense_count=3, dense=[0, 0, 0, 1, 0, 0], dense_rate=1, stop=1.0)
        with tempfile.TemporaryDirectory() as tmp:
            report = anim.export_bundles(
                [("bad.ab", [("Avatar", broken), ("AnimationClip", c)]),
                 ("good.ab", [("Avatar", RIG), ("AnimationClip", good)])], Path(tmp))
            self.assertEqual(report["status"], "partial")
            self.assertEqual(report["counts"]["failed"], 1)
            self.assertEqual(report["failures"][0]["source"], "bad.ab")
            self.assertIsNone(report["failures"][0]["name"])
            self.assertFalse((Path(tmp) / "bad.ab.glb").exists())
            self.assertTrue((Path(tmp) / "good.ab.glb").is_file())
            Draft202012Validator(REPORT_DOCUMENT).validate(report)


def _identity_bindpose():
    return {"e%d%d" % (r, c): (1.0 if r == c else 0.0) for r in range(4) for c in range(4)}


class MeshAttachmentTests(unittest.TestCase):
    """A mesh_provider attaches a skinned mesh to the same glTF as the rig, and the report records it."""

    # One triangle, every vertex on bone 0, two bones matching the rig (hashes 0 and 100).
    DECODED = dict(vertices=[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], normals=[], uvs=[],
                   submeshes=[[(0, 1, 2)]], bone_indices=[(0, 0, 0, 0)] * 3,
                   bone_weights=[(1.0, 0.0, 0.0, 0.0)] * 3, vertex_count=3)

    def _provider(self, hashes):
        def provider(name, index):
            entry = unity_mesh.mesh_entry("m", self.DECODED, [_identity_bindpose(), _identity_bindpose()],
                                          hashes, index, material_slots=[0])
            rows = [dict(source=name, name="m", vertices=3, bones=len(hashes),
                         matchedBones=sum(1 for h in hashes if h in index), attached=entry is not None)]
            return ([entry] if entry else []), [("mat", None, None)], rows, []
        return provider

    def _own(self):
        c = clip("walk", [transform_binding(100, 1)], dense_count=3, dense=[0, 0, 0, 2, 0, 0], dense_rate=1, stop=1.0)
        return ("hero.ab", [("Avatar", RIG), ("AnimationClip", c)])

    def test_mesh_is_attached_with_a_skin_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = anim.export_bundles([self._own()], Path(tmp), mesh_provider=self._provider([0, 100]))
            gltf, binary = glb_parts((Path(tmp) / "hero.ab.glb").read_bytes())
            self.assertEqual(len(gltf["meshes"]), 1)
            self.assertEqual(len(gltf["skins"]), 1)
            self.assertEqual(len(gltf["skins"][0]["joints"]), 2)      # one node per mesh bone
            self.assertEqual(len(gltf["materials"]), 1)
            self.assertEqual(report["counts"]["meshesAttached"], 1)
            self.assertTrue(report["meshes"][0]["attached"])
            self.assertEqual(report["status"], "ok")
            Draft202012Validator(REPORT_DOCUMENT).validate(report)

    def test_a_foreign_mesh_is_dropped_not_attached(self):
        # Bones that do not match the rig at all: a different character's mesh sharing the package.
        with tempfile.TemporaryDirectory() as tmp:
            report = anim.export_bundles([self._own()], Path(tmp),
                                         mesh_provider=self._provider([7, 8]))
            gltf, _ = glb_parts((Path(tmp) / "hero.ab.glb").read_bytes())
            self.assertNotIn("skins", gltf)
            self.assertEqual(report["counts"]["meshesAttached"], 0)
            self.assertFalse(report["meshes"][0]["attached"])

    def test_unresolved_mesh_makes_the_status_partial(self):
        def provider(name, index):
            return [], [], [], [dict(source=name, reason="KeyError: external mesh not loaded")]
        with tempfile.TemporaryDirectory() as tmp:
            report = anim.export_bundles([self._own()], Path(tmp), mesh_provider=provider)
            self.assertEqual(report["status"], "partial")
            self.assertEqual(report["unresolvedMeshes"][0]["source"], "hero.ab")
            Draft202012Validator(REPORT_DOCUMENT).validate(report)


class SkippedFileTests(unittest.TestCase):
    """The command must list, not silently drop, a bundle-extension file it cannot read."""

    def test_unreadable_bundle_files_are_reported_and_counted(self):
        import argparse

        from grea.features.source import unity_animation_export as cmd

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            (src / "junk.ab").write_bytes(b"this is not a bundle at all")
            # UnityFS signature after a short prefix -- a Tuanjie .ab that still needs normalising.
            (src / "prefixed.ab").write_bytes(b"\x07\x11\x02\x03UnityFS\x00" + b"\x00" * 64)
            (src / "notes.txt").write_bytes(b"not a bundle, and not a bundle extension")
            out = Path(tmp) / "out"
            args = argparse.Namespace(source=str(src), output=str(out), skeleton=None, fps=None)

            result, code = cmd._export(args)
            report = json.loads((out / "unity-animation.json").read_text())
            skipped = {row["source"]: row["reason"] for row in report["skippedFiles"]}

            self.assertIn("junk.ab", skipped)
            self.assertIn("prefixed.ab", skipped)
            self.assertNotIn("notes.txt", skipped)                       # not a bundle extension -> silent
            self.assertIn("normalize-tuanjie", skipped["prefixed.ab"])    # prefix hint
            self.assertNotIn("normalize-tuanjie", skipped["junk.ab"])     # not prefixed -> no hint
            self.assertEqual(report["counts"]["skipped"], 2)
            self.assertEqual((report["status"], code), ("partial", 1))
            Draft202012Validator(REPORT_DOCUMENT).validate(report)


if __name__ == "__main__":
    unittest.main()
