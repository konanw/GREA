"""From a request to accepted pictures in the project, with a stand-in for the Unity Editor. test_replacement_unity.py runs
the same way through a real one."""

import json
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from grea.commands.interface import route
from grea.features.art import candidates, replace, sprites
from grea.kernel.io import sha
from grea.kernel.unity_version import PROJECT_VERSION_TEXT

from . import replacement as kit, samples


@pytest.fixture
def grea(capsys):
    def run(*args):
        code = route([str(arg) for arg in args])
        receipt = json.loads(capsys.readouterr().out)
        return receipt.get("result") or receipt.get("error"), code
    return run


class Desk:
    """A project with its inventory, library, style document and change contract."""

    def __init__(self, root, grea):
        self.root, self.grea, self.project = root, grea, root / "Game"
        (self.project / "ProjectSettings").mkdir(parents=True)
        (self.project / "ProjectSettings/ProjectVersion.txt").write_text(PROJECT_VERSION_TEXT)
        kit.project(self.project)
        (root / "style.md").write_text("Teal and sand.", encoding="utf-8")
        kit.contract(root / "contract.json")
        assert grea("art", "inventory", "--project", self.project, "--output", root / "inventory")[1] == 0
        assert grea("art", "library", "--inventory", root / "inventory", "--output", root / "library")[1] == 0
        self.ids = kit.ids(json.loads((root / "inventory/inventory.json").read_text(encoding="utf-8")))
        self.names = {ident: name for name, ident in self.ids.items()}

    def request(self, *options, output="request", code=0):
        result, got = self.grea("art", "request", "--inventory", self.root / "inventory", "--style", self.root / "style.md", "--output", self.root / output, *options)
        assert got == code, result
        return json.loads((self.root / output / "request.json").read_text(encoding="utf-8")) if not code else result

    def check(self, pictures, *options, request="request", output="check", **answer):
        folder = kit.answer(self.root / (output + "-result"), request, {self.ids[name]: value for name, value in pictures.items()}, **answer)
        result, code = self.grea("art", "check", "--inventory", self.root / "inventory", "--library", self.root / "library", "--request", self.root / request,
                                 "--result", folder, "--output", self.root / output, *options)
        document = json.loads((self.root / output / "check.json").read_text(encoding="utf-8")) if (self.root / output / "check.json").is_file() else result
        return document, code

    def said(self, document, name):
        """Codes and messages found on one picture."""
        item = next(item for item in document["items"] if item["id"] == self.ids[name])
        rows = [row for tried in item["tried"] for row in tried["findings"]] + item.get("findings", [])
        return item["verdict"], {row["code"]: row["message"] for row in rows}


@pytest.fixture
def desk(tmp_path, grea):
    return Desk(tmp_path, grea)


def files(root):
    return {path.relative_to(root).as_posix(): sha(path.read_bytes()) for path in sorted(root.rglob("*")) if path.is_file()}


# -- request -------------------------------------------------------------------------------------------------------


def test_a_request_tells_what_to_draw_and_nothing_about_the_game(desk):
    before = files(desk.project)
    purposes = desk.root / "purposes.json"
    purposes.write_text(json.dumps({desk.ids["icon"]: "a coin"}), encoding="utf-8")
    document = desk.request("--interface", kit.WINDOW, "--purposes", purposes, "--variants", "2")
    rows = {desk.names[row["id"]]: row for row in document["items"]}
    # The pressed picture is no Image of the window; it comes along with the normal one.
    assert set(rows) == {"icon", "panel", "button", "button_down"}
    assert rows["button"]["states"] == [dict(id=desk.ids["button_down"], state="pressed")]
    assert rows["button_down"]["states"] == [dict(id=desk.ids["button"], state="normal")]
    assert (rows["panel"]["kind"], rows["panel"]["border"], rows["icon"]["kind"]) == ("panel", [20, 20, 20, 20], "icon")
    assert (rows["icon"]["purpose"], rows["icon"]["variants"], rows["icon"]["reference"]) == ("a coin", 2, None)
    text = (desk.root / "request/request.json").read_text(encoding="utf-8")
    assert not any(word in text for word in ("Assets", "Mail", ".png", str(desk.root), "Game"))
    assert sorted(path.name for path in (desk.root / "request").rglob("*")) == ["request.json", "style.md"]
    assert files(desk.project) == before


