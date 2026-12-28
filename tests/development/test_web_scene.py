"""A web page built with three.js becomes a Unity scene: the translation, what the page may do, and what happens to the project.

The page of tests/fixtures/web_scene needs the build files of three.js, which are not part of the repository. Name their folder
in GREA_THREE_BUILD (for example node_modules/three/build); with GREA_RUN_UNITY_PLAYER_TESTS=1 the page is also taken to Unity."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from grea.contracts.web_scene import NOTES, PROBLEMS, READ
from grea.development.web_scene import build as building, read as reading
from grea.host.browser import find_browser
from grea.host.provider_tools import node_executable
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import sha
from grea.kernel.unity_version import PROJECT_VERSION_TEXT

SCRIPT = Path(__file__).with_name("web_scene_shader.cjs")
PAGE = Path(__file__).parents[1] / "fixtures/web_scene"
CASES = re.findall(r"^  '(.+)'\(\) \{", SCRIPT.read_text(encoding="utf-8"), re.M)
THREE = os.environ.get("GREA_THREE_BUILD")
needs_browser = pytest.mark.skipif(not find_browser(), reason="No Chrome, Edge or Chromium is installed")


# ---------- translation ----------

def test_the_cases_are_found():
    assert len(CASES) == 13


@pytest.mark.parametrize("name", CASES)
def test_translation(name):
    try:
        node = node_executable()
    except Exception:
        pytest.skip("Node.js is not installed")
    done = subprocess.run([str(node), str(SCRIPT), name], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr


def test_every_code_of_the_reader_has_a_meaning():
    text = (Path(reading.__file__).parent / "reader.js").read_text(encoding="utf-8")
    assert set(re.findall(r"problem\('(\w+)'", text)) <= set(PROBLEMS)
    assert set(re.findall(r"note\('(\w+)'", text)) | {f"{kind}_LEFT_OUT" for kind in ("POINTS", "LINES", "SPRITES")} <= set(NOTES)


# ---------- the page ----------

def site(folder, script):
    folder.mkdir()
    (folder / "index.html").write_text(f"<!DOCTYPE html><html><body><script>{script}</script></body></html>", encoding="utf-8")
    return folder


@needs_browser
def test_a_page_that_offers_nothing_is_named(tmp_path):
    with pytest.raises(DevelopmentError) as error:
        reading.read(site(tmp_path / "site", "console.error('no lamp oil')"), tmp_path / "out", timeout=20)  # Used up in full; a slow computer needs some of it to open the page
    assert error.value.code == "WEB_SCENE_NOT_READY"
    assert "no lamp oil" in error.value.message


@needs_browser
def test_a_page_reaches_no_other_computer(tmp_path):
    (tmp_path / "setup.js").write_text("fetch('https://example.com/three.js').catch(() => { throw Error('refused') })", encoding="utf-8")
    with pytest.raises(DevelopmentError) as error:
        reading.read(site(tmp_path / "site", ""), tmp_path / "out", setup=tmp_path / "setup.js", timeout=120)
    assert "refused" in error.value.message
    assert "https://example.com/three.js" in error.value.message


@needs_browser
def test_the_folder_is_all_that_is_served(tmp_path):
    (tmp_path / "secret.txt").write_text("not for the page", encoding="utf-8")
    (tmp_path / "setup.js").write_text("fetch('/..%2fsecret.txt').then(back => { throw Error('status ' + back.status) })", encoding="utf-8")
    with pytest.raises(DevelopmentError) as error:
        reading.read(site(tmp_path / "site", ""), tmp_path / "out", setup=tmp_path / "setup.js", timeout=120)
    assert "status 404" in error.value.message


@needs_browser
def test_an_error_in_the_setup_is_shown(tmp_path):
    (tmp_path / "setup.js").write_text("(async () => { throw Error('no garden here'); })()", encoding="utf-8")
    with pytest.raises(DevelopmentError) as error:
        reading.read(site(tmp_path / "site", ""), tmp_path / "out", setup=tmp_path / "setup.js", timeout=120)
    assert error.value.code == "WEB_SCENE_PAGE"
    assert "no garden here" in error.value.message


@pytest.fixture(scope="module")
def garden(tmp_path_factory):
    if not THREE or not find_browser():
        pytest.skip("needs GREA_THREE_BUILD and a browser")
    folder = tmp_path_factory.mktemp("garden")
    shutil.copytree(PAGE, folder / "site")
    for name in ("three.module.js", "three.core.js"):
        shutil.copy(Path(THREE) / name, folder / "site")
    return folder


def test_the_garden_is_read_whole(garden):
    told = reading.read(garden / "site", garden / "read", size="300x500")
    assert told["status"] == "ok" and not told["problems"]
    assert {row["code"] for row in told["notes"]} == {"SHADOW_ONLY_ON_FLOORS", "SPRITES_LEFT_OUT"}
    scene = json.loads((garden / "read/scene.json").read_text(encoding="utf-8"))
    names = [node["name"] for node in scene["nodes"]]
    assert names.count("trees") == 7 and names.count("house") == 6
    grass = next(row for row in scene["materials"] if row["name"] == "grass")
    assert grass["isPlaced"] and "pageTime" in (garden / f"read/shaders/page{grass['shader']}.shader").read_text(encoding="utf-8")
    assert scene["shade"]["box"] == pytest.approx([-22, -22, 44, 44], abs=0.01)


@pytest.mark.parametrize("change, code", [
    ("renderer.toneMapping = THREE.ACESFilmicToneMapping", "TONE_MAPPING"),
    ("floor.material.normalMap = lawn", "MAP_NOT_CARRIED"),
    ("let turns = 0; const plain = step; window.greaScene.step = seconds => { plain(seconds); wood.color.setRGB(++turns % 2, 0, 0); }", "UNIFORM_CHANGES"),
    ("gate.scale.set(1, 3, 1), post.rotation.z = .6", "SHEARED"),
    ("wall.onBeforeCompile = shader => { shader.fragmentShader = shader.fragmentShader.replace('void main() {', 'void main() { glow();'); }", "SHADER"),
])
def test_what_would_look_different_is_named(garden, tmp_path, change, code):
    shutil.copytree(garden / "site", tmp_path / "site")
    script = tmp_path / "site/garden.js"
    script.write_text(script.read_text(encoding="utf-8") + "\n" + change + ";\n", encoding="utf-8")
    told = reading.read(tmp_path / "site", tmp_path / "read", size="100x100")
    assert told["status"] == "partial"
    assert [row["code"] for row in told["problems"]] == [code]
    with pytest.raises(DevelopmentError) as error:
        building._load(tmp_path / "read")
    assert error.value.code == "WEB_SCENE_PROBLEMS"


# ---------- the project ----------

def written(folder, color="red"):
    """What the reader leaves, with one triangle."""
    from PIL import Image

    for name in ("textures", "shaders", "views"):
        (folder / name).mkdir(parents=True)
    (folder / "shaders/page0.shader").write_text(f'Shader "@NAME@" // {color}', encoding="utf-8")
    (folder / "shaders/GreaWebScene.cginc").write_text("//", encoding="utf-8")
    (folder / "meshes.bin").write_bytes(bytes(48))
    Image.new("RGB", (8, 8), color).save(folder / "views/front.png")
    ink = dict(id=0, kind="own", name="Tea: green?", side=0, isClear=False, blend=1, writes=True, tests=True, testKind=3, cutoff=0, shader=0, values={"_Page_uTone": [1, 0, 0, 0]}, textures={}, places={})
    scene = dict(contract=READ, shaderCount=1, background=[1, 1, 1], fog=None, shade=None, lights=[], size=[8, 8], textures=[], materials=[ink, dict(ink, id=1)],
                 shapes=[dict(id=0, name="leaf", count=3, cornerCount=3, corners=36, places=-1, isEndless=False, parts=[dict(name="position", size=3, at=0)])],
                 nodes=[dict(name="leaf", shape=0, ink=which, order=0, casts=True, receives=True, p=[0, 0, 0], q=[0, 0, 0, 1], s=[1, 1, 1]) for which in (0, 1)],
                 views=[dict(name="front", file="views/front.png", p=[0, 0, 0], q=[0, 0, 0, 1], fov=40, high=0, near=1, far=9)])
    (folder / "scene.json").write_text(json.dumps(scene), encoding="utf-8")
    files = {path.relative_to(folder).as_posix(): sha(path.read_bytes()) for path in folder.rglob("*") if path.is_file()}
    (folder / "read.json").write_text(json.dumps(dict(contract=READ, problems=[], files=files)), encoding="utf-8")
    return folder


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project whose Editor is played by the test: it makes the files that the job names."""
    root = tmp_path / "Game"
    for name in ("Assets", "Packages", "ProjectSettings"):
        (root / name).mkdir(parents=True)
    (root / "Packages/manifest.json").write_text("{}", encoding="utf-8")
    (root / "ProjectSettings/ProjectVersion.txt").write_text(PROJECT_VERSION_TEXT, encoding="utf-8")

    def editor(executable, project, job, log, timeout):
        assert (root / "Assets/GreaWebSceneImport/Editor/GreaWebSceneBuild.cs").is_file()
        told = json.loads(job.read_text(encoding="utf-8"))
        for folder, rows in (("Meshes", told["shapes"]), ("Materials", told["materials"])):
            (root / told["folder"] / folder).mkdir(exist_ok=True)
            for row in rows:
                (root / told["folder"] / folder / row["file"]).write_text(folder, encoding="utf-8")
        (root / told["scene"]).write_text("scene", encoding="utf-8")
        shutil.copy(tmp_path / "read/views/front.png", Path(told["output"]) / "unity-front.png")
        (Path(told["output"]) / "unity.json").write_text(json.dumps(dict(status="ok", objects=2, pipeline="Built-in", colorSpace="Linear", graphics="Metal")), encoding="utf-8")
        return 0

    monkeypatch.setattr(building, "_editor", editor)
    monkeypatch.setattr(building, "editor_path", Path)
    return root


