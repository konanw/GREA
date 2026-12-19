"""The release gate without a Unity Editor: pictures drawn here, really compressed and decoded, behind a stand-in for the
Unity file reader. test_release_art_unity.py runs the same cases on builds made by Unity."""

import json
import struct
from pathlib import Path
from types import SimpleNamespace as Row

import pytest
from PIL import Image

from grea.commands.interface import route
from grea.contracts.art import DECISIONS
from grea.contracts.release import ASSETS, MANIFEST
from grea.development.release import artifact
from grea.features.art import inventory, library
from grea.features.build import release_art
from grea.kernel import image_fingerprint as marks
from grea.kernel.io import encoded, sha, write_json
from grea.recovery.unity import unity_source_formats

from .samples import SCENE, draw, put

pytest.importorskip("UnityPy")
FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/unity-6000.6/fixture.bundle"
ART = {"plain": (96, 96), "astc": (96, 96), "small": (160, 128), "atlas": (80, 80)}
PATHS = {name: f"Assets/Art/{name}.png" for name in ART}


def astc(image):
    """What a device gets: the picture after ASTC 6x6 compression."""
    from UnityPy.enums import TextureFormat
    from UnityPy.export.Texture2DConverter import image_to_texture2d, parse_image_data

    raw, kind = image_to_texture2d(image, TextureFormat.ASTC_RGBA_6x6)
    return parse_image_data(raw, image.width, image.height, kind, (6000, 6, 2, 1), 20).convert("RGBA")


def texture(name, image, **extra):
    return Row(kind="Texture2D", value=Row(m_Name=name, m_Width=image.width, m_Height=image.height, image=image), **extra)


def in_atlas(pictures, name="Pack", missing=False, outside=False):
    """Objects of one atlas: its page, the atlas and a trimmed sprite for every picture. ``missing`` leaves the atlas out."""
    page, data, sprites, left = Image.new("RGBA", (512, 256)), [], [], 2
    for index, (title, image) in enumerate(pictures.items()):
        box = image.getchannel("A").getbbox()
        part = image.crop(box)
        page.paste(part, (left, 2))
        data.append((f"key{index}", Row(texture=Row(path_id=5, read=lambda: Row(m_Width=512, m_Height=256)), textureRect=Row(width=part.width, height=part.height),
                                        textureRectOffset=Row(x=box[0], y=image.height - box[3]))))
        sprites.append((title, f"key{index}", image.size, (left, 2, left + part.width, 2 + part.height)))
        left += part.width + 4
    page = astc(page)
    rows = [Row(kind="Sprite", value=Row(m_Name=title, m_RenderDataKey=key, m_SpriteAtlas=Row(path_id=9), m_Rect=Row(width=size[0], height=size[1]),
                                        image=page.crop(box))) for title, key, size, box in sprites]
    atlas = [texture("sactx-0-" + name, page), Row(kind="SpriteAtlas", value=Row(m_Name=name, m_RenderDataMap=data))]
    return atlas if outside else rows if missing else atlas + rows


class Reader:
    """Stands in for the Unity file reader: opens the objects registered for a file by its content."""

    def __init__(self):
        self.files = {}

    def add(self, objects, name="sharedassets0.assets", externals=()):
        # A complete container header of a format the reader knows; the rest only tells the files apart.
        raw = b"UnityFS\0" + struct.pack(">I", unity_source_formats.READER_BUNDLE_FORMAT) + b"5.x.x\0" + b"6000.0.1f1\0" + f"file {len(self.files)}".encode()
        self.files[raw] = objects, name, externals
        return raw

    def objects(self, raw):
        rows, name, externals = self.files[raw]
        file = Row(name=name, externals=[Row(name=value) for value in externals], objects={})
        return file, [Row(type=Row(name=row.kind), assets_file=file, path_id=index, container=getattr(row, "container", None),
                          read=lambda row=row: self.value(row)) for index, row in enumerate(rows, 1)]

    @staticmethod
    def value(row):
        if isinstance(row.value, Exception):
            raise row.value
        return row.value

    def load(self, source):
        raw = source if isinstance(source, bytes) else Path(source).read_bytes()
        if raw.startswith(b"UnityWebData1.0\0"):
            raw = raw[raw.index(b"UnityFS\0"):]
        file, objects = self.objects(raw)
        env = Row(file=file, objects=objects)
        env.load_file = lambda path: env.objects.extend(self.objects(Path(path).read_bytes())[1])
        return env


