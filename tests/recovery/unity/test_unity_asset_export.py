"""source export-unity-assets on bundles put together in memory: one of every kind, then damaged and interrupted ones.

``world`` exports one source that holds every kind of asset; the tests compare the files with what was put in.
"""
import json
import os
import struct
import wave

import pytest
from jsonschema import Draft202012Validator
from PIL import Image

from grea.commands.interface import route
from grea.contracts.unity_assets import REPORT_DOCUMENT
from grea.recovery.unity import unity_asset_export
from grea.recovery.unity.unity_export_names import Names, stem
from grea.recovery.unity.unity_inventory import Inventory

from ..test_scene3d_materials import document as gltf
from .test_unity_animation import clip, transform_binding
from .test_unity_legacy_clip import curve, key
from .unity_bundle_samples import bundle, material, pointer, prefab, skinned_mesh, texture

RED, BLUE = b"\xff\0\0\xff", b"\0\0\xff\xff"


def wav(samples, rate=8000):
    data = struct.pack("<%dh" % len(samples), *samples)
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(data), b"WAVE", b"fmt ", 16, 1, 1, rate, rate * 2, 2, 16, b"data", len(data)) + data


def stream(name, data, offset=0):
    return {"m_Source": f"archive:/{name}/{name}.resource", "m_Offset": offset, "m_Size": len(data)}


def fixed_mesh(name="Crate"):
    """A triangle without bones."""
    return dict(skinned_mesh(name, []), m_BindPose=[], m_BoneNameHashes=[])


def lines(name="Wire"):
    made = fixed_mesh(name)
    return dict(made, m_SubMeshes=[{"indexCount": 2, "vertexCount": 3, "topology": 3}])


def scene_objects():
    objects, _ = prefab(100, ("地面", dict(position=(0, -1, 0), components=[("BoxCollider", 190, {"m_Size": {"x": 2, "y": 3, "z": 4}})]), []))
    return [("RenderSettings", 1, {"m_Fog": True, "m_FogDensity": 0.1}), *objects]


