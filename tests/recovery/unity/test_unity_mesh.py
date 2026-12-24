"""Self-made tests for the Unity/Tuanjie skinned-mesh mapping.

Tiny hand-built meshes (two or three vertices, one or two bones); no real game data. The
coordinate and skin conversions here were pinned against reference exports, so the numbers
asserted below are the reference's own.
"""
import unittest

import grea.recovery.unity.unity_mesh as mesh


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
    def test_clamps_junk_weight_normalizes_and_zeroes_its_joint(self):
        joints, weights = mesh.sanitize_skin((2, 0, 3, 4), (0.7419, 0.0968, 0.0645, -27))
        self.assertEqual(joints[3], 0)                       # unused slot -> joint 0
        self.assertTrue(all(w >= 0 for w in weights))
        self.assertAlmostEqual(sum(weights), 1.0, places=6)

    def test_valid_weights_only_renormalized(self):
        joints, weights = mesh.sanitize_skin((1, 2, 0, 0), (0.25, 0.25, 0.0, 0.0))
        self.assertEqual(joints, (1, 2, 0, 0))
        self.assertAlmostEqual(weights[0], 0.5)
        self.assertAlmostEqual(sum(weights), 1.0, places=6)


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

    def test_empty_mesh_is_none(self):
        decoded = self._decoded()
        decoded["vertices"] = []
        self.assertIsNone(mesh.mesh_entry("m", decoded, [identity()], [1], {1: 0}))


if __name__ == "__main__":
    unittest.main()
