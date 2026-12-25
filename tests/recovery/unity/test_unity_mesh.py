"""Self-made tests for the Unity/Tuanjie skinned-mesh mapping.

Tiny hand-built meshes (two or three vertices, one or two bones); no real game data. The
coordinate and skin conversions here were pinned against reference exports, so the numbers
asserted below are the reference's own.
"""
import unittest
import unittest.mock

import grea.recovery.unity.unity_mesh as mesh
from grea.recovery.unity.unity_source_formats import load

from .unity_bundle_samples import bundle, packed, skinned_mesh


def identity():
    return {"e%d%d" % (r, c): (1.0 if r == c else 0.0) for r in range(4) for c in range(4)}


class ConvertTests(unittest.TestCase):
    def test_position_negates_x(self):
        self.assertEqual(mesh.convert_position([1.0, 2.0, 3.0]), [-1.0, 2.0, 3.0])

    def test_normal_negates_x(self):
        self.assertEqual(mesh.convert_normal([1.0, -2.0, 3.0]), [-1.0, -2.0, 3.0])

    def test_uv_flips_v_only(self):
        self.assertEqual(mesh.convert_uv([0.25, 0.1]), [0.25, 0.9])

    def test_bind_pose_identity_stays_identity(self):
        self.assertEqual(mesh.convert_bind_pose(identity()),
                         [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])

    def test_bind_pose_is_fMf_and_column_major(self):
        # A translation lives in column 3 (e03,e13,e23). F*M*F negates row 0; column-major
        # output puts that column last, so its first component flips sign.
        m = identity()
        m["e03"], m["e13"], m["e23"] = 5.0, 6.0, 7.0
        self.assertEqual(mesh.convert_bind_pose(m)[12:16], [-5.0, 6.0, 7.0, 1.0])

    def test_bind_pose_off_diagonal_sign(self):
        # e01 is row 0, col 1: F*M*F multiplies it by s[0]*s[1] = -1. Column-major index = 4.
        m = identity()
        m["e01"] = 0.5
        self.assertEqual(mesh.convert_bind_pose(m)[4], -0.5)


class TopologyTests(unittest.TestCase):
    def test_flatten_reverses_winding_and_records_spans(self):
        flat, spans = mesh._flatten_submeshes([[(0, 1, 2), (3, 4, 5)], [(6, 7, 8)]])
        self.assertEqual(flat, [2, 1, 0, 5, 4, 3, 8, 7, 6])
        self.assertEqual(spans, [(0, 6), (6, 3)])


class SkinJointTests(unittest.TestCase):
    def test_maps_bones_counts_matches_and_falls_back_to_zero(self):
        joints, matched = mesh.map_skin_joints([10, 20, 30], {10: 5, 30: 7})
        self.assertEqual(joints, [5, 0, 7])  # 20 has no node -> 0
        self.assertEqual(matched, 2)


class SanitizeTests(unittest.TestCase):
    def test_a_damaged_negative_weight_is_dropped_with_its_joint(self):
        joints, weights = mesh.sanitize_skin((2, 0, 3, 4), (0.75, 0.125, 0.125, -0.5))
        self.assertEqual(joints[3], 0)                       # unused slot -> joint 0
        self.assertTrue(all(w >= 0 for w in weights))
        self.assertAlmostEqual(sum(weights), 1.0, places=6)

    def test_valid_weights_only_renormalized(self):
        joints, weights = mesh.sanitize_skin((1, 2, 0, 0), (0.25, 0.25, 0.0, 0.0))
        self.assertEqual(joints, (1, 2, 0, 0))
        self.assertAlmostEqual(weights[0], 0.5)
        self.assertAlmostEqual(sum(weights), 1.0, places=6)

    def test_fewer_than_four_bones_per_vertex_are_filled_up(self):
        self.assertEqual(mesh.sanitize_skin((3, 4), (0.75, 0.25)), ((3, 4, 0, 0), (0.75, 0.25, 0.0, 0.0)))
        self.assertEqual(mesh.sanitize_skin((3,), None), ((3, 0, 0, 0), (1.0, 0.0, 0.0, 0.0)))


