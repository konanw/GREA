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
from unittest import mock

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
        gltf, binary = glb_parts(document.glb())
        sampler = gltf["animations"][0]["samplers"][0]
        self.assertEqual(accessor(gltf, binary, sampler["output"])[-1], (-2.0, 3.0, 4.0))  # X negated

        q = [0, 0, math.sin(math.pi / 4), math.cos(math.pi / 4)]
        c = clip("rot", [transform_binding(100, 2)], dense_count=4, dense=[0, 0, 0, 1, *q], dense_rate=1, stop=1.0)
        document, rows = anim.build_document("rig", SKELETON, [c])
        gltf, binary = glb_parts(document.glb())
        out = accessor(gltf, binary, gltf["animations"][0]["samplers"][0]["output"])[-1]
        self.assertAlmostEqual(out[2], -math.sin(math.pi / 4), places=5)  # y,z negated
        self.assertAlmostEqual(out[3], math.cos(math.pi / 4), places=5)

    def test_rest_pose_channel_is_dropped_and_constant_keeps_one_key(self):
        rest = clip("rest", [transform_binding(100, 1)], constant=[1.0, 0.0, 0.0], stop=0.0)  # == child rest
        self.assertEqual(anim.build_document("rig", SKELETON, [rest])[1][0]["channels"], 0)
        still = clip("still", [transform_binding(100, 1)], constant=[5.0, 0.0, 0.0], stop=0.0)
        document, rows = anim.build_document("rig", SKELETON, [still])
        gltf, binary = glb_parts(document.glb())
        sampler = gltf["animations"][0]["samplers"][0]
        self.assertEqual(accessor(gltf, binary, sampler["input"]), [(0.0,)])
        self.assertEqual(accessor(gltf, binary, sampler["output"]), [(-5.0, 0.0, 0.0)])
        self.assertEqual(rows[0]["moving"], 0)

    def test_unbound_path_is_reported(self):
        c = clip("u", [transform_binding(999, 1)], constant=[1.0, 2.0, 3.0], stop=0.0)
        rows = anim.build_document("rig", SKELETON, [c])[1]
        self.assertEqual((rows[0]["unbound"], rows[0]["channels"]), (1, 0))

    def test_node_hierarchy_and_glb_header(self):
        gltf, _ = glb_parts(anim.build_document("rig", SKELETON, [])[0].glb())
        self.assertEqual(len(gltf["nodes"]), 3)  # a root plus the two bones
        root = gltf["scenes"][0]["nodes"][0]
        self.assertEqual(len(gltf["nodes"][root]["children"]), 1)

    def test_bone_paths_and_clip_length_are_kept_as_extras(self):
        c = clip("mov", [transform_binding(100, 1)], dense_count=3, dense=[0, 0, 0, 2, 3, 4], stop=1.0, loop=1)
        data = anim.build_document("rig", SKELETON, [c])[0].glb()
        gltf, _ = glb_parts(data)
        self.assertEqual([node.get("extras") for node in gltf["nodes"]], [None, {"path": ""}, {"path": "root/child"}])
        self.assertEqual(gltf["animations"][0]["extras"], {"seconds": 1.0, "loop": True})
        self.assertEqual(struct.unpack_from("<I", data, 8)[0], len(data))

    def test_large_displacement_is_preserved_not_clamped(self):
        c = clip("far", [transform_binding(100, 1)], constant=[500.0, 0.0, 0.0], stop=0.0)
        document = anim.build_document("rig", SKELETON, [c])[0]
        gltf, binary = glb_parts(document.glb())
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
            rows = [dict(source=name, file=name + ".glb", name="m", vertices=3, bones=len(hashes),
                         matchedBones=sum(1 for h in hashes if h in index), attached=entry is not None,
                         reason=None if entry else "otherSkeleton", meshSource=name,
                         materialSource=None, variants=0, submeshes=[])]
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

    def test_a_mesh_step_that_raises_costs_neither_the_animation_nor_the_report(self):
        def broken(name, index):
            raise KeyError("mesh")

        def refused(name, index):  # an entry the glTF writer cannot serialise
            entries, materials, rows, _ = self._provider([0, 100])(name, index)
            return [dict(entries[0], joints=[("x",) * 4] * 3)], materials, rows, []
        for provider in (broken, refused):
            with self.subTest(provider.__name__), tempfile.TemporaryDirectory() as tmp:
                report = anim.export_bundles([self._own()], Path(tmp), mesh_provider=provider)
                gltf, _ = glb_parts((Path(tmp) / "hero.ab.glb").read_bytes())
                self.assertEqual(len(gltf["animations"]), 1)
                self.assertNotIn("meshes", gltf)
                self.assertEqual((report["counts"]["clipsExported"], report["counts"]["meshesAttached"]), (1, 0))
                self.assertEqual((report["status"], len(report["unresolvedMeshes"]), report["failures"]), ("partial", 1, []))
                Draft202012Validator(REPORT_DOCUMENT).validate(report)

    def test_unresolved_mesh_makes_the_status_partial(self):
        def provider(name, index):
            return [], [], [], [dict(source=name, reason="KeyError: external mesh not loaded")]
        with tempfile.TemporaryDirectory() as tmp:
            report = anim.export_bundles([self._own()], Path(tmp), mesh_provider=provider)
            self.assertEqual(report["status"], "partial")
            self.assertEqual(report["unresolvedMeshes"][0]["source"], "hero.ab")
            Draft202012Validator(REPORT_DOCUMENT).validate(report)


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
PREFIX = bytes(range(1, 41))