@pytest.fixture
def reader(monkeypatch):
    stand_in = Reader()
    monkeypatch.setattr(unity_source_formats, "load", stand_in.load)
    return stand_in


@pytest.fixture
def originals(tmp_path):
    """{name: picture} of the original project, and its library in ``library``."""
    pictures = {name: draw("original " + name, size) for name, size in ART.items()}
    for name, image in pictures.items():
        put(tmp_path / "Original", PATHS[name], image)
    folder = tmp_path / "list"
    folder.mkdir()
    write_json(folder / "inventory.json", inventory.inventory(tmp_path / "Original"))
    (tmp_path / "library").mkdir()
    library.create(folder, tmp_path / "library")
    return pictures


def web_build(folder, data, project, *, streaming=None, remote=None, missing=(), packed=None):
    """A release-build output: the player, its manifest, the input hashes and Unity's list of packed assets."""
    player, table = folder / "player", b""
    (player / "Build").mkdir(parents=True)
    head = 16 + 4 + 12 + len(b"data.unity3d")
    table = struct.pack("<III", head, len(data), len(b"data.unity3d")) + b"data.unity3d"
    (player / "Build/player.data").write_bytes(b"UnityWebData1.0\0" + struct.pack("<I", head) + table + data)
    (player / "Build/player.wasm").write_bytes(b"\0asm code")
    (player / "index.html").write_text("<html></html>")
    for name, raw in (streaming or {}).items():
        (player / "StreamingAssets" / name).parent.mkdir(parents=True, exist_ok=True)
        (player / "StreamingAssets" / name).write_bytes(raw)
    for name, raw in (remote or {}).items():
        (folder / "workspace" / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / "workspace" / name).write_bytes(raw)
    inputs = [dict(path=path, bytes=1, sha256=digest) for path, digest in sorted(project.items())]
    write_json(folder / "inputs.json", dict(schemaVersion=1, files=inputs))
    packed = sorted(project) if packed is None else packed
    write_json(folder / "release-assets.json", dict(contract=ASSETS, files=[dict(file="sharedassets0.assets", overhead=1, assets=[
        dict(path=path, type="Texture2D", bytes=10) for path in packed])], scenes=[dict(asset=path, scenes=[f"Scene 0 ({SCENE})"]) for path in packed]))
    files, digest = artifact.inventory(player), "0" * 64
    size = dict(bytes=1, compressedBytes=1)
    write_json(folder / "release-manifest.json", dict(
        schemaVersion=1, contract=MANIFEST, releaseId="r", createdUtc="now",
        source=dict(commit=None, dirty=None, ignoredInputs=None, inputsSha256=sha(encoded(inputs)), inputFiles=len(inputs)),
        tools=dict(grea="x", unity="x", emscripten=None, host="x", buildScriptsSha256=digest),
        parameters=dict(platform="web", development=False, scenes=[SCENE], contentBuild=None, viewport=None, library="cold"),
        artifact=dict(root="player", contentSha256=artifact.content_sha256(files), normalized=[]),
        sizes=dict(total=size, roles={}, data=[], largest=[]), files=files,
        assets=dict(path="release-assets.json", sha256=sha((folder / "release-assets.json").read_bytes())),
        **({"remote": dict(roots=["ServerData"], missing=list(missing), files=[
            dict(path=name, bytes=len(raw), sha256=sha(raw)) for name, raw in sorted((remote or {}).items())])} if remote or missing else {})))
    return folder


def gate(capsys, tmp_path, build, purpose="release", decisions=None):
    args = ["build", "release-art", "--build", build, "--library", tmp_path / "library", "--purpose", purpose]
    if decisions is not None:
        (tmp_path / "decisions.json").write_text(json.dumps(dict(contract=DECISIONS, **decisions)), encoding="utf-8")
        args += ["--decisions", tmp_path / "decisions.json"]
    code = route([str(arg) for arg in args])
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["result"], receipt
    report = json.loads(Path(receipt["result"]["report"]).read_text(encoding="utf-8"))
    return report, code


def hashes(**pictures):
    """{project path: file hash} as the build's input list has it."""
    from io import BytesIO

    rows = {}
    for name, image in pictures.items():
        stream = BytesIO()
        image.save(stream, "PNG")
        rows[PATHS.get(name, f"Assets/Art/{name}.png")] = sha(stream.getvalue())
    return rows