def sources():
    sound, movie = wav([0, 1000, -1000, 5]), b"\0\0\0\x18ftypmp42" + bytes(20)
    crate, places = prefab(100, ("Crate", dict(components=[("MeshFilter", 190, {"m_Mesh": pointer(5)}), ("MeshRenderer", 191, {"m_Materials": [pointer(7, 1)], "m_Enabled": True}),
                                                          ("MonoBehaviour", 192, {"m_Enabled": True, "m_Script": pointer(3, 2)})]), [
        ("手臂", dict(position=(1, 2, 3)), []), ("手臂", dict(active=False), [])]))
    cube = b"".join(bytes([40 * i, 0, 0, 255]) * 4 for i in range(6))
    door = {"m_Name": "open", "m_Legacy": True, "m_WrapMode": 2, "m_SampleRate": 10, "m_Events": [{"time": 0.5, "functionName": "Creak", "data": "loud"}],
            "m_PositionCurves": [curve("Hinge", key(0.0, (0, 0, 0)), key(1.0, (5, 0, 0)))]}
    hinge, _ = prefab(100, ("Door", dict(components=[("Animation", 190, {"m_Animations": [pointer(2)]})]), [("Hinge", {}, [])]))
    return {
        "models/crate.ab": bundle("cab-crate", [*crate, ("Mesh", 5, fixed_mesh()), ("Mesh", 6, lines())], ["cab-art", "cab-code"]),
        "art 图集/skin.ab": bundle("cab-art", [
            ("Material", 7, material("wood", [("_MainTex", pointer(8), (2, 2, 0, 0))], queue=2450, floats=[("_Cutoff", 0.25)], colours=[("_Color", (1, 0.5, 0, 1))], shader=pointer(4, 1))),
            ("Texture2D", 8, texture("wood grain")), ("Texture2D", 9, texture("Wood Grain")),
            ("Cubemap", 10, {"m_Name": "sky", "m_Width": 2, "m_Height": 2, "m_TextureFormat": 4, "m_ImageCount": 6, "image data": cube}),
            ("Texture2DArray", 11, {"m_Name": "tiles", "m_Width": 1, "m_Height": 2, "m_Depth": 2, "m_Format": 4, "image data": RED + BLUE + BLUE + RED}),
            ("Texture3D", 12, {"m_Name": "fog", "m_Width": 1, "m_Height": 1, "m_Depth": 2, "m_Format": 8, "image data": RED + BLUE}),
            ("Texture2D", 13, texture("light", size=(1, 2), number=20, data=struct.pack("<8f", 5, 0, 0, 1, 0.5, 0, 0, 1))),
            ("Sprite", 14, {"m_Name": "corner", "m_Rect": {"x": 1, "y": 0, "width": 2, "height": 1}, "m_PixelsToUnits": 100, "m_Border": {"x": 1, "y": 0, "z": 1, "w": 0},
                            "m_RD": {"settingsRaw": 2, "texture": pointer(8), "textureRect": {"x": 1, "y": 0, "width": 2, "height": 1}}})], ["cab-code"]),
        "code.ab": bundle("cab-code", [
            ("MonoScript", 3, {"m_ClassName": "Loot", "m_Namespace": "Game"}),
            ("Shader", 4, {"m_ParsedForm": {"m_Name": "Game/Wood", "m_FallbackName": "Diffuse", "m_SubShaders": [], "m_PropInfo": {"m_Props": [
                {"m_Name": "_Shine", "m_Description": "Shine", "m_Type": 3, "m_DefValue[0]": 0.5, "m_DefValue[1]": 0, "m_DefValue[2]": 1}]}}}),
            ("TextAsset", 5, {"m_Name": "prices.csv", "m_Script": "id,价格\n1,20\n"}), ("TextAsset", 6, {"m_Name": "notes", "m_Script": "hello"}),
            ("TextAsset", 7, {"m_Name": "blob", "m_Script": b"\0\1\2\xff".decode("utf-8", "surrogateescape")}),
            ("Font", 8, {"m_Name": "plain", "m_FontData": list(b"\0\1\0\0ttf")}),
            ("Font", 9, {"m_Name": "digits", "m_LineSpacing": 12, "m_CharacterRects": [{"index": 55, "advance": 6, "uv": {"x": 0, "y": 0.5, "width": 0.25, "height": 0.5}}]}),
            ("Font", 10, {"m_Name": "Arial"}), ("MonoBehaviour", 11, {"m_Name": "Settings", "m_Enabled": True, "m_Script": pointer(3)}),
            ("AssetBundle", 1, {"m_Container": [("assets/data/prices.csv", {"asset": pointer(5)})]})]),
        "media.ab": bundle("cab-media", [
            ("AudioClip", 1, {"m_Name": "click", "m_Channels": 1, "m_Frequency": 8000, "m_Length": 0.0005, "m_Resource": stream("cab-media", sound)}),
            ("VideoClip", 2, {"m_Name": "intro", "m_OriginalPath": "Assets/intro.mp4", "Width": 4, "Height": 2, "m_ExternalResources": stream("cab-media", movie, len(sound))})],
            resources={"cab-media.resource": sound + movie}),
        "maps/town.unity3d": bundle("BuildPlayer-Town", scene_objects()),
        "land.ab": bundle("cab-land", [("TerrainData", 1, {"m_Name": "hill", "m_Heightmap": {
            "m_Resolution": 3, "m_Heights": [0, 0, 0, 0, 32766, 0, 0, 0, 0], "m_Scale": {"x": 2, "y": 10, "z": 4}}})]),
        "door.ab": bundle("cab-door", [*hinge, ("AnimationClip", 2, door), ("AnimatorController", 3, {"m_Name": "gate", "m_TOS": [(1, "Base"), (2, "Open")], "m_AnimationClips": [pointer(2)],
            "m_Controller": {"m_LayerArray": [{"data": {"m_StateMachineIndex": 0, "m_Binding": 1}}], "m_StateMachineArray": [{"data": {"m_StateConstantArray": [{"data": {
                "m_NameID": 2, "m_Speed": 1.0, "m_Loop": True, "m_BlendTreeConstantArray": [{"data": {"m_NodeArray": [{"data": {"m_ClipID": 0}}]}}]}}]}}]}})]),
        "readme.txt": b"not a bundle",
    }


def write(folder, files):
    for name, data in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    return folder


