"""The art inventory and the fingerprint library of a small drawn project."""

import io
import json
import struct
import wave

import pytest
from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.art import INVENTORY_DOCUMENT, LIBRARY_DOCUMENT
from grea.features.art import inventory as art, library
from grea.kernel import image_fingerprint as marks, unity_prefab_refs
from grea.kernel.unity_version import PROJECT_VERSION_TEXT

from .samples import draw, guid, prefab, put

UI = "Assets/Game/Prefabs"


def cli(capsys, *args):
    code = route([str(arg) for arg in args])
    receipt = json.loads(capsys.readouterr().out)
    return receipt["result"], code, receipt


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Game"
    (root / "ProjectSettings").mkdir(parents=True)
    (root / "ProjectSettings/ProjectVersion.txt").write_text(PROJECT_VERSION_TEXT)
    sprite = "TextureImporter:\n  spriteBorder: {x: 8, y: 8, z: 8, w: 8}\n"
    button, shop, coin = "Assets/Game/Images/button.png", "Assets/Game/Images/Shop/sign.png", "Assets/Game/Images/coin.png"
    put(root, button, draw("button", (120, 48)), sprite)
    put(root, shop, draw("sign"))
    put(root, "Assets/Game/Images/Shop/sign_copy.png", draw("sign"))
    put(root, coin, draw("coin", (40, 40)))
    put(root, "Assets/Game/Images/Bag/unused.png", draw("unused"))
    put(root, "Assets/Game/Images/named_only.png", draw("named"))
    put(root, "Assets/Game/Images/blank.png", draw("blank").resize((1, 1)))
    put(root, "Assets/Game/Images/frame.png", draw("frame", (60, 60)))
    for number in range(6):
        put(root, f"Assets/Game/Icons/icon_{number}.png", draw(f"icon {number}", (48, 48)))
    for name in ("Shop", "Bag", "Mail", "Rank", "Guild", "Arena"):
        put(root, f"{UI}/{name}/{name}View.prefab", prefab(button, size=(160, 64), sliced=True))
    put(root, f"{UI}/Shop/ShopItem.prefab", prefab(shop, coin))
    put(root, f"{UI}/Bag/BagItem.prefab", prefab(coin))
    put(root, f"{UI}/Bag/BagFrame.prefab", prefab("Assets/Game/Images/frame.png", sliced=True))
    # A material stands between this effect and its picture.
    put(root, "Assets/Game/Images/spark.png", draw("spark"))
    put(root, "Assets/Game/Effects/spark.mat", f"%YAML 1.1\nMaterial:\n    m_Texture: {{fileID: 2800000, guid: {guid('Assets/Game/Images/spark.png')}, type: 3}}\n")
    put(root, "Assets/Game/Effects/Spark.prefab",
        f"%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Spark\n--- !u!198 &2\nParticleSystem:\n  guid: {guid('Assets/Game/Effects/spark.mat')}\n")
    put(root, "Assets/Game/Code/Names.cs", 'class Names { string a = "named_only"; }')
    sound = io.BytesIO()
    with wave.open(sound, "wb") as out:
        out.setnchannels(1), out.setsampwidth(2), out.setframerate(8000), out.writeframes(b"\0\0" * 4000)
    put(root, "Assets/Game/Audio/beep.wav", sound.getvalue())
    put(root, "Assets/Game/Audio/beep_copy.wav", sound.getvalue())
    return root


def by_path(document):
    return {file["path"]: item for item in document["items"] for file in item["files"]}


def test_each_content_is_listed_once_with_its_use_and_batch(project):
    before = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}
    document = art.inventory(project)
    Draft202012Validator(INVENTORY_DOCUMENT).validate(document)
    assert {path: path.read_bytes() for path in project.rglob("*") if path.is_file()} == before
    rows = by_path(document)
    button = rows["Assets/Game/Images/button.png"]
    assert (button["batch"], button["picture"]["border"], button["picture"]["sliced"]) == ("shared", [8, 8, 8, 8], True)
    assert button["picture"]["displaySizes"] == [[160, 64]] and button["use"]["prefabs"] == 6
    assert (button["picture"]["width"], button["picture"]["height"], button["picture"]["alpha"]) == (120, 48, True)
    sign = rows["Assets/Game/Images/Shop/sign.png"]
    assert sign is rows["Assets/Game/Images/Shop/sign_copy.png"] and len(sign["files"]) == 2
    assert sign["batch"] == "feature:Shop" and "review" not in sign
    assert rows["Assets/Game/Images/coin.png"]["batch"] == "semi-shared"
    assert rows["Assets/Game/Icons/icon_3.png"]["batch"] == "set:Assets/Game/Icons 48x48"
    assert "九宫格" in rows["Assets/Game/Images/frame.png"]["review"][0]
    assert document["missing"]["placeholders"] == ["Assets/Game/Images/blank.png"]
    assert len(document["items"]) == len({item["id"] for item in document["items"]})
    assert sum(row["items"] for row in document["batches"]) == len(document["items"])
    assert [row["kind"] for row in document["batches"]][:2] == ["shared", "semi-shared"]