class CompressedSkinTests(unittest.TestCase):
    """Self-made meshes read through the real decoder: weights are 31sts, and a fourth one is left to be worked out."""

    # (stored weights, bones) of one vertex; three weights below 31 are followed by one more bone.
    STORED = [((15, 9, 3), (4, 3, 2, 1)), ((1, 0, 0), (1, 2, 3, 4)), ((0, 0, 0), (1, 2, 3, 4)),
              ((31,), (3,)), ((20, 11), (2, 4)), ((10, 11, 10), (1, 2, 3))]

    def decode(self, tree):
        data = bundle("cab-mesh", [("Mesh", 5, tree)])
        return mesh.decode_mesh(next(reader for reader in load(data).objects if reader.type.name == "Mesh").read())

    def test_the_fourth_weight_is_what_is_missing_to_one_and_keeps_its_bone(self):
        weights = [value for stored, _ in self.STORED for value in stored]
        bones = [value for _, used in self.STORED for value in used]
        points = [value for i in range(len(self.STORED)) for value in (i, i % 2, 0)]
        tree = dict(skinned_mesh("body", [0, 1, 2, 3, 4], vertices=()), m_CompressedMesh={
            "m_Vertices": dict(packed(points, 4), m_Start=0.0, m_Range=15.0),  # a compressed mesh packs its positions too
            "m_Weights": packed(weights, 5), "m_BoneIndices": packed(bones, 3)})
        decoded = self.decode(tree)
        self.assertEqual(decoded["vertex_count"], len(self.STORED))
        for (stored, used), found, joints in zip(self.STORED, decoded["bone_weights"], decoded["bone_indices"], strict=True):
            with self.subTest(stored=stored):
                expected = [value / 31 for value in stored]
                if len(used) == 4:
                    expected.append((31 - sum(stored)) / 31)
                expected += [0.0] * (4 - len(expected))
                for one, other in zip(found, expected, strict=True):
                    self.assertAlmostEqual(one, other, places=12)
                self.assertAlmostEqual(sum(found), 1.0, places=12)
                self.assertEqual(tuple(joints), (*used, *[0] * (4 - len(used))))
                exported_joints, exported = mesh.sanitize_skin(joints, found)
                self.assertAlmostEqual(exported[3], expected[3], places=12)
                self.assertEqual(exported_joints[3], used[3] if len(used) == 4 else 0)

    def test_an_uncompressed_mesh_keeps_its_weights(self):
        for given in ((0.5, 0.25, 0.125, 0.125), (0.5, 0.25, 0.125, 0.0), (1.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)):
            with self.subTest(given=given), unittest.mock.patch.object(mesh, "restore_fourth_weights") as restore:
                decoded = self.decode(skinned_mesh("body", [0, 1], weights=given))
                self.assertEqual(decoded["bone_weights"], [given] * 3)
                restore.assert_not_called()

    def test_a_reader_that_has_the_sum_right_is_left_alone(self):
        right = [(15 / 31, 9 / 31, 3 / 31, 4 / 31), (1 / 31, 0.0, 0.0, 30 / 31), (1.0, 0.0, 0.0, 0.0)]
        self.assertEqual(mesh.restore_fourth_weights(right), right)


class MeshEntryTests(unittest.TestCase):
    def _decoded(self):
        return dict(
            vertices=[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
            normals=[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
            uvs=[[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]],
            submeshes=[[(0, 1, 2)]],
            bone_weights=[(1.0, 0, 0, 0), (0.5, 0.5, 0, 0), (1.0, 0, 0, 0)],
            bone_indices=[(0, 0, 0, 0), (0, 1, 0, 0), (1, 0, 0, 0)],
            vertex_count=3,
        )

    def test_builds_character_mesh_entry(self):
        entry = mesh.mesh_entry("m", self._decoded(), [identity(), identity()],
                                [100, 200], {100: 0, 200: 1})
        self.assertEqual(entry["positions"][0], [-1.0, 0.0, 0.0])
        self.assertEqual(entry["uvs"][2], [0.0, 0.0])          # [0,1] -> V flipped -> [0,0]
        self.assertEqual(entry["indices"], [2, 1, 0])           # winding reversed
        self.assertEqual(entry["primitives"], [(0, 3, None)])
        self.assertEqual(entry["skinJoints"], [0, 1])
        self.assertEqual(len(entry["inverseBind"]), 2)
        self.assertEqual(entry["joints"][0], (0, 0, 0, 0))
        self.assertAlmostEqual(sum(entry["weights"][1]), 1.0, places=6)

    def test_material_slots_land_on_primitives(self):
        decoded = self._decoded()
        decoded["submeshes"] = [[(0, 1, 2)], [(1, 2, 0)]]
        entry = mesh.mesh_entry("m", decoded, [identity(), identity()], [1, 2], {1: 0, 2: 1},
                                material_slots=[3, None])
        self.assertEqual(entry["primitives"], [(0, 3, 3), (3, 3, None)])

    def test_drops_mostly_unbound_mesh(self):
        # Four mesh bones, only one matches the rig -> a different character's mesh -> dropped.
        self.assertIsNone(
            mesh.mesh_entry("m", self._decoded(), [identity()] * 4, [1, 2, 3, 4], {1: 0}))

    def test_keeps_mesh_above_bound_threshold(self):
        entry = mesh.mesh_entry("m", self._decoded(), [identity()] * 4, [1, 2, 3, 4],
                                {1: 0, 2: 1, 3: 2})  # 3/4 matched
        self.assertIsNotNone(entry)

    def test_omits_normals_and_uvs_when_absent(self):
        decoded = self._decoded()
        decoded["normals"] = None
        decoded["uvs"] = None
        entry = mesh.mesh_entry("m", decoded, [identity(), identity()], [1, 2], {1: 0, 2: 1})
        self.assertNotIn("normals", entry)
        self.assertNotIn("uvs", entry)

    def test_contradicting_skin_data_is_refused(self):
        for change, poses in ((dict(bone_indices=[(9, 0, 0, 0)] * 3), 2), (dict(bone_indices=[(0, 0, 0, 0)]), 2),
                              (dict(submeshes=[[(0, 1, 3)]]), 2), ({}, 1)):
            with self.subTest(change=change, poses=poses), self.assertRaises(ValueError):
                mesh.mesh_entry("m", dict(self._decoded(), **change), [identity()] * poses, [100, 200], {100: 0, 200: 1})

    def test_empty_mesh_is_none(self):
        decoded = self._decoded()
        decoded["vertices"] = []
        self.assertIsNone(mesh.mesh_entry("m", decoded, [identity()], [1], {1: 0}))


if __name__ == "__main__":
    unittest.main()