def animated_bundle():
    """A self-made UnityFS bundle whose clip moves root/child: the committed fixture, its clip refilled in memory."""
    from grea.recovery.unity.unity_source_formats import load

    env = load((FIXTURES / "unity-content/unity-6000.6.bundle").read_bytes())
    made = next(obj for obj in env.objects if obj.type.name == "AnimationClip")
    tree = made.read_typetree()
    tree["m_Name"], tree["m_Legacy"] = "walk", False
    tree["m_ClipBindingConstant"]["genericBindings"] = [dict(
        transform_binding(100, 1), script={"m_FileID": 0, "m_PathID": 0}, customType=0, isPPtrCurve=0, isIntCurve=0,
        isSerializeReferenceCurve=0, metaData=0)]
    tree["m_MuscleClip"]["m_Clip"]["data"]["m_ConstantClip"]["data"] = [2.0, 0.0, 0.0]
    made.save_typetree(tree)
    return env.file.save()


class SourceFileTests(unittest.TestCase):
    """Every input file is exported, counted or listed with the real reason."""

    def export(self, files, skeleton=None):
        import argparse

        from grea.features.source import unity_animation_export as cmd

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            for name, data in files.items():
                (src / name).write_bytes(data)
            rig, read = None, cmd._read_source
            if skeleton:  # no self-made bundle holds an Avatar, so only the rig is handed over as a type tree
                rig = Path(tmp) / "rig.ab"
                rig.write_bytes(b"rig")
            out = Path(tmp) / "out"
            args = argparse.Namespace(source=str(src), output=str(out), skeleton=rig and str(rig), fps=None)
            with mock.patch.object(cmd, "_read_source", lambda path: (skeleton, []) if Path(path).name == "rig.ab" else read(path)):
                _, code = cmd._export(args)
            report = json.loads((out / "unity-animation.json").read_text())
            Draft202012Validator(REPORT_DOCUMENT).validate(report)
            counts = report["counts"]
            self.assertEqual(counts["inputFiles"], len(files))
            self.assertEqual(counts["inputFiles"], sum(counts[key] for key in (
                "bundles", "withoutAnimation", "unreadable", "skipped", "notBundles")))
            self.assertNotIn("normalize-tuanjie", json.dumps(report))
            return report, code, {str(p.relative_to(out)): p.read_bytes() for p in out.rglob("*.glb")}

    def test_a_file_that_is_no_bundle_is_listed_by_its_extension(self):
        report, code, _ = self.export({"junk.ab": b"this is not a bundle at all", "notes.txt": b"not a bundle either"})
        self.assertEqual(report["skippedFiles"], [{"source": "junk.ab", "reason": "not a readable UnityFS bundle"}])
        self.assertEqual((report["counts"]["notBundles"], report["status"], code), (1, "partial", 1))

    def test_a_bundle_without_animation_is_counted_with_or_without_a_prefix(self):
        bundle = (FIXTURES / "unity-6000.6/fixture.bundle").read_bytes()
        report, code, _ = self.export({"bare.ab": bundle, "prefixed.ab": PREFIX + bundle})
        self.assertEqual((report["skippedFiles"], report["failures"]), ([], []))
        self.assertEqual((report["counts"]["withoutAnimation"], report["status"], code), (2, "ok", 0))

    def test_a_prefixed_bundle_with_animation_exports_directly(self):
        bundle = animated_bundle()
        report, code, files = self.export({"bare.ab": bundle, "prefixed.ab": PREFIX + bundle}, [("Avatar", RIG)])
        self.assertEqual((report["status"], code, report["counts"]["clipsExported"]), ("ok", 0, 2))
        self.assertEqual(set(files), {"bare.ab.glb", "prefixed.ab.glb"})
        for data in files.values():
            document, _ = glb_parts(data)
            self.assertEqual([len(a["channels"]) for a in document["animations"]], [1])

    def test_a_cut_or_padded_bundle_names_the_size_mismatch(self):
        bundle = (FIXTURES / "unity-6000.6/fixture.bundle").read_bytes()
        report, code, _ = self.export({"cut.ab": PREFIX + bundle[:-5], "padded.ab": PREFIX + bundle + b"tail",
                                       "bare-cut.ab": bundle[:-5]})
        reasons = {row["source"]: row["reason"] for row in report["skippedFiles"]}
        self.assertEqual(set(reasons), {"cut.ab", "padded.ab", "bare-cut.ab"})
        for reason in reasons.values():
            self.assertIn("recorded size does not match the file", reason)
        self.assertEqual((report["status"], code), ("partial", 1))

    def test_a_bundle_with_damaged_content_is_a_failure_not_an_empty_one(self):
        bundle = bytearray((FIXTURES / "unity-6000.6/fixture.bundle").read_bytes())
        middle = len(bundle) // 2
        bundle[middle:middle + 64] = b"\xff" * 64  # the recorded size still matches
        report, code, _ = self.export({"damaged.ab": bytes(bundle), "prefixed.ab": PREFIX + bytes(bundle)})
        self.assertEqual([row["source"] for row in report["failures"]], ["damaged.ab", "prefixed.ab"])
        self.assertEqual((report["counts"]["withoutAnimation"], report["status"], code), (0, "partial", 1))

    def test_a_read_error_in_a_valid_prefixed_bundle_is_a_failure(self):
        bundle = bytearray((FIXTURES / "unity-6000.6/fixture.bundle").read_bytes())
        bundle[8:12] = (99).to_bytes(4, "big")  # a UnityFS format the reader refuses; the size still matches
        report, code, _ = self.export({"new.ab": PREFIX + bytes(bundle)})
        self.assertEqual([row["source"] for row in report["failures"]], ["new.ab"])
        self.assertEqual((report["skippedFiles"], report["status"], code), ([], "partial", 1))


if __name__ == "__main__":
    unittest.main()
