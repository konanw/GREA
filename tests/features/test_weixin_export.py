"""weixin-export with a stand-in Editor and a stand-in converter: what stops it, which corrections it makes and that two exports are the same.

Every registered correction has a test that it stops when the converter or the engine script is not the one it was made for.
"""

import contextlib
import io
import json
import os
from dataclasses import replace
from xml.etree import ElementTree

import pytest
from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.weixin import EXPORT_DOCUMENT
from grea.development.unity import VERSION
from grea.features.build import weixin_check, weixin_export, weixin_patches, weixin_recipes
from grea.kernel.errors import DevelopmentError
from tests.features import test_release_build as release
from tests.features import weixin_samples as made

project, editor, unix = release.project, release.editor, release.unix
REAL = weixin_recipes.RECIPES[0]
SOUND = "_JS_Sound_Init"
CHANGES = ([(name, one) for name, rows in REAL.sdk.items() for one in rows] + [("framework.js", one) for one in REAL.script]
           + [("game.js", one) for one in REAL.start])
LIBRARIES = sorted(REAL.texture_library.values())

# Stands in for Unity in the second run: the converter's output is made from the files of the Player.
CONVERTER = '''
if sys.argv[sys.argv.index("-executeMethod") + 1] == "GreaReleaseWeixin.Run":
    folder = Path(job["folder"])
    stage = json.loads((project / "Assets/converter.json").read_text())
    build = folder / "webgl/Build"
    assert sorted(path.name for path in build.iterdir()) == ["webgl.data", "webgl.framework.js", "webgl.loader.js", "webgl.wasm"]
    assert (project / "Packages/com.qq.weixin.minigame/Runtime/WXRuntimeExtDef.cs").read_text().count("GetHashCode") == 1
    game = folder / "minigame"
    for name, text in stage["files"].items():
        (game / name).parent.mkdir(parents=True, exist_ok=True)
        (game / name).write_text(text)
    if stage["succeeded"] and stage["hasData"]:
        import shutil
        (game / "data-package").mkdir(exist_ok=True)
        shutil.copyfile(build / "webgl.data", game / "data-package/1.data.bin")
        (game / "wasmcode").mkdir(exist_ok=True)
        shutil.copyfile(build / "webgl.wasm", game / "wasmcode/1.wasm.br")
    Path(job["report"]).write_text(json.dumps(dict(succeeded=stage["succeeded"], error=stage["error"], unmatched=stage["unmatched"], errors=[])))
    sys.exit(0 if stage["succeeded"] else 1)
'''


def script(leave_out=(), twice=()):
    """An engine script with every text the corrections look for."""
    rows = [one.old for one in REAL.script if one.id not in leave_out] + [one.old for one in REAL.script if one.id in twice]
    return "\n".join(rows) + "\n"


def converter_files(folder):
    texts = {"Editor/WXConvertCore.cs": "", "Runtime/WXRuntimeExtDef.cs": "", "LICENSE": "MIT", "package.json": '{"version": "0.1.1"}',
             "Runtime/Baker/Resources/a.shader": "left out", "Editor/Brotli/macos/brotli": "\0tool"}
    for name, rows in REAL.sdk.items():
        texts[name] = "before\n" + "\n".join(one.old for one in rows) + "\nafter\n"
    for name in LIBRARIES:
        texts[name] = "platformData:\n" + weixin_recipes.TEXTURES.old + "\n"
    for name, text in texts.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text.encode())
    return folder


@pytest.fixture
def sdk(tmp_path, monkeypatch):
    """A converter made for this test, registered in place of the real one."""
    folder = converter_files(tmp_path / "sdk")
    found = weixin_patches.sdk_sha256(weixin_patches.sdk_files(folder))
    recipe = replace(REAL, sdk_sha256=found, unmatched=frozenset({weixin_patches.fingerprint("known rule")}))
    monkeypatch.setattr(weixin_patches, "RECIPES", (recipe,))
    monkeypatch.setattr(weixin_patches, "lower", lambda *_: None)
    monkeypatch.setenv(weixin_check.APP_ID_VARIABLE, made.FAKE_ID)
    monkeypatch.delenv(weixin_recipes.SDK_VARIABLE, raising=False)
    return folder


@pytest.fixture
def game(project, editor):
    """The stand-in Editor of the release tests, with a program and data that weixin-check can read, and the converter's run."""
    fake = editor.read_text()
    fake = fake.replace('mode = (project', CONVERTER + 'mode = (project', 1)
    editor.write_text(fake)
    (project / "ProjectSettings/ProjectSettings.asset").write_text(
        "PlayerSettings:\n  productName: Paper Boat\n  defaultScreenOrientation: 0\n  m_ActiveColorSpace: 1\n")
    stage(project)
    return project


