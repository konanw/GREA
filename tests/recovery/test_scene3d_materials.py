"""Materials of the shared glTF writer. Tiling is an addition: descriptions without it are written as before."""
import json
import struct

from grea.recovery.scene3d import build_glb


def character(*materials):
    mesh = dict(name="m", positions=[(0, 0, 0), (1, 0, 0), (0, 1, 0)], uvs=[(0, 0), (1, 0), (0, 1)], indices=[0, 1, 2] * len(materials),
                primitives=[(3 * i, 3, i) for i in range(len(materials))])
    return dict(name="c", nodes=[dict(name="root")], roots=[0], meshes=[mesh], materials=list(materials), animations=[])


def document(glb):
    return json.loads(glb[20:20 + struct.unpack_from("<I", glb, 12)[0]])


def test_a_material_without_tiling_is_written_as_before():
    plain = [("a", "images/a.png", "MASK"), ("b", None, None), ("c", "images/a.png", None)]
    glb = build_glb(character(*plain))
    assert glb == build_glb(character(*((*spec, None) for spec in plain)))
    written = document(glb)
    assert "extensionsUsed" not in written
    assert written["materials"][0] == {
        "name": "a", "doubleSided": True, "alphaMode": "MASK",
        "pbrMetallicRoughness": {"metallicFactor": 0, "roughnessFactor": 0.9, "baseColorTexture": {"index": 0}}}


def test_one_picture_can_be_tiled_differently_by_two_materials():
    written = document(build_glb(character(("a", "a.png", None, (0.5, -1, 2, 2)), ("b", "a.png", None))))
    first, second = (row["pbrMetallicRoughness"]["baseColorTexture"] for row in written["materials"])
    assert (len(written["images"]), written["extensionsUsed"]) == (1, ["KHR_texture_transform"])
    assert first == {"index": 0, "extensions": {"KHR_texture_transform": {"offset": [0.5, -1], "scale": [2, 2]}}}
    assert second == {"index": 0}


def test_the_cut_out_threshold_is_written_for_cut_out_materials_only():
    written = document(build_glb(character(("a", "a.png", "MASK", None, 0.25), ("b", "a.png", "BLEND", None, 0.25), ("c", "a.png", "MASK"))))
    assert [row.get("alphaCutoff") for row in written["materials"]] == [0.25, None, None]
