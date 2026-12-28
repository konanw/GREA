"""asset index, search, preview, take and check-sources on a directory made here: a small export with pictures, models, a clip and a prefab."""
import json
import os
import shutil
import subprocess
import wave

import pytest
from jsonschema import Draft202012Validator
from PIL import Image

from grea.application import dispatch
from grea.commands.interface import route
from grea.contracts.asset_library import CONFIG_DOCUMENT, SOURCES_DOCUMENT
from grea.features.asset.library import files, preview, store
from grea.recovery.scene3d import build_glb

LICENCE = dict(method="purchased", creator="Studio", license="Commercial", licenseReference="invoice 7", restrictions=["not for resale"])
CONFIG = {"contract": "grea-asset-library/1",
          "categories": [{"category": "坐骑", "kinds": ["model", "prefab"], "match": ["mount_", "original/ride"], "notMatch": ["_shadow"]}, {"category": "界面", "match": ["(^|/)ui_"]}],
          "synonyms": {"马": ["horse", "mount_ma"]}, "sources": [{"match": ["pack/a"], "provenance": LICENCE}]}


def model(picture=None, clip=None, offset=0.0):
    mesh = dict(name="body", positions=[[offset, 0, 0], [offset + 1, 0, 0], [offset, 1, 0]], uvs=[[0, 0], [1, 0], [0, 1]], indices=[0, 1, 2], primitives=[(0, 3, 0 if picture else None)])
    moves = [dict(name=clip, channels=[dict(node=0, path="translation", times=[0.0, 1.5], values=[(0, 0, 0), (1, 0, 0)])])] if clip else []
    return build_glb(dict(name="made", nodes=[dict(name="root")] if clip else [], roots=[0] if clip else [], meshes=[mesh], materials=[("skin", picture, None)] if picture else [], animations=moves))


