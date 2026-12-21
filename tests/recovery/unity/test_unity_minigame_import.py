"""What the target Editor needs on top of a converted mini game, checked with a stand-in for the Editor."""

import io
import json
import os
import re
import struct
import tarfile
import time
import wave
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
            empty = dict(unloadable=[], missing=[dict(path="Assets/Shop.prefab", count=1)], shaderErrors=[], unusable=[], previews=[])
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


def test_what_a_scene_had_is_noted_before_unity_opens_it(tmp_path):
    (tmp_path / "Assets").mkdir()
    for name, data in dict(Full=THING.encode() + b"--- !u!1 &7 stripped\nGameObject:\n", Empty=HEAD.encode() + b"--- !u!29 &1\n", Text=b"x", None_=b"",
                           Binary=bytes(48) + b"2022.3.2f1").items():
        (tmp_path / f"Assets/{name}.unity").write_bytes(data)
    assert {Path(row["path"]).stem: row["count"] for row in importing.scene_objects(tmp_path)} == dict(Full=1, Empty=0, Text=-1, None_=-1, Binary=0)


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


# An object with a Transform and a SpriteMask, which newer Editors keep in a built-in package.
MASK = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &1234567890123456781
GameObject:
  m_Component:
  - component: {fileID: 1234567890123456782}
  - component: {fileID: 1234567890123456783}
  m_Name: Mask
  m_IsActive: 1
--- !u!4 &1234567890123456782
Transform:
  m_GameObject: {fileID: 1234567890123456781}
  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}
  m_LocalScale: {x: 1, y: 1, z: 1}
--- !u!331 &1234567890123456783
SpriteMask:
  m_GameObject: {fileID: 1234567890123456781}
  m_Enabled: 1
"""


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
    mask = candidate / "Assets/Mask.prefab"
    mask.write_text(MASK)
    Path(str(mask) + ".meta").write_text(f"fileFormatVersion: 2\nguid: {'9' * 32}\nPrefabImporter:\n  externalObjects: {{}}\n")
    _, report = importing.import_project(candidate, tmp_path / "out", installed, previews=0)
    assert report["status"] == "completed", report["reason"]
    assert report["scriptsLeftOut"] == [] and (report["counts"]["prefabs"], report["counts"]["components"]) == (1, 2)


def test_a_part_of_the_engine_in_a_built_in_package_is_enabled(candidate, editor, tmp_path, monkeypatch):
    path = importing.SCRIPTS + "/Assembly-CSharp/Game/Shop.cs"
    error = (f"{path}(3,4): error CS1069: The type name 'Cloth' could not be found in the namespace 'UnityEngine'. This type has been "
             "forwarded to assembly 'UnityEngine.ClothModule, Version=0.0.0.0, Culture=neutral' Enable the built in package\n")
    for name in ("spritemask", "cloth"):
        module = importing.editor_packages(editor) / f"com.unity.modules.{name}/package.json"
        module.parent.mkdir()
        module.write_text('{"version": "1.0.0"}')
    Editor(monkeypatch, [error, ""])
    report = run(candidate, editor, tmp_path / "out")
    both = ["com.unity.modules.spritemask", "com.unity.modules.cloth"]  # the first is added before any import
    assert (report["status"], report["modules"], report["scriptsLeftOut"]) == ("completed", both, [])
    assert json.loads((Path(report["project"]) / "Packages/manifest.json").read_text())["dependencies"] == dict.fromkeys(both, "1.0.0")
    # Without such a package the script is taken out as before.
    module.unlink()
    Editor(monkeypatch, [error, ""])
    assert [row["script"] for row in run(candidate, editor, tmp_path / "again")["scriptsLeftOut"]] == [path]


def test_scripts_that_use_one_that_was_left_out_go_with_it(candidate):
    scripts = candidate / importing.SCRIPTS / "Assembly-CSharp"
    script(scripts / "Game/Page.cs", "1" * 32, "public class Page { public global::Game.Shop.Row[] rows; }")
    script(scripts / "Game/Hall.cs", "2" * 32, "public class Hall : global::Game.Page { }")
    script(scripts / "Game/Shopping.cs", "3" * 32, "public class Shopping { public global::Game.Shops other; }")
    rows = importing.settle_scripts(candidate, f"{importing.SCRIPTS}/Assembly-CSharp/Game/Shop.cs(1,2): error CS0246: x\n", None)
    assert {Path(row["script"]).stem: row["reason"] for row in rows} == {
        "Shop": "CS0246: x", "Page": "It uses Game.Shop, which was left out", "Hall": "It uses Game.Page, which was left out"}
    assert [path.stem for path in scripts.rglob("*.cs")] == ["Shopping"]


def scaler(mode=1, unit=1, width=720, height=1280, match=0, weight=0):
    return f"""--- !u!114 &7
