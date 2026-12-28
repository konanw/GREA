"""A whole LayaAir game: packages and downloads laid together, then converted into one Unity project."""

import io
import json
from pathlib import Path

import brotli
import pytest
from PIL import Image

from grea.contracts.flow import EXIT
from grea.features.project import laya_game as importing
from grea.features.source import laya_game
from grea.features.workflow import laya_game as flow
from grea.kernel.errors import DevelopmentError
from grea.recovery.laya import game, loose

from features.workflow.test_to_project import cli
from recovery import fairygui_sample, laya_sample
from recovery.test_package import wxpackage

SERVER = "https://cdn.example.org/build_12/client/"
SKELETON = dict(skeleton=dict(hash="x", spine="3.8.99", width=8, height=8), bones=[dict(name="root")], slots=[dict(name="body", bone="root", attachment="body")],
                skins=[dict(name="default", attachments=dict(body=dict(body=dict(width=8, height=8))))], animations=dict(idle=dict()))
ENGINE = 'window.Laya=e;Laya.version="2.13.0";Laya.init(1,1);load("res/hall/Room/Room.lh");load("res/atlas/icons.atlas");load("res/ui/"+n);load("res/sound/hit.mp3")'


def picture(size, color=(200, 40, 40, 255)):
    out = io.BytesIO()
    Image.new("RGBA", size, color).save(out, "PNG")
    return out.getvalue()


def cache(folder, files):
    folder.mkdir()
    entries = {}
    for index, (url, raw) in enumerate(files.items()):
        (folder / f"{index}.bin").write_bytes(raw)
        entries[SERVER + url + "?v=3"] = {"url": f"wxfile://usr/gamecaches/{index}.bin"}
    (folder / "cacheList.json").write_text(json.dumps({"files": entries}))
    return folder


@pytest.fixture
def sample(tmp_path):
    """(packages, downloads) of a self-made game."""
    world = laya_sample.exported(tmp_path / "world")
    ui = fairygui_sample.write(tmp_path / "ui")
    packages = tmp_path / "packages"
    packages.mkdir()
    (packages / "main.wxapkg").write_bytes(wxpackage({"/game.js": ENGINE.encode(), "/game.json": b"{}", "/res/tables/level.json": brotli.compress(b'[{"id": 1}]')}))
    room = {"/" + path.relative_to(world).as_posix(): path.read_bytes() for path in sorted(world.rglob("*")) if path.is_file() and path.name != "Start.ls"}
    (packages / "sub.wxapkg").write_bytes(wxpackage({"/game.json": b"{}", **room}))
    frames = {"coin.png": dict(frame=dict(x=1, y=0, w=2, h=3, idx=0), sourceSize=dict(w=4, h=5), spriteSourceSize=dict(x=1, y=2)), "../out.png": dict(frame=dict(x=0, y=0, w=1, h=1, idx=0))}
    page = "\r\nhero.png\r\nsize: 8,8\r\nformat: RGBA8888\r\nfilter: Linear,Linear\r\nrepeat: none\r\nbody\r\n  rotate: false\r\n  xy: 0, 0\r\n  size: 8, 8\r\n  orig: 8, 8\r\n  offset: 0, 0\r\n  index: -1\r\n"
    downloads = cache(tmp_path / "gamecaches", {
        "res/atlas/icons.atlas": json.dumps(dict(frames=frames, meta=dict(image="icons.png", prefix="icons/"))).encode(), "res/atlas/icons.png": picture((8, 8)),
        "res/spine/hero.atlas": page.encode(), "res/spine/hero.png": picture((8, 8)), "res/spine/hero.json": json.dumps(SKELETON).encode(),
        "res/pic/back.png": picture((6, 6)), "res/sound/hit.mp3": b"ID3", "res/view/Main.scene": b'{"type":"Scene","props":{"width":750},"compId":2,"child":[]}',
        **{f"res/ui/{path.name}": path.read_bytes() for path in sorted((ui / "res/ui").iterdir())}})
    return packages, downloads


def test_the_place_of_a_file_in_the_game_comes_from_the_code():
    paths, first = laya_game.named_paths(['load("res/a/one.lh");load("res/"+x);v="image/png"'])
    names = ["build/v1/res/a/one.lh", "build/v1/res/b/two.lh", "build/v1/res/c.png"]
    assert laya_game.server_depth(names, paths, first) == 2
    assert laya_game.server_depth(["build/v1/res/a/one.lh"], paths, first) == 2
    assert laya_game.server_depth(["x/y/a/one.bin", "x/y/b/two.bin"], set(), {}) == 2  # nothing names them: what they share goes


def test_packages_and_downloads_become_one_project(sample, tmp_path):
    packages, downloads = sample
    status, receipt = cli("source", "convert-laya-game", "--source", packages, "--remote", downloads, "--output", tmp_path / "out")
    assert status == 1, receipt
    result, project = receipt["result"], tmp_path / "out/UnityProject"
    assert (tmp_path / "out/Source/res/atlas/icons.atlas").is_file() and result["source"]["olderVersions"] == 0
    assert set(result["parts"]) == {"interface", "world", "loose"}
    counts = result["parts"]["loose"]["counts"]
    assert {name: counts[name] for name in ("atlases", "atlasPictures", "pictures", "sounds", "spine", "tables")} == dict(atlases=1, atlasPictures=1, pictures=1, sounds=1, spine=1, tables=1)
    assert result["parts"]["loose"]["gaps"] == {"laya-interface": 1}
    content = project / "Assets/Game/Content"
    coin = Image.open(content / "Sprites/Atlas/res/atlas/icons/coin.png")
    assert coin.size == (4, 5) and coin.getpixel((1, 2))[3] == 255 and coin.getpixel((0, 0))[3] == 0
    assert json.loads((content / "Spine/res/spine/hero/hero.json").read_text())["skeleton"]["spine"].startswith("4.3")
    assert json.loads((content / "Config/Tables/res/tables/level.json").read_text()) == [{"id": 1}]
    assert not list(content.rglob("wood_2.png")) and not list((content / "Images/Runtime").rglob("*_atlas0.png"))  # nothing is converted twice
    manifest = json.loads((project / "Packages/manifest.json").read_text())["dependencies"]
    assert {"com.unity.ugui", "com.unity.render-pipelines.universal"} <= set(manifest)
    assert (project / "ProjectSettings/EditorSettings.asset").is_file()