def test_the_stretched_size_of_a_picture_is_read_from_its_import_settings(project):
    put(project, "Assets/Game/Images/page.png", draw("page", (150, 60)), "TextureImporter:\n  nPOTScale: 1\n")
    put(project, "Assets/Game/Images/square.png", draw("square", (64, 64)), "TextureImporter:\n  nPOTScale: 1\n")
    rows = by_path(art.inventory(project))
    assert rows["Assets/Game/Images/page.png"]["picture"]["builtSizes"] == [[128, 64]]
    assert "builtSizes" not in rows["Assets/Game/Images/square.png"]["picture"] and "builtSizes" not in rows["Assets/Game/Images/coin.png"]["picture"]
    assert [art.stretched(794, 664, mode) for mode in (1, 2, 3)] == [(1024, 512), (1024, 1024), (512, 512)]


def test_a_picture_loaded_by_name_gets_clues_and_no_use(project):
    rows = by_path(art.inventory(project))
    unused, named = rows["Assets/Game/Images/Bag/unused.png"], rows["Assets/Game/Images/named_only.png"]
    assert (unused["batch"], unused["hints"], unused["use"]["prefabs"]) == ("hint:Bag", {"feature": "Bag", "named": False}, 0)
    assert (named["batch"], named["hints"]) == ("unplaced", {"named": True})


def test_use_is_followed_through_materials_and_effects_are_listed(project):
    rows = by_path(art.inventory(project))
    spark = rows["Assets/Game/Images/spark.png"]
    assert spark["use"]["examples"] == ["Assets/Game/Effects/Spark.prefab"] and spark["use"]["assets"] == 1
    assert rows["Assets/Game/Effects/Spark.prefab"]["effect"] == {"particleSystems": 1}


def test_sounds_and_fonts(project):
    put(project, "Assets/Game/Fonts/bad.ttf", b"not a font")
    document = art.inventory(project)
    rows = by_path(document)
    beep = rows["Assets/Game/Audio/beep.wav"]
    assert beep["audio"] == {"seconds": 0.5} and len(beep["files"]) == 2 and beep["batch"] == "audio"
    assert rows["Assets/Game/Fonts/bad.ttf"]["font"] == {"name": None}
    assert {row["kind"]: (row["files"], row["items"]) for row in document["counts"]}["audio"] == (2, 1)


def test_mp3_and_ogg_lengths(tmp_path):
    frame = b"\xff\xfb\x90\x00" + bytes(413)  # MPEG 1 layer III, 128 kbit/s, 44100 Hz
    (tmp_path / "a.mp3").write_bytes(b"ID3\x04\0\0\0\0\0\x05" + bytes(5) + frame * 100)
    assert art.seconds(tmp_path / "a.mp3") == pytest.approx(2.61, abs=0.02)
    head = frame[:36] + b"Xing" + struct.pack(">II", 1, 441) + frame[48:]
    (tmp_path / "b.mp3").write_bytes(head + frame)
    assert art.seconds(tmp_path / "b.mp3") == 11.52
    page = lambda samples, body: b"OggS\0\0" + struct.pack("<q", samples) + bytes(12) + body
    (tmp_path / "c.ogg").write_bytes(page(0, b"\x01vorbis" + struct.pack("<IBI", 0, 2, 22050)) + page(44100, b"data"))
    assert art.seconds(tmp_path / "c.ogg") == 2.0
    (tmp_path / "d.mp3").write_bytes(b"nothing here")
    assert art.seconds(tmp_path / "d.mp3") is None


def test_spine_names_and_pages(project):
    skeleton = dict(skeleton=dict(spine="3.8.99", hash="x", width=1, height=1), bones=[dict(name="root")], slots=[dict(name="body", bone="root", attachment="body")],
                    skins=[dict(name="default", attachments=dict(body=dict(body=dict(width=32, height=32))))], events=dict(hit={}),
                    animations=dict(idle={}, attack=dict(events=[dict(time=0.1, name="hit")])))
    atlas = "\nhero.png\nsize: 64,64\nformat: RGBA8888\nfilter: Linear,Linear\nrepeat: none\nbody\n  rotate: false\n  xy: 0, 0\n  size: 32, 32\n  orig: 32, 32\n  offset: 0, 0\n  index: -1\n"
    put(project, "Assets/Game/Spine/hero.json", json.dumps(skeleton))
    put(project, "Assets/Game/Spine/hero.atlas.txt", atlas)
    put(project, "Assets/Game/Spine/hero.png", draw("hero", (64, 64)))
    put(project, "Assets/Game/Spine/lost.skel.bytes", b"\x08hash\x074.1.20" + bytes(30))
    put(project, "Assets/Game/Spine/lost.atlas.txt", atlas.replace("hero", "lost"))
    rows = by_path(art.inventory(project))
    hero = rows["Assets/Game/Spine/hero.json"]
    assert hero["spine"] == dict(version="3.8.99", bones=1, slots=1, skins=["default"], animations=["idle", "attack"], events=["hit"], regions=1, pages=["hero.png"])
    assert hero is rows["Assets/Game/Spine/hero.atlas.txt"] and rows["Assets/Game/Spine/hero.png"]["batch"] == "spine"
    lost = rows["Assets/Game/Spine/lost.skel.bytes"]
    assert lost["spine"]["version"] == "4.1.20" and "animations" not in lost["spine"] and "lost.png" in lost["review"][0]


