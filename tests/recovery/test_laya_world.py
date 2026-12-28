"""LayaAir 3D content: readers, coordinates, materials, particles and the written plan, on a self-made sample."""

import json
import os
from pathlib import Path

import brotli
import pytest
from grea.kernel.errors import DevelopmentError
from grea.recovery.laya import clips, files, materials, meshes, particles, scenes
from grea.recovery.laya.chunks import Chunks
from grea.recovery.laya.project import HERE, Source, build, curves, write

from . import laya_sample


@pytest.fixture
def source(tmp_path):
    return laya_sample.write(tmp_path / "source")


def plan_of(source, out, **options):
    result = write(Source(source), out, **options)
    plan = json.loads((out / "Assets/Game/Editor/Conversion/world-plan.json").read_text())
    for kind in ("prefabs", "scenes"):
        plan[kind] = [json.loads((out / row["file"]).read_text()) for row in plan[kind]]
    return result, plan


@pytest.mark.parametrize("packed", [True, False])
def test_mesh_returns_to_unity_space(packed):
    up = (127, 255, 127) if packed else (0, 1, 0)
    rows = [dict(POSITION=(-1, 2, 3), NORMAL=up, UV=(.25, .75)), dict(POSITION=(0, 0, 0), NORMAL=up, UV=(0, 0)), dict(POSITION=(4, 0, 0), NORMAL=up, UV=(1, 1))]
    mesh = meshes.read(laya_sample.mesh(["POSITION", "NORMAL", "UV"], rows, [0, 1, 2], packed=packed))
    assert mesh["count"] == 3 and mesh["parts"] == [[0, 1, 2]] and not mesh["bones"]
    import struct
    data = meshes.packed(mesh)
    assert struct.unpack_from("<3f", data, 10) == (1, 2, 3)  # X is mirrored back
    assert struct.unpack_from("<2f", data, 10 + 3 * 12 * 2) == (.25, .25)  # V counts from the bottom


def test_bones_of_separate_draws_get_the_numbers_of_the_mesh(source):
    mesh = meshes.read((source / "Assets/Hero/bar.lm").read_bytes())
    assert [row[0] for row in mesh["vertices"]["BLENDINDICES"]] == [0, 0, 0, 1, 1, 1]
    assert [name for name, _ in mesh["bones"]] == ["Low", "High"]


def test_a_vertex_shared_by_two_draws_is_copied():
    rows = [dict(POSITION=(index, 0, 0), BLENDWEIGHT=(255, 0, 0, 0), BLENDINDICES=(0, 0, 0, 0)) for index in range(4)]
    bones = [("A", laya_sample.STILL), ("B", laya_sample.STILL)]
    mesh = meshes.read(laya_sample.mesh(["POSITION", "BLENDWEIGHT", "BLENDINDICES"], rows, [0, 1, 2, 2, 1, 3], bones, [(0, 3, (0,)), (3, 3, (1,))]))
    first, second = mesh["parts"][0][:3], mesh["parts"][0][3:]
    assert mesh["count"] == 6 and not set(first) & set(second)
    assert {mesh["vertices"]["BLENDINDICES"][index][0] for index in second} == {1}


def test_mirrored_matrix_keeps_the_middle():
    matrix = [float(value) for value in range(1, 17)]
    mirrored = meshes.mirrored(matrix)
    assert mirrored == [1, -2, -3, -4, -5, 6, 7, 8, -9, 10, 11, 12, -13, 14, 15, 16]


def test_clip_reads_one_or_two_tangents(source):
    clip = clips.read((source / "Assets/Hero/wave.lani").read_bytes())
    position, rotation, tint, unknown = clip["tracks"]
    assert (clip["name"], clip["loop"], clip["rate"]) == ("move", True, 30)
    assert position["keys"][1] == (1, (1, 0, 0), (1, 0, 0), (1, 0, 0)) and rotation["path"] == "Low/High"
    assert tint["keys"][1] == (1, (0,), (2,), (.5,)) and unknown["properties"] == ["mystery"]