def test_an_import_leaves_only_the_folder_of_the_scene(tmp_path, project):
    told = building.build(written(tmp_path / "read"), project, tmp_path / "out", "Unity", name="Tea")
    assert told["status"] == "ok" and not told["replaced"]
    assert {path.name for path in (project / "Assets").iterdir()} == {"WebScenes"}
    place = project / "Assets/WebScenes/Tea"
    assert sorted(path.name for path in (place / "Materials").iterdir()) == ["Tea-green-2.mat", "Tea-green.mat"]
    assert (place / "Shaders/page0.shader").read_text(encoding="utf-8").startswith('Shader "GREA Web Scene/Tea/page0"')
    assert Path(told["compare"]).is_file()


def test_a_second_import_keeps_the_identity_and_takes_away_what_is_gone(tmp_path, project):
    building.build(written(tmp_path / "read"), project, tmp_path / "out", "Unity", name="Tea")
    place = project / "Assets/WebScenes/Tea"
    (place / "Shaders/page0.shader.meta").write_text("guid: 1", encoding="utf-8")
    shutil.rmtree(tmp_path / "read")
    written(tmp_path / "read", color="blue")
    scene = json.loads((tmp_path / "read/scene.json").read_text(encoding="utf-8"))
    scene["nodes"], scene["materials"] = scene["nodes"][:1], scene["materials"][:1]
    (tmp_path / "read/scene.json").write_text(json.dumps(scene), encoding="utf-8")
    report = json.loads((tmp_path / "read/read.json").read_text(encoding="utf-8"))
    report["files"]["scene.json"] = sha((tmp_path / "read/scene.json").read_bytes())
    (tmp_path / "read/read.json").write_text(json.dumps(report), encoding="utf-8")
    told = building.build(tmp_path / "read", project, tmp_path / "again", "Unity", name="Tea")
    assert told["replaced"]
    assert (place / "Shaders/page0.shader.meta").read_text(encoding="utf-8") == "guid: 1"
    assert "blue" in (place / "Shaders/page0.shader").read_text(encoding="utf-8")
    assert [path.name for path in (place / "Materials").iterdir()] == ["Tea-green.mat"]


