"""Clips without an Avatar: which prefab supplies the rig, and which of its meshes are drawn.

Every bundle is put together in memory. The character is ``Hero`` with ``Hips/Spine``, its meshes hang on those nodes.
"""
import argparse
import json

import pytest
from jsonschema import Draft202012Validator

from grea.contracts.unity_animation import REPORT_DOCUMENT
from grea.features.source import unity_animation_export
from grea.recovery.unity.unity_legacy_clip import path_hash

from .test_unity_animation import avatar, clip, glb_parts, transform_binding
from .unity_bundle_samples import bundle, material, pointer, prefab, skinned_mesh, texture

HIPS, SPINE = path_hash("Hips"), path_hash("Hips/Spine")
STILL = {"x": 0, "y": 0, "z": 0}


def turning(name, nodes=(HIPS, SPINE), **options):
    """A packed clip that turns and moves the given nodes."""
    return dict(clip(name, [transform_binding(node, 2) for node in nodes] + [transform_binding(nodes[0], 1)],
                     constant=[0.0, 1.0, 0.0, 0.0] * len(nodes) + [3.0, 0.0, 0.0], stop=0.0), **options)


def hero(first=100, name="Hero", animator=None, components=(), renderers=(), spine="Spine", active=True):
    """A prefab whose renderers are ``[(path id, mesh pointer, material pointer or None, active)]``."""
    parts = [("body%d" % path_id, dict(active=shown, components=[("SkinnedMeshRenderer", path_id, {"m_Mesh": mesh, "m_Materials": [skin] if skin else []})]), [])
             for path_id, mesh, skin, shown in renderers]
    own = list(components) + ([("Animator", first + 90, animator)] if animator else [])
    objects, nodes = prefab(first, (name, dict(active=active, components=own), [
        ("Hips", dict(position=(1, 2, 3)), [(spine, dict(position=(0, 1, 0)), [])]), *parts]))
    bones = [pointer(nodes["Hips"]), pointer(nodes["Hips/" + spine])]
    return [(kind, path_id, dict(tree, m_Bones=bones) if kind == "SkinnedMeshRenderer" else tree) for kind, path_id, tree in objects]


@pytest.fixture
def export(tmp_path):
    def run(files):
        source, output = tmp_path / "src", tmp_path / "out"
        for name, data in files.items():
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_bytes(data)
        _, code = unity_animation_export._export(argparse.Namespace(source=str(source), output=str(output), skeleton=None, fps=None))
        report = json.loads((output / "unity-animation.json").read_text(encoding="utf-8"))
        Draft202012Validator(REPORT_DOCUMENT).validate(report)
        found = report["counts"]
        assert found["meshesFound"] == sum(found[key] for key in (
            "meshesAttached", "meshesUnused", "meshesOtherSkeleton", "meshesFailed", "meshesInactive", "meshesEffectLayer"))
        return report, code, {path.relative_to(output).as_posix(): glb_parts(path.read_bytes())[0] for path in output.rglob("*.glb")}
    return run


def moved(gltf, number=0):
    """The paths of the nodes that one animation moves."""
    return sorted({gltf["nodes"][channel["target"]["node"]]["extras"]["path"] for channel in gltf["animations"][number]["channels"]})


def played(package="walk.ab"):
    """A prefab that plays the clip 2 of cab-walk through a controller in a third bundle."""
    controller = [("AnimatorController", 3, {"m_AnimationClips": [pointer(2, 1)]})]
    return {package: bundle("cab-walk", [("AnimationClip", 2, turning("walk"))]),
            "logic.ab": bundle("cab-logic", controller, ["cab-walk"])}