@pytest.mark.parametrize("reader, start", [(meshes, "LAYAMODEL:0301"), (clips, "LAYAANIMATION:03")])
def test_other_versions_are_refused(reader, start):
    data = laya_sample._chunks(start, ["X"], [])
    with pytest.raises(DevelopmentError):
        reader.read(data, "old")


def test_damaged_file_is_refused(source):
    data = (source / "Assets/Map/floor.lm").read_bytes()
    with pytest.raises(DevelopmentError):
        meshes.read(data[:60], "short")


def test_places_and_cameras():
    position, rotation, _ = scenes.place(dict(position=[1, 2, 3], rotation=[.1, .2, .3, .9]))
    assert position == [-1, 2, 3] and rotation == [-.1, .2, .3, -.9]
    assert scenes.half_turn([0, 0, 0, 1]) == [0, 1, 0, 0]


def test_material_states_and_own_types():
    source = dict(type="Laya.UnlitMaterial", renderStates=[dict(blend=1, srcBlend=770, dstBlend=771, cull=0, depthTest=513, depthWrite=False)])
    row, gaps = materials.convert(source, materials.BUILTIN)
    numbers = row["numbers"]
    assert not gaps and (numbers["_SrcBlend"], numbers["_DstBlend"], numbers["_Cull"], numbers["_ZTest"], numbers["_ZWrite"]) == (5, 10, 0, 2, 0)
    glow, _ = materials.convert(dict(type="Laya.UnlitMaterial", srcBlend=1, dstBlend=1), materials.BUILTIN)
    assert (glow["numbers"]["_SrcBlend"], glow["numbers"]["_DstBlend"]) == (1, 1)
    own = dict(type="Laya.Own", renderMode=1, power=2, textures=[dict(name="mainTexture", path="a.png")])
    row, gaps = materials.convert(own, materials.BUILTIN)
    assert gaps == [("material-type", "Laya.Own")] and row["textures"]["_MainTex"]["path"] == "a.png"
    rule = {"Laya.Own": dict(name="Mine", properties=dict(mainTexture="_MainTex"), modes={"1": dict(queue=2450, numbers=dict(_Clip=1))}, present=dict(mainTexture=dict(_Has=1)), defines=dict(CUT=dict(_Cut=1)))}
    row, gaps = materials.convert(dict(own, defines=["CUT", "OTHER"]), rule)
    assert not gaps and row["queue"] == 2450 and row["numbers"]["_Clip"] == row["numbers"]["_Has"] == row["numbers"]["_Cut"] == 1 and row["numbers"]["_power"] == 2


def test_particles_fill_in_the_defaults_of_the_engine():
    row, gaps = particles.convert(dict(main={}, emission=dict(bases=dict(enable=True))))
    assert not gaps and row["duration"] == 5 and row["loop"] and row["rate"] == 10 and row["speed"] == dict(kind="constant", high=5)


def test_unusual_particle_starts():
    row, gaps = particles.convert(dict(main=dict(bases=dict(startLifetimeConstant="Infinity", startSpeedType=3, startSpeedConstantMax=2, startColorType=1)), emission={}))
    assert row["lifetime"]["high"] == particles.ENDLESS and row["speed"] == dict(kind="constant", high=2)
    assert [code for code, _ in gaps] == ["particle-start", "particle-start"]