def test_the_newest_of_several_downloads_is_used(tmp_path):
    import os
    from grea.features.analyze.remote import RemoteFiles

    folder = tmp_path / "cache"
    folder.mkdir()
    entries = {}
    for index, version in enumerate(("1", "2")):
        path = folder / f"{index}.bin"
        path.write_text(version)
        os.utime(path, (1000 + index, 1000 + index))
        entries[f"{SERVER}res/a.json?v={version}"] = {"url": f"wxfile://usr/gamecaches/{index}.bin"}
    (folder / "cacheList.json").write_text(json.dumps({"files": entries}))
    rows, older = laya_game.downloads(RemoteFiles([folder]), ['x="res/a.json";y="res/"'])
    assert [(name, path.read_text()) for name, path in rows] == [("res/a.json", "2")] and older == 1


def test_a_source_without_content_is_refused(tmp_path):
    (tmp_path / "source").mkdir()
    (tmp_path / "source/game.js").write_text("1")
    with pytest.raises(DevelopmentError, match="LAYA_NOT_FOUND"):
        game.convert(tmp_path / "source", tmp_path / "project")


def test_spine_pages():
    assert loose.spine_pages("a.png\nsize: 1,1\nbody\n  xy: 0, 0\n\nb.png\nsize: 1,1\n") == ["a.png", "b.png"]


def test_the_flow_stops_after_the_conversion_and_says_what_is_left(sample, tmp_path):
    packages, downloads = sample
    editor = tmp_path / "Unity"
    editor.write_text("")
    editor.chmod(0o755)
    run = tmp_path / "run"
    status, receipt = cli("workflow", "to-project", "--source", packages, "--remote", downloads, "--output", run, "--editor-path", editor, "--stop-after", "convert")
    result = receipt["result"]
    assert status in EXIT.values() and result["steps"][1]["status"] == "ok", receipt
    assert result["inferred"][0]["value"] == "LayaAir 2.13.0" and [row["id"] for row in result["steps"]] == ["identify", "convert", "import", "check"]
    assert {"SCRIPTS_NOT_CONVERTED", "WORLD_GAPS", "LOOSE_GAPS"} <= {row["code"] for row in result["followUps"]}
    assert Path(result["steps"][1]["outputs"]["project"], "Assets/Game/Editor/Conversion/world-plan.json").is_file()


def verification(**changes):
    run = dict(status="completed", unity="6000.7.1f1", prefabs=2, scenes=1, nodes=5, missingScripts=0, missingReferences=0, problems=[])
    return {"world": dict(**{"import": dict(run)}, verification=dict(run, **changes))}


@pytest.mark.parametrize("changes, status, judged", [({}, "completed", "ok"), (dict(missingReferences=1), "completed_with_problems", "partial")])
def test_import_counts_what_was_opened_again(tmp_path, monkeypatch, changes, status, judged):
    candidate, editor = tmp_path / "UnityProject", tmp_path / "Unity"
    (candidate / "ProjectSettings").mkdir(parents=True)
    (candidate / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 6000.7.1f1")
    editor.write_text("")
    monkeypatch.setattr(game, "build", lambda project, editor, seconds: verification(**changes))
    args = importing.command().parser.parse_args(["--candidate", str(candidate), "--output", str(tmp_path / "step/output"), "--editor-path", str(editor)])
    (tmp_path / "step").mkdir()
    result, code = importing._import(args)
    assert (result["status"], code) == (status, int(status != "completed")) and result["counts"]["prefabs"] == 2
    outcome = flow.import_judge({}, None, tmp_path / "step")
    assert outcome.status == judged and outcome.outputs["project"] == str(tmp_path / "step/output/UnityProject")


def test_a_failed_import_keeps_its_reason(tmp_path, monkeypatch):
    candidate, editor = tmp_path / "UnityProject", tmp_path / "Unity"
    (candidate / "ProjectSettings").mkdir(parents=True)
    (candidate / "ProjectSettings/ProjectVersion.txt").write_text("1")
    editor.write_text("")

    def broken(project, editor, seconds):
        raise DevelopmentError("UNITY_IMPORT_FAILED", "log", "Package could not be resolved")

    monkeypatch.setattr(game, "build", broken)
    (tmp_path / "step").mkdir()
    with pytest.raises(DevelopmentError):
        importing._import(importing.command().parser.parse_args(["--candidate", str(candidate), "--output", str(tmp_path / "step/output"), "--editor-path", str(editor)]))
    outcome = flow.import_judge({}, None, tmp_path / "step")
    assert outcome.status == "error" and outcome.retry and outcome.failure["code"] == "UNITY_IMPORT_FAILED"
