"""Release builds: the project copy, the content identity, comparison, the browser check's verdict and the commands."""

import contextlib
import io
import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import brotli
import pytest
from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.release import CONFIG, CONFIG_DOCUMENT, MANIFEST_DOCUMENT, SIZE_DOCUMENT
from grea.development.release import artifact, build, size, smoke, workspace
from grea.development.release.compare import compare
from grea.development.unity import VERSION
from grea.host.browser import Browser, WebSocket, find_browser
from grea.host.interactive import probe_pid
from grea.kernel.errors import DevelopmentError

SCENE = "Assets/Boot.unity"
GUIDS = ("a" * 32, "0123456789abcdef0123456789abcdef")

# Stands in for the Unity Editor: it reads the same job and writes the files a WebGL build writes.
FAKE = '''#!/usr/bin/env python3
import base64, json, os, secrets, struct, sys
from pathlib import Path
from types import SimpleNamespace
job = json.loads(Path(base64.b64decode(os.environ["GREA_DEVELOPMENT_RELEASE_JOB_BASE64"]).decode()).read_text())
project = Path(sys.argv[sys.argv.index("-projectPath") + 1])
log = Path(sys.argv[sys.argv.index("-logFile") + 1])
mode = (project / "Assets/mode.txt").read_text() if (project / "Assets/mode.txt").is_file() else ""
assert sys.argv[sys.argv.index("-buildTarget") + 1] == "WebGL" and "SECRET_TOKEN" not in os.environ
log.write_text("Assets/A.cs(1,2): error CS0619: obsolete\\n" if mode == "compile" else "ok\\n")
if mode == "compile":
    sys.exit(1)
if mode == "hang":
    import time
    time.sleep(60)
report = dict(stage="done", error="", result="Succeeded", errors=0, warnings=3, missingScenes=[])
if mode == "content":
    report.update(stage="content", error="InvalidOperationException: no bundles")
else:
    (project / "ProjectSettings/ProjectSettings.asset").write_text("rewritten by the build")
    out = Path(job["output"]) / "Build"
    out.mkdir(parents=True)
    # Every *.png below Assets is packed with the first scene; the ones outside Resources are used by it.
    images = sorted(path.relative_to(project).as_posix() for path in (project / "Assets").rglob("*.png"))
    content = (project / job["scenes"][0]).read_bytes() + b"".join((project / name).read_bytes() for name in images)
    files = {"boot.config": b"player-connection-debug=0\\nbuild-guid=" + secrets.token_hex(16).encode() + b"\\nx=1\\n",
             "data.unity3d": content}
    packed = [dict(path=name, type="Texture2D", bytes=(project / name).stat().st_size) for name in images]
    packed.append(dict(path=job["scenes"][0], type="GameObject", bytes=(project / job["scenes"][0]).stat().st_size))
    Path(job["assets"]).write_text(json.dumps(dict(contract="grea-release-assets/1", scenes=[
        dict(asset=name, scenes=[f"Scene 0 ({job['scenes'][0]})"]) for name in images if "/Resources/" not in name],
        files=[dict(file="sharedassets0.assets", overhead=100, assets=packed), dict(file="globalgamemanagers", overhead=50,
               assets=[dict(path="", type="PlayerSettings", bytes=40)])])))
    # Stands in for a contentBuild that writes bundles to a remote folder.
    for root in (project / "Assets/remote.txt").read_text().split() if (project / "Assets/remote.txt").is_file() else ():
        (project / root / "bundles").mkdir(parents=True)
        for index in range(3):
            (project / root / "bundles" / f"b{index}.bundle").write_bytes(bytes([index]) * (1000 * (index + 1)))
    head = 16 + 4 + sum(12 + len(name) for name in files)
    table, body = b"", b""
    for name, raw in files.items():
        table += struct.pack("<III", head + len(body), len(raw), len(name)) + name.encode()
        body += raw
    (out / "player.data").write_bytes(b"UnityWebData1.0\\0" + struct.pack("<I", head) + table + body)
    for name in ("player.wasm", "player.framework.js", "player.loader.js"):
        (out / name).write_bytes((b"\\0asm" if name.endswith(".wasm") else b"") + name.encode() * 50)
    (out.parent / "index.html").write_text("<html></html>")
Path(job["report"]).write_text(json.dumps(report))
sys.exit(0 if report["stage"] == "done" else 1)
'''
unix = pytest.mark.skipif(os.name == "nt", reason="The stand-in Editor is a script with an interpreter line")