def test_pictures_that_cannot_be_replaced_in_place_are_named(desk):
    result, code = desk.grea("art", "request", "--inventory", desk.root / "inventory", "--style", desk.root / "style.md", "--interface", kit.WINDOW,
                             "--output", desk.root / "request")
    assert code == 0 and result["leftOut"] == 1
    assert {row["code"] for row in result["followUps"]} == {"ART_LEFT_OUT", "ART_PURPOSE_EMPTY"}
    assert "raw.png：没有导入成 Sprite" in next(row for row in result["followUps"] if row["code"] == "ART_LEFT_OUT")["details"][0]


def test_originals_leave_the_project_only_with_a_name(desk):
    icon = ("--item", desk.ids["icon"])
    original = desk.project / kit.ICON
    assert desk.request(*icon, "--include-originals", output="a", code=3)["code"] == "ART_ORIGINALS_APPROVAL"
    # A resaved original is still the original.
    with Image.open(original) as image:
        image.save(desk.root / "board.png", compress_level=1)
    assert desk.request(*icon, "--style-reference", desk.root / "board.png", output="b", code=3)["code"] == "ART_STYLE_REFERENCE"
    assert not (desk.root / "a").exists() and not (desk.root / "b").exists()
    samples.draw("board").save(desk.root / "fresh.png")
    assert desk.request(*icon, "--style-reference", desk.root / "fresh.png", output="c")["style"]["references"] == ["style/reference-1.png"]
    document = desk.request(*icon, "--include-originals", "--approved-by", "Lee", output="d")
    assert document["originals"] == dict(included=True, approvedBy="Lee")
    assert (desk.root / "d" / document["items"][0]["reference"]).read_bytes() == original.read_bytes()


# -- check ---------------------------------------------------------------------------------------------------------


def test_fitting_pictures_pass_and_larger_ones_are_shrunk(desk):
    desk.request("--interface", kit.WINDOW)
    names = ("icon", "panel", "button", "button_down")
    pictures = {name: kit.new_art(name) for name in names}
    pictures["icon"] = samples.draw("new icon", (384, 384))
    before = files(desk.project)
    document, code = desk.check(pictures)
    assert (code, document["status"], document["counts"]["accepted"]) == (0, "ok", 4)
    icon = next(item for item in document["items"] if item["id"] == desk.ids["icon"])
    assert icon["picked"]["source"]["width"] == 384
    with Image.open(desk.root / "check" / icon["picked"]["path"]) as image:
        assert (image.size, image.mode) == ((96, 96), "RGBA")
    assert icon["provenance"] == kit.PROVENANCE
    assert files(desk.project) == before
    page = (desk.root / "check/index.html").read_text(encoding="utf-8")
    assert "拉伸后" in page and (desk.root / f"check/accepted/{desk.ids['panel']}-stretched.png").is_file()


@pytest.mark.parametrize("case, picture, code, words", [
    ("another shape", lambda: samples.draw("x", (128, 120)), "SIZE", "要 96×96，收到 128×120，宽高比不同"),
    ("too small", lambda: samples.draw("x", (48, 48)), "SIZE", "比原图小"),
    ("opaque", lambda: samples.draw("x").convert("RGB"), "TRANSPARENT", "背景要抠掉"),
    ("empty", lambda: Image.new("RGBA", (96, 96)), "TRANSPARENT", "整张图都是透明的"),
    ("the original", lambda: samples.draw("original icon"), "ORIGINAL", "这就是原图"),
    ("the original, saved as JPEG once", lambda: _worn(samples.draw("original icon")), "ORIGINAL", "几乎一样"),
    ("another original", lambda: samples.draw("original back", (200, 100)).resize((96, 96)), "ORIGINAL", None),
])
def test_unfit_pictures_are_refused_with_the_reason(desk, case, picture, code, words):
    desk.request("--item", desk.ids["icon"])
    document, exit_code = desk.check({"icon": picture()})
    verdict, said = desk.said(document, "icon")
    if words is None:  # squeezed into another shape it is no longer recognised; it must not be called an original by chance
        assert "ORIGINAL" not in said
        return
    assert (exit_code, verdict, document["status"]) == (1, "rejected", "rejected")
    assert words in said[code], said
    assert not list((desk.root / "check/accepted").iterdir())


