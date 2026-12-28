"""Background test Players: the project stays untouched, the copy is prepared, and the startup check reports what it saw."""

import json
import os
import plistlib
import sys
from pathlib import Path

import pytest

from grea.development import build_player, unity
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import encoded, sha

macos = pytest.mark.skipif(sys.platform != "darwin", reason="Copies with clonefile and signs with codesign")
posix = pytest.mark.skipif(os.name == "nt", reason="The stand-in programs are POSIX scripts")
SETTINGS = """PlayerSettings:
  productName: My Game 2
  scriptingBackend:
    Android: 1
    Standalone: 1
  il2cppCompilerConfiguration: {}
"""


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8", newline="\n")
    return path


def unity_project(root, scenes=("Boot",), enabled=()):
    write(root / "ProjectSettings/ProjectVersion.txt", f"m_EditorVersion: {unity.VERSION}\n")
    write(root / "ProjectSettings/ProjectSettings.asset", SETTINGS)
    rows = "".join(f"  - enabled: {on}\n    path: Assets/Scenes/{name}.unity\n    guid: 0\n" for name, on in enabled)
    write(root / "ProjectSettings/EditorBuildSettings.asset", "EditorBuildSettings:\n  m_Scenes:\n" + rows)
    write(root / "Packages/manifest.json", {"dependencies": {"com.unity.ugui": "2.7.0"}})
    for name in scenes:
        write(root / f"Assets/Scenes/{name}.unity", "%YAML 1.1\n")
    return root


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_start_scenes_come_from_one_clear_source(tmp_path):
    listed = unity_project(tmp_path / "a", ("Boot", "Main", "Old"), [("Main", 1), ("Old", 0), ("Gone", 1), ("Boot", 1)])
    assert build_player.scenes(listed)[0] == ["Assets/Scenes/Main.unity", "Assets/Scenes/Boot.unity"]
    boot = unity_project(tmp_path / "b", ("Boot", "Preview"), [("Boot", 0)])
    assert build_player.scenes(boot)[0] == ["Assets/Scenes/Boot.unity"]
    assert build_player.scenes(unity_project(tmp_path / "c", ("Level",)))[0] == ["Assets/Scenes/Level.unity"]
    chosen, _, candidates = build_player.scenes(unity_project(tmp_path / "d", ("One", "Two")))
    assert not chosen and candidates == ["Assets/Scenes/One.unity", "Assets/Scenes/Two.unity"]


def test_product_names_become_plain_file_names(tmp_path):
    project = unity_project(tmp_path / "a")
    assert build_player.product_name(project) == "MyGame2"
    write(project / "ProjectSettings/ProjectSettings.asset", "  productName: \"\\u6e38\\u620f\"\n")
    assert build_player.product_name(project) == "u6e38u620f"
    write(project / "ProjectSettings/ProjectSettings.asset", "  productName: 123\n")
    assert build_player.product_name(project) == "Game"


def test_only_the_macos_backend_is_changed(tmp_path):
    project = unity_project(tmp_path / "a")
    assert build_player._mono(project)
    assert (project / "ProjectSettings/ProjectSettings.asset").read_text(encoding="utf-8") == SETTINGS.replace("Standalone: 1", "Standalone: 0")
    assert not build_player._mono(project)


EDITOR = """#!{python}
import pathlib, sys
project = pathlib.Path(sys.argv[sys.argv.index("-projectPath") + 1])
assert (project / "Assets/GreaViewport/GreaViewport.asmdef").is_file()
pathlib.Path(sys.argv[sys.argv.index("-logFile") + 1]).write_text("opened")
(project / "Assets/Scenes.meta").write_text("guid: 0")
if "-executeMethod" in sys.argv:
    (project / "Assets/Content.txt").write_text(sys.argv[sys.argv.index("-executeMethod") + 1])
sys.exit({code})
"""


def editor(root, code=0):
    path = write(root / "Unity", EDITOR.format(python=sys.executable, code=code))
    path.chmod(0o755)
    return path


@macos
def test_copy_prepares_a_project_without_touching_the_original(tmp_path):
    project = unity_project(tmp_path / "project")
    shared = tmp_path / "shared/tool"
    write(shared / "package.json", {"name": "com.example.tool"})
    write(project / "Packages/manifest.json", {"dependencies": {"com.example.tool": "file:../../shared/tool",
                                                                "com.unity.modules.ui": "1.0.0"}})
    write(project / "Packages/packages-lock.json", {"dependencies": {}})
    for name in ("Library/ArtifactDB", "Library/Bee/old.dag", "Temp/x", "Builds/old", ".git/HEAD", "My.sln", "Tools/pack.json"):
        write(project / name, "x")
    before, outside = files(project), files(shared)
    result = build_player.copy_project(project, tmp_path / "out", editor(tmp_path), 60)
    assert files(project) == before and files(shared) == outside
    copy = Path(result["project"])
    assert (copy / "Library/ArtifactDB").is_file() and not (copy / "Library/Bee").exists() and not (copy / "Temp").exists()
    assert result["notCopied"] == ["Builds", "My.sln", "Temp"] and result["importCacheCopied"]
    assert result["changes"] == dict(addedModules=["com.unity.modules.audio", "com.unity.modules.imageconversion"],
                                     embeddedPackages=["com.example.tool"], monoInsteadOfIl2cpp=True, stepRunner="no-ugui")
    assert (copy / "Tools/pack.json").is_file() and not (copy / ".git").exists()
    dependencies = json.loads((copy / "Packages/manifest.json").read_bytes())["dependencies"]
    assert "com.example.tool" not in dependencies and (copy / "Packages/com.example.tool/package.json").is_file()
    assert result["completedByUnity"]["files"] == ["Assets/Scenes.meta"]  # Recorded, not refused.
    with pytest.raises(DevelopmentError) as failed:
        build_player.copy_project(project, tmp_path / "failed", editor(tmp_path, 1), 60)
    assert failed.value.code == "PLAYER_COPY_OPEN_FAILED" and failed.value.status == "failed"