def test_plan_of_the_sample(source, tmp_path):
    mapping = tmp_path / "own"
    mapping.mkdir()
    (mapping / "Own.shader").write_text('Shader "Sample/Own" { Properties { _Tint ("Tint", Color) = (1,1,1,1) } SubShader { Pass { } } }')
    (mapping / "materials.json").write_text(json.dumps({"Laya.SampleOwnMaterial": dict(shader="Own.shader", name="Sample/Own", properties=dict(mainTexture="_MainTex", tint="_Tint"))}))
    result, plan = plan_of(source, tmp_path / "project", mapping=mapping / "materials.json")
    assert {row["code"]: row["count"] for row in result["gaps"]} == {"animated-property": 1, "component": 1}
    assert result["counts"]["prefabs"] == result["counts"]["scenes"] == 1
    hero, yard = plan["prefabs"][0], plan["scenes"][0]
    skin = hero["nodes"][3]["skin"][0]
    assert (skin["bones"], skin["root"]) == ([1, 2], 1) and hero["nodes"][1]["position"] == [3, 0, 0]
    floor, spark, view, _ = yard["nodes"]
    assert floor["mesh"][0]["lightmapPlace"] == [.5, .5, .1, .2] and floor["colliders"][0]["center"] == [-1, 0, 0]
    assert [axis["high"] for axis in spark["particle"][0]["velocityOver"]] == [-1, 2, 3]
    assert view["rotation"] == [0, 0, 0, -1] or view["rotation"] == [0, 0, 0, 1]  # turned to look along +Z
    clip = (tmp_path / "project" / plan["clips"][0]["file"]).read_bytes()
    assert b"_Tint.x" in clip and b"mystery" not in clip
    assert "Laya" not in (tmp_path / "project/Assets/Game/Editor/Conversion/WorldImporter.cs").read_text()


def test_shaders_read_the_ambient_light_of_the_pipeline():
    for shader in (HERE / "Shaders").glob("*.shader"):
        assert "UNITY_LIGHTMODEL_AMBIENT" not in shader.read_text(encoding="utf-8"), shader.name  # stays black in URP


def test_missing_files_are_gaps(source, tmp_path):
    (source / "Assets/Map/floor.png").unlink()
    (source / "Assets/Hero/wave.lani").unlink()
    result, _ = plan_of(source, tmp_path / "project", wanted={"Hero"})
    assert next(row for row in result["gaps"] if row["code"] == "missing-file")["count"] == 2


def test_damaged_files_are_left_out(source, tmp_path):
    (source / "Assets/Map/floor.png").write_bytes(b"no picture")
    (source / "Assets/Map/floor.lm").write_bytes((source / "Assets/Map/floor.lm").read_bytes()[:80])
    result, plan = plan_of(source, tmp_path / "project", wanted={"Yard"})
    assert {"picture", "damaged-file"} <= {row["code"] for row in result["gaps"]}
    assert not plan["textures"] and not plan["meshes"] and plan["scenes"][0]["nodes"][0]["mesh"][0]["mesh"] == ""
    assert not any(row["textures"] for row in plan["materials"]) and plan["scenes"][0]["lightmaps"] == [""]


def test_textures_carry_their_settings(source, tmp_path):
    _, plan = plan_of(source, tmp_path / "project", wanted={"Yard"})
    meta = (tmp_path / "project" / (plan["textures"][0]["path"] + ".meta")).read_text()
    assert "wrapU: 1" in meta and "wrapV: 0" in meta and "alphaIsTransparency: 0" in meta


def test_exported_files_refer_to_each_other_from_their_own_place(tmp_path):
    result, plan = plan_of(laya_sample.exported(tmp_path / "source"), tmp_path / "project")
    room, plate, trail, baked = plan["prefabs"][0]["nodes"]
    mesh = plate["mesh"][0]["mesh"]
    assert mesh and plate["colliders"][0] == dict(plate["colliders"][0], kind="mesh", mesh=mesh, convex=True)
    assert plate["body"] == [dict(mass=3, held=True, drag=0, turnDrag=0, falls=False)]
    assert trail["trail"][0]["materials"] == plate["mesh"][0]["materials"] and trail["trail"][0]["alphas"] == [0, 1, 1, 0]
    assert baked["skin"][0]["bones"] == [1]
    material, = plan["materials"]
    assert [row["name"] for row in material["textures"]] == ["_MainTex"] and material["textures"][0]["path"].endswith("wood.png")
    assert material["shader"] == "Game/World/Lit"  # it has a light color
    values = {row["name"]: row["value"] for row in material["vectors"]}
    assert values["_MainTex_ST"] == [2, 2, 0, 0] and values["_Color"] == [1, .5, 0, 1]
    assert {row["code"] for row in result["gaps"]} == {"baked-animation", "material-type", "missing-file", "newer-format"}