def test_a_prefab_that_plays_the_clip_supplies_rig_and_meshes(export):
    objects = hero(animator={"m_Controller": pointer(3, 1), "m_HasTransformHierarchy": True}, renderers=[(300, pointer(5), pointer(7), True)])
    objects += [("Mesh", 5, skinned_mesh("body", [11, 12], bone=1)), ("Material", 7, material("skin", [("_MainTex", pointer(8))])),
                ("Texture2D", 8, texture("skin"))]
    report, code, written = export({**played(), "hero.ab": bundle("cab-hero", objects, ["cab-logic"])})
    assert (report["status"], code, list(written)) == ("ok", 0, ["walk.ab.glb"])
    assert report["prefabRigs"] == [dict(source="walk.ab", file="walk.ab.glb", rigSource="hero.ab", rig="Hero", clips=1, referenced=1, candidates=1)]
    gltf = written["walk.ab.glb"]
    assert moved(gltf) == ["Hips", "Hips/Spine"]
    hips = next(node for node in gltf["nodes"] if node["name"] == "Hips")
    assert hips["translation"] == [-1, 2, 3]  # the prefab's own pose, X mirrored
    # The mesh was made with other bone names; the renderer's list of nodes decides.
    assert [gltf["nodes"][joint]["name"] for joint in gltf["skins"][0]["joints"]] == ["Hips", "Spine"]
    assert gltf["images"] == [{"uri": "images/skin.png"}]


def test_an_override_controller_counts_with_what_it_overrides(export):
    logic = bundle("cab-logic", [("AnimatorController", 3, {"m_AnimationClips": [pointer(2, 1)]}), (
        "AnimatorOverrideController", 4, {"m_Controller": pointer(3), "m_Clips": [{"m_OriginalClip": pointer(2, 1), "m_OverrideClip": pointer(12, 1)}]})], ["cab-walk"])
    walk = bundle("cab-walk", [("AnimationClip", 2, turning("walk")), ("AnimationClip", 12, turning("sneak"))])
    report, _, written = export({"walk.ab": walk, "logic.ab": logic, "hero.ab": bundle(
        "cab-hero", hero(animator={"m_Controller": pointer(4, 1), "m_HasTransformHierarchy": True}), ["cab-logic"])})
    assert (report["prefabRigs"][0]["clips"], report["prefabRigs"][0]["referenced"]) == (2, 2)
    assert len(written["walk.ab.glb"]["animations"]) == 2


def test_a_clip_loaded_by_name_goes_to_the_rig_that_has_its_nodes(export):
    report, code, written = export({
        "walk.ab": bundle("cab-walk", [("AnimationClip", 2, turning("walk"))]),
        "other.ab": bundle("cab-other", hero(name="Other", spine="Tail", renderers=[(300, pointer(5), None, True)])),
        "hero.ab": bundle("cab-hero", [*hero(renderers=[(300, pointer(5), None, True)]), ("Mesh", 5, skinned_mesh("body", [11, 12]))])})
    assert (code, report["prefabRigs"][0]["rig"], report["prefabRigs"][0]["referenced"]) == (0, "Hero", 0)
    assert moved(written["walk.ab.glb"]) == ["Hips", "Hips/Spine"]


def test_of_equal_variants_the_one_named_like_the_clips_package_is_taken(export):
    files = {"anim/knight/walk.ab": bundle("cab-walk", [("AnimationClip", 2, turning("walk"))])}
    for name in ("archer", "knight", "wizard"):
        files["model/%s/body.ab" % name] = bundle("cab-" + name, hero(name=name, renderers=[(300, pointer(5), None, True)]))
    report, _, _ = export(files)
    assert [(row["rig"], row["candidates"]) for row in report["prefabRigs"]] == [("knight", 3)]


def test_a_clip_that_no_rig_fits_is_reported(export):
    report, code, written = export({
        "walk.ab": bundle("cab-walk", [("AnimationClip", 2, turning("walk", (77, 78, 79)))]),
        "hero.ab": bundle("cab-hero", hero(renderers=[(300, pointer(5), None, True)]))})
    assert (report["status"], code, written) == ("partial", 1, {})
    assert report["packagesWithoutSkeleton"] == [dict(source="walk.ab", clips=["walk"])]