MonoBehaviour:
  m_UiScaleMode: {mode}
  m_ReferencePixelsPerUnit: {unit}
  m_ScaleFactor: 1
  m_ReferenceResolution: {{x: {width}, y: {height}}}
  m_ScreenMatchMode: {match}
  m_MatchWidthOrHeight: {weight}
"""


def test_previews_use_the_canvas_of_the_game(tmp_path):
    assets = tmp_path / "Assets"
    assets.mkdir()
    assert importing.canvas_scaler(tmp_path) is None
    (assets / "Tool.prefab").write_text("%YAML 1.1\n" + scaler(0, 100, 800, 600) * 3)
    assert importing.canvas_scaler(tmp_path)["pixelsPerUnit"] == 100
    (assets / "Root.prefab").write_text("%YAML 1.1\n" + scaler(1, 50, 1080, 1920) * 2)
    assert importing.canvas_scaler(tmp_path)["width"] == 1080
    (assets / "Main.unity").write_text("%YAML 1.1\n" + scaler(0, 100, 800, 600) + scaler(match=1, weight=0.5))
    found = importing.canvas_scaler(tmp_path)
    assert found == dict(mode=1, match=1, pixelsPerUnit=1, scale=1, width=720, height=1280, weight=0.5)
    # The converter writes the same vector on lines of its own.
    main = (assets / "Main.unity").read_text()
    (assets / "Main.unity").write_text(main.replace("{x: 720, y: 1280}", "\n    x: 720\n    y: 1280"))
    assert "    x: 720\n" in (assets / "Main.unity").read_text() and importing.canvas_scaler(tmp_path) == found
    assert importing.picture_size(found, (750, 1334)) == (750, 1334) == importing.picture_size(None, (750, 1334))
    assert importing.picture_size(dict(found, width=1280, height=720), (750, 1334)) == (1334, 750)


IMAGE, SCALER = "fe87c0e1cc204ed48ad3b37840f39efc", "0cd44c1031e13a943bb63640046fad76"  # uGUI's own scripts


def sliced_project(root, with_scaler):
    """A popup background of 200 pixels with a red border of 8 pixels, for a canvas with 1 pixel per unit."""
    from PIL import Image

    assets = root / "Assets"
    picture = Image.new("RGB", (32, 32), (255, 0, 0))
    picture.paste((0, 255, 0), (8, 8, 24, 24))
    picture.save(assets / "Box.png")
    (assets / "Box.png.meta").write_text(f"""fileFormatVersion: 2
guid: {'7' * 32}
TextureImporter:
  mipmaps:
    enableMipMap: 0
  textureSettings:
    filterMode: 0
  nPOTScale: 0
  spriteMode: 1
  spriteMeshType: 0
  spritePixelsToUnits: 1
  spriteBorder: {{x: 8, y: 8, z: 8, w: 8}}
  textureType: 8
  textureCompression: 0
""")
    ids = [1234567890123456780 + n for n in range(4)]
    (assets / "Popup.prefab").write_text(f"""%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &{ids[0]}
GameObject:
  m_Component:
  - component: {{fileID: {ids[1]}}}
  - component: {{fileID: {ids[2]}}}
  - component: {{fileID: {ids[3]}}}
  m_Layer: 0
  m_Name: Popup
  m_IsActive: 1
--- !u!224 &{ids[1]}
RectTransform:
  m_GameObject: {{fileID: {ids[0]}}}
  m_LocalRotation: {{x: 0, y: 0, z: 0, w: 1}}
  m_LocalScale: {{x: 1, y: 1, z: 1}}
  m_AnchorMin: {{x: 0.5, y: 0.5}}
  m_AnchorMax: {{x: 0.5, y: 0.5}}
  m_SizeDelta: {{x: 200, y: 200}}
  m_Pivot: {{x: 0.5, y: 0.5}}