def forms(pictures):
    """The same pictures as Unity delivers them: uncompressed, compressed, shrunk and in an atlas."""
    return [texture("plain", pictures["plain"]), texture("astc", astc(pictures["astc"])), texture("small", astc(pictures["small"].resize((64, 51), Image.BOX))),
            *in_atlas({"atlas": pictures["atlas"], "other": draw("other sprite", (80, 80))})]


@pytest.mark.parametrize("left", ART)
def test_one_forgotten_original_is_found_in_every_form_and_located(left, reader, originals, tmp_path, capsys):
    new = {name: originals[name] if name == left else draw("new " + name, size) for name, size in ART.items()}
    build = web_build(tmp_path / "build", reader.add(forms(new)), hashes(**new))
    for purpose in ("release", "daily"):
        report, code = gate(capsys, tmp_path, build, purpose)
        assert (code, report["verdict"], len(report["residue"])) == (1, "residue", 1), report
    row, = report["residue"]
    assert row["originalPaths"] == [PATHS[left]] and row["foundBy"] == ["file", "pixels" if left == "plain" else "likeness"]
    assert row["places"][0]["sources"] == [PATHS[left]] and row["places"][0]["scenes"] == [SCENE]
    seen = next(place for place in row["places"] if "picture" in place)
    assert seen["file"] == "Build/player.data/sharedassets0.assets" and seen["name"] == left
    assert seen.get("atlas") == ("Pack" if left == "atlas" else None)
    assert report["problems"][0]["code"] == "ORIGINAL_ART_IN_BUILD" and PATHS[left] in report["problems"][0]["details"][0]
    folder = tmp_path / "build/art/attempt-2"
    assert (folder / seen["thumbnail"]).is_file() and (folder / row["thumbnail"]).is_file() and PATHS[left] in (folder / "index.html").read_text(encoding="utf-8")


def test_of_files_with_one_name_only_the_unchanged_original_is_reported(reader, originals, tmp_path, capsys):
    objects = [texture("plain", astc(originals["plain"])), texture("plain", astc(draw("new plain", (96, 96))))]
    project = {**hashes(plain=originals["plain"]), "Assets/Shop/plain.png": "1" * 64}
    report, code = gate(capsys, tmp_path, web_build(tmp_path / "build", reader.add(objects), project))
    row, = report["residue"]
    assert code == 1 and [place["sources"] for place in row["places"]] == [[PATHS["plain"]]] * 2


def test_the_built_picture_is_found_even_when_the_project_file_was_saved_again(reader, originals, tmp_path, capsys):
    build = web_build(tmp_path / "build", reader.add(forms(originals)), {})
    report, code = gate(capsys, tmp_path, build)
    assert code == 1 and {tuple(row["foundBy"]) for row in report["residue"]} == {("pixels",), ("likeness",)} and len(report["residue"]) == 4


def test_a_fully_replaced_build_passes(reader, originals, tmp_path, capsys):
    new = {name: draw("new " + name, size) for name, size in ART.items()}
    build = web_build(tmp_path / "build", reader.add(forms(new)), hashes(**new), streaming={"note.txt": "说明".encode()})
    report, code = gate(capsys, tmp_path, build)
    assert (code, report["verdict"], report["problems"], report["notChecked"]) == (0, "clean", [], [])
    assert report["checked"]["textures"] == 4 and report["checked"]["sprites"] == 2


def between(original):
    """A repainting of ``original`` that is alike enough to need a person and not enough to be certain."""
    other = draw("another hand", original.size)
    index = marks.Index([("art", marks.take(original), ())])
    for step in range(5, 95, 3):
        mixed = Image.blend(original, other, step / 100)
        score = index.best(marks.take(mixed))[0][0]
        if release_art.REVIEW + .02 <= score < release_art.BLOCK - .02:
            return mixed
    raise AssertionError("no such mixture")