def test_packed_data_may_begin_like_a_document():
    assert files.content(b"[1, 2]", "a.json") == b"[1, 2]"
    raw = json.dumps(dict(data=list(range(400)))).encode()
    packed = next(data for window in range(10, 25) if (data := brotli.compress(raw, lgwin=window)))
    assert files.content(packed, "a.lh") == raw and files.content(b"\x5b\xff\xfe", "a.lh") == b"\x5b\xff\xfe"


def test_blocks_are_found_by_the_table_of_a_mesh():
    import struct
    data = laya_sample.mesh(["POSITION"], [dict(POSITION=(0, 0, 0))] * 3, [0, 1, 2])
    chunks = Chunks(data)
    table = 2 + len(chunks.version) + 8 + 2
    first = chunks.position
    assert [name for name in chunks.names()][:1] == ["MESH"]
    spaced = bytearray(data[:first] + bytes(6) + data[first:])  # a gap that only the table knows
    size = struct.unpack_from("<I", data, table - 10)[0]
    struct.pack_into("<I", spaced, table - 10, size + 6)
    second = data.index(struct.pack("<HhIIH", 1, 0, 0, 3, 1), first)
    struct.pack_into("<4I", spaced, table, first + 6, 0, second + 6, 0)
    assert meshes.read(bytes(spaced))["parts"] == [[0, 1, 2]]


def test_weighted_clips_keep_their_weights():
    import struct
    head = laya_sample.clip([(1, ["Low"], "transform", ["localPosition"], [])], [0, 1])
    strings = Chunks(head[:0] + head).strings
    assert strings[0] == "ANIMATIONS"
    names = ["ANIMATIONS", "move", "Low", "transform", "localPosition"]
    key = struct.pack("<H3f3f3f3B3f3f", 1, *(1, 0, 0), *(2, 0, 0), *(5, 6, 7), 0, 3, 1, *(.1, .2, .3), *(.4, .5, .6))
    body = struct.pack("<HH2f", 0, 2, 0, 1) + struct.pack("<HfBhh", 1, 1, 1, 30, 1) + struct.pack("<BHHHHHH", 1, 1, 2, 3, 1, 4, 1) + key + struct.pack("<H", 0)
    clip = clips.read(laya_sample._chunks("LAYAANIMATION:WEIGHT_04", names, [lambda data, at: body]))
    track, = clip["tracks"]
    assert track["keys"][0][3] == (5, 6, 7) and track["weights"][0][0] == (0, 3, 1)
    data, skipped = curves(clip, {})
    at = data.index(b"m_LocalPosition.y") + len(b"m_LocalPosition.y")
    weighted, count, time, value, *_ = struct.unpack_from("<BI4f", data, at)
    mode, before, after = struct.unpack_from("<Bff", data, at + 5 + 16)
    assert (weighted, count, time, value, mode) == (1, 1, 1, 6, 3) and round(before, 3) == .2 and round(after, 3) == .5 and not skipped


@pytest.mark.skipif(os.environ.get("GREA_RUN_UNITY_NATIVE_TESTS") != "1", reason="Starts the Unity Editor")
@pytest.mark.parametrize("make", [laya_sample.write, laya_sample.exported])
def test_unity_builds_the_sample(make, tmp_path):
    from grea.kernel.unity_version import UNITY_EDITOR

    editor = Path(os.environ.get("GREA_UNITY_EDITOR", f"/Applications/Unity/Hub/Editor/{UNITY_EDITOR}/Unity.app/Contents/MacOS/Unity"))
    plan_of(make(tmp_path / "source"), tmp_path / "project")
    runs = build(tmp_path / "project", editor, 900)
    assert [run["status"] for run in runs.values()] == ["completed", "completed"], runs
    assert runs["verification"]["missingScripts"] == runs["verification"]["missingReferences"] == 0
