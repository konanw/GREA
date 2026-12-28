"""Views measured in a running game: what the Player is told, how its notes are judged, and the map of layers."""
import json
from pathlib import Path

from PIL import Image
import pytest

from grea.contracts.scene_budget import CONTRACT, MEASURED
from grea.development import qa_steps
from grea.development.scene import measured
from grea.development.scene.budget import read_budget
from grea.development.scene.check import check
from grea.kernel.errors import DevelopmentError
from tests.development.scene_sample import SHADER, Objects, town

TARGETS = Path(__file__).resolve().parents[2] / "src/grea/development/targets"
MAC = dict(platform="OSXPlayer", model="Mac", graphics="GPU", api="Metal", build="b1", development=True, window=False, quality="High")


def part(name, triangles=0, draws=1, covers=0.0, count=1, clear=False):
    return dict(name=name, kind="mesh", count=count, triangles=triangles, draws=draws, clear=clear, covers=covers)


def noted(view, triangles=9000, draws=20, parts=(), lights=(), casters=(), particles=0, **more):
    """One line as GreaSceneMeter.cs writes it."""
    return dict(dict(contract=MEASURED, scenario="town", step=0, view=view, scene="Town", size=[40, 80], camera=dict(name="Main", position=[0, 1, 2], rotation=[3, 4, 5], fieldOfView=60),
                     picture=f"{view}.png", layers=f"{view}-layers.png", counters=dict(triangles=[triangles, triangles], draws=[draws, draws], passes=[5, 5]),
                     seen=dict(triangles=triangles, draws=draws, particles=particles), parts=list(parts), materials=3, textureBytes=2 ** 20, meshBytes=2 ** 19, textures=[dict(name="Wall", bytes=2 ** 20, size=[512, 512])],
                     shadows=dict(lights=list(lights), count=len(casters), triangles=sum(row["triangles"] for row in casters), parts=list(casters)),
                     device=MAC, ms=dict(draw=[1.0, 1.2, 3.0], processor=None, graphics=None)), **more)