def test_an_unresolved_likeness_fails_a_release_and_only_reminds_in_daily_builds(reader, originals, tmp_path, capsys):
    build = web_build(tmp_path / "build", reader.add([texture("mixed", between(originals["plain"]))]), {})
    report, code = gate(capsys, tmp_path, build, "release")
    assert (code, report["verdict"], [row["code"] for row in report["problems"]]) == (1, "review", ["ART_REVIEW_PENDING"])
    row, = report["review"]
    assert release_art.REVIEW <= row["score"] < release_art.BLOCK
    report, code = gate(capsys, tmp_path, build, "daily")
    assert (code, report["verdict"], report["problems"], [row["code"] for row in report["warnings"]]) == (0, "review", [], ["ART_REVIEW_PENDING"])
    decision = dict(original=row["original"], picture=row["places"][0]["picture"], reason="新画的图", confirmedBy="美术负责人")
    report, code = gate(capsys, tmp_path, build, "release", dict(pictures=[decision]))
    assert (code, report["verdict"], report["accepted"]) == (0, "clean", [decision])
    # The decision is about that picture alone: the original itself is still refused.
    build = web_build(tmp_path / "second", reader.add([texture("plain", originals["plain"])]), {})
    report, code = gate(capsys, tmp_path, build, "release", dict(pictures=[decision]))
    assert (code, report["verdict"], [row["code"] for row in report["warnings"]]) == (1, "residue", ["ART_DECISIONS_UNUSED"])


def test_an_original_that_may_stay_needs_a_reason_and_a_name(reader, originals, tmp_path, capsys):
    build = web_build(tmp_path / "build", reader.add([texture("plain", originals["plain"])]), hashes(plain=originals["plain"]))
    report, _ = gate(capsys, tmp_path, build)
    ident = report["residue"][0]["original"]
    report, code = gate(capsys, tmp_path, build, "release", dict(pictures=[dict(original=ident, reason="平台标志", confirmedBy="负责人")]))
    assert (code, report["verdict"], len(report["accepted"])) == (0, "clean", 1)
    (tmp_path / "decisions.json").write_text(json.dumps(dict(contract=DECISIONS, pictures=[dict(original=ident, reason="平台标志")])), encoding="utf-8")
    code = route(["build", "release-art", "--build", str(build), "--library", str(tmp_path / "library"), "--purpose", "release", "--decisions", str(tmp_path / "decisions.json")])
    assert code == 3 and json.loads(capsys.readouterr().out)["error"]["code"] == "ART_DECISIONS"


def test_what_cannot_be_read_is_not_checked_and_never_passes(reader, originals, tmp_path, capsys):
    broken = Row(kind="Texture2D", value=Row(m_Name="odd", m_Width=8, m_Height=8))  # its picture cannot be decoded
    cases = {"texture": dict(data=reader.add([broken])), "object": dict(data=reader.add([Row(kind="Texture2D", value=ValueError("damaged"))])),
             "bundle": dict(streaming={"a.bundle": b"\x93encrypted\0"}), "unknown": dict(streaming={"pack.dat": b"\x93\0\1"}), "zip": dict(streaming={"a.zip": b"PK\3\4"}),
             "picture": dict(streaming={"a.png": b"\x89PNG damaged"}), "remote": dict(missing=["ServerData"]),
             "atlas": dict(data=reader.add(in_atlas({"atlas": originals["atlas"]}, missing=True)))}
    for name, options in cases.items():
        build = web_build(tmp_path / name, **{"data": reader.add([]), "project": {}, **options})
        for purpose in ("release", "daily"):
            report, code = gate(capsys, tmp_path, build, purpose)
            assert (code, report["verdict"], len(report["notChecked"])) == (3, "not_checked", 1), (name, report)
    report, code = gate(capsys, tmp_path, tmp_path / "unknown", "release", dict(files=[dict(path="StreamingAssets/*.dat", reason="关卡数据", confirmedBy="程序")]))
    assert (code, report["verdict"]) == (0, "clean")
    # Original art outweighs a gap: the result names it and still lists what was not read.
    build = web_build(tmp_path / "both", reader.add([texture("plain", originals["plain"]), broken]), {})
    report, code = gate(capsys, tmp_path, build)
    assert (code, report["verdict"], len(report["notChecked"])) == (1, "residue", 1)


def test_a_removed_or_changed_remote_bundle_is_not_checked(reader, originals, tmp_path, capsys):
    raw = reader.add([texture("plain", originals["plain"], container="assets/art/plain.png")], "CAB-1")
    build = web_build(tmp_path / "build", reader.add([]), {}, remote={"ServerData/art": raw})
    report, code = gate(capsys, tmp_path, build)
    place = report["residue"][0]["places"][0]
    assert code == 1 and (place["file"], place["loadPath"]) == ("ServerData/art/CAB-1", "assets/art/plain.png")
    (build / "workspace/ServerData/art").write_bytes(raw + b" changed")
    assert gate(capsys, tmp_path, build)[1] == 3