def stage(project, succeeded=True, error="", unmatched=("known rule",), has_data=True, framework=None, files=None):
    texts = {
        "game.js": 'import "./wx-game-kit/index";\nimport commFrameWork from "./framework";\n', "framework.js": script() if framework is None else framework,
        "game.json": json.dumps(dict(deviceOrientation="portrait", subpackages=[dict(name="wasmcode", root="wasmcode/"), dict(name="data-package", root="data-package/")])),
        "project.config.json": json.dumps(dict(appid="", projectname="game", setting=dict(es6=True))),
        "wx-game-kit/config.json": json.dumps(dict(project=dict(app=dict(name="game", appID="")))),
        "unity-sdk/index.js": "never loaded", "webgl.wasm.symbols.unityweb": "names", **(files or {})}
    (project / "Assets/converter.json").write_text(json.dumps(dict(files=texts, succeeded=succeeded, error=error, unmatched=list(unmatched), hasData=has_data)))


def cli(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route([str(arg) for arg in args])
    text = output.getvalue()
    assert made.FAKE_ID not in text
    return code, json.loads(text)


def run(game, sdk, editor, output, *more):
    return cli("build", "weixin-export", "--project", game, "--sdk", sdk, "--editor-path", editor, "--output", output, *more)


# -- one run ----------------------------------------------------------------------------------------------------------


@unix
def test_one_command_makes_a_package_and_two_exports_give_the_same_document(game, sdk, editor, tmp_path):
    before = release.files(game)
    code, answer = run(game, sdk, editor, tmp_path / "one")
    assert answer["result"], answer["error"]
    result = answer["result"]
    # The stand-in program is not a real one, so weixin-check has to refuse it: an export never hides a failed check.
    assert code == 1 and result["verdict"] == "failed" and any(text.startswith("code.size") for text in result["problems"])
    assert result["checks"] == dict(package="failed", size="within", devtools="not_run", phone="not_run")
    assert run(game, sdk, editor, tmp_path / "deeper/two")[0] == 1
    one, two = ((tmp_path / name / "weixin-export.json").read_bytes() for name in ("one", "deeper/two"))
    assert one == two
    document = json.loads(one)
    Draft202012Validator(EXPORT_DOCUMENT).validate(document)
    assert str(tmp_path) not in one.decode() and made.FAKE_ID not in one.decode()
    assert release.files(game) == before
    package = tmp_path / "one/minigame"
    assert not (package / "unity-sdk").exists() and not (package / "webgl.wasm.symbols.unityweb").exists()
    settings = json.loads((package / "project.config.json").read_text())
    assert settings["appid"] == made.FAKE_ID and settings["projectname"] == "Paper Boat"
    assert json.loads((package / "game.json").read_text())["iOSHighPerformance+"] is True
    # The AppID is in the package and in no log, job or report beside it.
    for path in (tmp_path / "one").rglob("*"):
        if path.is_file() and not path.is_relative_to(package) and not path.is_relative_to(tmp_path / "one/workspace"):
            assert made.FAKE_ID.encode() not in path.read_bytes(), path


@unix
def test_the_editor_gets_what_the_converter_needs_before_the_build(game, sdk, editor, tmp_path):
    (game / "Packages/com.qq.weixin.minigame").mkdir()
    (game / "Packages/com.qq.weixin.minigame/own.cs").write_text("an older copy in the project")
    release.configure(game, weixin=dict(memoryMegabytes=320, orientation="landscape", defines=["MY_WEIXIN"]))
    run(game, sdk, editor, tmp_path / "out")
    first, second = (json.loads((tmp_path / "out/logs" / name).read_text()) for name in ("job.json", "weixin-job.json"))
    assert "EXPORTED_FUNCTIONS=_main," in first["emscriptenArgs"] and "TOTAL_MEMORY=320MB" in first["emscriptenArgs"] and first["defines"] == ["MY_WEIXIN"]
    assert (second["orientation"], second["memoryMegabytes"]) == ("Landscape", 320)
    installed = tmp_path / "out/workspace/Packages/com.qq.weixin.minigame"
    assert not (installed / "own.cs").exists() and not (installed / "Runtime/Baker").exists() and os.access(installed / "Editor/Brotli/macos/brotli", os.X_OK)
    linear, gamma = (installed / REAL.texture_library[name] for name in ("linear", "gamma"))
    assert linear.read_text().endswith("enabled: 1\n") and gamma.read_text().endswith("enabled: 0\n")


@unix
@pytest.mark.parametrize("change, code, status, text", [
    (dict(succeeded=False, error="DoExport returned BUILD_WEBGL_FAILED"), "WEIXIN_CONVERT_FAILED", 2, "BUILD_WEBGL_FAILED"),
    (dict(has_data=False), "WEIXIN_CONVERT_FAILED", 2, "首资源包"),
    (dict(unmatched=["known rule", "another rule"]), "WEIXIN_RULES", 3, "another rule"),
    (dict(framework=script(leave_out=["script.start-order"])), "WEIXIN_PATCH", 3, "script.start-order")])
def test_a_conversion_that_went_wrong_is_not_reported_as_a_package(game, sdk, editor, tmp_path, change, code, status, text):
    stage(game, **change)
    exit_code, answer = run(game, sdk, editor, tmp_path / "out")
    assert (exit_code, answer["error"]["code"]) == (status, code) and text in answer["error"]["message"]
    assert not (tmp_path / "out/weixin-export.json").exists()


# -- before the build -------------------------------------------------------------------------------------------------


@unix
def test_everything_that_is_missing_is_named_at_once(game, sdk, editor, tmp_path, monkeypatch):
    monkeypatch.delenv(weixin_check.APP_ID_VARIABLE)
    settings = game / "ProjectSettings/ProjectSettings.asset"
    settings.write_text(settings.read_text().replace("defaultScreenOrientation: 0", "defaultScreenOrientation: 4"))
    (game / "Assets/Pipeline.asset").write_text("%YAML 1.1\nMonoBehaviour:\n    m_UseExposure: 1\n")
    (game / "Assets/StreamingAssets").mkdir()
    (game / "Assets/StreamingAssets/list.txt").write_text("a")
    (game / "ProjectSettings/EditorBuildSettings.asset").write_text("m_Scenes: []\n")
    code, answer = cli("build", "weixin-export", "--project", game, "--editor-path", editor, "--output", tmp_path / "out")
    message = answer["error"]["message"]
    assert code == 3 and answer["error"]["code"] == "WEIXIN_PREREQUISITES" and "还缺 6 样" in message
    for word in ("Assets/Boot.unity", weixin_recipes.SDK_VARIABLE, weixin_check.APP_ID_VARIABLE, "weixin.orientation", "Assets/Pipeline.asset", "weixin.cdn"):
        assert word in message
    assert not (tmp_path / "out").exists()


@unix
def test_files_for_the_server_are_laid_out_and_listed(game, sdk, editor, tmp_path):
    release.configure(game, weixin=dict(cdn="https://cdn.example.com/game"))
    player = tmp_path / "out/player/StreamingAssets"
    editor.write_text(editor.read_text().replace('(out.parent / "index.html")', '(out.parent / "StreamingAssets").mkdir(); (out.parent / "StreamingAssets/a.bundle").write_bytes(b"a")\n    (out.parent / "index.html")'))
    run(game, sdk, editor, tmp_path / "out")
    document = json.loads((tmp_path / "out/weixin-export.json").read_text())
    assert player.is_dir() and [row["path"] for row in document["remote"]] == ["StreamingAssets/a.bundle"]
    assert (tmp_path / "out/cdn/StreamingAssets/a.bundle").read_bytes() == b"a" and document["parameters"]["hasCdn"] is True
    release.configure(game)
    assert run(game, sdk, editor, tmp_path / "none")[1]["error"]["code"] == "WEIXIN_CDN"


@unix
def test_own_scripts_run_before_the_engine_and_yooasset_is_kept(game, sdk, editor, tmp_path):
    run(game, sdk, editor, tmp_path / "out")
    package = tmp_path / "out/minigame"
    lines = (package / "game.js").read_text().splitlines()
    assert lines[1:] == ["import './grea-calls';", "import './grea-files';", "import './grea-screen';", 'import commFrameWork from "./framework";']
    assert all((package / name).is_file() for name in weixin_recipes.SCRIPTS)
    link = (tmp_path / "out/workspace/Assets/GreaRelease/Weixin/link.xml").read_text()
    assert ElementTree.fromstring(link).find("assembly").get("ignoreIfMissing") == "1" and link.count("FileSystem") == 3


@unix
def test_an_update_lists_only_new_files_and_names_overwritten_ones(game, sdk, editor, tmp_path):
    release.configure(game, weixin=dict(cdn="https://cdn.example.com/game"), contentBuild="Game.Build", remote=["ServerData"])
    (game / "Assets/remote.txt").write_text("ServerData")
    run(game, sdk, editor, tmp_path / "one")
    result = run(game, sdk, editor, tmp_path / "two", "--previous", tmp_path / "one/weixin-export.json")[1]["result"]
    assert result["update"] == dict(files=[], bytes=0, total=3, overwritten=[]) and result["remote"]["files"] == 3
    assert (tmp_path / "two/cdn/ServerData/bundles/b0.bundle").is_file()
    rows = json.loads((tmp_path / "two/weixin-export.json").read_text())["remote"]
    changed = [dict(rows[0], sha256="0" * 64), rows[1], dict(rows[2], path="ServerData/new.bundle")]
    assert weixin_export.new_files(changed, tmp_path / "one/weixin-export.json") == dict(
        files=["ServerData/new.bundle"], bytes=rows[2]["bytes"], total=3, overwritten=[rows[0]["path"]])


@unix
def test_files_the_build_makes_again_with_other_content_are_named(game, sdk, editor, tmp_path):
    (game / "Assets/table.json").write_text("as committed")
    assert run(game, sdk, editor, tmp_path / "same")[1]["result"]["generated"] == []
    editor.write_text(editor.read_text().replace("report = dict(stage", '(project / "Assets/table.json").write_text("made from newer sources")\nreport = dict(stage', 1))
    assert run(game, sdk, editor, tmp_path / "other")[1]["result"]["generated"] == ["Assets/table.json"]


# -- versions ---------------------------------------------------------------------------------------------------------


def test_the_recipe_is_for_the_unity_this_version_builds_with():
    assert {one.unity for one in weixin_recipes.RECIPES} == {VERSION}, "check every correction on the new Unity, then register it"
    names = [one.id for _, one in CHANGES]
    assert len(set(names)) == len(names) and all(one.old != one.new for _, one in CHANGES)


def refused(code, operation, *args):
    with pytest.raises(DevelopmentError) as caught:
        operation(*args)
    assert (caught.value.code, caught.value.status) == (code, "blocked")
    return caught.value.message


def test_another_converter_is_refused_by_its_content_whatever_its_version_says(sdk):
    recipe, _ = weixin_patches.recipe_for(sdk, REAL.emscripten)
    source = sdk / "Editor/WXConvertCore.cs"
    source.write_bytes(source.read_bytes().replace(b"\n", b"\r\n"))  # Git on Windows
    assert weixin_patches.recipe_for(sdk, REAL.emscripten)[0] == recipe
    source.write_text(source.read_text() + "// newer")
    assert REAL.commit in refused("WEIXIN_SDK_VERSION", weixin_patches.recipe_for, sdk, REAL.emscripten)
    refused("WEIXIN_SDK", weixin_patches.recipe_for, sdk / "Runtime", REAL.emscripten)


def test_another_engine_is_refused(sdk, monkeypatch):
    assert "5.0.0" in refused("WEIXIN_RECIPE", weixin_patches.recipe_for, sdk, "5.0.0")
    monkeypatch.setattr(weixin_patches, "VERSION", "7000.0.1f1")
    assert "7000.0.1f1" in refused("WEIXIN_RECIPE", weixin_patches.recipe_for, sdk, REAL.emscripten)


@pytest.mark.parametrize("place, one", CHANGES, ids=[one.id for _, one in CHANGES])
def test_every_correction_stops_on_another_version(place, one):
    text = f"before {one.needs or ''} {one.old} after"
    made_text, rows = weixin_patches.change(text, [one], place)
    assert one.new in made_text and rows == [dict(id=one.id, purpose=one.purpose, state="applied")]
    for other in (f"before {one.needs or ''} after", text + one.old):
        assert one.id in refused("WEIXIN_PATCH", weixin_patches.change, other, [one], place)


@pytest.mark.parametrize("name", LIBRARIES)
def test_the_texture_library_stops_on_another_version(sdk, name):
    recipe, files = weixin_patches.recipe_for(sdk, REAL.emscripten)
    space = next(key for key, value in REAL.texture_library.items() if value == name)
    weixin_patches.Converter(recipe, files, space, {}, {})
    refused("WEIXIN_PATCH", weixin_patches.Converter, recipe, {**files, name: b"another layout"}, space, {}, {})


def test_a_rule_of_the_converter_may_only_find_nothing_when_its_part_is_not_used():
    recipe = replace(REAL, unmatched=frozenset({weixin_patches.fingerprint("old")}), unmatched_without={"_Web": frozenset({weixin_patches.fingerprint("web")})})
    assert weixin_patches.unknown_rules(recipe, ["old", "web"], "function _Sound") == []
    assert weixin_patches.unknown_rules(recipe, ["old", "web"], "function _Web") == ["web"]


def test_a_correction_for_a_part_the_game_does_not_use_is_reported():
    text = script(leave_out=["script.sound-start"])
    assert SOUND not in text
    rows = weixin_patches.change(text, REAL.script, "framework.js")[1]
    assert [row["id"] for row in rows if row["state"] == "not_needed"] == ["script.sound-start"]
