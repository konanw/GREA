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

import pytest
from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.release import CONFIG, CONFIG_DOCUMENT, MANIFEST_DOCUMENT
from grea.development.release import artifact, build, smoke, workspace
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
    files = {"boot.config": b"player-connection-debug=0\\nbuild-guid=" + secrets.token_hex(16).encode() + b"\\nx=1\\n",
             "data.unity3d": (project / job["scenes"][0]).read_bytes()}
    head = 16 + 4 + sum(12 + len(name) for name in files)
    table, body = b"", b""
    for name, raw in files.items():
        table += struct.pack("<III", head + len(body), len(raw), len(name)) + name.encode()
        body += raw
    (out / "player.data").write_bytes(b"UnityWebData1.0\\0" + struct.pack("<I", head) + table + body)
    for name in ("player.wasm", "player.framework.js", "player.loader.js"):
        (out / name).write_bytes(name.encode() * 50)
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
                       "Packages/manifest.json": '{"dependencies": {"com.unity.ugui": "2.6.0"}}',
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
    refused("RELEASE_UNITY_VERSION", project, editor)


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
    assert code == (1 if expected else 0), receipt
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