def test_a_small_original_in_a_bundle_is_proven_by_the_path_the_bundle_names(reader, tmp_path, capsys):
    small = draw("small icon", (20, 20))
    put(tmp_path / "Original", "Assets/Art/Dot.png", small)
    (tmp_path / "list").mkdir(), (tmp_path / "library").mkdir()
    write_json(tmp_path / "list/inventory.json", inventory.inventory(tmp_path / "Original"))
    library.create(tmp_path / "list", tmp_path / "library")
    remote = {"ServerData/icons": reader.add([texture("Dot", astc(small), container="assets/art/dot.png")], "CAB-1")}
    report, code = gate(capsys, tmp_path, web_build(tmp_path / "left", reader.add([]), hashes(Dot=small), remote=remote, packed=[]))
    row, = report["residue"]
    assert (code, row["foundBy"], row["places"][0]["sources"], row["places"][0]["file"]) == (1, ["file"], ["Assets/Art/Dot.png"], "ServerData/icons/CAB-1")
    # A cube map is not compared either way; its path proves it just the same.
    cube = {"ServerData/sky": reader.add([Row(kind="Cubemap", value=None, container="assets/art/dot.png")], "CAB-2")}
    report, code = gate(capsys, tmp_path, web_build(tmp_path / "cube", reader.add([]), hashes(Dot=small), remote=cube, packed=[]))
    assert (code, report["residue"][0]["foundBy"]) == (1, ["file"]) and any("Cubemap" in note for note in report["notes"])
    # Compressed this small it cannot be recognised by itself; the note says so.
    report, code = gate(capsys, tmp_path, web_build(tmp_path / "saved", reader.add([]), {}, remote=remote))
    assert code == 0 and any("太小" in note for note in report["notes"])


def test_sprites_find_their_atlas_in_another_bundle(reader, originals, tmp_path, capsys):
    pictures = {"atlas": originals["atlas"]}
    own = in_atlas({"own": draw("own sprite", (80, 80))}, name="Own")  # this one is complete and looked at once
    for row in own:
        row.value = Row(**{**vars(row.value), **({"m_RenderDataKey": "own"} if row.kind == "Sprite" else {}),
                           **({"m_RenderDataMap": [("own", row.value.m_RenderDataMap[0][1])]} if row.kind == "SpriteAtlas" else {})})
    remote = {"ServerData/a_sprites": reader.add(own + in_atlas(pictures, missing=True), "CAB-1", ["CAB-2"]),
              "ServerData/b_atlas": reader.add(in_atlas(pictures, outside=True), "CAB-2")}
    report, code = gate(capsys, tmp_path, web_build(tmp_path / "build", reader.add([]), {}, remote=remote))
    assert (code, report["notChecked"]) == (1, []), report
    assert [(row["originalPaths"], [place["type"] for place in row["places"]].count("Sprite")) for row in report["residue"]] == [([PATHS["atlas"]], 1)]
    assert report["checked"]["sprites"] == 2


def test_loose_pictures_and_pictures_in_text_assets_are_checked(reader, originals, tmp_path, capsys):
    raw = (tmp_path / "Original" / PATHS["astc"]).read_bytes()
    data = reader.add([Row(kind="TextAsset", value=Row(m_Name="carrier", m_Script=raw.decode("utf-8", "surrogateescape")))])
    build = web_build(tmp_path / "build", data, {}, streaming={"ads/plain.png": (tmp_path / "Original" / PATHS["plain"]).read_bytes()})
    report, code = gate(capsys, tmp_path, build)
    assert code == 1 and {row["originalPaths"][0]: row["places"][0]["file"] for row in report["residue"]} == {
        PATHS["astc"]: "Build/player.data/carrier", PATHS["plain"]: "StreamingAssets/ads/plain.png"}


def test_the_real_reader_opens_a_unity_bundle_and_reports_a_damaged_one(originals, tmp_path, capsys):
    raw = FIXTURE.read_bytes()
    build = web_build(tmp_path / "build", b"", {}, remote={"ServerData/good": raw, "ServerData/bad": raw[:900]})
    report, code = gate(capsys, tmp_path, build)
    assert code == 3 and [row["file"] for row in report["notChecked"] if "ServerData" in row["file"]] == ["ServerData/bad"]