def test_counts_are_compared_with_the_package_analysis(project, tmp_path):
    scale = [dict(id="image", count=200, method="paths"), dict(id="audio", count=1, method="paths"), dict(id="spine", count=None, method="—")]
    (tmp_path / "analysis.json").write_text(json.dumps(dict(contract="grea-analysis/1", scale=scale)), encoding="utf-8")
    document = art.inventory(project, tmp_path / "analysis.json")
    counts = {row["kind"]: row.get("package") for row in document["counts"]}
    assert counts["image"] == dict(count=200, method="paths") and counts["font"] is None
    assert [row["message"] for row in document["followUps"] if row["code"] == "ART_PACKAGE_HAS_MORE"] == [
        f"图片与纹理：原包有 200，工程里只有 {sum(item['kind'] == 'image' for item in document['items'])}。缺的部分没有进清单，先确认是没有转换还是不需要。"]


def test_unreadable_pictures_and_binary_prefabs_make_the_list_partial(project, capsys, tmp_path):
    put(project, "Assets/Game/Images/broken.png", b"\x89PNG broken")
    put(project, f"{UI}/Mail/Binary.prefab", b"\0\0\0\x01binary")
    result, code, _ = cli(capsys, "art", "inventory", "--project", project, "--output", tmp_path / "list")
    assert (code, result["status"]) == (1, "partial")
    document = json.loads((tmp_path / "list/inventory.json").read_text(encoding="utf-8"))
    assert [row["path"] for row in document["unread"]] == ["Assets/Game/Images/broken.png"]
    assert {"ART_BINARY_ASSETS", "ART_PICTURES_UNREAD"} <= {row["code"] for row in document["followUps"]}
    page = (tmp_path / "list/index.html").read_text(encoding="utf-8")
    assert "button.png" in page and "http" not in page
    assert len(list((tmp_path / "list/thumbs").iterdir())) == sum(item["kind"] == "image" for item in document["items"])


def test_library_keeps_hashes_and_likenesses_and_refuses_changed_originals(project, capsys, tmp_path):
    assert cli(capsys, "art", "inventory", "--project", project, "--output", tmp_path / "list")[1] == 0
    result, code, _ = cli(capsys, "art", "library", "--inventory", tmp_path / "list/inventory.json", "--output", tmp_path / "library")
    assert code == 0 and sorted(path.name for path in (tmp_path / "library").iterdir()) == ["art-library.json", "art-library.xz"]
    Draft202012Validator(LIBRARY_DOCUMENT).validate(json.loads((tmp_path / "library/art-library.json").read_text(encoding="utf-8")))
    opened = library.Library(tmp_path / "library")
    mark = marks.take(draw("sign"))
    (score, ident), = opened.index.best(mark)
    assert score == 1 and opened.pixels[mark.pixels] == ident
    assert [file["path"] for file in opened.originals[ident]["files"]] == ["Assets/Game/Images/Shop/sign.png", "Assets/Game/Images/Shop/sign_copy.png"]
    assert not any(row["kind"] == "effect" for row in opened.originals.values())
    (tmp_path / "library/art-library.xz").write_bytes(b"other")
    with pytest.raises(ValueError, match="ART_LIBRARY_PICTURES"):
        library.Library(tmp_path / "library")
    put(project, "Assets/Game/Images/coin.png", draw("new coin", (40, 40)))
    _, code, receipt = cli(capsys, "art", "library", "--inventory", tmp_path / "list", "--output", tmp_path / "late")
    assert code == 3 and receipt["error"]["code"] == "ART_ORIGINALS_CHANGED" and not (tmp_path / "late").exists()


def test_a_folder_that_is_no_project_is_refused(tmp_path, capsys):
    (tmp_path / "empty").mkdir()
    _, code, receipt = cli(capsys, "art", "inventory", "--project", tmp_path / "empty", "--output", tmp_path / "list")
    assert code == 3 and receipt["error"]["code"] == "ART_PROJECT" and not (tmp_path / "list").exists()


def test_picture_uses_give_the_shown_size_only_where_it_is_fixed():
    text = prefab("Assets/a.png", "Assets/b.png", size=(10, 20), sliced=True).replace("m_AnchorMax: {x: 0.5, y: 0.5}", "m_AnchorMax: {x: 1, y: 0.5}", 1)
    assert unity_prefab_refs.picture_uses(text) == [(guid("Assets/a.png"), None, True), (guid("Assets/b.png"), (10.0, 20.0), True)]