def _worn(image):
    import io

    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=70)
    worn = Image.open(buffer).convert("RGBA")
    worn.putalpha(image.getchannel("A"))
    return worn


def test_what_a_check_refused_is_asked_for_again_with_the_reason(desk):
    desk.request("--item", desk.ids["icon"], "--item", desk.ids["panel"], "--item", desk.ids["back"])
    desk.check({"icon": samples.draw("original icon"), "panel": kit.new_art("panel")})
    document = desk.request("--refused", desk.root / "check", output="second")
    asked = {desk.names[row["id"]]: row.get("feedback") for row in document["items"]}
    assert asked == {"icon": ["和原图太像，请重新画"], "back": None}


@pytest.mark.parametrize("provenance, words", [
    (None, "method、creator、license、licenseReference"),
    (dict(kit.PROVENANCE, license="unknown"), "缺少来源或授权记录：license"),
    (dict(kit.PROVENANCE, creator=" "), "creator"),
    (dict(kit.PROVENANCE, method="found"), "method 只能是"),
    (dict(kit.PROVENANCE, method="ai", tool="painter"), "AI 出的图要写明工具和模型，缺少：model"),
])
def test_pictures_without_provenance_are_refused(desk, provenance, words):
    desk.request("--item", desk.ids["icon"])
    document, code = desk.check({"icon": kit.new_art("icon")}, provenance=provenance)
    verdict, said = desk.said(document, "icon")
    assert (code, verdict) == (1, "rejected") and words in said["PROVENANCE"]


def test_a_panel_keeps_its_filling_and_its_plain_middle(desk):
    desk.request("--item", desk.ids["panel"])
    hollow = kit.panel(fill=(0, 0, 0, 0))
    document, _ = desk.check({"panel": hollow}, output="hollow")
    assert "面板中间是空的" in desk.said(document, "panel")[1]["HOLLOW"]
    document, code = desk.check({"panel": kit.panel(fill=(250, 220, 200, 255), pattern=True)}, output="pattern")
    verdict, said = desk.said(document, "panel")
    assert (code, verdict) == (0, "accepted") and "横向拉伸的部分有图案" in said["STRETCH"]
    document, _ = desk.check({"panel": kit.new_art("panel")}, output="plain")
    verdict, said = desk.said(document, "panel")
    assert verdict == "accepted" and not {"HOLLOW", "STRETCH", "EDGE", "MARGIN"} & set(said)


def test_a_subject_cut_by_the_canvas_is_pointed_out_only_where_the_original_kept_away(desk):
    desk.request("--item", desk.ids["icon"], "--item", desk.ids["panel"])
    document, _ = desk.check({"icon": samples.draw("new icon", (120, 96)).crop((12, 0, 108, 96)), "panel": kit.new_art("panel")})
    assert "左、右边" in desk.said(document, "icon")[1]["EDGE"] and "EDGE" not in desk.said(document, "panel")[1]


def test_a_moved_subject_is_pointed_out(desk):
    desk.request("--item", desk.ids["icon"])
    image = Image.new("RGBA", (96, 96))
    image.paste(kit.new_art("icon").resize((70, 70)), (26, 20))
    document, code = desk.check({"icon": image})
    verdict, said = desk.said(document, "icon")
    assert (code, verdict) == (0, "accepted") and "偏右" in said["MARGIN"] and "偏下" in said["MARGIN"]


