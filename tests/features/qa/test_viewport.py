import json
import plistlib
import shutil
import sys

import pytest

from grea.development import viewport
from grea.kernel.errors import DevelopmentError


def project(tmp_path):
    root = tmp_path / "Project"
    (root / "ProjectSettings").mkdir(parents=True)
    (root / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 6000.7.1f1\n")
    (root / "Assets").mkdir()
    return root


def bundle(tmp_path, *, background=True, runtime=True, dlls=("GameLogic.dll", "Assembly-CSharp.dll")):
    app = tmp_path / "Game.app"
    managed = app / "Contents/Resources/Data/Managed"
    managed.mkdir(parents=True)
    info = {"CFBundleExecutable": "Game"}
    if background:
        info["LSBackgroundOnly"] = True
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    names = list(dlls) + ["UnityEngine.CoreModule.dll", "UnityEngine.UI.dll", "System.Core.dll", "mscorlib.dll",
                          "Unity.TextMeshPro.dll", "Newtonsoft.Json.dll"]
    if runtime:
        names.append("GreaViewport.dll")
    for name in names:
        (managed / name).write_bytes(name.encode())
    return app


def test_stage_writes_runtime_assembly_and_receipt(tmp_path):
    result = viewport.stage(project(tmp_path), tmp_path / "out")
    out = tmp_path / "out"
    runtime = (out / "Assets/GreaViewport/GreaDevelopmentViewport.cs").read_text()
    assert "GreaViewportScreen" in runtime and "GREA_VIEWPORT" in runtime
    asmdef = json.loads((out / "Assets/GreaViewport/GreaViewport.asmdef").read_text())
    assert asmdef["name"] == "GreaViewport" and asmdef["references"] == []
    receipt = json.loads((out / "apply.json").read_text())
    assert receipt == {k: v for k, v in result.items() if k != "report"}
    assert {row["path"] for row in receipt["files"]} == {
        "Assets/GreaViewport/GreaDevelopmentViewport.cs", "Assets/GreaViewport/GreaViewport.asmdef",
        "Assets/GreaViewport/GreaDevelopmentAudioTrace.cs"}
    assert all(row["oldSha256"] is None for row in receipt["files"])
    assert receipt["environment"] == {"GREA_VIEWPORT": "750x1334"}


def compiled(source, defines):
    """Lines the C# compiler sees with these defines (#if NAME, #if !NAME, #else and #endif only)."""
    lines, active = [], []
    for line in source.splitlines():
        word = line.strip()
        if word.startswith("#if "):
            name = word[4:]
            active.append(name[1:] not in defines if name.startswith("!") else name in defines)
        elif word == "#else":
            active[-1] = not active[-1]
        elif word == "#endif":
            active.pop()
        else:
            assert not word.startswith("#"), word
            if all(active):
                lines.append(line)
    assert not active
    return "\n".join(lines)


def test_code_for_optional_unity_modules_compiles_only_where_they_are_resolved(tmp_path):
    # Projects that GREA converts enable neither the Screen Capture nor the Image Conversion module.
    viewport.stage(project(tmp_path), tmp_path / "out")
    folder = tmp_path / "out/Assets/GreaViewport"
    defines = {row["define"]: row["name"] for row in json.loads((folder / "GreaViewport.asmdef").read_text())["versionDefines"]}
    assert defines == {"GREA_HAS_AUDIO": "com.unity.modules.audio", "GREA_HAS_SCREENCAPTURE": "com.unity.modules.screencapture",
                       "GREA_HAS_IMAGECONVERSION": "com.unity.modules.imageconversion"}
    trace = (folder / "GreaDevelopmentAudioTrace.cs").read_text()
    uses = {"GREA_HAS_SCREENCAPTURE": "ScreenCapture.", "GREA_HAS_IMAGECONVERSION": "EncodeToJPG"}
    full = compiled(trace, set(defines))
    assert full.count("ScreenCapture.") == full.count("EncodeToJPG") == 1 and "frames-unavailable" not in full
    assert compiled(trace, set(defines) - {"GREA_HAS_AUDIO"}) == ""
    for name, call in uses.items():
        without = compiled(trace, set(defines) - {name})
        assert call not in without and "frames-unavailable" in without and defines[name] in without
    runtime = (folder / "GreaDevelopmentViewport.cs").read_text()
    assert not any(call in runtime for call in (*uses.values(), "EncodeToPNG"))


def test_stage_accepts_identical_and_rejects_different_existing_files(tmp_path):
    root = project(tmp_path)
    viewport.stage(root, tmp_path / "first")
    shutil.copytree(tmp_path / "first/Assets/GreaViewport", root / "Assets/GreaViewport")
    again = viewport.stage(root, tmp_path / "second")
    assert all(row["oldSha256"] == row["sha256"] for row in again["files"])
    (root / "Assets/GreaViewport/GreaViewport.asmdef").write_text("{}")
    with pytest.raises(DevelopmentError) as error:
        viewport.stage(root, tmp_path / "third")
    assert error.value.code == "VIEWPORT_STAGING_COLLISION"


def test_stage_requires_unity_project_and_fresh_output(tmp_path):
    with pytest.raises(DevelopmentError) as error:
        viewport.stage(tmp_path, tmp_path / "out")
    assert error.value.code == "VIEWPORT_PROJECT"
    root = project(tmp_path)
    (tmp_path / "taken").mkdir()
    with pytest.raises(DevelopmentError):
        viewport.stage(root, tmp_path / "taken")


@pytest.mark.parametrize("value", ["750x1334", "16x16", " 8192X8192 "])
def test_size_accepts(value):
    width, height = viewport.size(value)
    assert 16 <= width <= 8192 and 16 <= height <= 8192


@pytest.mark.parametrize("value", ["", "750", "750x", "0x1334", "15x100", "9000x100", "750*1334", "-750x1334"])
def test_size_rejects(value):
    with pytest.raises(DevelopmentError):
        viewport.size(value)


def test_candidates_keep_engine_and_framework_assemblies(tmp_path):
    managed = bundle(tmp_path) / "Contents/Resources/Data/Managed"
    assert viewport.candidates(managed) == ["Assembly-CSharp.dll", "GameLogic.dll"]


@pytest.mark.parametrize("kwargs,code", [
    ({"background": False}, "VIEWPORT_PLAYER_FOREGROUND"),
    ({"runtime": False}, "VIEWPORT_RUNTIME_MISSING"),
    ({"dlls": ()}, "VIEWPORT_NO_ASSEMBLIES"),
])
def test_player_preconditions(tmp_path, kwargs, code):
    app = bundle(tmp_path, **kwargs)
    with pytest.raises(DevelopmentError) as error:
        viewport.player(app, tmp_path / "out", runner=[sys.executable, "-c", "raise SystemExit(9)"])
    assert error.value.code == code


FAKE_RETARGET = r'''
import json, pathlib, sys
spec = json.loads(pathlib.Path(sys.argv[1]).read_text())
managed, out = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
out.mkdir()
rows = []
for name in spec["assemblies"]:
    counts = {"UnityEngine.Screen.get_width": 2} if name == "GameLogic.dll" else {}
    if counts:
        (out / name).write_bytes(b"patched")
    rows.append({"path": name, "sha256": "a" * 64, "patchedSha256": "b" * 64 if counts else None, "retargeted": counts})
assert spec["shimAssembly"] == "GreaViewport" and spec["targets"][0]["getters"] == ["width", "height", "safeArea"]
print(json.dumps({"schemaVersion": 1, "assemblies": rows}))
'''


@pytest.mark.skipif(sys.platform != "darwin", reason="copies with cp -c and signs with codesign")
def test_player_copies_retargets_and_records(tmp_path):
    app = bundle(tmp_path)
    result = viewport.player(app, tmp_path / "out", "750x1334", runner=[sys.executable, "-c", FAKE_RETARGET])
    copy = tmp_path / "out/Game.app/Contents/Resources/Data/Managed"
    assert (copy / "GameLogic.dll").read_bytes() == b"patched"
    assert (copy / "Assembly-CSharp.dll").read_bytes() == b"Assembly-CSharp.dll"
    assert (app / "Contents/Resources/Data/Managed/GameLogic.dll").read_bytes() == b"GameLogic.dll"
    assert result["environment"] == {"GREA_VIEWPORT": "750x1334"}
    assert result["retargetedAssemblies"] == 1 and result["retargetedCalls"] == 2
    assert json.loads((tmp_path / "out/viewport.json").read_text())["viewport"] == [750, 1334]


@pytest.mark.skipif(sys.platform != "darwin", reason="copies with cp -c")
def test_player_reports_retarget_failure(tmp_path):
    app = bundle(tmp_path)
    failing = [sys.executable, "-c", "import json;print(json.dumps({'schemaVersion':1,'error':'SHIM_TYPE_MISSING x'}));raise SystemExit(2)"]
    with pytest.raises(DevelopmentError) as error:
        viewport.player(app, tmp_path / "out", runner=failing)
    assert error.value.code == "VIEWPORT_RETARGET_FAILED"


def test_timed_frames_draw_the_viewport_before_they_read_it():
    # A batch-mode Player presents no frames: without its own drawing every saved frame was black.
    trace = (viewport.TARGETS / "GreaDevelopmentAudioTrace.cs").read_text(encoding="utf-8")
    runtime = (viewport.TARGETS / "GreaDevelopmentViewport.cs").read_text(encoding="utf-8")
    assert trace.count("Viewport.Capture()") == 1
    assert trace[:trace.index("Viewport.Capture()")].rstrip().splitlines()[-2].strip() == "GreaDevelopmentViewport.Draw();"
    draw = runtime[runtime.index("public static void Draw()"):runtime.index("public static Texture2D Capture()")]
    assert "isBatchMode" in draw and "camera.Render()" in draw


def test_runtime_source_contracts():
    runtime = (viewport.TARGETS / viewport.RUNTIME).read_text()
    for getter in viewport.GETTERS:
        assert f"public static {'Rect' if getter == 'safeArea' else 'int'} {getter} =>" in runtime
    capture = (viewport.TARGETS / "GreaDevelopmentPlayInput.cs").read_text()
    assert '"GreaDevelopment.Tools.GreaViewportScreen, GreaViewport"' in capture
    assert viewport.SHIM_TYPE == "GreaDevelopment.Tools.GreaViewportScreen"