def test_work_done_in_unity_is_not_overwritten(tmp_path, project):
    building.build(written(tmp_path / "read"), project, tmp_path / "out", "Unity", name="Tea")
    ink = project / "Assets/WebScenes/Tea/Materials/Tea-green.mat"
    ink.write_text("a warmer green", encoding="utf-8")
    with pytest.raises(DevelopmentError) as error:
        building.build(tmp_path / "read", project, tmp_path / "again", "Unity", name="Tea")
    assert error.value.code == "WEB_SCENE_EDITED" and ink.read_text(encoding="utf-8") == "a warmer green"
    building.build(tmp_path / "read", project, tmp_path / "third", "Unity", name="Tea", replace_edited=True)
    assert (tmp_path / "third/before/Materials/Tea-green.mat").read_text(encoding="utf-8") == "a warmer green"


def test_a_failed_import_leaves_the_project_as_it_was(tmp_path, project, monkeypatch):
    def broken(executable, project, job, log, timeout):
        (job.parent / "unity.json").write_text(json.dumps(dict(status="failed", stage="shaders", message="page0.shader(3): syntax error")), encoding="utf-8")
        return 1

    good = building._editor
    monkeypatch.setattr(building, "_editor", broken)
    with pytest.raises(DevelopmentError) as error:
        building.build(written(tmp_path / "read"), project, tmp_path / "out", "Unity", name="Tea")
    assert "shaders: page0.shader(3): syntax error" in error.value.message
    assert not list((project / "Assets").iterdir())
    monkeypatch.setattr(building, "_editor", good)
    building.build(tmp_path / "read", project, tmp_path / "good", "Unity", name="Tea")
    before = building._state(project / "Assets/WebScenes/Tea")
    monkeypatch.setattr(building, "_editor", broken)
    with pytest.raises(DevelopmentError):
        building.build(tmp_path / "read", project, tmp_path / "bad", "Unity", name="Tea")
    assert building._state(project / "Assets/WebScenes/Tea") == before