class Export:
    def __init__(self, folder, code):
        self.folder, self.code = folder, code
        self.report = self.json("unity-assets.json")
        Draft202012Validator(REPORT_DOCUMENT).validate(self.report)
        self.assets = [json.loads(line) for line in (folder / "assets.jsonl").read_text(encoding="utf-8").splitlines()]
        self.files = {row["file"]: row for row in map(json.loads, (folder / "files.jsonl").read_text(encoding="utf-8").splitlines())}
        files, objects = self.report["files"], self.report["objects"]
        assert files["input"] == len(self.files) == sum(files[name] for name in ("exported", "unreadable", "failed", "tooLarge", "damaged", "notBundles"))
        assert objects["total"] == sum(objects[name] for name in ("exported", "inside", "read", "skipped", "failed"))
        for row in self.report["types"].values():
            assert row["objects"] == sum(row[name] for name in ("exported", "inside", "read", "skipped", "failed"))
            assert (row["skipped"], row["failed"]) == (sum(row["skippedBecause"].values()), sum(row["failedBecause"].values()))
        for row in self.assets:
            assert (folder / row["path"]).is_file(), row
        assert not list(folder.glob("export-state*"))

    def json(self, path):
        return json.loads((self.folder / path).read_text(encoding="utf-8"))

    def row(self, kind, name):
        found, = [row for row in self.assets if (row["type"], row["name"]) == (kind, name)]
        return found


def export(source, output, *more):
    code = route(["source", "export-unity-assets", "--source", str(source), "--output", str(output), "--jobs", "2", *more])
    return Export(output, code)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    folder = tmp_path_factory.mktemp("输出 one")
    return export(write(folder / "来源 dir", sources()), folder / "out")


def test_every_object_of_every_file_is_accounted_for(world):
    assert (world.report["status"], world.code, world.report["problems"]) == ("ok", 0, [])
    assert world.report["files"] == dict(input=8, exported=7, unreadable=0, failed=0, tooLarge=0, damaged=0, notBundles=1, notBundlesByExtension={".txt": 1})
    assert world.report["types"]["Font"]["skippedBecause"] == {"systemFont": 1}
    assert world.files["maps/town.unity3d"]["objects"] == {"GameObject": {"inside": 1}, "Transform": {"inside": 1}, "BoxCollider": {"inside": 1}, "RenderSettings": {"inside": 1}}
    kinds = {row["type"] for row in world.assets}
    assert kinds == {"Texture2D", "Cubemap", "Texture2DArray", "Texture3D", "Sprite", "Mesh", "Material", "Shader", "TextAsset", "Font", "MonoBehaviour", "AudioClip", "VideoClip", "Scene",
                     "Prefab", "TerrainData", "AnimationClip", "AnimatorController", "Animation"}


def test_pictures_have_the_pixels_of_the_source(world):
    first, second = world.row("Texture2D", "wood grain"), world.row("Texture2D", "Wood Grain")
    assert (first["path"], second["path"]) == ("images/art 图集/skin.ab/wood grain.png", "images/art 图集/skin.ab/Wood Grain-2.png")
    image = Image.open(world.folder / first["path"])
    assert (image.size, image.getpixel((0, 3)), image.getpixel((0, 0))) == ((4, 4), (255, 0, 0, 128), (0, 0, 255, 128))
    sky = world.json(world.row("Cubemap", "sky")["path"])
    assert [Image.open(world.folder / path).getpixel((0, 0))[0] for path in sky["layers"]] == [0, 40, 80, 120, 160, 200]
    tiles = world.json(world.row("Texture2DArray", "tiles")["path"])
    assert [[Image.open(world.folder / path).getpixel((0, y))[:3] for y in (0, 1)] for path in tiles["layers"]] == [[(0, 0, 255), (255, 0, 0)], [(255, 0, 0), (0, 0, 255)]]
    assert len(world.json(world.row("Texture3D", "fog")["path"])["layers"]) == 2


def test_values_beyond_one_are_kept_next_to_the_picture(world):
    data = (world.folder / world.row("Texture2D", "light")["values"]).read_bytes()
    length, = struct.unpack_from("<H", data, 8)
    assert "'shape': (2, 1, 4)" in data[10:10 + length].decode()
    assert struct.unpack("<8f", data[10 + length:]) == (0.5, 0, 0, 1, 5, 0, 0, 1)  # top row first