def make(root):
    """An export in the form of source export-unity-assets below a directory, and some files nobody described."""
    export = root / "游戏 one"
    for folder in ("images/pack/a.ab", "models/pack/a.ab", "prefabs/pack/a.ab", "animations", "materials/pack/b.ab", "audio"):
        (export / folder).mkdir(parents=True)
    Image.new("RGBA", (8, 4), (200, 30, 30, 255)).save(export / "images/pack/a.ab/皮 肤.png")
    Image.new("RGB", (300, 20)).save(export / "images/pack/a.ab/ui_bar.png")
    (export / "models/pack/a.ab/mount_ma_01.glb").write_bytes(model("../../../images/pack/a.ab/%E7%9A%AE%20%E8%82%A4.png"))
    (export / "models/pack/a.ab/mount_ma_shadow.glb").write_bytes(model())
    (export / "animations/walk.glb").write_bytes(model(clip="Walk_Slow"))
    (export / "materials/pack/b.ab/skin.json").write_text("{}")
    (export / "prefabs/pack/a.ab/Ride.json").write_text("{}")
    with wave.open(str(export / "audio/click.wav"), "wb") as sound:
        sound.setparams((1, 2, 8000, 0, "NONE", ""))
        sound.writeframes(bytes(8000))
    rows = [
        dict(type="Texture2D", path="images/pack/a.ab/皮 肤.png", name="皮 肤", source="pack/a.ab"),
        dict(type="Mesh", path="models/pack/a.ab/mount_ma_01.glb", name="mount_ma_01", source="pack/a.ab", bones=12, uses=["images/pack/a.ab/皮 肤.png", "materials/pack/b.ab/skin.json"]),
        dict(type="Material", path="materials/pack/b.ab/skin.json", name="skin", source="pack/b.ab", uses=["images/pack/a.ab/皮 肤.png"]),
        dict(type="Prefab", path="prefabs/pack/a.ab/Ride.json", name="Ride", source="pack/a.ab", asset="original/ride/horse.prefab", uses=["models/pack/a.ab/mount_ma_01.glb"]),
        dict(type="AnimatorController", path="materials/pack/b.ab/none.json", name="gone", clips=3, uses=None)]
    (export / "assets.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    (root / "loose.PNG").write_bytes(b"no picture")
    return root


def run(capsys, *arguments):
    capsys.readouterr()
    code = route(["asset", *map(str, arguments)])
    answer = json.loads(capsys.readouterr().out)
    if isinstance(answer["result"], dict) and "operation" in answer["result"]:  # the same envelope as through MCP
        answer = answer["result"]
    return code, answer["result"], (answer.get("error") or {}).get("code")


@pytest.fixture
def library(tmp_path, capsys):
    source = make(tmp_path / "素材 source")
    (tmp_path / "config.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    code, result, _ = run(capsys, "index-assets", "--source", source, "--output", tmp_path / "index", "--config", tmp_path / "config.json")
    assert (code, result["status"]) == (0, "ok")
    return source, tmp_path / "index", result


def names(result):
    return [row["name"] for row in result["results"]]


def test_the_index_knows_kind_size_faces_bones_clips_and_references(library, capsys):
    source, index, built = library
    assert built["counts"] | dict(seconds=0) == dict(files=10, read=10, reused=0, damaged=1, missingLinks=0, seconds=0, unreadableLists=[])
    assert built["kinds"] == {"image": 3, "model": 2, "animation": 1, "audio": 1, "data": 1, "material": 1, "prefab": 1}
    assert built["damaged"][0]["path"] == "loose.PNG"
    horse = run(capsys, "search-assets", "--index", index, "--asset", "游戏 one/models/pack/a.ab/mount_ma_01.glb")[1]
    assert {key: horse[key] for key in ("kind", "category", "triangles", "vertices", "bones", "textures", "package")} == dict(
        kind="model", category="坐骑", triangles=1, vertices=3, bones=12, textures=1, package="pack/a.ab")
    assert [use["path"] for use in horse["uses"]] == ["游戏 one/images/pack/a.ab/皮 肤.png", "游戏 one/materials/pack/b.ab/skin.json"]
    assert ([user["path"] for user in horse["usedBy"]], horse["provenance"]) == (["游戏 one/prefabs/pack/a.ab/Ride.json"], LICENCE)
    walk = run(capsys, "search-assets", "--index", index, "--kinds", "animation")[1]["results"][0]
    assert (walk["clips"], walk["seconds"]) == (1, 1.5)
    assert run(capsys, "search-assets", "--index", index, "--kinds", "audio")[1]["results"][0]["seconds"] == 0.5


def test_searching_by_words_and_by_facts(library, capsys):
    _, index, _ = library

    def found(*arguments):
        return names(run(capsys, "search-assets", "--index", index, *(("--words", arguments[0], *arguments[1:]) if arguments[0][:2] != "--" else arguments))[1])

    assert set(found("马")) == {"mount_ma_01", "mount_ma_shadow", "Ride"}  # by other spellings and by the path in the original project
    assert found("马 ride") == ["Ride"]
    assert found("walk_sl") == ["walk"]  # the name of a clip
    assert found("皮") == ["皮 肤"] and found("nothing like it") == []
    assert set(found("--categories", "坐骑")) == {"mount_ma_01", "Ride"}
    assert found("--categories", "界面") == ["ui_bar"]
    assert "mount_ma_shadow" in found("--categories", "未分类")
    assert found("--kinds", "model", "--textured") == ["mount_ma_01"] and found("--kinds", "model", "--no-textured") == ["mount_ma_shadow"]
    assert found("--min-size", "100") == ["ui_bar"] and found("--min-bones", "3") == ["mount_ma_01"]
    assert found("%") == found('"') == found("' OR 1") == []
    page = run(capsys, "search-assets", "--index", index, "--limit", "2", "--offset", "9", "--kinds", "image", "--kinds", "model")[1]
    assert (page["total"], page["results"]) == (5, [])
    everything = run(capsys, "search-assets", "--index", index)[1]
    assert (everything["categories"]["未分类"], everything["index"]["state"]) == (7, "current")


def test_a_changed_directory_is_noticed_and_only_the_change_is_read_again(library, capsys):
    source, index, _ = library
    assert run(capsys, "index-assets", "--source", source, "--output", index, "--check")[:2][0] == 0
    (source / "游戏 one/audio/new.ogg").write_bytes(b"OggS")
    (source / "游戏 one/images/pack/a.ab/ui_bar.png").unlink()
    Image.new("RGB", (5, 5)).save(source / "loose.PNG", format="PNG")
    state = run(capsys, "search-assets", "--index", index, "--words", "loose")[1]["index"]
    assert state["state"] == "stale" and "loose.PNG" in state["changed"]
    code, compared, _ = run(capsys, "index-assets", "--source", source, "--output", index, "--check")
    assert (code, compared["counts"]) == (1, dict(added=1, changed=1, removed=1))
    code, built, _ = run(capsys, "index-assets", "--source", source, "--output", index)
    assert (code, built["counts"]["read"], built["counts"]["reused"], built["counts"]["damaged"]) == (0, 2, 8, 0)
    assert built["categories"]["坐骑"] == 2  # the configuration of the first index stays
    assert run(capsys, "search-assets", "--index", index)[1]["index"]["state"] == "current"


def test_the_directory_is_only_read(library, tmp_path, capsys, monkeypatch):
    source, index, _ = library
    monkeypatch.setattr(preview, "renderer", lambda given=None: None)
    before = {path: (path.stat().st_mtime_ns, path.stat().st_size) for path in source.rglob("*")}
    assert run(capsys, "index-assets", "--source", source, "--output", source / "index")[2] == "ASSET_INDEX_OUTPUT"
    run(capsys, "preview-assets", "--index", index, "--assets", "loose.PNG", "--output", tmp_path / "p")
    assert run(capsys, "take-assets", "--index", index, "--assets", "loose.PNG", "--output", source / "x")[2] == "ASSET_TAKE_OUTPUT"
    run(capsys, "take-assets", "--index", index, "--assets", "loose.PNG", "--output", tmp_path / "t")
    assert {path: (path.stat().st_mtime_ns, path.stat().st_size) for path in source.rglob("*")} == before


@pytest.mark.parametrize("change, place", [
    ({"categories": [{"category": "x", "match": ["("]}]}, "categories/0"), ({"categories": [{"category": "x"}]}, "categories/0"),
    ({"sources": [{"match": ["a"], "provenance": {"method": "found somewhere"}}]}, "sources/0/provenance/method"), ({"colour": 1}, "")])
def test_a_wrong_configuration_is_refused(tmp_path, capsys, change, place):
    source = make(tmp_path / "s")
    (tmp_path / "config.json").write_text(json.dumps({"contract": "grea-asset-library/1", **change}))
    error = dispatch("index_assets", dict(source=str(source), output=str(tmp_path / "i"), config=str(tmp_path / "config.json")))["error"]
    assert error["code"] == "ASSET_CONFIG" and place in error["details"]["location"]
    assert not (tmp_path / "i").exists()


def test_a_list_that_cannot_be_read_is_reported(tmp_path, capsys):
    source = make(tmp_path / "s")
    with (source / "游戏 one/assets.jsonl").open("a") as stream:
        stream.write("{cut")
    code, result, _ = run(capsys, "index-assets", "--source", source, "--output", tmp_path / "i")
    assert (code, result["status"], result["counts"]["unreadableLists"][0]["file"]) == (1, "partial", "游戏 one/assets.jsonl")


def test_paths_that_lead_out_of_the_directory_are_not_followed():
    assert [store._inside("a/b", address) for address in ("../c.png", "../../../c.png", "/etc/x", "C:/x", "http://x/y", "..\\..\\..\\x", "d e.png")] == [
        "a/c.png", None, None, None, None, None, "a/b/d e.png"]


def test_damaged_models_and_pictures_keep_their_place(tmp_path):
    for name, data in {"cut.glb": model()[:40], "other.glb": b"PK", "cut.png": b"\x89PNG\r\n", "none.wav": b"RIFF"}.items():
        (tmp_path / name).write_bytes(data)
        found = files.facts(tmp_path / name)
        assert found["problem"] and found["kind"] in ("model", "image", "audio"), name


def test_taking_brings_what_is_used_and_its_source(library, tmp_path, capsys):
    source, index, _ = library
    target = tmp_path / "Project/Assets/Taken"
    code, taken, _ = run(capsys, "take-assets", "--index", index, "--assets", "游戏 one/prefabs/pack/a.ab/Ride.json", "--output", target)
    record = json.loads((target / "asset-sources.json").read_text(encoding="utf-8"))
    Draft202012Validator(SOURCES_DOCUMENT).validate(record)
    rows = {row["file"].rpartition("/")[2]: row for row in record["files"]}
    assert {name: row["reason"] for name, row in rows.items()} == {"Ride.json": "selected", "mount_ma_01.glb": "used", "皮 肤.png": "used", "skin.json": "used"}
    assert all((target / row["file"]).read_bytes() == (source / row["file"]).read_bytes() for row in record["files"])
    assert (rows["Ride.json"]["provenance"], rows["Ride.json"]["originalPath"]) == (LICENCE, "original/ride/horse.prefab")
    # The material came from another package, whose source nobody wrote down.
    assert (code, taken["status"], taken["withoutSource"], taken["restrictions"]) == (1, "incomplete", 1, ["not for resale"])
    assert taken["lacking"] == [dict(file=rows["skin.json"]["file"], missing=["method", "creator", "license", "licenseReference"])]
    assert run(capsys, "check-glb", "--source", target)[0] == 0  # the model still finds its picture

    code, checked, _ = run(capsys, "check-sources", "--project", tmp_path / "Project")
    assert (code, checked["counts"]) == (1, dict(incomplete=1, changed=0, absent=0))
    rows["skin.json"]["provenance"] = dict(LICENCE, method="ai")
    (target / "asset-sources.json").write_text(json.dumps(record), encoding="utf-8")
    assert run(capsys, "check-sources", "--project", tmp_path / "Project")[1]["incomplete"][0]["missing"] == ["tool", "model"]
    rows["skin.json"]["provenance"] = LICENCE
    (target / "asset-sources.json").write_text(json.dumps(record), encoding="utf-8")
    (target / rows["Ride.json"]["file"]).write_text("changed")
    code, checked, _ = run(capsys, "check-sources", "--project", tmp_path / "Project")
    assert (code, checked["counts"]) == (0, dict(incomplete=0, changed=1, absent=0))

    # A second time: what is there stays, and so does what a person wrote; a changed file is not replaced.
    assert run(capsys, "take-assets", "--index", index, "--assets", "游戏 one/materials/pack/b.ab/skin.json", "--output", target)[1]["copied"] == 0
    again = {row["file"]: row for row in json.loads((target / "asset-sources.json").read_text(encoding="utf-8"))["files"]}
    assert len(again) == 4 and again[rows["skin.json"]["file"]]["provenance"] == LICENCE
    code, _, error = run(capsys, "take-assets", "--index", index, "--assets", "游戏 one/prefabs/pack/a.ab/Ride.json", "--output", target)
    assert (code, error, (target / rows["Ride.json"]["file"]).read_text()) == (2, "ASSET_TAKE_CONFLICT", "changed")


def test_a_missing_reference_is_reported_when_taking(library, tmp_path, capsys):
    source, index, _ = library
    (source / "游戏 one/images/pack/a.ab/皮 肤.png").unlink()
    run(capsys, "index-assets", "--source", source, "--output", index)
    code, taken, _ = run(capsys, "take-assets", "--index", index, "--assets", "游戏 one/models/pack/a.ab/mount_ma_01.glb", "--output", tmp_path / "t")
    assert (code, taken["missingFileCount"], taken["missingFiles"][0]["missing"]) == (1, 2, "游戏 one/images/pack/a.ab/皮 肤.png")


def test_other_files_are_not_mixed_with_taken_ones(library, tmp_path, capsys):
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine/notes.txt").write_text("x")
    assert run(capsys, "take-assets", "--index", library[1], "--assets", "loose.PNG", "--output", tmp_path / "mine")[2] == "ASSET_TAKE_OUTPUT"
    assert run(capsys, "check-sources", "--project", tmp_path / "mine")[2] == "ASSET_SOURCES_NONE"
    assert run(capsys, "take-assets", "--index", library[1], "--assets", "99999", "--output", tmp_path / "t")[2] == "ASSET_UNKNOWN"


def test_a_release_build_is_refused_while_a_source_is_unknown(library, tmp_path, capsys, monkeypatch):
    from grea.development.release import build as release
    from grea.features.build import release as commands

    project, started = tmp_path / "Project", []
    monkeypatch.setattr(commands, "_editor", lambda args: "editor")
    monkeypatch.setattr(release, "build", lambda *args, **options: started.append(options["development"]) or {})

    def build(*more):
        capsys.readouterr()
        code = route(["build", "release-build", "--project", str(project), "--platform", "web", "--output", str(tmp_path / "b"), *more])
        return code, (json.loads(capsys.readouterr().out).get("error") or {}).get("code")

    run(capsys, "take-assets", "--index", library[1], "--assets", "loose.PNG", "--output", project / "Assets/Taken")
    assert (build(), started) == ((3, "RELEASE_ASSET_SOURCES"), [])
    assert (build("--development")[0], started) == (0, [True])
    record = project / "Assets/Taken/asset-sources.json"
    document = json.loads(record.read_text())
    document["files"][0]["provenance"] = LICENCE
    record.write_text(json.dumps(document))
    assert (build()[0], started) == (0, [True, False])


def test_without_a_renderer_pictures_are_still_shown(library, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(preview, "renderer", lambda given=None: None)
    code, shown, _ = run(capsys, "preview-assets", "--index", library[1], "--assets", "游戏 one/images/pack/a.ab/皮 肤.png", "--assets", "游戏 one/models/pack/a.ab/mount_ma_01.glb",
                         "--assets", "游戏 one/materials/pack/b.ab/skin.json", "--assets", "loose.PNG", "--output", tmp_path / "p")
    assert (code, shown["status"], shown["rendererMissing"], shown["notShown"]) == (1, "partial", True, 2)
    assert "Blender was not found" in shown["assets"][1]["notShown"][0]["reason"] and "UnidentifiedImageError" in shown["assets"][3]["notShown"][0]["reason"]
    assert [len(asset["pictures"]) for asset in shown["assets"]] == [1, 0, 1, 0]
    assert Image.open(shown["assets"][0]["pictures"][0]["file"]).getpixel((0, 0)) == (200, 30, 30, 255) and os.path.isfile(shown["sheet"])


@pytest.mark.parametrize("colour, reason", [((9, 9, 9, 255), None), ((0, 0, 0, 0), "The picture is empty: nothing of it is visible"), (None, "Blender ended before it drew this model")])
def test_what_the_renderer_leaves_behind_is_looked_at(library, tmp_path, capsys, monkeypatch, colour, reason):
    def renders(command, **options):
        jobs = json.loads(open(command[-1], encoding="utf-8").read())
        lines = []
        for job in jobs if colour else ():
            for picture in job["pictures"]:
                Image.new("RGBA", (4, 4), colour).save(picture)
            lines.append("GREA " + json.dumps(dict(number=job["number"], reason=None, farAway=[])))
        return subprocess.CompletedProcess(command, 0, "\n".join(lines).encode())

    monkeypatch.setattr(preview, "renderer", lambda given=None: "blender")
    monkeypatch.setattr(preview.subprocess, "run", renders)
    code, shown, _ = run(capsys, "preview-assets", "--index", library[1], "--assets", "游戏 one/prefabs/pack/a.ab/Ride.json", "--assets", "游戏 one/animations/walk.glb", "--output", tmp_path / "p")
    if reason:
        assert (code, [asset["notShown"][0]["reason"] for asset in shown["assets"]]) == (1, [reason] * 2)
    else:
        assert (code, [len(asset["pictures"]) for asset in shown["assets"]], shown["assets"][1]["pictures"][0]["clip"]) == (0, [2, 3], "Walk_Slow")


@pytest.mark.skipif(not shutil.which("blender"), reason="Blender is not installed")
def test_blender_draws_models_and_leaves_far_parts_out(tmp_path, capsys):
    from grea.recovery.scene3d import build_glb as glb

    source = tmp_path / "模型 s"
    source.mkdir()
    shape = dict(uvs=[[0, 0], [1, 0], [0, 1]], indices=[0, 1, 2], primitives=[(0, 3, None)])
    parts = [dict(shape, name=name, positions=[[0, y, 0], [1, y, 0], [0, y + 1, 0]]) for name, y in (("near", 0), ("parked", -1000))]
    (source / "two.glb").write_bytes(glb(dict(name="two", nodes=[], roots=[], meshes=parts, materials=[], animations=[])))
    (source / "walk.glb").write_bytes(model(clip="Walk"))
    (source / "bad.glb").write_bytes(model()[:-30])
    run(capsys, "index-assets", "--source", source, "--output", tmp_path / "i")
    code, shown, _ = run(capsys, "preview-assets", "--index", tmp_path / "i", "--renderer", shutil.which("blender"), *(part for name in ("two", "walk", "bad") for part in ("--assets", name + ".glb")),
                         "--output", tmp_path / "p")
    two, walk, bad = shown["assets"]
    assert (code, [len(asset["pictures"]) for asset in shown["assets"]], bool(bad["notShown"])) == (1, [2, 3, 0], True)
    assert two["farAway"] == ["parked_node"] and "farAway" not in walk
    left, top, right, bottom = Image.open(two["pictures"][0]["file"]).getchannel("A").getbbox()
    assert max(right - left, bottom - top) > 300  # of 384


def test_the_same_through_mcp(library, tmp_path, monkeypatch):
    source, index, _ = library
    monkeypatch.setattr(preview, "renderer", lambda given=None: None)
    built = dispatch("index_assets", dict(source=str(source), output=str(index)))
    found = dispatch("search_assets", dict(index=str(index), words="马", kinds=["model"], textured=True))
    number = str(found["result"]["results"][0]["id"])
    one = dispatch("search_assets", dict(index=str(index), asset=number))
    shown = dispatch("preview_assets", dict(index=str(index), assets=[number], output=str(tmp_path / "p")))
    taken = dispatch("take_assets", dict(index=str(index), assets=[number], output=str(tmp_path / "t")))
    assert [answer["status"] for answer in (built, found, one, shown, taken)] == ["ok", "ok", "ok", "partial", "partial"]
    assert (one["result"]["name"], shown["result"]["rendererMissing"], taken["result"]["files"]) == ("mount_ma_01", True, 3)
    assert dispatch("search_assets", dict(index=str(tmp_path / "none")))["status"] == "error"


def test_the_example_of_the_guide_is_a_valid_configuration():
    Draft202012Validator(CONFIG_DOCUMENT).validate(CONFIG)