def prepared(tmp_path):
    project = unity_project(tmp_path / "copy/UnityProject")
    write(tmp_path / "copy/player-copy.json", dict(contract=build_player.COPY, sourceSha256="0" * 64))
    return project


def test_only_a_prepared_copy_is_built(tmp_path):
    project = unity_project(tmp_path / "project")
    for place in (project, project.parent):
        with pytest.raises(DevelopmentError) as refused:
            build_player.build(place, tmp_path / "out", None, ["Assets/Scenes/Boot.unity"])
        assert refused.value.code == "PLAYER_BUILD_COPY" and not (tmp_path / "out").exists()


def test_a_build_that_completes_settings_is_repeated(tmp_path, monkeypatch):
    project, calls = prepared(tmp_path), []
    write(project / ".grea-development/operation.lock", "1")  # Left by a build that was killed.

    def plan(root, spec, output):
        calls.append(json.loads(spec.read_bytes())["scenes"])
        return dict(report=str(output / "unity-plan.json"), planSha256="1" * 64)

    def apply(report, stage, editor, digest, timeout, maximum):
        assert not (project / ".grea-development/operation.lock").exists() and timeout <= maximum
        (stage / "player/My.app").mkdir(parents=True)
        if len(calls) <= drifts:
            write(stage / "journal.json", {"changes": [{"path": "ProjectSettings/New.json"}]})
            raise DevelopmentError("BUILD_SOURCE_DRIFT", stage, "changed")
        write(stage / "artifact-manifest.json", {})
        return dict(nativeReadback=dict(buildErrors=3, buildErrorMessages=["shader"]))

    monkeypatch.setattr(unity, "plan", plan)
    monkeypatch.setattr(unity, "apply", apply)
    drifts = 1
    result = build_player.build(tmp_path / "copy", tmp_path / "out", None, ["Assets/Scenes/Boot.unity"])
    assert (result["attempts"], result["completedByUnity"]) == (2, ["ProjectSettings/New.json"]) and len(calls) == 2
    assert result["status"] == "partial" and result["buildErrors"] == dict(count=3, messages=["shader"])
    assert Path(result["app"]).parts[-3:] == ("build-2", "player", "My.app")
    calls.clear()
    drifts = 9
    with pytest.raises(DevelopmentError):
        build_player.build(tmp_path / "copy", tmp_path / "again", None, ["Assets/Scenes/Boot.unity"])
    assert len(calls) == build_player.BUILD_ATTEMPTS


@posix
def test_a_project_prepares_its_content_before_the_build(tmp_path, monkeypatch):
    project = prepared(tmp_path)
    write(project / "Assets/GreaViewport/GreaViewport.asmdef", "{}")

    def apply(report, stage, *options, **more):
        assert (project / "Assets/Content.txt").read_text(encoding="utf-8") == "Game.Content.Pack"
        (stage / "player/My.app").mkdir(parents=True)
        write(stage / "artifact-manifest.json", {})
        return dict(nativeReadback=dict(buildErrors=0))

    monkeypatch.setattr(unity, "plan", lambda *options: dict(report="plan", planSha256="1" * 64))
    monkeypatch.setattr(unity, "apply", apply)

    def build(name, program, method):
        return build_player.build(tmp_path / "copy", tmp_path / name, program, ["Assets/Scenes/Boot.unity"], prepare=[method])

    result = build("out", editor(tmp_path), "Game.Content.Pack")
    assert result["prepared"] == dict(methods=["Game.Content.Pack"], count=2, files=["Assets/Content.txt", "Assets/Scenes.meta"])
    for method, code, program in (("Pack; rm", "PLAYER_PREPARE_METHOD", None), ("Game.Pack", "PLAYER_PREPARE_FAILED", editor(tmp_path, 1))):
        with pytest.raises(DevelopmentError) as failed:
            build("failed", program, method)
        assert failed.value.code == code