def test_a_sprite_is_cut_out_and_knows_its_texture(world):
    sprite = world.json(world.row("Sprite", "corner")["path"])
    assert (sprite["rect"], sprite["border"], sprite["texture"]["ref"]) == ([1.0, 0.0, 2.0, 1.0], [1.0, 0.0, 1.0, 0.0], "images/art 图集/skin.ab/wood grain.png")
    assert Image.open(world.folder / sprite["image"]).size == (2, 1)


def test_a_model_has_the_material_of_the_renderer_in_another_bundle(world):
    row = world.row("Mesh", "Crate")
    model = gltf((world.folder / row["path"]).read_bytes())
    assert model["materials"][0] == {"name": "wood", "doubleSided": True, "alphaMode": "MASK", "alphaCutoff": 0.25, "pbrMetallicRoughness": {
        "metallicFactor": 0, "roughnessFactor": 0.9, "baseColorTexture": {"index": 0, "extensions": {"KHR_texture_transform": {"offset": [0.0, -1.0], "scale": [2.0, 2.0]}}}}}
    assert model["images"] == [{"uri": "../../../images/art%20%E5%9B%BE%E9%9B%86/skin.ab/wood%20grain.png"}]
    assert model["accessors"][0]["min"] == [-1, 0, 0]  # X is mirrored
    assert (row["triangles"], row["vertices"], row["drawnBy"]) == (1, 3, 1)
    assert set(row["uses"]) == {"images/art 图集/skin.ab/wood grain.png", "materials/art 图集/skin.ab/wood.json"}
    wire = gltf((world.folder / world.row("Mesh", "Wire")["path"]).read_bytes())
    assert (wire["meshes"][0]["primitives"][0]["mode"], wire["accessors"][1]["count"]) == (1, 2)


def test_a_mesh_drawn_by_particles_has_their_material_and_not_that_of_the_trails(tmp_path):
    def sparks(mode):
        return prefab(100, ("Sparks", dict(components=[("ParticleSystemRenderer", 190, {"m_RenderMode": mode, "m_Mesh": pointer(5), "m_Materials": [pointer(7), pointer(6)]})]), []))[0]

    looks = [("Material", 7, material("glow", [("_MainTex", pointer(8))])), ("Material", 6, material("trail", [("_MainTex", pointer(9))])),
             ("Texture2D", 8, texture("glow")), ("Texture2D", 9, texture("trail")), ("Mesh", 5, fixed_mesh())]
    made = export(write(tmp_path / "src", {f"{mode}.ab": bundle(f"cab-{mode}", [*sparks(mode), *looks]) for mode in (0, 4)}), tmp_path / "out")
    assert {row["source"]: row.get("uses") for row in made.assets if row["type"] == "Mesh"} == {"0.ab": None, "4.ab": ["images/4.ab/glow.png", "materials/4.ab/glow.json"]}


def test_a_renderer_whose_picture_is_in_the_source_counts_before_the_others(tmp_path):
    def drawn(name, *looks):
        body, _ = prefab(100, (name, dict(components=[("MeshFilter", 190, {"m_Mesh": pointer(5, 1)}), ("MeshRenderer", 191, {"m_Materials": [pointer(7)]})]), []))
        return bundle("cab-" + name, [*body, *looks], ["cab-mesh", "cab-gone"])

    made = export(write(tmp_path / "src", {
        "m.ab": bundle("cab-mesh", [("Mesh", 5, fixed_mesh())]), "a.ab": drawn("a", ("Material", 7, material("Default", []))),
        "b.ab": drawn("b", ("Material", 7, material("lost", [("_MainTex", pointer(8, 2))]))),
        "c.ab": drawn("c", ("Material", 7, material("real", [("_MainTex", pointer(8))])), ("Texture2D", 8, texture("real")))}), tmp_path / "out")
    assert made.row("Mesh", "Crate")["uses"] == ["images/c.ab/real.png", "materials/c.ab/real.json"]