def cli(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route([str(arg) for arg in args])
    return code, json.loads(output.getvalue())


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Game"
    for name, text in {"ProjectSettings/ProjectVersion.txt": f"m_EditorVersion: {VERSION}\n",
                       "ProjectSettings/ProjectSettings.asset": "original",
                       "ProjectSettings/EditorBuildSettings.asset":
                           f"EditorBuildSettings:\n  m_Scenes:\n  - enabled: 0\n    path: Assets/Off.unity\n  - enabled: 1\n    path: {SCENE}\n",
                       "Packages/manifest.json": '{"dependencies": {"com.unity.ugui": "2.7.0"}}',
                       SCENE: "scene"}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def editor(tmp_path):
    """The layout of a Windows or Linux Editor, which needs no application bundle."""
    root = tmp_path / "editor" / VERSION / "Editor"
    version = root / "Data/PlaybackEngines/WebGLSupport/BuildTools/Emscripten/emscripten/emscripten-version.txt"
    version.parent.mkdir(parents=True)
    version.write_text('"4.0.20-git"\n')
    (root / "Unity").write_text(FAKE)
    (root / "Unity").chmod(0o755)
    return root / "Unity"


def files(root):
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def configure(project, **fields):
    path = project / "Release/release.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(dict(contract=CONFIG, **fields)))


def refused(code, *args, **options):
    with pytest.raises(DevelopmentError) as caught:
        build.plan(*args, **options)
    assert caught.value.code == code, caught.value
    return caught.value


# -- build -------------------------------------------------------------------------------------------------------


@unix
def test_repeated_builds_deliver_the_same_bytes_and_leave_the_project_alone(project, editor, tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_TOKEN", "do-not-leak")
    before = files(project)
    code, receipt = cli("build", "release-build", "--project", project, "--platform", "web", "--editor-path", editor,
                        "--output", tmp_path / "one")
    assert code == 0, receipt
    cli("build", "release-build", "--project", project, "--platform", "web", "--editor-path", editor, "--output", tmp_path / "deeper/two")
    assert files(project) == before
    one, two = (json.loads((tmp_path / name / "release-manifest.json").read_text()) for name in ("one", "deeper/two"))
    Draft202012Validator(MANIFEST_DOCUMENT).validate(one)
    assert one["artifact"] == two["artifact"] and one["files"] == two["files"]
    assert one["artifact"]["normalized"] == [{"path": "Build/player.data", "entry": "boot.config", "field": "build-guid"}]
    assert one["source"]["commit"] is None and one["tools"]["emscripten"] == "4.0.20-git"
    assert one["parameters"]["scenes"] == [SCENE]  # The disabled scene is left out.
    assert str(tmp_path) not in json.dumps(one)
    code, receipt = cli("build", "release-compare", "--left", tmp_path / "one", "--right", tmp_path / "deeper/two")
    assert code == 0 and receipt["result"]["identical"] and not receipt["result"]["files"]
    # The same document is a payload manifest.
    code, receipt = cli("build", "payload-verify", "--root", tmp_path / "one/player", "--manifest", tmp_path / "one/release-manifest.json")
    assert code == 0, receipt


@unix
def test_comparison_names_the_changed_input_file_and_entry(project, editor, tmp_path):
    build.build(project, tmp_path / "one", editor)
    (project / SCENE).write_text("another scene")
    build.build(project, tmp_path / "two", editor, development=True)
    result = compare(tmp_path / "one", tmp_path / "two")
    assert not result["identical"] and not result["sameInputs"]
    assert result["inputs"] == [SCENE] and result["settings"] == ["parameters.development"]
    # The derived GUID follows the source, so boot.config differs along with the content.
    assert result["files"] == [dict(path="Build/player.data", change="modified", entries=["boot.config", "data.unity3d"])]


@unix
@pytest.mark.parametrize("mode, code, text", [("compile", "RELEASE_SCRIPTS_FAILED", "CS0619"),
                                              ("content", "RELEASE_BUILD_FAILED", "no bundles")])
def test_a_failed_editor_run_reports_its_cause_and_publishes_no_manifest(project, editor, tmp_path, mode, code, text):
    (project / "Assets/mode.txt").write_text(mode)
    exit_code, receipt = cli("build", "release-build", "--project", project, "--platform", "web", "--editor-path", editor,
                             "--output", tmp_path / "out")
    assert exit_code == 2 and receipt["error"]["code"] == code and text in receipt["error"]["message"]
    assert not (tmp_path / "out/release-manifest.json").exists()


@unix
def test_the_editor_is_stopped_at_the_time_limit(project, editor, tmp_path):
    (project / "Assets/mode.txt").write_text("hang")
    with pytest.raises(DevelopmentError) as caught:
        build.build(project, tmp_path / "out", editor, timeout=2)
    assert caught.value.code == "RELEASE_EDITOR_TIMEOUT"


@unix
def test_a_terminated_command_leaves_no_editor_behind(project, editor, tmp_path):
    (project / "Assets/mode.txt").write_text("hang")
    command = subprocess.Popen([sys.executable, "-m", "grea.cli", "build", "release-build", "--project", project, "--platform", "web",
                                "--editor-path", editor, "--output", tmp_path / "out"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log, deadline = tmp_path / "out/logs/unity.log", time.monotonic() + 30
    while not log.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    running = subprocess.run(["pgrep", "-f", str(log)], capture_output=True, text=True).stdout.split()
    assert running
    command.terminate()
    command.wait(timeout=30)
    for pid in running:
        if int(pid) != command.pid:
            with pytest.raises(ProcessLookupError):
                probe_pid(int(pid))


# -- preconditions -----------------------------------------------------------------------------------------------


@unix
def test_preconditions_are_refused_before_anything_is_written(project, editor, tmp_path):
    refused("RELEASE_SCENES", project, editor, ["Assets/Missing.unity"])
    (project / "Assets/big.png").write_bytes(b"version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 1\n")
    assert "big.png" in str(refused("RELEASE_LFS_POINTER", project, editor))
    (project / "Assets/big.png").unlink()
    (project / "Packages/manifest.json").write_text('{"dependencies": {"com.example.tool": "file:../../tool"}}')
    refused("RELEASE_LOCAL_PACKAGE", project, editor)
    (project / "Packages/manifest.json").write_text('{"dependencies": {"com.example.tool": "file:tool"}}')
    (project / "Assets/link").symlink_to(tmp_path)
    refused("RELEASE_SYMLINK", project, editor)
    (project / "Assets/link").unlink()
    (project / "ProjectSettings/EditorBuildSettings.asset").write_text("m_Scenes: []\n")
    assert SCENE in str(refused("RELEASE_SCENES", project, editor))  # The message lists what can be chosen.
    (editor.parent / "Data/PlaybackEngines/WebGLSupport").rename(editor.parent / "Data/PlaybackEngines/Other")
    refused("RELEASE_WEBGL_MODULE", project, editor)
    (project / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 2022.3.1f1\n")
    refused("UNITY_PROJECT_VERSION", project, editor)


@unix
def test_a_missing_compressor_is_refused_before_the_build(project, editor, monkeypatch):
    monkeypatch.setitem(sys.modules, "brotli", None)  # What an environment without the base dependencies sees.
    assert "brotli" in str(refused("RELEASE_COMPRESSOR", project, editor))


@unix
def test_release_settings_choose_scenes_and_extra_inputs(project, editor, tmp_path):
    (project / "Tools").mkdir()
    (project / "Tools/startup.json").write_text("{}")
    configure(project, scenes=["Assets/Generated.unity"], contentBuild="Game.Editor.Content.Build", viewport="720x1280",
              extraInputs=["Tools/startup.json"])
    plan = build.plan(project, editor)  # contentBuild may create the scene, so it need not exist yet.
    assert plan["scenes"] == ["Assets/Generated.unity"] and plan["contentBuild"] == "Game.Editor.Content.Build"
    source, rows = workspace.prepare(project, tmp_path / "copy", plan["extra"], False)
    assert "Tools/startup.json" in [row["path"] for row in rows] and source["inputFiles"] == len(rows)
    for bad in ("../outside", "Library/x", str(tmp_path)):
        configure(project, extraInputs=[bad])
        refused("RELEASE_INPUT_PATH", project, editor)
    configure(project, extraInputs=["Tools", "Tools/startup.json"])
    refused("RELEASE_INPUT_PATH", project, editor)
    configure(project, password="x")
    refused("RELEASE_CONFIG", project, editor)


@unix
def test_the_manifest_of_the_bundles_reaches_the_editor(project, editor, tmp_path):
    configure(project, contentBuild="Game.Editor.Content.Build", bundleManifest="Build/Bundles/WebGL.manifest")
    build.build(project, tmp_path / "out", editor)
    assert json.loads((tmp_path / "out/logs/job.json").read_text())["bundleManifest"] == "Build/Bundles/WebGL.manifest"
    for bad in ("/tmp/a.manifest", "../a.manifest", "Build/../../a.manifest", "Build/a.txt"):
        configure(project, bundleManifest=bad)
        refused("RELEASE_CONFIG", project, editor)


def test_release_settings_have_no_place_for_credentials():
    assert not any(word in name.lower() for name in CONFIG_DOCUMENT["properties"] for word in ("secret", "password", "key", "token"))


def test_revision_reports_uncommitted_and_ignored_inputs(project):
    def git(*args):
        subprocess.run(["git", "-C", str(project), "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True,
                       stdout=subprocess.DEVNULL)

    assert workspace.revision(project, [])["commit"] is None
    git("init", "-q")
    assert workspace.revision(project, [])["commit"] is None
    (project / ".gitignore").write_text("*.tmp\n.DS_Store\n")
    git("add", "-A")
    git("commit", "-qm", "one")
    (project / "Assets/.DS_Store").write_text("x")
    (project / "Notes.txt").write_text("not an input")
    clean = workspace.revision(project, [])
    assert len(clean["commit"]) == 40 and clean["dirty"] is False and clean["ignoredInputs"] == 0
    (project / "Assets/local.tmp").write_text("x")
    assert workspace.revision(project, [])["ignoredInputs"] == 1
    (project / "Assets/new.txt").write_text("x")
    assert workspace.revision(project, [])["dirty"] is True


# -- artifact ----------------------------------------------------------------------------------------------------


def container(path, entries):
    head = 20 + sum(12 + len(name) for name in entries)
    table, body = b"", b""
    for name, raw in entries.items():
        table += struct.pack("<III", head + len(body), len(raw), len(name)) + name.encode()
        body += raw
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(artifact.MAGIC + struct.pack("<I", head) + table + body)


def test_only_the_build_guid_is_replaced(tmp_path):
    for side, guid in zip(("a", "b"), GUIDS):
        container(tmp_path / side / "Build/player.data", {"boot.config": f"x=1\nbuild-guid={guid}\ny=2\n".encode(),
                                                          "data.unity3d": b"build-guid=" + b"c" * 32})
        assert artifact.pin_build_guid(tmp_path / side, "f" * 32)
    assert files(tmp_path / "a") == files(tmp_path / "b")
    assert b"build-guid=" + b"c" * 32 in files(tmp_path / "a")["Build/player.data"]  # Content is never touched.


@pytest.mark.parametrize("raw", [b"", b"UnityWebData1.0\0", artifact.MAGIC + struct.pack("<I", 1 << 30), artifact.MAGIC + struct.pack("<I", 40) + b"\xff" * 40,
                                 b"\x1f\x8b" + b"x" * 60])
def test_an_unknown_data_file_is_left_alone(tmp_path, raw):
    path = tmp_path / "Build/player.data"
    path.parent.mkdir()
    path.write_bytes(raw)
    assert artifact.data_entries(path) is None and artifact.pin_build_guid(tmp_path, "f" * 32) == []
    assert path.read_bytes() == raw


def test_sizes_by_role_and_inside_the_data_file(tmp_path):
    container(tmp_path / "Build/player.data", {"small": b"x", "large": b"y" * 5000})
    (tmp_path / "Build/player.wasm").write_bytes(b"z" * 10000)
    (tmp_path / "StreamingAssets").mkdir()
    (tmp_path / "StreamingAssets/a.bundle").write_bytes(os.urandom(300))
    (tmp_path / "index.html").write_bytes(b"<html>")
    sizes = artifact.sizes(tmp_path, artifact.inventory(tmp_path))
    assert set(sizes["roles"]) == {"code", "data", "streaming", "page"} and sizes["data"][0] == dict(name="large", bytes=5000)
    assert sizes["largest"][0] == dict(path="Build/player.wasm", bytes=10000)
    assert sizes["total"]["bytes"] == sum(row["bytes"] for row in sizes["roles"].values())
    assert sizes["roles"]["code"]["compressedBytes"] < 100 and sizes["roles"]["streaming"] == dict(bytes=300, compressedBytes=300)
    assert sizes["total"]["compressedBytes"] == sum(row["compressedBytes"] for row in sizes["roles"].values())


def test_brotli_is_a_base_dependency():
    # Delivered sizes are part of every manifest, so the plugin's main environment must have the compressor.
    import tomllib

    project = tomllib.loads((Path(__file__).parents[2] / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert any(item.split("==")[0].strip() == "brotli" for item in project["dependencies"])


# -- sizes and budget --------------------------------------------------------------------------------------------


def image(project, name, count):
    """Stands in for a large texture: bytes that do not compress. No real image is committed."""
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(count))


@unix
def test_a_large_image_over_the_hard_limit_is_named_with_its_scene(project, editor, tmp_path):
    image(project, "Assets/Art/Big.png", 31 * 1024**2)
    image(project, "Assets/Resources/Font.png", 200_000)
    (project / "Assets/remote.txt").write_text("ServerData/WebGL")
    configure(project, budget={"main": "3MiB", "startup": "2.5MiB", "package": "40MiB"}, startupData="package",
              remote=["ServerData/WebGL"])
    code, receipt = cli("build", "release-build", "--project", project, "--platform", "web", "--editor-path", editor,
                        "--output", tmp_path / "one")
    assert code == 0, receipt
    manifest = json.loads((tmp_path / "one/release-manifest.json").read_text())
    assert manifest["assets"]["path"] == "release-assets.json" and len(manifest["remote"]["files"]) == 3
    code, receipt = cli("build", "release-size", "--build", tmp_path / "one")
    result = receipt["result"]
    assert code == 1 and receipt["status"] == "partial" and result["verdict"] == "exceeded", receipt
    Draft202012Validator(SIZE_DOCUMENT).validate({key: value for key, value in result.items() if key != "report"})
    [over] = result["problems"]  # The data file is in the package, which is over the 30 MiB hard limit.
    assert over["code"] == "BUDGET_EXCEEDED" and over["budget"] == "package" and over["file"] == "Build/player.data"
    assert over["source"]["path"] == "Assets/Art/Big.png" and over["source"]["scenes"] == [SCENE]
    assert "Assets/Art/Big.png" in over["message"] and SCENE in over["message"] and "超出微信的硬上限 30.00 MiB" in over["message"]
    [late] = result["warnings"]  # A target only reminds.
    assert late["code"] == "BUDGET_TARGET_MISSED" and late["budget"] == "startup" and "超出工程目标 2.50 MiB" in late["message"]
    states = {row["budget"]: row["state"] for row in result["checks"]}
    assert states == dict(main="not_checked", package="exceeded", startup="target_missed")
    assert any("不低于微信的硬上限" in note for note in result["notes"])  # The 40 MiB target cannot relax 30 MiB.
    assert result["limits"]["values"] == dict(main=4 * 1024**2, package=30 * 1024**2) and result["limits"]["sources"]
    sources = {row["path"]: row for row in result["sources"]}
    assert sources["Assets/Resources/Font.png"]["reason"] == "resources" and sources[size.NO_SOURCE]["reason"] == "builtin"
    assert [row["file"] for row in result["data"]["packed"]] == ["sharedassets0.assets", "globalgamemanagers"]
    parts = result["partitions"]
    assert parts["startup"] == parts["package"] and parts["package"]["compressedBytes"] > 30 * 1024**2
    assert parts["remote"]["files"] == 3 and parts["remote"]["largest"][0]["path"] == "ServerData/WebGL/bundles/b2.bundle"
    assert Path(result["report"]).is_file() and Path(result["report"]).parent.name == "attempt-1"
    # With the data file on the content server the package is small; settings in another file need no new build.
    served = tmp_path / "served.json"
    served.write_text(json.dumps(dict(contract=CONFIG, budget={"startup": "64MiB"})))
    code, receipt = cli("build", "release-size", "--build", tmp_path / "one", "--config", served)
    result = receipt["result"]
    assert code == 0 and result["verdict"] == "within" and not result["problems"] and not result["warnings"], receipt
    assert "Build/player.data" in [row["path"] for row in result["partitions"]["remote"]["largest"]]
    assert Path(result["report"]).parent.name == "attempt-2"


@unix
def test_without_targets_the_hard_limits_still_apply(project, editor, tmp_path):
    configure(project, remote=["ServerData"])  # contentBuild never writes it.
    build.build(project, tmp_path / "one", editor)
    code, receipt = cli("build", "release-size", "--build", tmp_path / "one")
    result = receipt["result"]
    assert code == 0 and receipt["status"] == "ok" and result["verdict"] == "within", receipt
    assert [row["budget"] for row in result["checks"]] == ["main", "package"] and result["checks"][0]["state"] == "not_checked"
    assert result["sources"] and any("ServerData" in note for note in result["notes"])
    code, receipt = cli("build", "release-size", "--build", tmp_path / "one", "--config", tmp_path / "missing.json")
    assert code == 3 and receipt["error"]["code"] == "RELEASE_CONFIG"


@unix
def test_the_main_package_is_measured_on_the_mini_game_package_of_this_build(project, editor, tmp_path):
    build.build(project, tmp_path / "one", editor)
    package = tmp_path / "minigame"
    (package / "code").mkdir(parents=True)
    (package / "game.json").write_text(json.dumps(dict(subpackages=[dict(name="code", root="code/")])))
    (package / "game.js").write_bytes(b"x" * 1000)
    program = next((tmp_path / "one").rglob("player.wasm")).read_bytes()
    (package / "code/1.wasm.br").write_bytes(brotli.compress(program))
    code, receipt = cli("build", "release-size", "--build", tmp_path / "one", "--weixin-package", package)
    result = receipt["result"]
    main = 1000 + (package / "game.json").stat().st_size
    assert code == 0 and {row["budget"]: row["state"] for row in result["checks"]} == dict(main="within", package="within")
    assert result["partitions"]["main"]["compressedBytes"] == main
    assert result["partitions"]["package"]["compressedBytes"] == main + (package / "code/1.wasm.br").stat().st_size
    assert not any("没有主包" in note for note in result["notes"])
    (package / "music.mp3").write_bytes(bytes(5 * 1024**2))
    code, receipt = cli("build", "release-size", "--build", tmp_path / "one", "--weixin-package", package)
    [over] = receipt["result"]["problems"]
    assert code == 1 and over["budget"] == "main" and over["file"] == "music.mp3"
    (package / "code/1.wasm.br").write_bytes(brotli.compress(program + b"another build"))
    code, receipt = cli("build", "release-size", "--build", tmp_path / "one", "--weixin-package", package)
    assert code == 3 and receipt["error"]["code"] == "WEIXIN_PACKAGE_OTHER_BUILD"


def test_only_the_main_package_of_a_web_build_is_not_measured():
    parts = {name: dict(compressedBytes=10, largest=[]) for name in ("main", "package", "startup")}
    verdict, checks, problems, warnings = size.judge(parts, dict(main=4), {}, None, "weixin", [])
    assert verdict == "not_checked" and checks[0]["state"] == "not_checked" and not problems


@unix
def test_a_changed_asset_list_is_refused_and_an_old_build_has_no_sources(project, editor, tmp_path):
    build.build(project, tmp_path / "one", editor)
    (tmp_path / "one/release-assets.json").write_text("{}")
    with pytest.raises(DevelopmentError) as caught:
        size.size(tmp_path / "one")
    assert caught.value.code == "RELEASE_ASSETS_CHANGED"
    path = tmp_path / "one/release-manifest.json"
    manifest = json.loads(path.read_text())
    for key in ("assets",):
        del manifest[key]
    del manifest["sizes"]["compressed"]  # Builds from before this record are measured again.
    path.write_text(json.dumps(manifest))
    result = size.size(tmp_path / "one")
    assert result["sources"] is None and any("资源清单" in note for note in result["notes"])
    assert result["partitions"]["startup"]["compressedBytes"] == manifest["sizes"]["total"]["compressedBytes"]


def test_budget_units_and_scene_names():
    assert size.budget_bytes("3.5MiB") == 3_670_016 and size.budget_bytes("512KiB") == 524_288 and size.budget_bytes(10) == 10
    for bad in ("20MB", "20 MiB", 0, "-1MiB"):
        assert next(Draft202012Validator(CONFIG_DOCUMENT).iter_errors(dict(contract=CONFIG, budget={"main": bad})), None)
    assert not list(Draft202012Validator(CONFIG_DOCUMENT).iter_errors(dict(contract=CONFIG, budget={"main": "4MiB"})))
    assert size.scene_path("Scene 0 (Assets/Game/Boot.unity)") == "Assets/Game/Boot.unity"  # As Unity 6000.6 writes it.
    assert size.scene_path("Scene 1 (Packages/com.example/Demo.unity)") == "Packages/com.example/Demo.unity"
    assert size.reason("Resources/unity_builtin_extra", []) == "builtin"
    assert size.reason("Built-in Texture2D: Splash Screen Unity Logo", []) == "builtin"
    assert size.reason("Assets/UI/Resources/Icon.png", []) == "resources" and size.reason("Assets/A.mat", []) == "other"
    # Referenced from a Resources folder: Unity packs it into resources.assets.
    assert size.reason("Assets/Map/floor.png", [], {"resources.assets"}) == "resources"


@unix
def test_remote_folders_stay_inside_the_project(project, editor):
    for bad in ("../outside", "Library/bundles", "/tmp/bundles"):
        configure(project, remote=[bad])
        refused("RELEASE_REMOTE_PATH", project, editor)


# -- browser check -----------------------------------------------------------------------------------------------


def seen(**changes):
    return dict(dict(state="ready", message="", issues=[], screenshots=[dict(dominantShare=0.4)]), **changes)


def test_verdict_needs_a_started_quiet_and_visible_game():
    assert smoke.judge(seen(), 60) == []
    assert "60 秒" in smoke.judge(seen(state="loading"), 60)[0]
    assert "broken" in smoke.judge(seen(state="failed", message="broken"), 60)[0]
    assert "画面是空的" in smoke.judge(seen(screenshots=[dict(dominantShare=0.4), dict(dominantShare=1.0)]), 60)[0]
    reasons = smoke.judge(seen(issues=[dict(kind="console", text="first\nsecond", count=2), dict(kind="console", text="x", count=1)]), 60)
    assert reasons == ["错误日志 3 次，第一条：first"]
    text = "An abnormal situation has occurred: the PlayerLoop internal function has been called recursively. Please contact Customer Support"
    assert "Flush(true)" in smoke.judge(seen(issues=[dict(kind="console", text=text, count=1)]), 60)[1]


LOADER = """function createUnityInstance(canvas,config,progress){return new Promise(function(resolve,reject){
fetch(config.codeUrl).then(function(r){return r.arrayBuffer()}).then(function(){%s})})}"""
DRAW = """canvas.width=750;canvas.height=1334;var g=canvas.getContext("2d");g.fillStyle="#f00";g.fillRect(0,0,400,900);
console.log("Renderer: Test");"""
CASES = {
    "good": (DRAW + "resolve({GetMetricsInfo:function(){return {totalWASMHeapSize:4096}}})", []),
    "black": ("resolve({})", ["画面是空的"]),
    "throws": (DRAW + "resolve({});setTimeout(function(){throw new Error('null function')},50)", ["null function"]),
    "alert": (DRAW + "resolve({});setTimeout(function(){alert('An error occurred')},50)", ["An error occurred"]),
    "missing": (DRAW + "fetch('StreamingAssets/none.bundle');resolve({})", ["404"]),
    "stuck": (DRAW + "resolve({});setTimeout(function(){console.log('waiting for login');while(true){}},50)", ["停止响应", "waiting for login"]),
    "rejects": ("reject('no memory')", ["no memory"]),
}


@pytest.mark.skipif(not find_browser(), reason="No Chrome, Edge or Chromium is installed")
@pytest.mark.parametrize("name", CASES)
def test_smoke_in_a_real_browser(tmp_path, monkeypatch, name):
    monkeypatch.setattr(smoke, "PATIENCE", 5)
    script, expected = CASES[name]
    player = tmp_path / "build/player"
    container(player / "Build/player.data", {"boot.config": b""})
    (player / "Build/player.wasm").write_bytes(b"\0asm")
    (player / "Build/player.framework.js").write_text("")
    (player / "Build/player.loader.js").write_text(LOADER % script)
    rows = artifact.inventory(player)
    manifest = dict(schemaVersion=1, contract="grea-release/1", releaseId="x", createdUtc="x",
                    source=dict(commit=None, dirty=None, ignoredInputs=None, inputsSha256="0" * 64, inputFiles=0),
                    tools=dict(grea="x", unity="x", emscripten=None, host="x", buildScriptsSha256="0" * 64),
                    parameters=dict(platform="web", development=False, scenes=[SCENE], contentBuild=None, viewport=None, library="cold"),
                    artifact=dict(root="player", contentSha256=artifact.content_sha256(rows), normalized=[]),
                    sizes=artifact.sizes(player, rows), files=rows)
    (tmp_path / "build/release-manifest.json").write_text(json.dumps(manifest))
    code, receipt = cli("build", "release-smoke", "--build", tmp_path / "build", "--seconds", "5", "--start-timeout", "30")
    result = receipt["result"]
    assert code == (1 if expected else 0), json.dumps(receipt, ensure_ascii=False)
    assert result["status"] == ("failed" if expected else "passed")
    for text in expected:
        assert any(text in reason for reason in result["reasons"]), result["reasons"]
    if name == "good":
        assert result["heapBytes"] == 4096 and result["renderer"] == "Test" and len(result["screenshots"]) == 2
        (player / "index.html").write_text("edited")
        code, receipt = cli("build", "release-smoke", "--build", tmp_path / "build")
        assert code == 3 and receipt["error"]["code"] == "RELEASE_ARTIFACT_CHANGED"


def test_a_missing_browser_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr("grea.host.browser.find_browser", lambda: None)
    code, receipt = cli("build", "release-smoke", "--build", tmp_path)
    assert code == 3 and receipt["error"]["code"] == "BROWSER_MISSING"


def test_a_browser_that_never_answers_is_named(tmp_path, monkeypatch):
    import socket

    from grea.host import browser

    monkeypatch.setattr(browser, "STARTUP", 1)
    with socket.create_server(("127.0.0.1", 0)) as silent:
        port_file = tmp_path / "DevToolsActivePort"
        port_file.write_text(f"{silent.getsockname()[1]}\n/devtools/browser/x\n")
        own = browser.Browser.__new__(browser.Browser)
        own.process = SimpleNamespace(poll=lambda: None)
        with pytest.raises(browser.BrowserError, match="did not answer within 1 seconds"):
            own._connect(port_file)


def test_a_port_file_that_is_still_being_written_is_read_again(tmp_path, monkeypatch):
    from grea.host import browser

    answers = [FileNotFoundError(), PermissionError(13, "Permission denied"), "9222\n", "9222\n/devtools/browser/x\n"]

    class PortFile:
        def read_text(self, encoding):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    class Reached(Exception):
        pass

    def opener(*handlers):
        raise Reached

    monkeypatch.setattr(browser.urllib.request, "build_opener", opener)
    own = browser.Browser.__new__(browser.Browser)
    own.process = SimpleNamespace(poll=lambda: None)
    with pytest.raises(Reached):
        own._connect(PortFile())
    assert not answers


def test_websocket_frames_split_over_packets_are_joined():
    import socket

    ours, theirs = socket.socketpair()
    client = WebSocket.__new__(WebSocket)
    client.socket, client.buffer, client.message = ours, b"", b""
    text = "数" * 30000
    raw = text.encode()
    first, rest = raw[:200], raw[200:]
    stream = b"\x01\x7e" + struct.pack(">H", 200) + first + b"\x89\x00" + b"\x80\x7f" + struct.pack(">Q", len(rest)) + rest
    theirs.sendall(stream[:3])
    assert client.receive(time.monotonic() + 0.05) is None  # A partial frame is kept for the next call.
    import threading

    sender = threading.Thread(target=theirs.sendall, args=(stream[3:],))
    sender.start()
    assert client.receive(time.monotonic() + 10) == text
    sender.join()
    assert theirs.recv(6)[0] == 0x8A  # The ping was answered.
    ours.close()
    theirs.close()


def test_a_browser_that_ends_at_once_is_an_error(tmp_path):
    from grea.host.browser import BrowserError

    with pytest.raises((BrowserError, OSError)):
        Browser(sys.executable, tmp_path, (100, 100), lambda method, params: None)