def test_one_package_for_two_characters_gives_two_files(export):
    legs = [path_hash("Hips"), path_hash("Hips/Tail")]
    report, code, written = export({
        "moves.ab": bundle("cab-moves", [("AnimationClip", 2, turning("walk")), ("AnimationClip", 3, turning("wag", legs))]),
        "hero.ab": bundle("cab-hero", hero(renderers=[(300, pointer(5), None, False)])),
        "wolf.ab": bundle("cab-wolf", hero(name="Wolf", spine="Tail", renderers=[(300, pointer(5), None, False)]))})
    assert set(written) == {"moves.ab.glb", "moves.ab~Wolf.glb"}
    assert (report["counts"]["clipsExported"], [row["rig"] for row in report["prefabRigs"]]) == (2, ["Hero", "Wolf"])


@pytest.mark.parametrize("shown, attached", [(True, ["body"]), (False, ["body", "armour"])])
def test_a_part_that_is_switched_off_is_left_off_unless_everything_is(export, shown, attached):
    objects = hero(renderers=[(300, pointer(5), None, shown), (301, pointer(6), None, False)])
    objects += [("Mesh", 5, skinned_mesh("body", [11, 12])), ("Mesh", 6, skinned_mesh("armour", [11, 12]))]
    report, _, _ = export({"walk.ab": bundle("cab-walk", [("AnimationClip", 2, turning("walk"))]), "hero.ab": bundle("cab-hero", objects)})
    rows = {row["name"]: row["reason"] for row in report["meshes"]}
    assert [mesh for mesh, reason in rows.items() if reason is None] == attached
    assert set(rows.values()) <= {None, "inactive"}


def test_a_glow_over_the_body_is_left_off_and_reported(export):
    objects = hero(renderers=[(300, pointer(5), pointer(7), True), (301, pointer(5), pointer(9), True)])
    objects += [("Mesh", 5, skinned_mesh("Hero_robe", [11, 12])),
                ("Material", 7, material("robe", [("_MainTex", pointer(8))])), ("Texture2D", 8, texture("hero_robe_d")),
                ("Material", 9, material("glow", [("_MainTex", pointer(10))], queue=3000)), ("Texture2D", 10, texture("noise_03"))]
    report, code, written = export({"walk.ab": bundle("cab-walk", [("AnimationClip", 2, turning("walk"))]), "hero.ab": bundle("cab-hero", objects)})
    assert (report["status"], code) == ("ok", 0)
    assert [(row["reason"], row["submeshes"][0]["texture"]) for row in report["meshes"]] == [
        (None, "images/hero_robe_d.png"), ("effectLayer", "images/noise_03.png")]
    assert (len(written["walk.ab.glb"]["meshes"]), report["counts"]["submeshes"]) == (1, 1)


@pytest.mark.parametrize("dressed, reason", [(True, "effectLayer"), (False, None)])
def test_a_blended_mesh_without_a_picture_is_a_glow_beside_a_textured_body(export, dressed, reason):
    objects = hero(renderers=[(301, pointer(6), pointer(9), True), *([(300, pointer(5), pointer(7), True)] if dressed else [])])
    objects += [("Mesh", 5, skinned_mesh("robe", [11, 12])), ("Mesh", 6, skinned_mesh("aura", [11, 12])),
                ("Material", 7, material("robe", [("_MainTex", pointer(8))])), ("Texture2D", 8, texture("robe")),
                ("Material", 9, material("glow", queue=3000))]
    report, _, _ = export({"walk.ab": bundle("cab-walk", [("AnimationClip", 2, turning("walk"))]), "hero.ab": bundle("cab-hero", objects)})
    assert {row["name"]: row["reason"] for row in report["meshes"]}["aura"] == reason


def test_a_legacy_clip_played_by_an_animation_component(export):
    key = dict(time=0.0, value=STILL, inSlope=STILL, outSlope=STILL)
    wave = {"m_Name": "wave", "m_Legacy": True, "m_WrapMode": 2, "m_SampleRate": 10, "m_PositionCurves": [
        {"path": "Hips/Spine", "curve": {"m_Curve": [key, dict(key, time=1.0, value={"x": 5, "y": 0, "z": 0})]}}]}
    report, code, written = export({
        "wave.ab": bundle("cab-wave", [("AnimationClip", 2, wave)]),
        "hero.ab": bundle("cab-hero", hero(components=[("Animation", 190, {"m_Animations": [pointer(2, 1)]})]), ["cab-wave"])})
    row, = report["animations"]
    assert (code, row["seconds"], row["loop"], row["moving"]) == (0, 1.0, True, 1)
    assert (report["prefabRigs"][0]["referenced"], moved(written["wave.ab.glb"])) == (1, ["Hips/Spine"])