def test_a_skinned_mesh_stands_the_way_its_bones_hold_it(tmp_path):
    half = 0.5 ** 0.5
    body, places = prefab(100, ("Hero", dict(position=(50, 0, 0), components=[("SkinnedMeshRenderer", 190, {"m_Mesh": pointer(5), "m_Bones": [pointer(103)]})]), [
        ("Root", dict(position=(0, 2, 0), rotation=(half, 0, 0, half)), [])]))
    made = export(write(tmp_path / "src", {"hero.ab": bundle("cab-h", [*body, ("Mesh", 5, skinned_mesh("Body", [7]))])}), tmp_path / "out")
    row = made.row("Mesh", "Body")
    node, = [node for node in gltf((made.folder / row["path"]).read_bytes())["nodes"] if "mesh" in node]
    # A quarter turn about X takes Y to Z, and the root bone is two up; the place of the prefab itself does not count.
    assert node["matrix"] == pytest.approx([1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 2, 0, 1], abs=1e-6)
    assert (row["pose"], row["bones"], made.report["status"]) == ("prefab", 1, "ok")


def test_a_prefab_shows_its_nodes_and_where_its_references_lead(world):
    row = world.row("Prefab", "Crate")
    root = world.json(row["path"])["root"]
    assert [child["path"] for child in root["children"]] == ["Crate/手臂", "Crate/手臂[2]"]
    assert (root["children"][0]["position"], root["children"][1]["active"], row["nodes"]) == ([1.0, 2.0, 3.0], False, 3)
    parts = {part["type"]: part for part in root["components"]}
    assert set(parts) == {"MeshFilter", "MeshRenderer", "Game.Loot"}
    assert parts["MeshFilter"]["fields"]["m_Mesh"] == {"ref": "models/models/crate.ab/Crate.glb", "type": "Mesh", "name": "Crate"}
    assert parts["MeshRenderer"]["fields"]["m_Materials"] == [{"ref": "materials/art 图集/skin.ab/wood.json", "type": "Material", "name": "wood"}]
    assert "[1.0, 2.0, 3.0]" in (world.folder / row["path"]).read_text(encoding="utf-8")


def test_a_scene_keeps_its_settings_and_objects(world):
    scene = world.json(world.row("Scene", "Town")["path"])
    assert (scene["settings"]["RenderSettings"]["m_Fog"], scene["settings"]["RenderSettings"]["m_FogDensity"]) == (True, 0.1)
    assert (scene["roots"][0]["name"], scene["roots"][0]["components"][0]["fields"]["m_Size"]) == ("地面", [2.0, 3.0, 4.0])


def test_materials_and_shaders_keep_their_properties(world):
    wood = world.json(world.row("Material", "wood")["path"])
    assert (wood["shader"]["name"], wood["renderQueue"], wood["numbers"], wood["colors"]) == ("Game/Wood", 2450, {"_Cutoff": 0.25}, {"_Color": [1.0, 0.5, 0.0, 1.0]})
    assert (wood["textures"]["_MainTex"]["texture"]["ref"], wood["textures"]["_MainTex"]["scale"]) == ("images/art 图集/skin.ab/wood grain.png", [2.0, 2.0])
    shader = world.json(wood["shader"]["ref"])
    assert shader["properties"] == [dict(name="_Shine", label="Shine", type="range", default=0.5, range=[0.0, 1.0])]


def test_texts_fonts_sounds_and_videos_are_the_stored_bytes(world):
    read = {row["name"]: (row["path"].rpartition("/")[2], (world.folder / row["path"]).read_bytes()) for row in world.assets if row["type"] in ("TextAsset", "Font", "VideoClip")}
    assert read["prices.csv"] == ("prices.csv", "id,价格\n1,20\n".encode())
    assert (read["notes"][0], read["blob"], read["plain"]) == ("notes.txt", ("blob.bytes", b"\0\1\2\xff"), ("plain.ttf", b"\0\1\0\0ttf"))
    assert (read["intro"][0], read["intro"][1][4:12]) == ("intro.mp4", b"ftypmp42")
    assert world.json(world.row("Font", "digits")["path"])["glyphs"] == [dict(char="7", uv=dict(x=0.0, y=0.5, width=0.25, height=0.5), rect=dict(x=0.0, y=0.0, width=0.0, height=0.0), advance=6.0)]
    assert world.row("TextAsset", "prices.csv")["asset"] == "assets/data/prices.csv"
    with wave.open(str(world.folder / world.row("AudioClip", "click")["path"])) as sound:
        assert struct.unpack("<4h", sound.readframes(9)) == (0, 1000, -1000, 5)
    assert world.json(world.row("MonoBehaviour", "Settings")["path"])["script"] == "Game.Loot"


