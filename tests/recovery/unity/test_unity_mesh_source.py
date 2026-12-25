"""Mesh-reader integration logic: self-made checks that read no resource package.

The engine-specific reading (UnityPy load, ``MeshHandler`` decode, cross-bundle resolution) is exercised by
the real-package acceptance runs, not here. These checks cover the parts that are pure: how the command's
mesh provider finalises decoded meshes against a rig and merges their materials, and how the reader turns a
renderer's material pointers into specs. All inputs are built from code.
"""
import unittest

from grea.features.source.unity_animation_export import _mesh_provider
from grea.recovery.unity import unity_mesh_source


def _identity():
    return {"e%d%d" % (r, c): (1.0 if r == c else 0.0) for r in range(4) for c in range(4)}


def _decoded(bones=2):
    return dict(vertices=[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], normals=[], uvs=[],
                submeshes=[[(0, 1, 2)]], bone_indices=[(0, 0, 0, 0)] * 3,
                bone_weights=[(1.0, 0.0, 0.0, 0.0)] * 3, vertex_count=3)


def _spec(name, hashes, material):
    return dict(name=name, decoded=_decoded(), bind_poses=[_identity() for _ in hashes],
                bone_name_hashes=list(hashes), materials=[(material, None, None)], material_slots=[0])


INDEX = {0: 1, 100: 2}  # a two-bone rig: path hash -> glTF node


class MeshProviderTests(unittest.TestCase):
    def test_two_meshes_merge_materials_with_offset_slots(self):
        raw = {"pkg.ab": dict(meshes=[_spec("m0", [0, 100], "red"), _spec("m1", [0, 100], "blue")],
                              unresolved=[])}
        entries, materials, rows, unresolved = _mesh_provider(raw)("pkg.ab", INDEX)
        self.assertEqual(len(entries), 2)
        self.assertEqual(materials, [("red", None, None), ("blue", None, None)])
        # Each mesh's one sub-mesh points at its own material: the second is offset into the merged list.
        self.assertEqual(entries[0]["primitives"][0][2], 0)
        self.assertEqual(entries[1]["primitives"][0][2], 1)
        self.assertTrue(all(row["attached"] for row in rows))
        self.assertEqual(unresolved, [])

    def test_foreign_mesh_is_reported_but_not_attached(self):
        raw = {"pkg.ab": dict(meshes=[_spec("ok", [0, 100], "a"), _spec("foreign", [7, 8], "b")],
                              unresolved=[])}
        entries, materials, rows, _ = _mesh_provider(raw)("pkg.ab", INDEX)
        self.assertEqual(len(entries), 1)
        attached = {row["name"]: row["attached"] for row in rows}
        self.assertEqual(attached, {"ok": True, "foreign": False})
        self.assertEqual(rows[1]["matchedBones"], 0)

    def test_unresolved_meshes_pass_through(self):
        raw = {"pkg.ab": dict(meshes=[], unresolved=["KeyError: external mesh"])}
        entries, _, rows, unresolved = _mesh_provider(raw)("pkg.ab", INDEX)
        self.assertEqual((entries, rows), ([], []))
        self.assertEqual(unresolved, [dict(source="pkg.ab", reason="KeyError: external mesh")])

    def test_a_package_with_no_meshes_yields_nothing(self):
        self.assertEqual(_mesh_provider({})("absent.ab", INDEX), ([], [], [], []))


class _Pointer:
    def __init__(self, name):
        self._name = name

    def read(self):
        return type("Material", (), {"m_Name": self._name})()


class _Renderer:
    def __init__(self, names):
        self.m_Materials = [_Pointer(n) for n in names]


class MaterialExtractionTests(unittest.TestCase):
    def test_materials_and_slots_from_a_renderer(self):
        specs, slots = unity_mesh_source._materials(_Renderer(["body", "cloak"]))
        self.assertEqual(specs, [("body", None, None), ("cloak", None, None)])
        self.assertEqual(slots, [0, 1])

    def test_a_renderer_with_no_materials(self):
        self.assertEqual(unity_mesh_source._materials(_Renderer([])), ([], []))


if __name__ == "__main__":
    unittest.main()