def test_a_prefab_whose_bones_were_left_out_uses_its_avatar(export):
    rig = avatar([(0, -1, "", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1)), (HIPS, 0, "Hips", (1, 0, 0), (0, 0, 0, 1), (1, 1, 1)),
                  (SPINE, 1, "Hips/Spine", (0, 1, 0), (0, 0, 0, 1), (1, 1, 1))])
    objects, _ = prefab(100, ("Hero", dict(components=[
        ("Animator", 190, {"m_Controller": pointer(3, 1), "m_Avatar": pointer(9), "m_HasTransformHierarchy": False})]), [
        ("body", dict(components=[("SkinnedMeshRenderer", 300, {"m_Mesh": pointer(5)})]), [])]))
    objects += [("Avatar", 9, rig), ("Mesh", 5, skinned_mesh("body", [HIPS, SPINE]))]
    report, code, written = export({**played(), "hero.ab": bundle("cab-hero", objects, ["cab-logic"])})
    assert (code, report["counts"]["meshesAttached"]) == (0, 1)
    gltf = written["walk.ab.glb"]
    assert [gltf["nodes"][joint]["extras"]["path"] for joint in gltf["skins"][0]["joints"]] == ["Hips", "Hips/Spine"]


def test_an_avatar_that_was_not_made_for_the_clips_does_not_win_over_a_prefab(export):
    stranger = avatar([(0, -1, "", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1)), (55, 0, "Wheel", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))])
    report, code, written = export({
        "walk.ab": bundle("cab-walk", [("Avatar", 1, stranger), ("AnimationClip", 2, turning("walk"))]),
        "hero.ab": bundle("cab-hero", hero(components=[("Animation", 190, {})]))})
    assert (code, report["prefabRigs"][0]["rig"]) == (0, "Hero")
    assert moved(written["walk.ab.glb"]) == ["Hips", "Hips/Spine"]


def test_of_several_avatars_a_clip_gets_the_one_with_its_nodes(export):
    wheel = path_hash("Wheel"), path_hash("Wheel/Hub")
    rigs = [avatar([(0, -1, "", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1)), (one, 0, path, (0, 0, 0), (0, 0, 0, 1), (1, 1, 1)),
                    (two, 1, path + "/x", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))]) for one, two, path in ((*wheel, "Wheel"), (HIPS, SPINE, "Hips"))]
    report, code, written = export({"walk.ab": bundle("cab-walk", [("Avatar", 1, rigs[0]), ("Avatar", 3, rigs[1]), ("AnimationClip", 2, turning("walk"))])})
    assert (code, report["ambiguousSkeleton"], report["animations"][0]["unbound"]) == (0, ["walk.ab"], 0)
    assert len(written["walk.ab.glb"]["animations"]) == 1


def test_a_damaged_prefab_is_reported_and_the_others_are_used(export):
    broken, _ = prefab(100, ("Loop", {}, []))
    broken = [(kind, path_id, dict(tree, m_Children=[pointer(path_id)]) if kind == "Transform" else tree) for kind, path_id, tree in broken]
    broken.append(("Animator", 190, {"m_GameObject": pointer(100)}))
    report, code, written = export({
        "walk.ab": bundle("cab-walk", [("AnimationClip", 2, turning("walk"))]), "broken.ab": bundle("cab-broken", broken),
        "hero.ab": bundle("cab-hero", hero(components=[("Animation", 190, {})]))})
    assert (report["status"], code, list(written)) == ("partial", 1, ["walk.ab.glb"])
    assert [row["source"] for row in report["failures"]] == ["broken.ab"]
    assert report["unresolvedMeshes"] == []