def test_a_terrain_is_a_model_and_a_height_picture(world):
    row = world.row("TerrainData", "hill")
    model = gltf((world.folder / row["path"]).read_bytes())
    assert (model["accessors"][0]["min"], model["accessors"][0]["max"], row["triangles"]) == ([-4, 0, 0], [0, 10, 8], 8)
    heights = Image.open(world.folder / world.json("terrains/land.ab/hill.json")["heights"])
    assert (heights.size, heights.getpixel((1, 1)), heights.getpixel((0, 0))) == ((3, 3), 65532, 0)


def test_a_controller_leads_to_the_clip_and_the_clip_to_its_movement(world):
    gate = world.json(world.row("AnimatorController", "gate")["path"])
    state = gate["layers"][0]["states"][0]
    assert (gate["layers"][0]["name"], state["name"], state["loop"]) == ("Base", "Open", True)
    opening = world.json(state["clips"][0]["ref"])
    assert (opening["seconds"], opening["loop"], opening["events"][0]["function"], opening["curves"]) == (1.0, True, "Creak", {"position": 1})
    moved = gltf((world.folder / opening["motion"]["file"]).read_bytes())
    assert [animation["name"] for animation in moved["animations"]] == [opening["motion"]["clip"]] == ["open"]
    animation = world.row("Animation", "door.ab")
    assert (animation["clips"], world.row("AnimationClip", "open")["uses"]) == (["open"], [animation["path"]])


def test_missing_and_damaged_parts_are_reported_and_the_rest_is_exported(tmp_path):
    bad = texture("short", data=b"\0" * 8)
    torn = {"m_Name": "torn", "m_Rect": {"width": 2, "height": 2}, "m_PixelsToUnits": 1, "m_RD": {"settingsRaw": 2, "texture": pointer(2), "textureRect": {"width": 2, "height": 2}}}
    objects, _ = prefab(100, ("Lost", dict(components=[("MeshFilter", 190, {"m_Mesh": pointer(5, 1)})]), []))
    whole = bundle("cab-good", [("Texture2D", 1, texture("fine")), ("Texture2D", 2, bad), ("Sprite", 4, torn), ("Mesh", 3, dict(fixed_mesh(), m_IndexBuffer=list(struct.pack("<3H", 0, 1, 9)))), *objects], ["cab-gone"])
    made = export(write(tmp_path / "src", {"good.ab": whole, "cut.ab": whole[:-7], "junk.ab": b"\x01\x02" * 30}), tmp_path / "out")
    assert (made.report["status"], made.code) == ("partial", 1)
    assert (made.report["files"]["damaged"], made.report["files"]["notBundles"], made.files["cut.ab"]["state"]) == (1, 1, "damaged")
    assert (made.report["types"]["Texture2D"]["exported"], made.report["types"]["Texture2D"]["failed"], made.report["types"]["Mesh"]["failed"]) == (1, 1, 1)
    assert "the texture holds # bytes, its size and format need #" in next(iter(made.report["types"]["Texture2D"]["failedBecause"]))
    assert (made.report["references"]["missing"], made.report["references"]["missingFiles"]) == (1, {"cab-gone": 1})
    lost = made.json(made.row("Prefab", "Lost")["path"])["root"]["components"][0]["fields"]["m_Mesh"]
    assert lost == {"missing": "cab-gone", "id": 5}
    assert {row["name"] for row in made.report["problems"]} >= {"short", "Crate", "torn"}
    sprite = made.json(made.row("Sprite", "torn")["path"])
    assert (sprite["image"], sprite["rect"][2:]) == (None, [2.0, 2.0]) and "need 64" in sprite["note"]


def test_a_class_nobody_exports_is_listed_as_skipped(tmp_path, monkeypatch):
    objects = [("TextAsset", 1, {"m_Name": "a", "m_Script": "b"}), ("BoxCollider", 2, {})]
    made = export(write(tmp_path / "src", {"odd.ab": bundle("cab-odd", objects)}), tmp_path / "out")
    assert made.files["odd.ab"]["objects"] == {"BoxCollider": {"skipped: notExported": 1}, "TextAsset": {"exported": 1}}


