"""Binary skeletons of Spine 3.6 to 4.2 as JSON, their atlases and the picture of the setup pose, on files made here."""
import copy
import json
import random

import pytest
from PIL import Image

from grea.commands.interface import route
from grea.recovery.assets.spine_format import atlas, binary, binary38, json38, picture
from grea.recovery.assets.spine_format.binary38 import SpineFormatError
from tests.features.asset import spine38_builder, spine38_sample
from tests.features.asset.spine_binary_builder import build, document

VERSIONS = ("3.6", "4.1", "4.2")


@pytest.mark.parametrize("version", VERSIONS)
def test_every_part_of_a_skeleton_is_read(version):
    made = document(version)
    assert binary.read(build(made)) == made


@pytest.mark.parametrize("version", VERSIONS)
def test_a_skeleton_without_nonessential_data(version):
    made = document(version)
    raw = build(made)
    # Only the flag is cleared, so the bytes that follow no longer fit: the reader has to notice.
    fps = b"\x01\x41\xf0\x00\x00"
    assert raw.count(fps) == 1
    with pytest.raises(SpineFormatError):
        binary.read(raw.replace(fps, b"\x00\x41\xf0\x00\x00"))


def test_3_8_gives_the_same_as_the_reader_for_conversion():
    raw = spine38_builder.build(spine38_sample.sample())

    def close(one, other):
        if isinstance(one, dict):
            return one.keys() == other.keys() and all(close(value, other[key]) for key, value in one.items())
        if isinstance(one, (list, tuple)):
            return len(one) == len(other) and all(map(close, one, other))
        return one == pytest.approx(other, rel=1e-6, abs=1e-6) if isinstance(one, float) or isinstance(other, float) else one == other

    direct, through_json = binary38.read_skeleton(raw), json38.read_skeleton(binary.read(raw))
    for bone in through_json["bones"]:  # JSON leaves the usual colour out
        bone["color"] = bone["color"] or 0x9B9B9BFF
    for event in through_json["events"]:  # and has no difference between no text and an empty one
        event["string"] = event["string"] or None
    for animation in through_json["animations"]:
        for frame in animation["events"]:
            frame["string"] = frame["string"] or None
    assert close(direct, through_json)