def test_files_of_a_newer_unity_are_not_checked_and_the_reason_names_the_version(originals, tmp_path, capsys):
    raw = b"UnityFS\0" + struct.pack(">I", unity_source_formats.MAX_BUNDLE_FORMAT + 1) + b"5.x.x\0" + b"9000.1.2f1\0" + bytes(64)
    build = web_build(tmp_path / "build", raw, {}, remote={"ServerData/art": raw})
    for purpose in ("release", "daily"):
        report, code = gate(capsys, tmp_path, build, purpose)
        assert (code, report["verdict"], [row["file"] for row in report["notChecked"]]) == (3, "not_checked", ["Build/player.data/data.unity3d", "ServerData/art"])
        assert all("9000.1.2f1" in row["reason"] and "UnityFS 格式" in row["reason"] for row in report["notChecked"])


def test_changed_records_are_refused(reader, originals, tmp_path, capsys):
    build = web_build(tmp_path / "build", reader.add([]), hashes(plain=originals["plain"]))
    document = json.loads((build / "inputs.json").read_text())
    document["files"][0]["sha256"] = "1" * 64
    write_json(build / "inputs.json", document)
    assert route(["build", "release-art", "--build", str(build), "--library", str(tmp_path / "library"), "--purpose", "release"]) == 3
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "RELEASE_INPUTS_CHANGED"


def test_a_purpose_must_be_named(capsys):
    assert route(["build", "release-art", "--build", "b", "--library", "l"]) == 2
    assert "--purpose" in json.loads(capsys.readouterr().out)["diagnostics"]


# -- fingerprints --------------------------------------------------------------------------------------------------


def test_the_visible_hash_ignores_the_colour_of_clear_pixels():
    image = draw("hash")
    bled = Image.new("RGBA", image.size, (200, 10, 10, 0))
    bled.paste(image, (0, 0), image.getchannel("A").point(lambda v: 255 if v else 0))
    assert bled.tobytes() != image.tobytes() and marks.visible_hash(bled) == marks.visible_hash(image)


def test_small_and_plain_pictures_are_not_judged_by_likeness():
    assert marks.take(draw("tiny", (20, 20))).check == "exact" and marks.take(draw("large")).check == "likeness"
    assert marks.take(Image.new("RGBA", (64, 64), (255, 255, 255, 255))).check == "none"
    assert marks.take(Image.new("RGBA", (64, 64))) is None


def test_an_original_is_no_candidate_for_a_larger_picture():
    original = draw("glow", (40, 40))
    index = marks.Index([("art", marks.take(original), ())])
    assert index.best(marks.take(original.resize((30, 30), Image.BOX)))[0][0] > release_art.REVIEW
    assert index.best(marks.take(original.resize((128, 128), Image.BICUBIC))) == []


def test_a_picture_the_import_stretches_is_found_at_its_stretched_size():
    original = draw("page", (200, 90))
    built = marks.take(astc(original.resize((256, 64), Image.BICUBIC)))
    assert marks.Index([("art", marks.take(original), ())]).best(built) == []
    assert marks.Index([("art", marks.take(original), [(256, 64)])]).best(built)[0][0] > release_art.BLOCK


def test_of_equal_variants_the_one_with_the_name_in_the_build_is_reported(reader, tmp_path, capsys):
    image = draw("variant", (96, 96))
    other = image.copy()
    other.putpixel((48, 48), (1, 2, 3, 255))  # another file of the same art
    for name, picture in (("a_first", image), ("b_second", other)):
        put(tmp_path / "Original", f"Assets/Art/{name}.png", picture)
    (tmp_path / "list").mkdir(), (tmp_path / "library").mkdir()
    write_json(tmp_path / "list/inventory.json", inventory.inventory(tmp_path / "Original"))
    library.create(tmp_path / "list", tmp_path / "library")
    for name in ("a_first", "b_second"):
        build = web_build(tmp_path / name, reader.add([texture(name, astc(image))]), {})
        report, _ = gate(capsys, tmp_path, build)
        assert [row["originalPaths"] for row in report["residue"]] == [[f"Assets/Art/{name}.png"]]


def test_unrelated_pictures_stay_below_the_review_threshold():
    index = marks.Index([(number, marks.take(draw(f"one {number}")), ()) for number in range(60)])
    scores = [index.best(marks.take(draw(f"two {number}"))) for number in range(60)]
    assert max(row[0][0] for row in scores if row) < release_art.REVIEW