--- !u!222 &{ids[2]}
CanvasRenderer:
  m_GameObject: {{fileID: {ids[0]}}}
--- !u!114 &{ids[3]}
MonoBehaviour:
  m_GameObject: {{fileID: {ids[0]}}}
  m_Enabled: 1
  m_Script: {{fileID: 11500000, guid: {IMAGE}, type: 3}}
  m_Material: {{fileID: 0}}
  m_Color: {{r: 1, g: 1, b: 1, a: 1}}
  m_Maskable: 1
  m_Sprite: {{fileID: 21300000, guid: {'7' * 32}, type: 3}}
  m_Type: 1
  m_FillCenter: 1
  m_PixelsPerUnitMultiplier: 1
""")
    (assets / "Popup.prefab.meta").write_text(f"fileFormatVersion: 2\nguid: {'8' * 32}\nPrefabImporter:\n  externalObjects: {{}}\n")
    if with_scaler:
        owner = scaler(1, 1, 375, 667, 0, 0).replace("&7", "&1234567890123456790").replace(
            "MonoBehaviour:\n", f"MonoBehaviour:\n  m_Enabled: 1\n  m_Script: {{fileID: 11500000, guid: {SCALER}, type: 3}}\n")
        (assets / "Main.unity").write_text("%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n" + owner)


def border_width(path):
    """Red pixels from the left edge of the box on the middle row, and the width of the box."""
    from PIL import Image

    picture = Image.open(path).convert("RGB")
    row = [picture.getpixel((x, picture.height // 2)) for x in range(picture.width)]
    red = [r > 200 and g < 60 for r, g, _ in row]
    box = [red[x] or (row[x][1] > 200 and row[x][0] < 60) for x in range(len(row))]
    start = box.index(True)
    return next(n for n in range(len(row)) if not red[start + n]), sum(box)


@pytest.mark.parametrize("with_scaler, expected", [(True, (16, 400)), (False, (200, 200))])
@pytest.mark.skipif(os.environ.get("GREA_RUN_UNITY_NATIVE_TESTS") != "1", reason="set GREA_RUN_UNITY_NATIVE_TESTS=1 with Unity installed")
def test_a_sliced_border_is_drawn_as_wide_as_in_the_game(candidate, tmp_path, with_scaler, expected):
    """Twice the size for a design of half the width. Unity's default canvas swells the border until nothing else is left."""
    from grea.features.workflow.editors import find_editor

    installed = find_editor() or pytest.skip("the supported Unity is not installed")
    (candidate / "Packages/manifest.json").write_text(json.dumps(dict(dependencies={"com.unity.ugui": UGUI_VERSION})))
    for path in (candidate / "ProjectSettings/GraphicsSettings.asset", candidate / "Assets/Shop.prefab"):
        path.unlink()
    sliced_project(candidate, with_scaler)
    _, report = importing.import_project(candidate, tmp_path / "out", installed, previews=1)
    assert report["status"] == "completed", report["reason"]
    assert (report["previewCanvas"]["scaler"] is not None) is with_scaler
    drawn, width = border_width(tmp_path / "out" / report["previews"][0]["picture"])
    assert abs(drawn - expected[0]) <= 2 and abs(width - expected[1]) <= 2


HEAD = "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n"
THING = HEAD + """--- !u!1 &100000001
GameObject:
  serializedVersion: 6
  m_Component:
  - component: {fileID: 100000002}
  m_Name: Thing
  m_IsActive: 1
--- !u!4 &100000002
Transform:
  m_GameObject: {fileID: 100000001}
  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}
  m_LocalScale: {x: 1, y: 1, z: 1}
"""
SCRIPTLESS = HEAD + f"--- !u!114 &11400000\nMonoBehaviour:\n  m_Name: Data\n  m_Script: {{fileID: 11500000, guid: {'e' * 32}, type: 3}}\n"
FONT = Path(__file__).parents[3] / "examples/firefly-ferry/Project/Assets/Game/Content/Fonts/FerrySans-Medium.ttf"