def test_fit_visible_places_a_subject_drawn_on_any_canvas(desk):
    desk.request("--item", desk.ids["icon"])
    wide = Image.new("RGBA", (1200, 700))
    wide.paste(samples.draw("new icon", (600, 600)), (40, 60))
    document, _ = desk.check({"icon": wide}, output="canvas")
    assert "宽高比不同" in desk.said(document, "icon")[1]["SIZE"]
    document, code = desk.check({"icon": wide}, output="visible", fit="visible")
    assert code == 0 and desk.said(document, "icon") == ("accepted", {})


def test_fit_visible_makes_up_for_the_proportion_of_a_panel_in_its_middle(desk):
    desk.request("--item", desk.ids["panel"])
    for number, size in enumerate(((480, 360), (960, 240))):
        # Corners of 12 pixels at the size the panel ends up with, whatever its proportion was.
        image = Image.new("RGBA", (1200, 800))
        image.paste(kit.panel(size, fill=(250, 220, 200, 255), rim=(120, 40, 90, 255)), (30, 200))
        document, code = desk.check({"panel": image}, output=f"check{number}", fit="visible")
        verdict, said = desk.said(document, "panel")
        assert (code, verdict) == (0, "accepted") and "拉伸了九宫格的中间" in said["FITTED"] and not {"MARGIN", "HOLLOW", "STRETCH"} & set(said)
        with Image.open(desk.root / f"check{number}" / document["items"][0]["picked"]["path"]) as picture:
            assert picture.size == (120, 60) and picture.getchannel("A").getbbox() == (0, 0, 120, 60)
    # An icon has no middle to stretch: it keeps its proportion.
    desk.request("--item", desk.ids["icon"], output="icons")
    document, _ = desk.check({"icon": samples.draw("flat", (400, 200))}, request="icons", output="flat", fit="visible")
    assert set(desk.said(document, "icon")[1]) == {"MARGIN"}


def test_a_panel_that_is_too_low_is_not_called_hollow(desk):
    low = Image.new("RGBA", (120, 60))
    low.paste(kit.panel((120, 30)), (0, 15))
    assert candidates.filling(low, (20, 0, 20, 0)) > 250


def test_the_pictures_of_one_button_pass_or_fail_together(desk):
    desk.request("--item", desk.ids["button"])
    document, code = desk.check({"button": kit.new_art("button"), "button_down": kit.button((30, 70, 150, 255), at=(12, 6))}, output="jump")
    assert code == 1 and "主体位置不一致" in desk.said(document, "button")[1]["STATES"]
    assert document["counts"]["accepted"] == 0 and not list((desk.root / "jump/accepted").iterdir())
    document, _ = desk.check({"button": kit.new_art("button")}, output="half")
    assert document["counts"] == dict(accepted=0, rejected=1, missing=1, confirm=0, reminders=0)
    assert "整套一起退回" in desk.said(document, "button")[1]["STATES"]


def test_the_version_with_the_fewest_notes_is_taken_unless_one_is_picked(desk):
    desk.request("--item", desk.ids["icon"])
    versions = [samples.draw("x", (128, 120)), samples.draw("first", (96, 96)), samples.draw("second", (96, 96))]
    document, code = desk.check({"icon": versions})
    assert code == 0 and document["items"][0]["picked"]["source"]["path"].endswith("-2.png")
    moved = Image.new("RGBA", (96, 96))
    moved.paste(samples.draw("first", (64, 64)), (30, 16))
    document, _ = desk.check({"icon": [moved, versions[1]]}, output="better")
    assert document["items"][0]["picked"]["source"]["path"].endswith("-2.png") and document["counts"]["reminders"] == 0
    document, code = desk.check({"icon": versions}, "--pick", desk.ids["icon"] + "=3", output="picked")
    assert code == 0 and document["items"][0]["picked"]["source"]["path"].endswith("-3.png")
    assert desk.check({"icon": versions}, "--pick", desk.ids["icon"] + "=4", output="wrong")[0]["code"] == "ART_PICK"
    assert not (desk.root / "wrong").exists()