@pytest.mark.parametrize("version", VERSIONS)
def test_damaged_files_are_refused_and_never_half_read(version):
    raw = build(document(version))
    for data in (raw + b"\0", raw[:-1], raw[:len(raw) // 2], raw[:30]):
        with pytest.raises(SpineFormatError):
            binary.read(data)
    chance = random.Random(3)
    for _ in range(300):
        place = chance.randrange(24, len(raw))
        broken = raw[:place] + bytes([raw[place] ^ 1 << chance.randrange(8)]) + raw[place + 1:]
        try:
            binary.read(broken)
        except SpineFormatError:
            pass  # any other error would end the export of a whole directory


@pytest.mark.parametrize("head", [b"", b"\x04abc\x083.7.94\0", b"\x04abc\x085.0.01\0", b"PK\3\4"])
def test_other_versions_are_named(head):
    with pytest.raises(SpineFormatError, match="are not supported; known are 3.6, 3.8, 4.1, 4.2"):
        binary.read(head + bytes(50))


def test_numbers_are_the_shortest_that_give_the_same_value():
    assert [binary.shortest(value) for value in (0.10000000149011612, 1.0, -0.0, 14.142135620117188, 1e-9)] == [0.1, 1, 0, 14.142136, 1e-9]
    assert binary.seconds(document("4.2")["animations"]["move"]) == 1.5


OLD = """
sheet.png
size: 64,32
format: RGBA8888
filter: Linear,Linear
repeat: none
body
  rotate: false
  xy: 0, 0
  size: 16, 8
  orig: 20, 12
  offset: 3, 1
  index: -1
turn/ed
  rotate: true
  xy: 20, 0
  size: 16, 8
  orig: 16, 8
  offset: 0, 0
  index: 2
"""
NEW = "sheet.png\nsize:64,32\nfilter:Linear,Linear\npma:true\nbody\nbounds:0,0,16,8\noffsets:3,1,20,12\nturn/ed\nindex:2\nbounds:20,0,16,8\nrotate:90\n\nzweite.png\nsize:8,8\nhalf\nbounds:0,0,8,8\nrotate:180\n"


def marked(size=(16, 8)):
    """A part whose top left corner is red."""
    image = Image.new("RGBA", size, (0, 0, 255, 255))
    image.paste((255, 0, 0, 255), (0, 0, 4, 4))
    return image


def sheet():
    page = Image.new("RGBA", (64, 32))
    page.paste(marked(), (0, 0))
    page.paste(marked().transpose(Image.ROTATE_90), (20, 0))
    return page


def test_both_forms_of_the_atlas_say_the_same():
    old, new = atlas.read(OLD), atlas.read("\ufeff" + NEW)
    assert old[0]["regions"] == new[0]["regions"] and [page["name"] for page in new] == ["sheet.png", "zweite.png"]
    body, turned = old[0]["regions"]
    assert turned == dict(name="turn/ed", index=2, position=[20, 0], size=[16, 8], original=[16, 8], offset=[0, 0], turned=90)
    whole = atlas.cut(sheet(), body, [64, 32])
    # Three pixels of border on the left, one at the bottom, three on top.
    assert (whole.size, whole.getpixel((2, 5)), whole.getpixel((3, 3)), whole.getpixel((19, 10))) == ((20, 12), (0, 0, 0, 0), (255, 0, 0, 255), (0, 0, 0, 0))
    assert atlas.cut(sheet(), turned, [64, 32]).tobytes() == marked().tobytes()
    small = sheet().resize((32, 16), Image.NEAREST)
    assert atlas.cut(small, turned, [64, 32]).size == (16, 8)


@pytest.mark.parametrize("text", ["", "size: 1,2\n", "a.png\nsize: x\n", "a.png\npart\nrotate: false\n", "a.png\npart\nbounds: 1,2,3\n"])
def test_a_damaged_atlas_is_refused(text):
    with pytest.raises(SpineFormatError):
        atlas.read(text)


def test_a_part_outside_of_its_page_is_refused():
    region = dict(atlas.read(OLD)[0]["regions"][0], position=[60, 0])
    with pytest.raises(SpineFormatError, match="outside"):
        atlas.cut(sheet(), region, [64, 32])


def figure():
    """A square on a turned bone, a mesh hanging on two bones, and the same mesh linked from a skin."""
    mesh = dict(type="mesh", uvs=[0, 0, 1, 0, 1, 1, 0, 1], triangles=[0, 1, 2, 2, 3, 0], hull=4,
                vertices=[1, 0, 100, 40, 1, 1, 0, 140, 40, 1, 2, 0, 140, 0, 0.5, 2, 0, 0, 0.5, 1, 0, 100, 0, 1])
    return dict(bones=[dict(name="root"), dict(name="up", parent="root", rotation=90), dict(name="far", parent="root", x=140)],
                slots=[dict(name="a", bone="up", attachment="a"), dict(name="b", bone="root", attachment="b"), dict(name="c", bone="root")],
                skins=[dict(name="default", attachments=dict(a=dict(a=dict(width=40, height=40)), b=dict(b=mesh, m=mesh))), dict(name="x", attachments=dict(b=dict(b=dict(type="linkedmesh", parent="m", path="linked"))))])


def test_the_picture_shows_the_parts_where_the_bones_hold_them():
    parts = dict(a=marked((40, 40)), linked=Image.new("RGBA", (4, 4), (0, 255, 0, 255)))
    parts["a"].paste((255, 0, 0, 255), (0, 0, 20, 20))
    image, missing = picture.draw(figure(), parts.get, side=328)  # two pixels for one unit
    assert (image.size, missing) == ((328, 128), [])
    # The square is turned a quarter to the left: its red corner goes from the top left to the bottom left.
    assert [image.getpixel(place)[:3] for place in ((20, 100), (20, 70), (70, 100))] == [(255, 0, 0), (0, 0, 255), (0, 0, 255)]
    assert image.getpixel((280, 60)) == (0, 255, 0, 255) and image.getpixel((160, 60)) == (0, 0, 0, 0)
    image, missing = picture.draw(figure(), {}.get)
    assert (image, missing) == (None, ["a", "linked"])


def test_what_a_bone_takes_from_its_parent():
    def tip(mode, version="inherit"):
        return [round(value, 3) for value in picture.world([dict(name="p", rotation=90, scaleX=2, scaleY=3), {"name": "c", "parent": "p", "x": 1, version: mode}])["c"]]

    assert tip("normal") == [0, -3, 2, 0, 0, 2]
    assert tip("onlyTranslation", "transform") == [1, 0, 0, 1, 0, 2]
    assert tip("noScale") == [0, -1, 1, 0, 0, 2]
    assert tip("noRotationOrReflection") == [2, 0, 0, 3, 0, 2]


def skeleton_files(folder, version="4.2", stem="hero"):
    folder.mkdir(parents=True, exist_ok=True)
    made = document(version)
    (folder / f"{stem}.skel").write_bytes(build(made))
    names = ["sheet/body", "平", "sheet/arm"]
    (folder / f"{stem}.atlas").write_text("page 1.png\nsize:64,32\n" + "".join(f"{name}\nbounds:{number * 16},0,16,8\n" for number, name in enumerate(names)), encoding="utf-8")
    Image.new("RGBA", (64, 32), (200, 100, 50, 255)).save(folder / "page 1.png")
    return made


def export(capsys, source, output, *more):
    capsys.readouterr()
    code = route(["asset", "export-spine", "--source", str(source), "--output", str(output), *more])
    answer = json.loads(capsys.readouterr().out)
    return code, answer["result"], (answer.get("error") or {}).get("code")


def test_a_directory_is_exported(tmp_path, capsys):
    source, out = tmp_path / "骨架 s", tmp_path / "out"
    made = skeleton_files(source / "一", stem="英雄")
    skeleton_files(source / "二", "3.6")
    (source / "二/hero.skel").rename(source / "二/hero.skel.bytes")
    (source / "二/hero.atlas").rename(source / "二/hero.atlas.txt")
    (source / "other.json").write_text('{"skeleton": 1}')
    code, result, _ = export(capsys, source, out)
    report = json.loads((out / "spine-export.json").read_text(encoding="utf-8"))
    assert (code, result["status"], result["versions"]) == (0, "ok", {"4.2": 1, "3.6": 1}), report["files"]
    assert result["counts"] == dict(skeletons=2, exported=2, failed=0, withProblems=0, animations=4, parts=6, previews=2, nothingInSetupPose=0)
    assert json.loads((out / "一/英雄.json").read_text(encoding="utf-8")) == made
    assert Image.open(out / "一/英雄.parts/sheet/body.png").size == (16, 8) and (out / "一/英雄.parts/平.png").is_file()
    assert Image.open(out / "一/英雄.preview.png").getbbox()
    code, result, _ = export(capsys, out / "一/英雄.json", tmp_path / "again", "--no-parts", "--no-preview")
    assert (code, result["counts"]["exported"], sorted(path.name for path in (tmp_path / "again").iterdir())) == (0, 1, ["spine-export.json", "英雄.json"])


def test_what_is_missing_or_damaged_is_reported_and_the_rest_exported(tmp_path, capsys):
    source = tmp_path / "s"
    for name in ("good", "noatlas", "nopage", "nopart", "cut"):
        skeleton_files(source / name, stem=name)
    (source / "noatlas/noatlas.atlas").unlink()
    (source / "nopage/nopage.atlas").write_text("gone.png\nsize:1,1\nsheet/body\nbounds:0,0,1,1\n")
    (source / "nopart/nopart.atlas").write_text("page 1.png\nsize:64,32\nsheet/body\nbounds:0,0,16,8\n")
    raw = (source / "cut/cut.skel").read_bytes()
    (source / "cut/cut.skel").write_bytes(raw[:-3])
    code, result, _ = export(capsys, source, tmp_path / "out")
    assert (code, result["status"]) == (1, "partial")
    assert (result["counts"]["exported"], result["counts"]["failed"], result["counts"]["withProblems"]) == (4, 1, 3)
    assert (result["failed"][0]["path"], "SpineFormatError" in result["failed"][0]["failed"]) == ("cut/cut.skel", True)
    reasons = {row["path"].split("/")[0]: row["problems"] for row in result["incomplete"]}
    assert reasons["noatlas"] == [dict(part="noatlas.atlas", reason="the atlas is not in the source")]
    assert reasons["nopage"][0]["reason"] == "the picture of the page is not in the source"
    assert reasons["nopart"] == [dict(part="sheet/arm", reason="the setup pose uses a part the atlas does not have")]
    assert not (tmp_path / "out/cut/cut.json").exists() and (tmp_path / "out/noatlas/noatlas.json").is_file()


def test_names_that_meet_and_names_a_system_forbids(tmp_path, capsys):
    source = tmp_path / "s"
    made = skeleton_files(source)
    (source / "hero.json").write_text(json.dumps(made), encoding="utf-8")
    (source / "hero.atlas").write_text("page 1.png\nsize:64,32\nsheet/body\nbounds:0,0,16,8\nsheet/BODY\nbounds:0,0,8,8\nsheet/arm\nbounds:0,0,8,8\n../a*b?\nbounds:0,0,8,8\n", encoding="utf-8")
    code, result, _ = export(capsys, source, tmp_path / "out")
    names = sorted(path.relative_to(tmp_path / "out").as_posix() for path in (tmp_path / "out").rglob("*") if path.is_file())
    assert (code, result["counts"]["skeletons"]) == (0, 2) and len([name for name in names if name.endswith(".json")]) == 3
    assert {"hero.json", "hero.parts/sheet/body.png", "hero.parts/sheet/BODY-2.png", "hero.parts/a_b_.png"} <= set(names)


def test_a_source_without_a_skeleton_is_refused(tmp_path, capsys):
    (tmp_path / "s").mkdir()
    (tmp_path / "s/a.json").write_text("{}")
    assert export(capsys, tmp_path / "s", tmp_path / "out")[::2] == (3, "SPINE_SOURCE")
    assert export(capsys, tmp_path / "gone", tmp_path / "out")[::2] == (3, "SPINE_SOURCE")


def test_a_skeleton_that_shows_nothing_at_first_is_no_mistake(tmp_path, capsys):
    made = skeleton_files(tmp_path / "s")
    made = copy.deepcopy(made)
    for slot in made["slots"]:
        slot.pop("attachment", None)
    (tmp_path / "s/hero.skel").write_bytes(build(made))
    code, result, _ = export(capsys, tmp_path / "s", tmp_path / "out")
    assert (code, result["counts"]["previews"], result["counts"]["nothingInSetupPose"]) == (0, 0, 1)
