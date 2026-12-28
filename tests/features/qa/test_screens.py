"""Pages on several screens: each kind of defect is named, and pages that fit stay quiet."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw
import pytest

from grea.contracts.qa_progression import RESULT_CONTRACT
from grea.contracts.qa_screens import CONTRACT, DEFAULT_LIMITS, KINDS, SETTINGS
from grea.development import qa_captures, qa_screens
from grea.kernel.errors import DevelopmentError

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tools/unity/fixtures/screen-shapes"
TARGETS = ROOT / "src/grea/development/targets"
NORMAL, NOTCH, TABLET = qa_screens.settings()["shapes"]
PAPER, WORLD = (230, 220, 200), (20, 40, 120)


def text(words, seen, **extra):
    return dict(dict(node=f"/Page/{words}", text=words, letters=seen, seen=seen, box=seen, cut=False), **extra)


def button(name, area, **extra):
    return dict(dict(node=f"/Page/{name}", text=name, area=area, seen=area, hit=9, tries=9, over=None), **extra)


def picture(shape, *blocks, back=PAPER):
    image = Image.new("RGB", (shape["width"], shape["height"]), back)
    for area, color in blocks:
        ImageDraw.Draw(image).rectangle((area[0], area[1], area[2] - 1, area[3] - 1), fill=color)
    return image


def row(shape, texts=(), buttons=(), plates=None):
    size = [shape["width"], shape["height"]]
    return dict(size=size, texts=list(texts), buttons=list(buttons),
                plates=[dict(node="/Page/Back", area=[0, 0, *size], page=True)] if plates is None else plates)


def found(shape, *, image=None, limits=None, **parts):
    return qa_screens.examine(row(shape, **parts), shape, {**DEFAULT_LIMITS, **(limits or {})}, image or picture(shape))


def kinds(shape, **parts):
    return [one["kind"] for one in found(shape, **parts)]


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


# ---------- the notch ----------

def test_words_and_buttons_under_the_notch_are_named_only_on_that_screen():
    parts = dict(texts=[text("Title", [300, 20, 450, 60])], buttons=[button("Back", [30, 14, 170, 86])])
    assert kinds(NORMAL, **parts) == kinds(TABLET, **parts) == []
    names = {(one["kind"], one["node"]) for one in found(NOTCH, **parts)}
    assert names == {("under-notch", "/Page/Title"), ("under-notch", "/Page/Back")}


def test_a_bar_that_reaches_the_edge_on_purpose_may_run_under_it():
    assert kinds(NOTCH, buttons=[button("Tab", [0, 1454, 250, 1624])]) == []            # 68 of 170 px
    assert kinds(NOTCH, buttons=[button("Tab", [0, 1530, 250, 1624])]) == ["under-notch"]
    assert kinds(NOTCH, buttons=[button("Buy", [200, 1500, 500, 1590])]) == ["under-notch"]     # ends short of the edge


def test_only_the_notch_itself_counts_when_its_shape_is_given():
    shape = dict(NOTCH, cutouts=[[166, 0, 584, 60]])
    assert kinds(shape, texts=[text("9:41", [90, 20, 150, 50])]) == []
    assert kinds(shape, texts=[text("Gold", [300, 20, 400, 50])]) == ["under-notch"]


def test_a_round_corner_covers_too():
    shape = dict(NORMAL, corner=78)
    assert kinds(shape, texts=[text("A", [2, 2, 30, 30])]) == ["under-notch"]
    assert kinds(shape, texts=[text("A", [40, 40, 90, 70])]) == []


# ---------- texts ----------

def test_texts_over_each_other_and_beyond_their_frame():
    weight, price = text("Weight", [20, 500, 500, 540]), text("Price", [450, 500, 730, 540])
    assert [(one["kind"], one["node"], one["place"]) for one in found(NORMAL, texts=[weight, price])] == [("text-over-text", "/Page/Price", "/Page/Weight")]
    frame = dict(frame=[300, 700, 500, 780], frameNode="/Page/Sell")
    assert kinds(NORMAL, texts=[text("Sell everything", [250, 725, 550, 755], box=[300, 700, 500, 780], **frame)]) == ["text-out-of-frame"]


def test_what_only_looks_like_an_overflow_is_none():
    frame = dict(frame=[600, 20, 680, 80], frameNode="/Page/Basket")
    caption = text("Twenty baskets", [570, 88, 710, 112], **frame)      # placed below its picture
    shadow = [text("Gold", [100, 200, 200, 240]), text("Gold", [102, 202, 202, 242])]
    lines = [text("One", [100, 300, 400, 336]), text("Two", [100, 330, 400, 366])]      # letters of two lines touch
    whole = text("Long story", [30, 900, 740, 960], frame=[40, 0, 700, 1334], frameNode="/Page/Back")
    badge = text("New", [180, 590, 240, 618], box=[170, 580, 260, 625], frame=[200, 600, 300, 700], frameNode="/Page/Icon")
    assert kinds(NORMAL, texts=[caption, *shadow, *lines, whole, badge]) == []


def test_text_beyond_the_screen_and_left_out_letters():
    assert kinds(NORMAL, texts=[text("Wide", [700, 100, 790, 140]), text("Note", [100, 300, 400, 340], cut=True)]) == ["text-off-screen", "text-cut"]


# ---------- buttons ----------

def test_a_button_that_is_covered_small_or_off_the_screen():
    rows = [button("Weigh", [200, 300, 440, 388], hit=0, over="/Page/Glass"), button("Tiny", [100, 600, 126, 626]),
            button("Close", [200, 1290, 440, 1378], hit=0, tries=9, over="")]
    seen = found(NORMAL, buttons=rows, texts=[text("Close words", [250, 1320, 390, 1350], node="/Page/Close/Word")])
    assert [(one["kind"], one["node"]) for one in seen] == [("button-covered", "/Page/Weigh"), ("button-small", "/Page/Tiny"), ("button-off-screen", "/Page/Close")]
    assert "/Page/Glass lies over it" in seen[0]["detail"]


def test_buttons_scrolled_out_of_a_list_and_the_shade_behind_a_window_are_fine():
    scrolled = button("Row9", [40, 1200, 300, 1280], seen=[40, 1200, 300, 1220], hit=0)
    shade = button("Shade", [0, 0, 750, 1334], hit=1)
    under = button("Shop", [200, 400, 500, 480], hit=0, behind="/Page/Shade")
    assert kinds(NORMAL, buttons=[scrolled, shade, under, button("Take", [250, 800, 500, 880])]) == []


def test_the_rows_of_a_list_are_one_finding():
    rows = [button("Buy", [100, 100 * index, 126, 100 * index + 26], node=f"/Page/Row{index}(Clone)/Buy") for index in (1, 2, 13)]
    seen = found(NORMAL, buttons=[*rows, button("Other", [300, 100, 326, 126])])
    assert [(one["node"], len(one["areas"])) for one in seen] == [("/Page/Row1(Clone)/Buy", 3), ("/Page/Other", 1)]
    every = []
    assert [qa_screens.merge(every, screen, one) for screen in ("normal", "notch") for one in seen] == [1, 2, 1, 2]
    assert every[0]["alike"] == 2 and set(every[0]["screens"]) == {"normal", "notch"}


def test_a_screen_may_have_limits_of_its_own():
    assert kinds(NORMAL, buttons=[button("Tab", [100, 100, 300, 132])]) == ["button-small"]
    assert kinds(TABLET, buttons=[button("Tab", [100, 100, 300, 132])]) == []       # half the size on a device twice as wide


def test_a_layer_over_every_button_is_one_finding():
    rows = [button(name, [200, 300 + 100 * index, 500, 380 + 100 * index], hit=0, behind="/Top/Glow") for index, name in enumerate("abc")]
    assert [(one["kind"], one["node"]) for one in found(NORMAL, buttons=rows)] == [("button-covered", "/Top/Glow")]


def test_pixel_limits_grow_with_the_screen():
    wide = dict(id="wide", width=1500, height=2668, safe=[0, 0, 0, 0])
    assert kinds(wide, buttons=[button("Tiny", [100, 100, 170, 170])]) == ["button-small"]
    assert kinds(NORMAL, buttons=[button("Fine", [100, 100, 170, 170])]) == []


# ---------- edges ----------

@pytest.mark.parametrize("shape,area,side", [
    (NOTCH, [0, 88, 750, 1624], "top"), (NOTCH, [0, 0, 750, 1556], "bottom"),
    (TABLET, [94, 0, 750, 1000], "left"), (TABLET, [0, 0, 656, 1000], "right"),
])
def test_a_background_that_stops_before_the_edge(shape, area, side):
    plates = [dict(node="/Page/Back", area=area, page=True), dict(node="/Page/Icon", area=[100, 0, 200, 100], page=True)]
    seen = found(shape, plates=plates, image=picture(shape, (area, PAPER), back=WORLD))
    assert [(one["kind"], one["node"], one["place"]) for one in seen] == [("edge-gap", "/Page/Back", side)]


def test_no_gap_without_a_visible_one():
    area = [0, 88, 750, 1624]
    plates = [dict(node="/Page/Back", area=area, page=True)]
    assert kinds(NOTCH, plates=plates) == []        # the camera has the same colour
    shaded = [*plates, dict(node="/Page/Shade", area=[0, 0, 750, 1624], page=True)]
    smooth = picture(NOTCH)
    assert kinds(NOTCH, plates=shaded, image=smooth) == []
    window = [dict(node="/Page/Window", area=[75, 160, 675, 1464], page=True)]
    assert kinds(NOTCH, plates=window, image=picture(NOTCH, (window[0]["area"], PAPER), back=WORLD)) == []     # a window over the world


def test_the_border_of_a_wide_window_near_the_edge_is_no_seam():
    window = [52, 23, 698, 980]
    plates = [dict(node="/Page/Shade", area=[0, 0, 750, 1000], page=True), dict(node="/Page/Panel", area=window, page=True)]
    assert kinds(TABLET, plates=plates, image=picture(TABLET, (window, (30, 80, 110)))) == []


def test_a_background_that_changes_colour_behind_the_bar():
    low = [0, 1556, 750, 1624]
    plates = [dict(node="/Page/Back", area=[0, 0, 750, 1624], page=True), dict(node="/Page/Low", area=low, page=True)]
    seen = found(NOTCH, plates=plates, image=picture(NOTCH, (low, (90, 150, 100))))
    assert [(one["kind"], one["node"], one["place"]) for one in seen] == [("edge-seam", "/Page/Low", "bottom")]
    thin = picture(NOTCH, ([0, 1580, 750, 1586], (90, 150, 100)))       # a line the background goes on after
    assert kinds(NOTCH, plates=plates[:1], image=thin) == []


# ---------- settings ----------

@pytest.mark.parametrize("config,place", [
    ({"shapes": [dict(id="a", width=750, height=1334), dict(id="A", width=750, height=1000)]}, "shapes"),
    ({"shapes": [dict(id="a", width=750, height=100, safe=[0, 60, 0, 40])]}, "shapes.a.safe"),
])
def test_settings_that_cannot_work_are_refused(config, place):
    with pytest.raises(DevelopmentError) as error:
        qa_screens.settings(config)
    assert place in str(error.value.location if hasattr(error.value, "location") else error.value)


def test_the_player_gets_the_first_screen_from_its_start_and_time_for_the_rest(tmp_path):
    scenario = write(tmp_path / "s.json", dict(id="s", steps=[dict(root="Shop", captureViewport=True), dict(root="Bag")]))
    options = qa_screens.settings({"settleSeconds": 1, "shapes": [NOTCH, NORMAL]})
    case, = qa_screens.prepare([dict(id="a", scenario=str(scenario), captureSeconds=2, env={"GREA_VIEWPORT": "1x1", "KEEP": "1"})], tmp_path / "out", options)
    assert case["env"]["GREA_VIEWPORT"] == "750x1624" and case["env"]["GREA_VIEWPORT_SAFE"] == "0,88,0,68" and case["env"]["KEEP"] == "1"
    assert case["captureSeconds"] == 2 + 2 * 2 + 1
    given = json.loads(Path(case["env"][qa_screens.ENV]).read_text())
    assert [row["id"] for row in given["shapes"]] == ["notch", "normal"] and set(given["shapes"][0]) == {"id", "width", "height", "safe"}


# ---------- the report ----------

@pytest.fixture
def run(tmp_path):
    """A finished suite with two photographed pages; the second was not reached on the tablet."""
    root = tmp_path / "输出 1"
    steps = [dict(root="Shop", captureViewport=True, label="水果摊"), dict(root="Shop", click="Go", observe="Bag", captureViewport=True), dict(root="Bag")]
    scenario = write(root / "s.json", dict(id="tour", steps=steps))
    rows = []
    for index, page in enumerate(("Shop", "Bag")):
        for shape in (NORMAL, NOTCH, TABLET):
            if (page, shape["id"]) == ("Bag", "tablet"):
                continue
            place = root / f"{page}-{shape['id']}.png"
            picture(shape).save(place)
            rows.append(dict(contract=CONTRACT, scenario="tour", step=index, page=page, label=steps[index].get("label", ""), screen=shape["id"], picture=str(place),
                             **row(shape, texts=[text("今日特价", [300, 20, 450, 60])] if page == "Bag" else [])))
    write(root / "cases/1/screens.jsonl", "".join(json.dumps(one, ensure_ascii=False) + "\n" for one in rows))
    write(root / "results.json", dict(contract=RESULT_CONTRACT, cases=[dict(id="tour", status="failed", runDir="cases/1", scenario=str(scenario)),
                                                                       dict(id="later", status="blocked", runDir=None, diagnostic="Seed dependency did not pass: tour")]))
    return root


def test_a_page_that_was_not_photographed_is_never_fine(run, tmp_path):
    result = qa_screens.report([run], tmp_path / "out", qa_screens.settings({"pages": ["Shop", "Mail"]}))
    assert result["status"] == "partial" and result["findings"] == 1 and result["pictures"] == 5
    assert [(one["page"], one["screens"]) for one in result["notPhotographed"]] == [
        ("(all pages of later)", ["normal", "notch", "tablet"]), ("Bag", ["tablet"]), ("Mail", ["normal", "notch", "tablet"])]
    assert "ended as failed" in result["notPhotographed"][1]["why"]
    page = Path(result["page"]).read_text(encoding="utf-8")
    assert "水果摊" in page and "今日特价" in page and "Not photographed" in page
    document = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
    bag = next(one for one in document["pages"] if one["page"] == "Bag")
    assert bag["findings"][0]["screens"].keys() == {"notch"} and bag["findings"][0]["node"] == "/Page/今日特价"
    with Image.open(tmp_path / "out" / bag["sheet"]) as sheet:
        assert sheet.width == 3 * qa_screens.WIDE + 2 * qa_screens.GAP


def test_findings_left_out_on_purpose_are_counted(run, tmp_path):
    config = qa_screens.settings({"ignore": [{"reason": "the title is drawn beside the notch", "page": "B*", "kind": "under-notch"}]})
    result = qa_screens.report([run], tmp_path / "out", config)
    assert result["findings"] == 0 and json.loads(Path(result["report"]).read_text())["ignored"] == [{"reason": "the title is drawn beside the notch", "findings": 1}]


def test_runs_with_one_screen_each_are_put_together(run, tmp_path):
    second = tmp_path / "second"
    place = second / "tablet.png"
    second.mkdir()
    picture(TABLET).save(place)
    write(second / "cases/1/screens.jsonl", json.dumps(dict(contract=CONTRACT, scenario="tour", step=1, page="Bag", label="", screen="tablet", picture=str(place), **row(TABLET))) + "\n")
    rows = json.loads((run / "results.json").read_text())
    write(second / "results.json", dict(rows, cases=rows["cases"][:1]))
    write(run / "results.json", dict(rows, cases=rows["cases"][:1]))
    result = qa_screens.report([run, second], tmp_path / "out")
    assert result["missing"] == 0 and result["pictures"] == 6 and result["status"] == "review"


def test_a_player_that_cannot_change_its_screen_says_why(run, tmp_path):
    (run / "cases/1/screens.jsonl").unlink()
    write(run / "cases/1/player.log", "GREA-STEPS 2026 tour play screens skipped detail=the Player has no viewport runtime\n")
    result = qa_screens.report([run], tmp_path / "out")
    assert result["status"] == "partial" and result["pictures"] == 0
    assert {one["why"] for one in result["notPhotographed"] if one["case"] == "tour"} == {"the Player has no viewport runtime"}


def test_another_file_is_refused(tmp_path):
    for value in ({"contract": "other"}, []):
        with pytest.raises(DevelopmentError):
            qa_screens.report([write(tmp_path / "results.json", value)], tmp_path / "out")
    with pytest.raises(DevelopmentError):
        qa_screens.report([write(tmp_path / "screens.jsonl", '{"contract": "x"}\n{}\n')], tmp_path / "out")


# ---------- the Player side ----------

def test_the_player_and_the_report_share_one_set_of_names():
    source = (TARGETS / "GreaStepScreens.cs").read_text(encoding="utf-8")
    assert f'ScreensContract = "{CONTRACT}"' in source and f'ScreensEnv = "{qa_screens.ENV}"' in source and f'"{qa_screens.JOURNAL}"' in source
    assert qa_screens.SKIPPED.strip() in source and tuple(qa_screens.TITLES) == KINDS
    viewport = (TARGETS / "GreaDevelopmentViewport.cs").read_text(encoding="utf-8")
    assert "public static bool Set(int w, int h, Rect safe)" in viewport and 'SafeVariable = "GREA_VIEWPORT_SAFE"' in viewport
    assert not qa_captures.CAPTURE.search("screens skipped detail=x")


def test_the_fixture_is_valid_and_holds_every_kind_but_the_words_beyond_a_screen():
    suite = json.loads((FIXTURE / "suite.json").read_text(encoding="utf-8"))
    screens = suite["runner"]["screens"]
    assert not list(Draft202012Validator(SETTINGS).iter_errors(screens)) and qa_screens.settings(screens)["pages"] == ["Shop", "Bag", "Mail"]
    readme = (FIXTURE / "README.md").read_text(encoding="utf-8")
    assert {kind for kind in KINDS if f"`{kind}`" in readme} == {*KINDS} - {"text-off-screen"}