def test_a_folder_of_somebody_else_is_not_touched(tmp_path, project):
    place = project / "Assets/WebScenes/Tea"
    place.mkdir(parents=True)
    (place / "mine.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(DevelopmentError) as error:
        building.build(written(tmp_path / "read"), project, tmp_path / "out", "Unity", name="Tea")
    assert error.value.code == "WEB_SCENE_TARGET" and (place / "mine.txt").is_file()


@pytest.mark.parametrize("options, code", [(dict(name="../Tea"), "WEB_SCENE_NAME"), (dict(name="Tea", folder="Packages"), "WEB_SCENE_TARGET"), (dict(name="Tea", folder="Assets/../../x"), "WEB_SCENE_TARGET")])
def test_only_a_folder_below_assets_is_written(tmp_path, project, options, code):
    with pytest.raises(DevelopmentError) as error:
        building.build(written(tmp_path / "read"), project, tmp_path / "out", "Unity", **options)
    assert error.value.code == code


def test_files_changed_after_reading_are_refused(tmp_path, project):
    source = written(tmp_path / "read")
    (source / "meshes.bin").write_bytes(bytes(47))
    with pytest.raises(DevelopmentError) as error:
        building.build(source, project, tmp_path / "out", "Unity", name="Tea")
    assert error.value.code == "WEB_SCENE_READ_CHANGED"


def test_a_picture_that_differs_is_pointed_out(tmp_path):
    from PIL import Image

    source = written(tmp_path / "read")
    (tmp_path / "out").mkdir()
    Image.new("RGB", (8, 8), "black").save(tmp_path / "out/unity-front.png")
    [row] = building._views(json.loads((source / "scene.json").read_text(encoding="utf-8")), source, tmp_path / "out")
    assert row["look"] and row["points"] == 85


# ---------- in Unity ----------

@pytest.mark.skipif(os.environ.get("GREA_RUN_UNITY_PLAYER_TESTS") != "1", reason="native Editor gate")
def test_the_garden_looks_the_same_in_unity(garden, tmp_path):
    from grea.features.workflow.editors import find_editor

    editor = find_editor()
    if not editor:
        pytest.skip("needs the supported Unity")
    root = tmp_path / "Game"
    for name in ("Assets", "Packages", "ProjectSettings"):
        (root / name).mkdir(parents=True)
    (root / "Packages/manifest.json").write_text('{"dependencies": {"com.unity.modules.imageconversion": "1.0.0", "com.unity.modules.jsonserialize": "1.0.0"}}', encoding="utf-8")
    (root / "ProjectSettings/ProjectVersion.txt").write_text(PROJECT_VERSION_TEXT, encoding="utf-8")
    reading.read(garden / "site", tmp_path / "read", size="300x500")
    told = building.build(tmp_path / "read", root, tmp_path / "out", editor, name="Garden")
    assert told["status"] == "ok" and len(told["views"]) == 3
    assert all(row["points"] < 4 for row in told["views"])
    metas = {path.name: path.read_bytes() for path in (root / "Assets/WebScenes/Garden").rglob("*.meta")}
    again = building.build(tmp_path / "read", root, tmp_path / "again", editor, name="Garden")
    assert again["replaced"]
    now = {path.name: path.read_bytes() for path in (root / "Assets/WebScenes/Garden").rglob("*.meta")}
    assert {name: now.get(name) for name in metas} == metas