def test_a_reference_goes_to_the_nearest_of_two_versions(tmp_path):
    def user(name):
        return bundle(name, [("Material", 1, material("m", [("_MainTex", pointer(8, 1))]))], ["cab-art"])

    art = [bundle("cab-art", [("Texture2D", 8, texture(name))]) for name in ("old", "new")]
    made = export(write(tmp_path / "src", {"a/art.ab": art[0], "b/art.ab": art[1], "b/use.ab": user("cab-b"), "c/use.ab": user("cab-c")}), tmp_path / "out")
    used = {row["source"]: row["uses"] for row in made.assets if row["type"] == "Material"}
    assert used == {"b/use.ab": ["images/b/art.ab/new.png"], "c/use.ab": ["images/a/art.ab/old.png"]}


def test_an_interrupted_export_goes_on_where_it_stopped(tmp_path, monkeypatch, capsys):
    source = write(tmp_path / "src", sources())
    expected = export(source, tmp_path / "whole")
    finish, done = Inventory.finish, []

    def interrupted(self, bundle, *rest):
        if len(done) == 3:
            raise KeyboardInterrupt
        done.append(bundle)
        finish(self, bundle, *rest)
        self.commit()

    monkeypatch.setattr(Inventory, "finish", interrupted)
    with pytest.raises(KeyboardInterrupt):
        export(source, tmp_path / "out")
    assert (tmp_path / "out/export-state.sqlite").is_file()
    again = []
    monkeypatch.setattr(Inventory, "finish", lambda self, bundle, *rest: (again.append(bundle), finish(self, bundle, *rest)))
    made = export(source, tmp_path / "out", "--resume")
    assert not set(done) & set(again) and len(done) + len(again) == 7
    assert (made.assets, made.report, made.files) == (expected.assets, expected.report, expected.files)
    capsys.readouterr()
    arguments = ["source", "export-unity-assets", "--source", str(source), "--output", str(tmp_path / "out"), "--resume"]
    assert route(arguments) == 3  # it is finished
    assert "UNITY_ASSETS_RESUME" in capsys.readouterr().out


def test_resuming_refuses_a_changed_source(tmp_path, monkeypatch, capsys):
    source = write(tmp_path / "src", {"a.ab": bundle("cab-a", [("Texture2D", 1, texture("one"))])})
    monkeypatch.setattr(Inventory, "add_survey", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        export(source, tmp_path / "out")
    write(source, {"b.ab": bundle("cab-b", [])})
    assert route(["source", "export-unity-assets", "--source", str(source), "--output", str(tmp_path / "out"), "--jobs", "2", "--resume"]) == 3
    assert "The source changed" in capsys.readouterr().out


def fragile(task):
    """A worker whose native decoder ends the process on one of its tasks."""
    if task[0] == "bad":
        os._exit(9)
    return task[0], "done", None


def test_a_decoder_that_ends_its_process_costs_one_bundle(tmp_path):
    tasks = [(name, "") for name in ("a", "b", "bad", "c", "d", "e", "f")]
    found = {name: (value, why) for name, value, why in unity_asset_export.each(fragile, tasks, 2, (str(tmp_path / "x"), str(tmp_path), str(tmp_path)))}
    assert {name for name, (value, _) in found.items() if value == "done"} == set("abcdef")
    assert found["bad"] == (None, "the decoder ended the process while reading this bundle")


def test_names_fit_every_file_system():
    names = Names()
    assert [names.path("a", name, ".png", "picture") for name in ("Con", "x/y:z", "X_Y_Z", "", "é", "é")] == [
        "a/_Con.png", "a/x_y_z.png", "a/X_Y_Z-2.png", "a/picture.png", "a/é.png", "a/é-2.png"]
    assert (names.folder("dir\\in windows\\a.ab"), names.folder("Dir/In Windows/A.ab")) == ("dir/in windows/a.ab", "Dir/In Windows/A.ab-2")
    assert len(stem("字" * 300, "x")) == 60


def test_a_packed_clip_reports_its_curves(tmp_path):
    walk = clip("walk", [transform_binding(1, 1)], constant=[1.0, 0.0, 0.0], stop=2.0, loop=1)
    made = export(write(tmp_path / "src", {"walk.ab": bundle("cab-w", [("AnimationClip", 2, walk)])}), tmp_path / "out", "--no-animations")
    document = made.json(made.row("AnimationClip", "walk")["path"])
    assert (document["seconds"], document["loop"], document["curves"], document["motion"]) == (2.0, True, {"transform": 1}, None)
    assert made.report["animations"]["requested"] is False