PLAYER = """#!{python}
import io, os, pathlib, sys, time
from PIL import Image
assert "-batchmode" in sys.argv and os.environ["CFFIXED_USER_HOME"].endswith("home") and "GREA_OTHER" not in os.environ
log = pathlib.Path(sys.argv[sys.argv.index("-logFile") + 1])
size = tuple(map(int, os.environ["GREA_VIEWPORT"].split("x")))
frames = pathlib.Path(os.environ["GREA_AUDIO_TRACE"]) / "run-1/frames"
frames.mkdir(parents=True)
mode = {mode!r}
lines = ["Initialize engine"]
if mode == "exception":
    lines += ["NullReferenceException: Object reference not set", "  at A.B ()", "NullReferenceException: Object reference not set"]
if mode == "source":
    lines += ["GREA source package stopped subpackages/main/game.js registered=2 HostNotBoundError: cc.x is not bound",
              "GREA source component class missing main:1#1", "GREA source lifecycle main:1#2 Home.start TypeError: x"]
if mode == "thrown":
    lines += ["GreaJsValues_0a1bThrow: HostNotBoundError: Host member 'cc.x' is not bound", "  at A.B ()"]
if mode != "blank":
    picture = Image.new("RGB", size, (10, 20, 30))
    picture.paste((200, 90, 10), (0, 0, size[0] // 2, size[1] // 2))
    picture.save(frames / "0001.0.jpg")
    if mode == "plain":
        Image.new("RGB", size, (10, 20, 30)).save(frames / "0002.0.jpg")
    (frames / "0009.0.jpg").write_bytes(b"cut off")
log.write_text("\\n".join(lines))
if mode == "exit":
    sys.exit(3)
time.sleep(60)
"""


def player(root, mode, information=None):
    app = root / "build/player/My.app"
    executable = write(app / "Contents/MacOS/My", PLAYER.format(python=sys.executable, mode=mode))
    executable.chmod(0o755)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(information or dict(CFBundleExecutable="My", LSBackgroundOnly=True)))
    return manifest_of(root / "build")


def manifest_of(root):
    rows = [dict(path=name, sha256=sha(raw), bytes=len(raw)) for name, raw in files(root).items() if name.startswith("player/")]
    path = root / "artifact-manifest.json"
    path.write_bytes(encoded(dict(schemaVersion=1, sourceSha256="0" * 64, files=rows)))
    return path, sha(path.read_bytes())


@posix
@pytest.mark.parametrize("mode, codes", [("good", []), ("plain", []), ("exception", ["PLAYER_EXCEPTIONS"]),
                                         ("source", ["PLAYER_SOURCE_ERRORS"]), ("thrown", ["PLAYER_SOURCE_ERRORS"]),
                                         ("blank", ["PLAYER_NO_PICTURE"]), ("exit", ["PLAYER_EXITED"])])
def test_the_startup_check_reports_what_it_saw(tmp_path, monkeypatch, mode, codes):
    monkeypatch.setenv("GREA_OTHER", "1")
    path, digest = player(tmp_path, mode)
    result = build_player.smoke(path, digest, tmp_path / "smoke", "300x500", 5)
    assert [row["code"] for row in result["findings"]] == codes and result["status"] == ("partial" if codes else "ok")
    assert result["stoppedByBudget"] is (mode != "exit") and result["exceptions"] == (2 if mode == "exception" else 0)
    if mode == "blank":
        assert result["screen"] is None
    else:  # The picture that was cut off at the end is skipped.
        assert result["screen"]["size"] == [300, 500] and result["screen"]["plainColor"] is (mode == "plain")


@posix
def test_a_changed_or_visible_player_is_not_started(tmp_path):
    path, digest = player(tmp_path, "good", dict(CFBundleExecutable="My"))
    with pytest.raises(ValueError, match="LSBackgroundOnly"):
        build_player.smoke(path, digest, tmp_path / "smoke")
    write(tmp_path / "build/player/My.app/Contents/extra", "x")
    for expected, code in ((digest, "PAYLOAD_UNLISTED"), ("0" * 64, "PLAYER_MANIFEST_DRIFT")):
        with pytest.raises(DevelopmentError) as refused:
            build_player.smoke(path, expected, tmp_path / "smoke")
        assert refused.value.code == code


@macos
def test_package_makes_a_background_copy_with_its_own_manifest(tmp_path):
    import shutil

    from grea.development.payload import verify_manifest

    app = tmp_path / "build/player/My.app"
    (app / "Contents/MacOS").mkdir(parents=True)
    shutil.copy("/usr/bin/true", app / "Contents/MacOS/My")
    write(app / "Contents/Resources/Data/Managed/GreaViewport.dll", "x")
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(dict(CFBundleExecutable="My", CFBundleIdentifier="com.example.my")))
    path, digest = manifest_of(tmp_path / "build")
    before = files(tmp_path / "build")
    result = build_player.package(path, digest, tmp_path / "package", "300x500")
    assert files(tmp_path / "build") == before and result["viewport"] == [300, 500]
    information = plistlib.loads((Path(result["player"]) / "Contents/Info.plist").read_bytes())
    assert information["LSBackgroundOnly"] is True
    verified = verify_manifest(tmp_path / "package", Path(result["manifest"]), scope="player", allow_links=True, artifact=True)
    assert verified["manifestSha256"] == result["manifestSha256"]