def files():
    """({name: bytes} that Unity can use, {name: bytes} that it cannot), all made for this test."""
    from PIL import Image

    sound, picture = io.BytesIO(), io.BytesIO()
    with wave.open(sound, "wb") as writer:
        writer.setparams((1, 2, 22050, 0, "NONE", None))
        writer.writeframes(b"".join(struct.pack("<h", n * 97 % 20000 - 10000) for n in range(22050)))
    Image.effect_noise((64, 64), 80).convert("RGB").save(picture, "PNG")
    sound, picture = sound.getvalue(), picture.getvalue()
    # A recovered sound looked like this before the converter filled in the lengths of the header.
    streamed = sound[:4] + bytes(4) + sound[8:40] + bytes(4) + sound[44:]
    model = "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
    lost = THING.replace("100000002}\n  m_Name", "100000002}\n  - component: {fileID: 100000003}\n  m_Name") + SCRIPTLESS.split("\n", 2)[2].replace(
        "11400000", "100000003").replace("  m_Name: Data", "  m_GameObject: {fileID: 100000001}")
    good = {"Sound.wav": sound, "Picture.png": picture, "Font.ttf": FONT.read_bytes(), "Model.obj": model, "Thing.prefab": THING, "Level.unity": THING,
            # Without its script an asset or a component is a finding of its own, and a scene may be empty.
            "Data.asset": SCRIPTLESS, "Lost.prefab": lost, "Empty.unity": HEAD + "--- !u!29 &1\nOcclusionCullingSettings:\n  serializedVersion: 2\n",
            "Notes.txt": "x", "Unknown.xyz": "x",
            # Unity leaves these alone.
            "StreamingAssets/Picture.png": picture, "StreamingAssets/Sound.wav": sound, "Plugins/Android/Own.androidlib/res/icon.png": picture}
    bad = {"Bad/Streamed.wav": streamed, "Bad/Text.ogg": "x", "Bad/Half.png": picture[:len(picture) // 2], "Bad/Text.jpg": "x", "Bad/Half.ttf": good["Font.ttf"][:9999],
           "Bad/Text.ttf": "x", "Bad/Text.fbx": "x", "Bad/Text.obj": "x", "Bad/Text.unity": "x", "Bad/None.unity": b"", "Bad/Text.mat": "x", "Bad/Text.prefab": "x"}
    return good, bad


@pytest.mark.skipif(os.environ.get("GREA_RUN_UNITY_NATIVE_TESTS") != "1", reason="set GREA_RUN_UNITY_NATIVE_TESTS=1 with Unity installed")
def test_files_unity_cannot_use_are_named_and_the_others_are_not(candidate, tmp_path):
    from grea.features.workflow.editors import find_editor

    installed = find_editor() or pytest.skip("the supported Unity is not installed")
    modules = ("audio", "animation", "imageconversion")
    (candidate / "Packages/manifest.json").write_text(json.dumps(dict(dependencies={"com.unity.ugui": UGUI_VERSION} | {f"com.unity.modules.{name}": "1.0.0" for name in modules})))
    for path in (candidate / "ProjectSettings/GraphicsSettings.asset", candidate / "Assets/Shop.prefab"):
        path.unlink()
    good, bad = files()

    def imported(content, name):
        for path, data in content.items():
            (candidate / "Assets" / path).parent.mkdir(parents=True, exist_ok=True)
            (candidate / "Assets" / path).write_bytes(data if isinstance(data, bytes) else data.encode())
        _, report = importing.import_project(candidate, tmp_path / name, installed, previews=0)
        assert report["status"] == "completed", report["reason"]
        return report

    report = imported(good, "good")
    assert (report["unusableAssets"], report["unloadablePrefabs"]) == ([], [])
    assert {key: report["counts"][key] for key in ("prefabs", "missingScripts", "audioClips", "fonts")} == dict(prefabs=2, missingScripts=1, audioClips=1, fonts=1)
    report = imported(bad, "bad")
    found = {row["path"].removeprefix("Assets/"): row for row in report["unusableAssets"]}
    assert set(found) == set(bad) - {"Bad/Text.prefab"} and [row["path"] for row in report["unloadablePrefabs"]] == ["Assets/Bad/Text.prefab"]
    assert [found[f"Bad/{name}"]["kind"] for name in ("Streamed.wav", "Half.png", "Text.ttf", "Text.fbx", "Text.unity", "Text.mat")] == [
        "sound", "picture", "font", "model", "scene", "other"]
    assert all(row["detail"] and str(tmp_path) not in row["detail"] for row in found.values())
