"""What the target Editor needs on top of a converted mini game, checked with a stand-in for the Editor."""

import io
import json
import os
import re
import tarfile
import time
from pathlib import Path

import pytest

from grea.kernel.errors import DevelopmentError
from grea.kernel.unity_version import UGUI_VERSION, UNITY_EDITOR
from grea.recovery.unity import unity_minigame_import as importing

OWN, RENDERER, GONE, PACKAGE = ("abcd"[n] * 32 for n in range(4))
COUNTS = dict(prefabs=1, components=3, missingScripts=1, images=0, imagesWithoutSprite=0)


def script(path, guid, text="class A {}"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    Path(str(path) + ".meta").write_text(f"fileFormatVersion: 2\nguid: {guid}\n")


def reference(*guids):
    return "%YAML 1.1\n" + "".join(f"--- !u!114 &{n}\n  m_Script: {{fileID: 11500000, guid: {guid}, type: 3}}\n" for n, guid in enumerate(guids, 1))


@pytest.fixture
def candidate(tmp_path):
    root = tmp_path / "candidate"
    (root / "ProjectSettings").mkdir(parents=True)
    (root / "Packages").mkdir()
    (root / "ProjectSettings/ProjectVersion.txt").write_text(f"m_EditorVersion: {UNITY_EDITOR}\n")
    (root / "ProjectSettings/GraphicsSettings.asset").write_text(f"  m_CustomRenderPipeline: {{fileID: 11400000, guid: {OWN}, type: 2}}\n")
    (root / "Packages/manifest.json").write_text('{"dependencies": {}}')
    provider, scripts = root / importing.PROVIDER / "Scripts", root / importing.SCRIPTS
    script(provider / "Assembly-CSharp/Game/Shop.cs", OWN)
    script(provider / "Assembly-CSharp/Game/Lost.cs", GONE)
    script(scripts / "Assembly-CSharp/Game/Shop.cs", OWN)
    (root / "Assets/Shop.prefab").write_text(reference(OWN, GONE, GONE))
    return root


@pytest.fixture
def editor(tmp_path):
    """An Editor folder whose built-in packages are a small URP and ugui."""
    path, packages = tmp_path / "Editor/MacOS/Unity", tmp_path / "Editor/Resources/PackageManager/BuiltInPackages"
    path.parent.mkdir(parents=True)
    path.write_text("")
    universal = packages / importing.UNIVERSAL
    script(universal / "Runtime/UniversalAdditionalCameraData.cs", PACKAGE)
    script(universal / "Editor/ShaderGUI.cs", "e" * 32)
    (universal / "package.json").write_text('{"version": "17.7.0"}')
    resources = packages / "com.unity.ugui" / importing.unity_tmp_shaders.RESOURCES
    resources.parent.mkdir(parents=True)
    with tarfile.open(resources, "w:gz") as tar:
        for name, data in {"1/pathname": b"Assets/TextMesh Pro/Resources/TMP Settings.asset\n00", "1/asset": b"settings", "1/asset.meta": b"meta"}.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


class Editor:
    """Runs no Unity: each call takes the next log, and the probe writes its figures."""

    def __init__(self, monkeypatch, logs, probe=None):
        self.logs, self.methods, self.probe = list(logs), [], probe
        monkeypatch.setattr(importing, "run_editor", self)

    def __call__(self, editor, project, log, deadline, method=None, environment=None):
        self.methods.append(method)
        if method:
            request = json.loads(Path(environment["GREA_MINIGAME_PROBE"]).read_text())
            assert (project / importing.PROBE_FOLDER / "Editor/UnityMinigameProbe.cs").is_file()
            if self.probe is not None:
                log.write_text(self.probe)
                return 1
            empty = dict(unloadable=[], missing=[dict(path="Assets/Shop.prefab", count=1)], shaderErrors=[], previews=[])
            Path(request["output"]).write_text(json.dumps(dict(COUNTS, error="", **empty)))
            return 0
        text = self.logs.pop(0)
        if text is None:
            return None
        log.write_text(text)
        return 1 if text else 0


def run(candidate, editor, out):
    return importing.import_project(candidate, out, editor)[1]


def test_a_project_that_imports_is_counted_and_left_clean(candidate, editor, tmp_path, monkeypatch):
    steps = Editor(monkeypatch, [""])
    report = run(candidate, editor, tmp_path / "out")
    assert (report["status"], report["counts"], report["pipeline"], report["textMeshPro"]) == ("completed", COUNTS, None, None)
    assert report["missingScriptClasses"] == [dict(script="Assembly-CSharp/Game/Lost", references=2)]
    assert steps.methods == [None, "Grea.Recovery.MinigameProbe.Run"] and not (Path(report["project"]) / importing.PROBE_FOLDER).exists()
    assert "not compared" in report["visual"]


def test_scripts_that_do_not_compile_are_taken_out_and_named(candidate, editor, tmp_path, monkeypatch):
    path = importing.SCRIPTS + "/Assembly-CSharp/Game/Shop.cs"
    Editor(monkeypatch, [f"{path}(3,4): error CS0246: no type Foo\n{path}(5,6): error CS0103: x\n", ""])
    report = run(candidate, editor, tmp_path / "out")
    project = Path(report["project"])
    assert report["status"] == "completed" and report["scriptsLeftOut"] == [dict(script=path, reason="CS0246: no type Foo")]
    assert not (project / path).exists() and (project / importing.LEFT_OUT / "Game/Scripts/Assembly-CSharp/Game/Shop.cs.meta").is_file()
    assert (candidate / path).is_file()


@pytest.mark.parametrize("log, code", [("Assets/Other/A.cs(1,2): error CS0246: x\n", "IMPORT_FAILED"), (None, "IMPORT_TIMEOUT")])
def test_an_import_that_cannot_be_helped_stops_with_its_reason(candidate, editor, tmp_path, monkeypatch, log, code):
    steps = Editor(monkeypatch, [log])
    report = run(candidate, editor, tmp_path / "out")
    assert (report["status"], report["reason"]["code"], len(steps.methods)) == ("failed", code, 1)
    assert json.loads((tmp_path / "out/import.json").read_text())["reason"] == report["reason"]


def test_a_game_with_the_universal_pipeline_uses_the_one_of_the_editor(candidate, editor, tmp_path, monkeypatch):
    Editor(monkeypatch, [""])
    name = importing.UNIVERSAL_RUNTIME
    script(candidate / importing.PROVIDER / f"Scripts/{name}/UnityEngine/UniversalAdditionalCameraData.cs", RENDERER)
    script(candidate / importing.SCRIPTS / f"{name}/UnityEngine/UniversalAdditionalCameraData.cs", RENDERER)
    (candidate / "Assets/Camera.prefab").write_text(reference(RENDERER, OWN))
    report = run(candidate, editor, tmp_path / "out")
    project = Path(report["project"])
    assert report["pipeline"]["version"] == "17.7.0" and report["pipeline"]["assemblies"][0]["scripts"] == 1
    assert json.loads((project / "Packages/manifest.json").read_text())["dependencies"][importing.UNIVERSAL] == "17.7.0"
    assert (project / "Assets/Camera.prefab").read_text() == reference(PACKAGE, OWN)
    assert not (project / importing.SCRIPTS / name).exists()
    assert "m_CustomRenderPipeline: {fileID: 0}" in (project / "ProjectSettings/GraphicsSettings.asset").read_text()


def test_text_mesh_pro_gets_its_settings_only_when_the_source_has_none(candidate, editor, tmp_path, monkeypatch):
    Editor(monkeypatch, ["", ""])
    script(candidate / importing.PROVIDER / "Scripts/Unity.TextMeshPro/TMPro/TMP_Text.cs", RENDERER)
    report = run(candidate, editor, tmp_path / "out")
    settings = Path(report["project"]) / "Assets/TextMesh Pro/Resources/TMP Settings.asset"
    assert report["textMeshPro"]["settings"] == "package" and settings.read_bytes() == b"settings"
    own = candidate / "Assets/Resources/TMP Settings.asset"
    own.parent.mkdir()
    own.write_text("own")
    report = run(candidate, editor, tmp_path / "again")
    assert report["textMeshPro"]["settings"] == "source" and not (Path(report["project"]) / "Assets/TextMesh Pro").exists()


def test_an_assembly_that_an_installed_package_has_is_not_declared_twice(candidate, editor):
    folder = candidate / importing.SCRIPTS / importing.UNIVERSAL_RUNTIME
    folder.mkdir()
    definition = (folder / f"{importing.UNIVERSAL_RUNTIME}.asmdef")
    definition.write_text("{}")
    log = f"Assembly with name '{importing.UNIVERSAL_RUNTIME}' already exists ({definition.relative_to(candidate).as_posix()})"
    rows = importing.settle_scripts(candidate, log, importing.editor_packages(editor))
    assert [row["script"] for row in rows] == [importing.UNIVERSAL_RUNTIME] and not folder.exists()


def test_package_scripts_leave_out_editor_code_and_names_used_twice(editor):
    packages = importing.editor_packages(editor)
    assert importing.package_scripts(packages, (importing.UNIVERSAL,)) == {"UniversalAdditionalCameraData": PACKAGE}
    script(packages / importing.UNIVERSAL / "Runtime/Other/UniversalAdditionalCameraData.cs", OWN)
    assert importing.package_scripts(packages, (importing.UNIVERSAL,)) == {}


def test_the_editor_is_never_started_for_another_project_version(candidate, editor, tmp_path):
    (candidate / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 2022.3.1f1\n")
    with pytest.raises(DevelopmentError):
        importing.run_editor(editor, candidate, tmp_path / "x.log", time.monotonic() + 5)
    with pytest.raises(DevelopmentError, match="UNITY_PROJECT_MISSING"):
        importing.import_project(tmp_path, tmp_path / "out", editor)


def test_a_check_that_stops_names_its_first_compile_error(candidate, editor, tmp_path, monkeypatch):
    broken = "Assets/GreaMinigameProbe/Editor/UnityMinigameProbe.cs(59,30): error CS0117: no definition"
    Editor(monkeypatch, [""], "Some Exception before it\n" + broken + "\nAborting batchmode due to failure\n")
    report = run(candidate, editor, tmp_path / "out")
    assert report["reason"] == dict(code="PROBE_FAILED", message="工程已导入，但核对没有完成：" + broken)
    Editor(monkeypatch, [""], "nothing to see\n")
    assert run(candidate, editor, tmp_path / "again")["reason"]["message"].endswith("原因见 probe.log")


PLACED = [importing.PROBE, importing.PROBE.with_name("UnitySerializedFieldReadback.cs"), importing.PROBE.with_name("GreaOriginalSerializedFields.cs"),
          Path(importing.__file__).with_name("GreaLayoutSizeLimits.cs.txt")]


@pytest.mark.parametrize("path", PLACED, ids=lambda path: path.name)
def test_scripts_placed_beside_the_games_own_look_up_unity_first(path):
    """C# prefers a class without a namespace to the names of a using directive, unless the directive is inside the namespace."""
    before, after = re.split(r"^namespace ", path.read_text(encoding="utf-8"), maxsplit=1, flags=re.M)
    assert not re.search(r"^\s*using ", before, re.M) and re.search(r"^    using UnityEngine;", after, re.M)


SAME_NAMES = ("GraphicsSettings", "Image", "Canvas", "Camera", "Debug", "Shader", "GameObject", "Transform", "Component", "Texture2D", "RenderTexture",
              "AssetDatabase", "SerializedObject", "Color", "Rect", "Vector3", "File", "Path", "Environment", "LayoutUtility", "ILayoutElement", "ScriptableObject")


@pytest.mark.skipif(os.environ.get("GREA_RUN_UNITY_NATIVE_TESTS") != "1", reason="set GREA_RUN_UNITY_NATIVE_TESTS=1 with Unity installed")
def test_a_game_whose_classes_are_called_like_unitys_is_checked_by_the_real_editor(candidate, tmp_path):
    from grea.features.workflow.editors import find_editor

    installed = find_editor() or pytest.skip("the supported Unity is not installed")
    (candidate / "Packages/manifest.json").write_text(json.dumps(dict(dependencies={"com.unity.ugui": UGUI_VERSION})))
    for path in (candidate / "ProjectSettings/GraphicsSettings.asset", candidate / "Assets/Shop.prefab"):
        path.unlink()
    folder = candidate / "Assets/Game/Scripts/Assembly-CSharp"
    folder.joinpath("SameNames.cs").write_text("".join(f"public class {name} {{ }}\n" for name in SAME_NAMES))
    # A game may also add to Unity's own namespace, and bring the same extension methods.
    folder.joinpath("Extensions.cs").write_text("namespace UnityEngine { public static class Extra { public static System.Collections.Generic.IEnumerable<T> "
                                                "Take<T>(this System.Collections.Generic.IEnumerable<T> rows, int count) { return rows; } } }\n")
    folder.joinpath("GreaLayoutSizeLimits.cs").write_text(PLACED[3].read_text(encoding="utf-8"), encoding="utf-8")
    folder.joinpath("GreaOriginalSerializedFields.cs").write_text(PLACED[2].read_text(encoding="utf-8"), encoding="utf-8")
    editor_folder = candidate / "Assets/Game/Editor"
    editor_folder.mkdir(parents=True)
    editor_folder.joinpath("UnitySerializedFieldReadback.cs").write_text(PLACED[1].read_text(encoding="utf-8"), encoding="utf-8")
    _, report = importing.import_project(candidate, tmp_path / "out", installed, previews=0)
    assert report["status"] == "completed", report["reason"]
    assert report["scriptsLeftOut"] == [] and report["counts"]["prefabs"] == 0
