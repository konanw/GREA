"""The scene check on a small town made by code: the good one is silent, and each fault is named with the thing it comes from."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from grea.contracts.scene_budget import CONTRACT, LIMITS, RULES
from grea.development.scene import models, textures, words
from grea.development.scene.check import check
from grea.development.scene.files import Project
from grea.kernel import unity_model_ids as ids
from grea.kernel.errors import DevelopmentError
from tests.development.scene_sample import SHADER, Objects, fbx, guid, town

ROOT = Path(__file__).resolve().parents[2]
WALL, LEAF = "Assets/Town/Wall.mat", "Assets/Town/Leaf.mat"


def budget(path, **more):
    path.write_text(json.dumps(dict(contract=CONTRACT, **more), ensure_ascii=False), encoding="utf-8")
    return path


def look(tmp_path, name="out", platform="Android", **more):
    result = check(tmp_path / name, project=tmp_path / "小镇 工程", platform=platform, **more)
    return result, json.loads(Path(result["report"]).read_text(encoding="utf-8"))


def scene(report):
    return next(row for row in report["scenes"] if row["path"] == "Assets/Town/Town.unity")


# ---------- the good town ----------

def test_the_good_town_is_within_the_budget_and_counted_exactly(tmp_path):
    town(tmp_path / "小镇 工程")
    result, report = look(tmp_path)
    assert result["status"] == "ok" and result["over"] == {} and report["notChecked"] == [] and result["running"] == "not_run"
    # twelve houses near, the ground, Unity's sphere, and the two parts of the well
    assert scene(report)["triangles"] == 12 * 1200 + 200 + 768 + 301 + 80
    assert {key: scene(report)[key] for key in ("draws", "materials", "transparent", "particles", "lights", "shadowLights")} == dict(
        draws=17, materials=4, transparent=2, particles=40, lights=1, shadowLights=0)
    assert "没有超预算的" in Path(result["page"]).read_text(encoding="utf-8")


# ---------- the faults ----------

def shadows(made, objects):
    made.pipeline(1)
    objects.light("Lantern", shadows=2)
    return dict(scene=dict(lights=2))


def heavy_model(made, objects):
    made.model("Assets/Town/Statue.fbx", [("Base", 40), ("Lion", 90000)])
    objects.nested("Assets/Town/Statue.fbx", [(ids.object_id(), "m_Name", "Lion Statue", None)])
    return dict(scene=dict(withoutLod=None))


def unpacked_texture(made, objects):
    made.texture("Assets/Town/Sign.png", (2048, 2048), mode="RGBA", compression=0)
    made.material("Assets/Town/Sign.mat", ["Assets/Town/Sign.png"], shader="Assets/Town/Solid.shader")
    objects.drawn("Sign", 10210, ["Assets/Town/Sign.mat"])
    return dict(texture=dict(side=2048))


def many_materials(made, objects):
    for index in range(70):
        made.material(f"Assets/Town/Tile{index}.mat", shader="Assets/Town/Solid.shader")
        objects.drawn(f"Tile {index}", 10210, [f"Assets/Town/Tile{index}.mat"])
    return {}


def fog(made, objects):
    for index in range(45):
        objects.drawn(f"Fog {index}", 10210, [LEAF])
    return {}


def bloom(made, objects):
    objects.volume("Mood", made.profile("Assets/Town/Mood.asset", [("Bloom", 1, 1), ("Vignette", 0, 1), ("Tonemapping", 1, 0)]))
    return {}


def smoke(made, objects):
    objects.particles("Chimney", 4000, LEAF)
    return {}


def no_simpler_version(made, objects):
    made.mesh("Assets/Town/Tower.asset", 9000)
    objects.drawn("Tower", "Assets/Town/Tower.asset", [WALL])
    return {}


def large_texture(made, objects):
    made.texture("Assets/Town/Sky.png", (4096, 2048), largest=4096)
    made.material("Assets/Town/Sky.mat", ["Assets/Town/Sky.png"], shader="Assets/Town/Solid.shader")
    objects.drawn("Sky", 10207, ["Assets/Town/Sky.mat"])
    return {}


def no_mipmaps(made, objects):
    made.texture("Assets/Town/Road.png", (512, 512), mipmaps=0)
    made.material("Assets/Town/Road.mat", ["Assets/Town/Road.png"], shader="Assets/Town/Solid.shader")
    objects.drawn("Road", 10209, ["Assets/Town/Road.mat"])
    return {}


def many_bones(made, objects):
    made.mesh("Assets/Town/Guard.asset", 800)
    guard = Objects("guard")
    guard.skinned("Guard", "Assets/Town/Guard.asset", [WALL], 120)
    made.prefab("Assets/Town/Guard.prefab", guard)
    return {}


def many_lights(made, objects):
    for index in range(3):
        objects.light(f"Lamp {index}", kind=2)
    return {}


FAULTS = {
    shadows: ("realtime-shadows", "Assets/Town/Town.unity", "Lantern"), heavy_model: ("triangles", "Assets/Town/Statue.fbx", "Lion"),
    unpacked_texture: ("texture-unpacked", "Assets/Town/Sign.png", "RGBA32"), many_materials: ("materials", "Assets/Town/Town.unity", "Tile0"),
    fog: ("transparent", "Assets/Town/Town.unity", "Fog 0"), bloom: ("effects", "Assets/Town/Town.unity", "Bloom"), smoke: ("particles", "Assets/Town/Town.unity", "Chimney"),
    no_simpler_version: ("without-lod", "Assets/Town/Town.unity", "Tower"), large_texture: ("texture-size", "Assets/Town/Sky.png", "4096"),
    no_mipmaps: ("texture-no-mipmaps", "Assets/Town/Road.png", "512"), many_bones: ("bones", "Assets/Town/Guard.prefab", "Guard"),
    many_lights: ("lights", "Assets/Town/Town.unity", "Lamp 0")}


@pytest.mark.parametrize("fault", FAULTS, ids=lambda fault: fault.__name__)
def test_every_fault_is_named_with_the_thing_it_comes_from(tmp_path, fault):
    objects = Objects()
    made = town(tmp_path / "小镇 工程", objects)
    limits = fault(made, objects)
    made.scene("Assets/Town/Town.unity", objects)
    result, report = look(tmp_path, budget=budget(tmp_path / "budget.json", limits=limits))
    rule, path, word = FAULTS[fault]
    assert result["status"] == "partial" and [(row["rule"], row["path"]) for row in report["over"]] == [(rule, path)], report["over"]
    assert word in json.dumps(report["over"][0], ensure_ascii=False)
    page = Path(result["page"]).read_text(encoding="utf-8")
    assert all(part in page for part in words.RULES[rule]) and word in page


def test_a_scene_of_too_many_faces_names_the_heaviest_first(tmp_path):
    town(tmp_path / "小镇 工程")
    _, report = look(tmp_path, budget=budget(tmp_path / "b.json", limits=dict(scene=dict(triangles=10000, draws=10))))
    faces, draws = report["over"]
    assert (faces["rule"], faces["value"], faces["items"][0]) == ("triangles", 15749, dict(name="Ground/House 0/near", amount=14400, what="12 times"))
    assert draws["rule"] == "draws" and draws["value"] == 17


def test_shadows_that_the_platform_never_draws_are_not_reported(tmp_path):
    objects = Objects()
    made = town(tmp_path / "小镇 工程", objects, shadows=0)
    objects.light("Sun 2", shadows=1, baked=4)
    made.scene("Assets/Town/Town.unity", objects)
    limits = budget(tmp_path / "b.json", limits=dict(scene=dict(lights=2)))
    result, report = look(tmp_path, budget=limits)
    assert result["status"] == "ok" and report["picture"]["mainShadows"] is False and "灯上开了也不画" in Path(result["page"]).read_text(encoding="utf-8")
    made.pipeline(1)
    result, report = look(tmp_path, "again", budget=limits)
    row = report["over"][0]
    assert row["rule"] == "realtime-shadows" and row["lights"] == ["Sun 2"] and row["casters"] == 15 and "Tree" not in json.dumps(row)


def test_features_of_the_renderer_count_as_effects_in_every_scene(tmp_path):
    made = town(tmp_path / "小镇 工程")
    made.pipeline(0, [("ScreenSpaceAmbientOcclusion", 1), ("Decals", 0)])
    _, report = look(tmp_path)
    assert [(row["rule"], row["items"][0]["name"], row["value"]) for row in report["over"]] == [("effects", "ScreenSpaceAmbientOcclusion", 1)]


# ---------- what a scene changes in a nested Prefab ----------

def test_changes_of_a_nested_prefab_count(tmp_path):
    made = town(tmp_path / "小镇 工程")
    rows = Project(made.root).tree("Assets/Town/House.prefab")
    find = lambda **what: next(ident for ident, row in rows.items() if all(row.get(key) == value for key, value in what.items()))
    near = find(kind=1, name="near")
    renderer, place = find(kind=23, owner=near), find(kind=4, owner=near)
    objects = Objects()
    objects.nested("Assets/Town/House.prefab", [(near, "m_IsActive", 0, None)])
    objects.nested("Assets/Town/House.prefab", [(renderer, "m_Enabled", 0, None)])
    objects.nested("Assets/Town/House.prefab", gone=[near, renderer, find(kind=33, owner=near), place])
    objects.nested("Assets/Town/House.prefab", [(renderer, "'m_Materials.Array.data[0]'", "", f"{{fileID: 2100000, guid: {guid(LEAF)}, type: 2}}")])
    kept = objects.nested("Assets/Town/House.prefab")
    objects.drawn("Sign", 10210, [WALL], objects.stand_in(kept, place, "Assets/Town/House.prefab"))
    objects.drawn("Off", 10207, [WALL], objects.thing("Group", active=0)[1])
    made.scene("Assets/Town/Town.unity", objects)
    _, report = look(tmp_path, budget=budget(tmp_path / "b.json", limits=dict(scene=dict(draws=0))))
    assert scene(report)["triangles"] == 2 * 1200 + 2 and scene(report)["transparent"] == 1 and scene(report)["hidden"] == 3
    assert {row["name"] for row in report["over"][0]["items"]} == {"House/near", "House/near/Sign"}


def test_a_material_of_a_model_can_be_replaced_in_the_scene(tmp_path):
    objects = Objects()
    made = town(tmp_path / "小镇 工程")
    stones = ids.component_id("MeshRenderer", ("Stones",))
    objects.nested("Assets/Town/Well.fbx", [(stones, "'m_Materials.Array.data[0]'", "", f"{{fileID: 2100000, guid: {guid(LEAF)}, type: 2}}"), (stones, "m_CastShadows", 0, None)])
    objects.drawn("Lid", ("Assets/Town/Well.fbx", ids.mesh_id("Roof")), [WALL])
    made.scene("Assets/Town/Town.unity", objects)
    _, report = look(tmp_path)
    assert (scene(report)["triangles"], scene(report)["transparent"], scene(report)["materials"]) == (301 + 80 + 80, 1, 3)


def test_things_drawn_late_without_mixing_are_solid(tmp_path):
    objects = Objects()
    made = town(tmp_path / "小镇 工程")
    made.material("Assets/Town/Hedge.mat", shader="Assets/Town/Late.shader")
    made.material("Assets/Town/Glass.mat", more="    - _Surface: 1\n")
    objects.drawn("Hedge", 10207, ["Assets/Town/Hedge.mat"])
    objects.drawn("Glass", 10207, ["Assets/Town/Glass.mat"])
    made.scene("Assets/Town/Town.unity", objects)
    assert scene(look(tmp_path)[1])["transparent"] == 1


# ---------- meshes ----------

@pytest.mark.parametrize("version", [7400, 7700])
def test_fbx_files_of_both_layouts_are_counted(tmp_path, version):
    (tmp_path / "x.fbx").write_bytes(fbx([("A_LOD0", 101), ("A_LOD1", 6)], version))
    rows = models.read(tmp_path / "x.fbx")
    assert [(row["name"], row["path"], row["triangles"], row["materials"], row["level"], row["bones"]) for row in rows] == [
        ("A_LOD0", ["Top", "A_LOD0"], 101, ["Mat0"], 0, 0), ("A_LOD1", ["Top", "A_LOD1"], 6, ["Mat1"], 1, 0)]


def test_a_model_with_levels_in_its_names_has_a_simpler_version(tmp_path):
    objects = Objects()
    made = town(tmp_path / "小镇 工程")
    made.model("Assets/Town/Rock.fbx", [("Rock_LOD0", 6000), ("Rock_LOD1", 900)])
    objects.nested("Assets/Town/Rock.fbx")
    made.scene("Assets/Town/Town.unity", objects)
    result, report = look(tmp_path)
    assert result["over"] == {} and scene(report)["triangles"] == 6000


def test_obj_and_gltf_files_are_counted(tmp_path):
    (tmp_path / "a.obj").write_text("v 0 0 0\no Cube\nusemtl red\nf 1 2 3 4\nf 1 2 3\n", encoding="utf-8")
    (tmp_path / "b.gltf").write_text(json.dumps(dict(accessors=[dict(count=36), dict(count=10)], meshes=[dict(name="M", primitives=[dict(attributes=dict(POSITION=1), indices=0), dict(attributes=dict(POSITION=1), mode=5)])],
                                                     nodes=[dict(name="N", mesh=0)])), encoding="utf-8")
    assert [(row["name"], row["triangles"], row["materials"]) for row in models.read(tmp_path / "a.obj")] == [("Cube", 3, ["red"])]
    assert [(row["name"], row["triangles"]) for row in models.read(tmp_path / "b.gltf")] == [("N", 12 + 8)]


def test_file_ids_are_those_of_unity():
    """IDs that Unity itself wrote into the sample scenes of its packages."""
    assert ids.xxhash64(b"") == 0xEF46DB3751D8E999 and ids.xxhash64(b"a" * 40) == ids.xxhash64(bytes(b"a" * 40))
    assert (ids.object_id(), ids.component_id("Transform"), ids.component_id("MeshRenderer")) == (919132149155446097, -8679921383154817045, -7511558181221131132)
    assert ids.mesh_id("Sphere") == 4711208715938537054 and ids.mesh_id("Cube") == -5495902117074765545 and ids.object_id(("Circle2",)) == 3650834566929780429


@pytest.mark.parametrize("table", ["  internalIDToNameTable:\n  - first:\n      43: 4300002\n    second: Lion\n", "  fileIDToRecycleName:\n    4300000: Base\n    4300002: Lion\n"])
def test_models_of_older_unity_versions_list_their_ids(tmp_path, table):
    objects = Objects()
    made = town(tmp_path / "小镇 工程")
    made.file("Assets/Town/Old.fbx", fbx([("Base", 40), ("Lion", 900)]), f"ModelImporter:\n{table}")
    objects.drawn("Lion", ("Assets/Town/Old.fbx", 4300002), [WALL])
    made.scene("Assets/Town/Town.unity", objects)
    _, report = look(tmp_path)
    assert scene(report)["triangles"] == 900 and report["notChecked"] == []


def test_what_cannot_be_counted_is_listed_and_does_not_count_as_nothing(tmp_path):
    objects = Objects()
    made = town(tmp_path / "小镇 工程")
    objects.drawn("Water", None, [WALL])
    objects.drawn("Old", ("Assets/Town/Old.fbx", ids.mesh_id("Old")), [WALL])
    made.file("Assets/Town/Old.fbx", "; FBX 6.1.0 project file\n", "ModelImporter:\n  meshes:\n")
    made.scene("Assets/Town/Town.unity", objects)
    result, report = look(tmp_path)
    assert result["status"] == "ok" and {row["reason"] for row in report["notChecked"]} == {"a mesh that is made or set by code", "the FBX file is written as text; only the usual binary form is read"}
    page = Path(result["page"]).read_text(encoding="utf-8")
    assert "网格由代码生成" in page and "FBX 是文本格式的" in page
    made.scene("Assets/Town/Binary.unity", Objects())
    (made.root / "Assets/Town/Binary.unity").write_bytes(b"\0\0\0\x16binary")
    result, report = look(tmp_path, "again")
    assert result["status"] == "partial" and "存成了二进制" in Path(result["page"]).read_text(encoding="utf-8")


# ---------- textures ----------

def size(tmp_path, platform, family=None, **options):
    made = town(tmp_path / "t")
    path = made.texture("Assets/T.png", **options)
    found = textures.imported(made.root, path, platform, family)
    return found.width, found.height, found.format, found.bytes


@pytest.mark.parametrize("platform, family, options, wanted", [
    ("Android", None, dict(size=(512, 512), mipmaps=0), (512, 512, "ASTC 6x6", 86 * 86 * 16)),
    ("Android", None, dict(size=(512, 512), compression=2, mipmaps=0), (512, 512, "ASTC 4x4", 512 * 512)),
    ("Android", "etc2", dict(size=(512, 512), mode="RGBA", mipmaps=0), (512, 512, "ETC2 RGBA", 512 * 512)),
    ("WebGL", None, dict(size=(512, 512), mipmaps=0), (512, 512, "DXT1", 512 * 512 // 2)),
    ("WebGL", None, dict(size=(512, 512), mode="RGBA"), (512, 512, "DXT5", 512 * 512 * 4 // 3)),
    ("Standalone", None, dict(size=(300, 500), mipmaps=0), (256, 512, "DXT1", 256 * 512 // 2)),
    ("WebGL", None, dict(size=(301, 500), power=0, mipmaps=0), (301, 500, "RGBA32", 301 * 500 * 4)),
    ("Android", None, dict(size=(301, 500), power=0, mipmaps=0), (301, 500, "ASTC 6x6", 51 * 84 * 16)),
    ("Android", None, dict(size=(2000, 1000), power=0, largest=1024, mipmaps=0), (1024, 512, "ASTC 6x6", 171 * 86 * 16)),
    ("Android", None, dict(size=(64, 64), compression=0, mipmaps=0), (64, 64, "RGBA32", 64 * 64 * 4)),
])
def test_textures_take_the_memory_of_their_import_format(tmp_path, platform, family, options, wanted):
    assert size(tmp_path, platform, family, **options) == wanted


def test_the_settings_of_the_platform_win(tmp_path):
    own = "  - serializedVersion: 4\n    buildTarget: WebGL\n    maxTextureSize: 128\n    textureFormat: 50\n    textureCompression: 1\n    overridden: 1\n" \
          "  - serializedVersion: 4\n    buildTarget: Android\n    maxTextureSize: 64\n    textureFormat: 4\n    textureCompression: 1\n    overridden: 0\n"
    assert size(tmp_path / "a", "WebGL", own=own, mipmaps=0) == (128, 128, "ASTC 6x6", 22 * 22 * 16)
    assert size(tmp_path / "b", "Android", own=own, mipmaps=0)[:3] == (256, 256, "ASTC 6x6")
    assert size(tmp_path / "c", "MiniGame", own=own, mipmaps=0)[:2] == (128, 128)
    mini = own + "  - serializedVersion: 4\n    buildTarget: WeixinMiniGame\n    maxTextureSize: 32\n    textureFormat: 48\n    textureCompression: 1\n    overridden: 1\n"
    assert size(tmp_path / "d", "MiniGame", own=mini, mipmaps=0)[:3] == (32, 32, "ASTC 4x4")


def test_a_picture_that_cannot_be_packed_says_why(tmp_path):
    objects = Objects()
    made = town(tmp_path / "小镇 工程", objects)
    made.texture("Assets/Town/Poster.png", (601, 800), power=0)
    made.material("Assets/Town/Poster.mat", ["Assets/Town/Poster.png"], shader="Assets/Town/Solid.shader")
    objects.drawn("Poster", 10210, ["Assets/Town/Poster.mat"])
    made.scene("Assets/Town/Town.unity", objects)
    assert look(tmp_path)[0]["status"] == "ok"
    result, report = look(tmp_path, "web", "WebGL")
    assert [(row["rule"], row["path"]) for row in report["over"]] == [("texture-unpacked", "Assets/Town/Poster.png")] and "不是 4 的倍数" in Path(result["page"]).read_text(encoding="utf-8")


# ---------- the budget ----------

def test_platforms_and_groups_have_limits_of_their_own(tmp_path):
    town(tmp_path / "小镇 工程")
    rules = budget(tmp_path / "b.json", project="小镇 工程", platform="Android", limits=dict(scene=dict(triangles=20000)), platforms=dict(WebGL=dict(limits=dict(scene=dict(triangles=9000)))))
    assert check(budget=rules)["status"] == "ok"
    assert check(budget=rules, platform="WebGL")["over"] == {"triangles": 1}
    wide = budget(tmp_path / "c.json", project="小镇 工程", platform="WebGL", platforms=dict(WebGL=dict(limits=dict(scene=dict(triangles=9000)))),
                  groups=[dict(name="big city", match=["*/Town.unity"], limits=dict(scene=dict(triangles=16000)))])
    assert check(budget=wide)["status"] == "ok"


def test_old_problems_may_shrink_but_not_grow(tmp_path):
    town(tmp_path / "小镇 工程")
    limits = dict(scene=dict(triangles=10000))
    _, first = look(tmp_path, budget=budget(tmp_path / "a.json", limits=limits))
    assert first["allowedNow"] == [dict(match=["Assets/Town/Town.unity"], rule="triangles", value=15749, reason="there before the budget")]
    result, report = look(tmp_path, "b", budget=budget(tmp_path / "b.json", limits=limits, allowed=first["allowedNow"]))
    assert result["status"] == "ok" and result["known"] == 1 and result["canLower"] == 0 and "可以变少，不能变多" in Path(result["page"]).read_text(encoding="utf-8")
    grown = [dict(first["allowedNow"][0], value=15000)]
    result, report = look(tmp_path, "c", budget=budget(tmp_path / "c.json", limits=limits, allowed=grown))
    assert result["status"] == "partial" and report["over"][0]["allowed"] == 15000 and "现在更多了" in Path(result["page"]).read_text(encoding="utf-8")
    old = [dict(first["allowedNow"][0], value=99999), dict(match=["Assets/Gone.unity"], rule="draws", value=5, reason="x")]
    result, report = look(tmp_path, "d", budget=budget(tmp_path / "d.json", limits=limits, allowed=old))
    assert [(row["value"], row["now"]) for row in report["canLower"]] == [(99999, 15749), (5, 0)] and result["status"] == "ok"


def test_only_the_chosen_files_are_read(tmp_path):
    made = town(tmp_path / "小镇 工程")
    made.scene("Assets/Try/Test.unity", Objects())
    result = check(budget=budget(tmp_path / "b.json", project="小镇 工程", platform="Android", scenes=["Assets/Town/*"], prefabs=["Assets/None/*"], exclude=["Assets/Try/*"]))
    assert (result["scenes"], result["prefabs"], result["report"]) == (1, 0, None)


@pytest.mark.parametrize("more", [dict(limits=dict(scene=dict(faces=1))), dict(platform="Phone"), dict(allowed=[dict(match=["a"], rule="draws", value=1)])])
def test_a_wrong_budget_is_refused(tmp_path, more):
    town(tmp_path / "小镇 工程")
    with pytest.raises(DevelopmentError):
        check(project=tmp_path / "小镇 工程", budget=budget(tmp_path / "b.json", **more), platform=None if "platform" in more else "Android")


def test_a_platform_and_a_project_are_needed(tmp_path):
    town(tmp_path / "小镇 工程")
    for options in (dict(project=tmp_path / "小镇 工程"), dict(platform="Android"), dict(project=tmp_path, platform="Android")):
        with pytest.raises(DevelopmentError):
            check(**options)


def test_every_rule_has_words_and_every_limit_a_rule():
    assert set(words.RULES) == set(RULES) and all(len(row) == 4 and all(row) for row in words.RULES.values())
    assert {name for _, _, name in words.COLUMNS} | {"withoutLod"} == set(LIMITS["scene"])


def test_the_command(tmp_path):
    made = town(tmp_path / "小镇 工程")
    command = [sys.executable, "-m", "grea.cli", "project", "scene-check", "--project", str(made.root), "--platform", "Android"]
    done = subprocess.run([*command, "--output", str(tmp_path / "out")], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0 and json.loads(done.stdout)["result"]["data"]["scenes"] == 1, done.stdout + done.stderr
    done = subprocess.run([*command, "--budget", str(budget(tmp_path / "b.json", limits=dict(scene=dict(triangles=1))))], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 1 and json.loads(done.stdout)["result"]["data"]["first"][0]["mostly"] == ["Ground/House 0/near", "Ground/Tree", "Well/Stones"]
    assert not list(made.root.rglob("scene-check*"))


def test_the_budget_in_the_manual_shows_the_built_in_limits(tmp_path):
    from grea.development.scene.budget import read_budget

    text = (ROOT / "plugin/skills/grea-develop/references/3D场景体检和画面预算.md").read_text(encoding="utf-8")
    path = tmp_path / "budget.json"
    path.write_text(text.split("```json\n")[1].split("```")[0], encoding="utf-8")
    assert read_budget(path)["limits"] == LIMITS and all(f"`{rule}`" in text for rule in RULES)