def folder(path, *rows, layers=None):
    """What a Player leaves: the lines, the pictures, and maps with the given layers on the left half."""
    path.mkdir(parents=True)
    with (path / "views.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    for row in rows:
        if "view" in row and "problem" not in row:
            Image.new("RGB", (40, 80), "teal").save(path / f"{row['view']}.png")
            map_ = Image.new("L", (20, 40), 0)
            map_.paste((layers or {}).get(row["view"], 0), (0, 0, 10, 40))
            map_.save(path / f"{row['view']}-layers.png")
    return path


def budget(path, **more):
    path.write_text(json.dumps(dict(dict(contract=CONTRACT, project="town", platform="Android", views=[dict(id="gate", title="城门", at="square")]), **more), ensure_ascii=False), encoding="utf-8")
    return path


def look(tmp_path, *rows, layers=None, name="out", **more):
    if not (tmp_path / "town").exists():
        town(tmp_path / "town")
    source = folder(tmp_path / f"{name}-seen", *rows, layers=layers)
    result = check(tmp_path / name, budget=budget(tmp_path / f"{name}.json", **more), running=[source])
    return result, json.loads(Path(result["report"]).read_text(encoding="utf-8")), Path(result["page"]).read_text(encoding="utf-8")


def rested(rate, asked=60):
    return dict(contract=MEASURED, scenario="town", step=0, idle=dict(framesPerSecond=rate, after=10, seconds=10, targetFrameRate=asked, vSyncCount=0, drawnEvery=1), device=MAC)


# ---------- the judgement ----------

def test_a_good_view_is_within_the_budget_and_says_where_it_was_measured(tmp_path):
    result, report, page = look(tmp_path, noted("gate", parts=[part("House", 8000)]), rested(20), layers=dict(gate=1), idle=dict(at="square"))
    assert result["status"] == "ok" and result["over"] == {} and (result["views"], result["running"], result["device"]) == (1, "measured", ["OSXPlayer, Mac"])
    assert report["views"][0]["layersMean"] == .5 and report["views"][0]["layersPeak"] == 1
    assert "这是电脑，不是手机" in page and "城门" in page and "每秒画 <span>20 帧</span>" in page and "没有量到" in page
    assert (tmp_path / "out/gate.jpg").is_file() and (tmp_path / "out/gate-layers.jpg").is_file()


FAULTS = {
    "view-triangles": (dict(triangles=400000, parts=[part("Statue", 390000), part("House", 100)]), "Statue"),
    "view-draws": (dict(draws=900, parts=[part("Tile", 2, 850, count=850)]), "Tile"),
    "view-passes": (dict(counters=dict(triangles=[9, 9], draws=[9, 9], passes=[80, 80]), parts=[part("Tile", 2, 9)]), "Tile"),
    "view-shadows": (dict(lights=["Sun"], casters=[part("Statue", 5000)]), "Sun"),
    "view-textures": (dict(textureBytes=99 * 2 ** 20), "Wall"),
    "view-meshes": (dict(meshBytes=40 * 2 ** 20, parts=[part("Statue", 5000)]), "Statue"),
}


@pytest.mark.parametrize("rule", FAULTS)
def test_every_fault_of_a_view_is_named_with_the_thing_it_comes_from(tmp_path, rule):
    more, word = FAULTS[rule]
    result, report, page = look(tmp_path, noted("gate", **more))
    assert result["status"] == "partial" and [row["rule"] for row in report["over"]] == [rule] and word in json.dumps(report["over"][0]) and word in page


def test_layers_are_counted_and_drawn_the_redder_the_more(tmp_path):
    result, report, page = look(tmp_path, noted("gate", parts=[part("Fog", covers=6.0, count=12, clear=True), part("Tree", covers=.001)]), layers=dict(gate=12))
    assert {row["rule"]: row["value"] for row in report["over"]} == {"view-layers": 6.0, "view-layers-peak": 12}
    assert [item["name"] for item in report["over"][0]["items"]] == ["Fog"] and "相当于把整个屏幕画 6 遍" in page and "屏幕上有 50% 的地方叠了五层以上" in page
    with Image.open(tmp_path / "out/gate-layers.jpg") as heat:
        left, right = heat.getpixel((8, 40)), heat.getpixel((32, 40))
    assert left[0] > 150 and left[1] < 60 and max(right) - min(right) < 12   # deep red where the fog lies, grey elsewhere


def test_the_map_gets_redder_step_by_step(tmp_path):
    map_ = Image.new("L", (5, 1))
    map_.putdata([0, 1, 3, 6, 20])
    map_.resize((50, 10), Image.NEAREST).save(tmp_path / "m.png")
    measured.heat(None, tmp_path / "m.png", tmp_path / "h.png")
    with Image.open(tmp_path / "h.png") as heat:
        greens = [heat.getpixel((index * 20 + 10, 10))[1] for index in range(5)]
    assert greens[1:] == sorted(greens[1:], reverse=True) and greens[4] < 40


def test_a_game_that_runs_on_at_full_speed_is_named(tmp_path):
    _, report, page = look(tmp_path, noted("gate"), rested(59.6), idle=dict(at="square"))
    assert [(row["rule"], row["value"], row["asked"]) for row in report["over"]] == [("idle-frames", 60, 60)] and "没人碰，还在满帧跑" in page
    _, report, page = look(tmp_path, noted("gate"), rested(800, asked=-1), name="free", idle=dict(at="square"))
    assert report["over"][0]["asked"] is None and "能跑多快就跑多快" in page


def test_a_view_can_have_limits_of_its_own_and_old_problems_may_not_grow(tmp_path):
    wide = [dict(id="gate", at="square", limits=dict(triangles=500000))]
    assert look(tmp_path, noted("gate", triangles=400000), views=wide)[0]["status"] == "ok"
    allowed = [dict(match=["gate"], rule="view-triangles", value=400000, reason="old city")]
    assert look(tmp_path, noted("gate", triangles=400000), name="same", allowed=allowed)[0]["known"] == 1
    assert look(tmp_path, noted("gate", triangles=400001), name="more", allowed=allowed)[0]["over"] == {"view-triangles": 1}


def test_times_are_only_judged_when_the_project_wants_it(tmp_path):
    slow = noted("gate", ms=dict(draw=[40.0, 41.0, 90.0], processor=None, graphics=None))
    assert look(tmp_path, slow)[0]["status"] == "ok"
    _, report, page = look(tmp_path, slow, name="strict", limits=dict(view=dict(drawMs=20)))
    assert [(row["rule"], row["value"]) for row in report["over"]] == [("view-draw-time", 41.0)] and "每次 40.00 到 90.00" in page


def test_what_was_not_measured_is_listed_and_never_a_pass(tmp_path):
    views = [dict(id="gate", at="square"), dict(id="bridge", at="square"), dict(id="tower", at="square")]
    result, report, page = look(tmp_path, noted("gate", layers=None, counters=dict(triangles=None, draws=[1, 1], passes=[1, 1])),
                                dict(contract=MEASURED, view="tower", problem="no camera draws the scene"), views=views, idle=dict(at="square"))
    assert result["status"] == "partial" and result["over"] == {}
    assert {(row["path"], row["reason"]) for row in report["notChecked"]} == {
        ("gate", "this Player does not tell triangles"), ("gate", "there is no map of see-through layers"), ("bridge", "this view was not measured"),
        ("tower", "no camera draws the scene"), ("idle", "this view was not measured")}
    assert "预算里写了，但没有量到" in page


def test_the_log_of_a_device_is_read(tmp_path):
    town(tmp_path / "town")
    phone = dict(MAC, platform="Android", model="Phone", window=True)
    line = json.dumps(noted("gate", picture=None, layers=None, device=phone, ms=dict(draw=None, processor=[9.0, 9.5], graphics=[12.0, 13.0])))
    (tmp_path / "phone.log").write_text(f"12-26 10:00 I Unity : GREA-SCENE {line}\nother\nI Unity : GREA-SCENE {line[:80]}\n", encoding="utf-8")
    result = check(tmp_path / "out", budget=budget(tmp_path / "b.json"), running=[tmp_path / "phone.log"])
    page = Path(result["page"]).read_text(encoding="utf-8")
    assert result["views"] == 1 and result["device"] == ["Android, Phone"] and "这是电脑" not in page and "12.5 毫秒" in page and "测量记录有几行读不出来" in page


def test_two_runs_of_one_build_are_compared_without_times_and_particles(tmp_path):
    first, second = [noted("gate", 9000, particles=40)], [noted("gate", 9020, particles=60, ms=dict(draw=[9.0, 9.0], processor=None, graphics=None))]
    assert measured.same(first, second) == [] and measured.same(first, [noted("gate", 9001, particles=40)]) == [("gate", "triangles", [8960, 8960], [8961, 8961])]


def test_the_times_of_a_view_fit_the_comparison_of_two_measurements(tmp_path):
    from grea.features.qa.performance_compare import compare

    look(tmp_path, noted("gate"))
    look(tmp_path, noted("gate", ms=dict(draw=[2.0, 2.4, 6.0], processor=None, graphics=None)), name="later")
    before, after = (json.loads((tmp_path / name / "gate.performance.json").read_text(encoding="utf-8")) for name in ("out", "later"))
    assert compare(before, after)["steady_delta_percent"]["p50"] == pytest.approx(100)


# ---------- what the Player is told ----------

def suite(tmp_path, label="square", capture=True):
    path = tmp_path / "steps.json"
    path.write_text(json.dumps(dict(id="town", phase="play", steps=[dict(root="Hud", label=label, captureViewport=capture)])), encoding="utf-8")
    return [dict(id="one", scenario=str(path))]


def test_every_case_is_told_the_views_and_gets_time_for_them(tmp_path):
    rules = read_budget(budget(tmp_path / "b.json", views=[dict(id="gate", at="square", position=[1, 2, 3], rotation=[4, 5, 6], fieldOfView=50, limits=dict(draws=9))], idle=dict(at="square", after=5, seconds=7)))
    case = measured.prepare(suite(tmp_path), tmp_path / "settings", measured.settings(rules, ["Hedge"]))[0]
    told = json.loads(Path(case["env"]["GREA_STEPS_SCENE"]).read_text(encoding="utf-8"))
    assert told["views"] == [dict(id="gate", at="square", position=[1, 2, 3], rotation=[4, 5, 6], fieldOfView=50)] and told["solid"] == ["Hedge"] and told["idle"]["after"] == 5
    assert case["captureSeconds"] > 12 + 3


@pytest.mark.parametrize("options", [dict(label="elsewhere"), dict(capture=False)])
def test_a_view_at_a_step_nobody_photographs_is_refused_before_a_player_starts(tmp_path, options):
    with pytest.raises(DevelopmentError) as error:
        measured.prepare(suite(tmp_path, **options), tmp_path / "settings", measured.settings(read_budget(budget(tmp_path / "b.json"))))
    assert "square" in str(error.value)


@pytest.mark.parametrize("more", [dict(views=[dict(id="gate")]), dict(views=[dict(id="a", at="x"), dict(id="A", at="x")]), dict(views=[dict(id="a", at="x", position=[1, 2])]), dict(idle=dict(seconds=5))])
def test_wrong_views_are_refused(tmp_path, more):
    with pytest.raises(DevelopmentError):
        read_budget(budget(tmp_path / "b.json", **more))


def test_solid_materials_that_are_drawn_late_are_told_to_the_player(tmp_path):
    from grea.development.scene.files import Project
    from grea.development.scene.look import Look

    made = town(tmp_path / "town", Objects())
    made.material("Assets/Town/Hedge.mat", shader="Assets/Town/Late.shader")
    assert SHADER and Look(Project(made.root)).solid() == ["Hedge"]


# ---------- the Player side ----------

def test_the_component_writes_what_is_read():
    source = (TARGETS / "GreaSceneMeter.cs").read_text(encoding="utf-8")
    for name in ("view", "picture", "layers", "counters", "seen", "parts", "shadows", "materials", "textureBytes", "meshBytes", "textures", "ms", "idle", "framesPerSecond", "device", "problem"):
        assert f'\\"{name}\\"' in source, name
    assert f'"{MEASURED}"' in source and f'"{measured.VARIABLE}"' in source and f'"{measured.MARK}"' in source
    assert "yield return MeasureScene(i, step);" in (TARGETS / "GreaStepRunner.cs").read_text(encoding="utf-8")


def test_the_runtime_is_staged_with_its_shader(tmp_path):
    made = town(tmp_path / "town")
    (made.root / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 6000.7.1f1\n", encoding="utf-8")
    result = qa_steps.stage(made.root, tmp_path / "stage")
    paths = {row["path"] for row in result["files"]}
    assert {"Assets/GreaSteps/GreaSceneMeter.cs", "Assets/GreaSteps/Resources/GreaSceneLayers.shader"} <= paths
    assert (tmp_path / "stage/Assets/GreaSteps/Resources/GreaSceneLayers.shader").read_bytes() == (TARGETS / "GreaSceneLayers.shader").read_bytes()