def test_an_edited_request_does_not_loosen_the_check_and_a_result_cannot_reach_outside(desk):
    document = desk.request("--item", desk.ids["icon"])
    document["items"][0].update(width=128, height=120, alpha=False)
    (desk.root / "request/request.json").write_text(json.dumps(document), encoding="utf-8")
    found, code = desk.check({"icon": samples.draw("x", (128, 120))})
    assert code == 1 and "要 96×96" in desk.said(found, "icon")[1]["SIZE"]
    folder = kit.answer(desk.root / "outside", "request", {desk.ids["icon"]: kit.new_art("icon")})
    result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    result["items"][0]["files"][0]["path"] = "../style.md"
    (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")
    receipt, code = desk.grea("art", "check", "--inventory", desk.root / "inventory", "--library", desk.root / "library", "--request", desk.root / "request",
                              "--result", folder, "--output", desk.root / "never")
    assert (code, receipt["code"]) == (3, "UNSAFE_PATH") and not (desk.root / "never").exists()


def test_importer_settings_are_read_from_the_meta_file():
    meta = kit.meta((1, 2, 3, 4), alignment=9)
    assert sprites.contract(meta, 30, 20) == dict(mode="single", width=30, height=20, file_id=21300000, pixels_per_unit=100.0, pivot=[0.25, 0.75], border=[1, 2, 3, 4])
    assert sprites.contract(kit.meta(alignment=6), 30, 20)["pivot"] == [0, 0]
    assert sprites.unsupported("a.png", "guid: 1\n" + meta) is None
    assert sprites.unsupported("a.jpg", meta) == "不是 PNG"
    assert sprites.unsupported("a.png", ("x\n" + meta).replace("spriteMode: 1", "spriteMode: 2")) == "一张图里有多个 Sprite"


def test_a_gradient_across_a_panel_is_no_pattern_along_it():
    down = Image.new("RGBA", (120, 60))
    for y in range(60):
        ImageDraw.Draw(down).line((0, y, 119, y), (40 + 3 * y, 120, 200, 255))
    across, _ = candidates.stretch_change(down, (20, 0, 20, 0))
    assert across == 0 and candidates.stretch_change(down, (20, 0, 20, 0))[1] is None


# -- compare, confirm, import, rollback ----------------------------------------------------------------------------


class Editor:
    """What the Editor scripts do to the files, without Unity."""

    def __init__(self):
        self.broken, self.fail_at, self.runs = set(), None, []

    def apply(self, project, job):
        for number, bundle in enumerate(map(Path, job["bundles"]), 1):
            plan = json.loads((bundle / "theme-plan.json").read_text(encoding="utf-8"))
            rows = []
            for row in plan["bundle"]:
                source = bundle / row["after" if job["action"] == "apply" else "before"]
                if self.fail_at == row["asset"]:
                    for path, kept in rows:
                        (project / path).write_bytes(kept)
                    return False
                rows.append((row["asset"], (project / row["asset"]).read_bytes()))
                shutil.copyfile(source, project / row["asset"])
            receipt = dict(action=job["action"], outcomes=[dict(asset=path, state="verified") for path, _ in rows])
            (Path(job["reports"]) / f"{number:03d}-{job['action']}.json").write_text(json.dumps(receipt), encoding="utf-8")
        return True

    def shoot(self, project, spec):
        """One picture per Prefab: the pictures its text names, next to each other."""
        out = Path(spec["output"])
        (out / "shots").mkdir()
        guids = {samples.guid(path): project / path for path in (kit.ICON, kit.PANEL, kit.NORMAL, kit.PLAIN)}
        with open(out / "shots.jsonl", "w", encoding="utf-8") as stream:
            for index, prefab in enumerate(spec["prefabs"]):
                row = dict(index=index, prefab=prefab, status="failed", error="boom")
                if prefab not in self.broken:
                    canvas, top = Image.new("RGBA", (spec["width"], spec["height"])), 10
                    text = (project / prefab).read_text(encoding="utf-8")
                    for guid, path in guids.items():
                        if f"m_Sprite: {{fileID: 21300000, guid: {guid}" in text:
                            with Image.open(path) as image:
                                canvas.paste(image.convert("RGBA").resize((400, 200)), (10, top))
                            top += 210
                    row = dict(index=index, prefab=prefab, status="ok", image=f"shots/{index:05d}.png")
                    canvas.save(out / row["image"])
                stream.write(json.dumps(row) + "\n")

    def __call__(self, project, editor, method, log, timeout, **arguments):
        self.runs.append((project, method, sorted(path.name for path in (project / "Assets/GreaArt/Editor").iterdir())))
        read = lambda name: json.loads(Path(arguments[name]).read_text(encoding="utf-8"))
        if "greaArtBefore" in arguments:
            self.shoot(project, read("greaArtBefore"))
        if not self.apply(project, read("greaArtJob")):
            return 1, "GREA_ART_FAILED boom"
        if "greaArtAfter" in arguments:
            self.shoot(project, read("greaArtAfter"))
        return 0, None


@pytest.fixture
def editor(monkeypatch, tmp_path):
    stand_in = Editor()
    monkeypatch.setattr(replace, "run_editor", stand_in)
    (tmp_path / "Unity").write_text("")
    stand_in.path = tmp_path / "Unity"
    return stand_in


def compared(desk, editor, *options, output="compare"):
    result, code = desk.grea("art", "compare", "--check", desk.root / "check", "--contract", desk.root / "contract.json", "--editor-path", editor.path,
                             "--output", desk.root / output, *options)
    path = desk.root / output / "compare.json"
    return (json.loads(path.read_text(encoding="utf-8")) if path.is_file() else result), code


def review(desk, *rows, compare="compare", name="review.json", by="Lee"):
    path = desk.root / name
    path.write_text(json.dumps(dict(contract="grea-art-review/1", compareSha256=sha((desk.root / compare / "compare.json").read_bytes()), confirmedBy=by, rows=list(rows))), encoding="utf-8")
    return path


def confirmed(desk, path, *options, output="confirmed", compare="compare"):
    return desk.grea("art", "confirm", "--compare", desk.root / compare, "--review", path, "--output", desk.root / output, *options)


@pytest.fixture
def checked(desk):
    """A window whose four pictures passed the check."""
    desk.request("--interface", kit.WINDOW)
    assert desk.check({name: kit.new_art(name) for name in ("icon", "panel", "button", "button_down")})[1] == 0
    return desk


def importing(desk, editor, *options, output="import"):
    return desk.grea("art", "import", "--check", desk.root / "check", "--contract", desk.root / "contract.json", "--editor-path", editor.path,
                     "--output", desk.root / output, *options)


def test_every_interface_that_shares_a_picture_is_compared_in_a_copy(checked, editor):
    before = files(checked.project)
    document, code = compared(checked, editor, "--interface", kit.WINDOW)
    assert code == 0 and files(checked.project) == before and not (checked.root / "compare/project").exists()
    rows = {row["prefab"]: row for row in document["interfaces"]}
    assert set(rows) == {kit.WINDOW, kit.OTHER, "Assets/Game/UI/Bag/BagWindow.prefab"} and document["interfaces"][0]["prefab"] == kit.WINDOW
    assert all(row["changed"] > 0 for row in rows.values())
    items = {checked.names[item["id"]]: item for item in document["items"]}
    assert items["panel"]["shown"] == [kit.WINDOW, kit.OTHER]
    # The pressed picture is in no still: a person judges it by itself.
    assert items["button_down"]["shown"] == [] and [row["code"] for row in document["followUps"]] == ["ART_COMPARE_NOT_SHOWN"]
    page = (checked.root / "compare/index.html").read_text(encoding="utf-8")
    assert f'data-key="{checked.ids["button_down"]}" data-kind=item' in page
    project, method, scripts = editor.runs[0]
    assert project != checked.project and method == "GreaArtTools.GreaArtCompare.Run" and scripts == ["GreaArtBatch.cs", "GreaArtCompare.cs", "ThemeAssetApply.cs"]


def test_a_failed_still_is_reported_and_the_limit_keeps_one_interface_per_picture(checked, editor):
    editor.broken.add(kit.OTHER)
    document, code = compared(checked, editor)
    assert code == 1 and document["status"] == "partial" and "ART_COMPARE_FAILED" in {row["code"] for row in document["followUps"]}
    editor.broken.clear()
    document, _ = compared(checked, editor, "--limit", "1", output="one")
    assert [row["prefab"] for row in document["interfaces"]] == [kit.WINDOW]
    assert next(row for row in document["followUps"] if row["code"] == "ART_COMPARE_LIMIT")["count"] == 2


def test_a_person_accepts_and_the_confirmed_pictures_go_in_and_out(checked, editor):
    compared(checked, editor)
    result, code = confirmed(checked, review(checked, dict(prefab=kit.WINDOW, verdict="pass"), dict(item=checked.ids["button_down"], verdict="pass")))
    assert (code, result["counts"]) == (0, dict(confirmed=4, returned=0, pending=0))
    record = json.loads((checked.root / "confirmed/confirmations.json").read_text(encoding="utf-8"))["items"]
    assert all(row["confirmedBy"] == "Lee" and row["provenance"] == kit.PROVENANCE and row["evidence"] for row in record)
    before = files(checked.project)
    result, code = importing(checked, editor, "--confirmed", checked.root / "confirmed")
    assert (code, result["pictures"], result["states"]) == (0, 4, dict(verified=4)), result
    after = files(checked.project)
    changed = {path for path in before if before[path] != after[path]}
    assert set(before) == set(after) and changed == {kit.ICON, kit.PANEL, kit.NORMAL, kit.PRESSED}
    # What is confirmed and in place is not asked for again.
    assert checked.request("--item", checked.ids["icon"], "--confirmed", checked.root / "confirmed", output="again", code=3)["code"] == "ART_NOTHING_LEFT"
    result, code = checked.grea("art", "rollback", "--import", checked.root / "import", "--editor-path", editor.path, "--output", checked.root / "back")
    assert code == 0 and files(checked.project) == before


def test_a_returned_picture_stays_out_and_goes_back_with_the_reason(checked, editor):
    compared(checked, editor)
    ids = checked.ids
    rows = [dict(prefab=kit.WINDOW, verdict="pass"), dict(prefab=kit.OTHER, verdict="return", reason="太亮", items=[ids["panel"]])]
    result, code = confirmed(checked, review(checked, *rows))
    assert (code, result["counts"], result["pending"]) == (1, dict(confirmed=2, returned=1, pending=1), [ids["button_down"]])
    result, _ = importing(checked, editor, "--confirmed", checked.root / "confirmed")
    assert (result["pictures"], result["leftOut"]) == (2, dict(returned=1, notConfirmed=1))
    document = checked.request("--interface", kit.WINDOW, "--confirmed", checked.root / "confirmed", output="second")
    asked = {checked.names[row["id"]]: row for row in document["items"]}
    assert set(asked) == {"panel", "button_down"} and asked["panel"]["feedback"] == ["太亮"]


def test_an_import_continues_where_the_last_one_stopped(checked, editor):
    compared(checked, editor)
    confirmed(checked, review(checked, dict(prefab=kit.WINDOW, verdict="pass")))
    assert importing(checked, editor, "--confirmed", checked.root / "confirmed")[0]["files"] == 3
    confirmed(checked, review(checked, dict(item=checked.ids["button_down"], verdict="pass")), "--confirmed", checked.root / "confirmed", output="more")
    result, code = importing(checked, editor, "--confirmed", checked.root / "more", output="second")
    assert (code, result["files"], result["states"]) == (0, 1, dict(verified=1)), result
    result, code = importing(checked, editor, "--confirmed", checked.root / "more", output="third")
    assert (code, result["code"]) == (3, "ART_ALREADY_IN_PLACE")


def test_naming_the_wrong_picture_of_an_interface_accepts_its_others(checked, editor):
    compared(checked, editor)
    wrong = dict(prefab=kit.WINDOW, verdict="return", reason="看不清", items=[checked.ids["panel"]])
    assert confirmed(checked, review(checked, wrong))[0]["counts"] == dict(confirmed=2, returned=1, pending=1)
    wrong.pop("items")
    assert confirmed(checked, review(checked, wrong), output="all")[0]["counts"] == dict(confirmed=0, returned=3, pending=1)


def test_a_confirmation_ends_when_the_picture_or_the_project_changes(checked, editor):
    compared(checked, editor)
    confirmed(checked, review(checked, dict(prefab=kit.WINDOW, verdict="pass")))
    # Another picture for the same place: checked, but nobody has seen it.
    pictures = {name: kit.new_art(name) for name in ("icon", "panel", "button", "button_down")}
    checked.check(dict(pictures, icon=samples.draw("late change")), output="later")
    result, code = checked.grea("art", "import", "--check", checked.root / "later", "--contract", checked.root / "contract.json", "--editor-path", editor.path,
                                "--output", checked.root / "late-import", "--confirmed", checked.root / "confirmed")
    assert code == 0 and result["leftOut"]["changed"] == 1 and result["pictures"] == 2
    samples.draw("edited by hand").save(checked.project / kit.ICON)
    result, code = importing(checked, editor, "--confirmed", checked.root / "confirmed")
    assert code == 3 or result["leftOut"].get("changed"), result


def test_decisions_belong_to_one_comparison_and_a_return_needs_a_reason(checked, editor):
    compared(checked, editor)
    good = dict(prefab=kit.WINDOW, verdict="pass")
    path = review(checked, good)
    document = json.loads(path.read_text(encoding="utf-8"))
    for change, code in ((dict(compareSha256="0" * 64), "ART_REVIEW_STALE"), (dict(rows=[dict(prefab=kit.WINDOW, verdict="return")]), "ART_REVIEW_REASON"),
                         (dict(rows=[good, good]), "ART_REVIEW_ROW"), (dict(rows=[dict(prefab="Assets/Other.prefab", verdict="pass")]), "ART_REVIEW_ROW")):
        path.write_text(json.dumps({**document, **change}), encoding="utf-8")
        result, status = confirmed(checked, path)
        assert (status, result["code"]) == (3, code)
    still = next((checked.root / "compare/after/shots").iterdir())
    Image.new("RGBA", (750, 1334)).save(still)
    path.write_text(json.dumps(document), encoding="utf-8")
    assert confirmed(checked, path)[0]["code"] == "ART_COMPARE_CHANGED"


def test_a_failed_import_leaves_the_originals(checked, editor):
    before, editor.fail_at = files(checked.project), kit.PANEL
    result, code = importing(checked, editor, "--unconfirmed")
    assert (code, result["code"]) == (2, "ART_IMPORT_FAILED") and "已退回原样" in result["message"]
    assert files(checked.project) == before


def test_an_import_needs_a_decision_a_closed_project_and_room_for_its_scripts(checked, editor, monkeypatch):
    assert importing(checked, editor, output="a")[1] == 2  # neither --confirmed nor --unconfirmed
    (checked.project / "Assets/GreaArt").mkdir()
    assert importing(checked, editor, "--unconfirmed", output="b")[0]["code"] == "ART_FOLDER_EXISTS"
    (checked.project / "Assets/GreaArt").rmdir()
    monkeypatch.undo()
    (checked.project / "Temp").mkdir()
    (checked.project / "Temp/UnityLockfile").write_text("")
    assert importing(checked, editor, "--unconfirmed", output="c")[0]["code"] == "ART_PROJECT_OPEN"
    assert not (checked.project / "Assets/GreaArt").exists()


def test_mappings_are_split_at_the_limits_of_theme_assets(monkeypatch):
    rows = [dict(asset=str(n), _pixels=10, _bytes=1) for n in range(600)]
    assert [len(group) for group in replace.split(rows)] == [256, 256, 88]
    monkeypatch.setattr(replace, "PIXELS", 25)
    assert [len(group) for group in replace.split(rows[:5])] == [2, 2, 1]
    assert "_pixels" not in replace.split(rows)[0][0]
