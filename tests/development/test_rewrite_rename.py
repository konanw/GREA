import json
from pathlib import Path
import shutil

import pytest

from grea.commands.interface import inventory
from grea.development.rewrite.rename import rewrite
from grea.kernel.errors import DevelopmentError

GUID = "1e83efec5bf75094d88e4531e5370bf9"
SCRIPT_GUID = "00000000000000000000000000000003"

UNITY_COMPONENT = """
namespace UnityEngine {
    public class Component : Object {
        public Transform transform => null;
    }
    public class Transform : Component {
        public Transform Find(string name) => null;
    }
}
"""



def _dotnet8():
    """Use GREA's pinned .NET 8 toolchain, not whichever dotnet is first on PATH."""
    from grea.development.csharp import _resolve_toolchain
    try:
        return _resolve_toolchain()["dotnet"]
    except Exception:
        return None

def put(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    return path


def put_json(path, value):
    return put(path, json.dumps(value))


def yaml_asset(names):
    text = "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n"
    for file_id, name, parent in names:
        text += (f"--- !u!1 &{file_id}\nGameObject:\n  m_Name: {name}\n"
                 f"--- !u!224 &{file_id + 100}\nRectTransform:\n"
                 f"  m_GameObject: {{fileID: {file_id}}}\n  m_Father: {{fileID: {parent + 100 if parent else 0}}}\n")
    return text


@pytest.fixture
def example(tmp_path):
    project = tmp_path / "project"
    scenarios = tmp_path / "qa"
    prefab = project / "Assets/Resources/ui/GardenUI.prefab"
    yaml = yaml_asset([(1, "GardenUI", 0), (2, "m_rectTools", 1), (3, "m_btnWater", 2),
                       (4, "m_imgDrop", 3), (5, "Viewport", 2)])
    put(prefab, yaml)
    put(Path(str(prefab) + ".meta"), f"fileFormatVersion: 2\nguid: {GUID}\n")
    attach_script(prefab, 1, SCRIPT_GUID)
    put(project / "Assets/Catalog.asset", "%YAML 1.1\nExample:\n  resourceKey: UI/GardenUI\n")
    put(project / "Assets/GardenUI.cs.meta", f"fileFormatVersion: 2\nguid: {SCRIPT_GUID}\n")
    put(project / "Assets/GardenUI.cs", """
namespace UnityEngine {
    public class Object { }
}
namespace UnityEngine.Scripting.APIUpdating {
    public sealed class MovedFromAttribute : System.Attribute {
        public MovedFromAttribute(bool auto, string ns, string assembly, string type) { }
    }
}
namespace Sample {
    // 🌱 UTF-16 positions after this comment differ from Python offsets.
    sealed class GardenUI : UnityEngine.Object
    {
        GardenUI() { }
    }
    class Registry
    {
        void Init() { RegisterWindow("GardenUI", "UI/GardenUI"); }
        static void RegisterWindow(string name, string path) { }
        object Make() => typeof(GardenUI);
        object OtherType() => typeof(Other.GardenUI);
#if EDITOR
        object EditorType() => typeof(Sample.GardenUI);
#endif
        string Unrelated() => "m_btnWater is a button";
        // FindChild("m_missing");
    }
}
""")
    put(project / "Assets/Other.cs", "namespace Other { class GardenUI { } }")
    town = project / "Assets/Town.unity"
    put(town, yaml_asset([(1, "m_rectTown", 0), (2, "m_btnEnter", 1)]))
    put(Path(str(town) + ".meta"), "fileFormatVersion: 2\nguid: 00000000000000000000000000000004\n")
    put_json(scenarios / "scene.json", {"steps": [
        {"root": "GardenUI", "observe": "GardenUI", "click": "m_rectTools/m_btnWater", "clickGraphic": "m_imgDrop",
         "text": ["Keep me"]},
        {"root": "GardenUI", "observe": "GardenUI", "click": "m_btnWater",
         "clickGraphic": "m_imgDrop", "waitClickRoot": "GardenUI",
         "waitClick": "m_rectTools/m_btnWater", "active": ["m_rectTools/Viewport"],
         "visible": ["m_rectTools/m_btnWater", "m_imgDrop"], "hidden": ["m_imgDrop"],
         "textPath": "m_rectTools/m_btnWater", "textTarget": "m_imgDrop"},
        {"root": "GardenUI", "click": "@Water", "within": "m_btnWater(Clone)", "itemText": "Tray 1"},
        {"root": "m_rectTown", "click": "m_btnEnter"},
    ]})
    suite = put_json(scenarios / "suite.json", {"cases": [
        {"id": "first", "scenario": "scene.json"}, {"id": "second", "scenario": "scene.json"},
    ]})
    return dict(project=project, suite=suite, scenario_root=scenarios, map_path=tmp_path / "map.json",
                report=tmp_path / "report.json", domain="garden", source_commit="fixture")


def compile_inputs(example, tmp_path, *extra_files):
    return [
        f"{profile}={put_json(tmp_path / (profile + '.json'), {'assemblies': [
            {'name': 'Sample', 'sourceFiles': ['Assets/GardenUI.cs', 'Assets/Other.cs', *extra_files], 'defines': [profile.upper()]}]})}"
        for profile in ("Standalone", "Editor")
    ]


def assets(example):
    return example["project"] / "Assets"


def attach_script(prefab, object_id, script_guid):
    with prefab.open("a") as stream:
        stream.write(f"--- !u!114 &{object_id + 1000}\nMonoBehaviour:\n"
                     f"  m_GameObject: {{fileID: {object_id}}}\n"
                     f"  m_Script: {{fileID: 11500000, guid: {script_guid}, type: 3}}\n")


def add_component_lookups(example, members):
    file = assets(example) / "GardenUI.cs"
    file.write_text(file.read_text().replace(": UnityEngine.Object", ": UnityEngine.Component")
                    .replace("        GardenUI() { }", members) + UNITY_COMPONENT)


def test_rename_plan_and_two_profile_application(example, tmp_path):
    dotnet = _dotnet8()
    if not dotnet:
        pytest.skip("requires a local .NET 8 SDK for verified apply")
    add_component_lookups(example, '''
        GardenUI() { }
        const string Path = @"m_rectTools/m_btnWater";
        object Read() => FindChild(Path);
        object Another() => FindChild("m_rectTools/Viewport");
        object TransformRead() => transform.Find("m_rectTools/m_btnWater");
        object FindChild(string path) => transform.Find(path);''')
    args = dict(**example, compilation=compile_inputs(example, tmp_path), dotnet=dotnet)
    before = (assets(example) / "Resources/ui/GardenUI.prefab").read_bytes()
    receipt = rewrite(**args)
    plan = json.loads(example["map_path"].read_bytes())
    assert receipt["counts"]["needsReview"] == 0, plan
    assert receipt["counts"]["selectors"] == 21
    assert receipt["counts"]["cases"] == 2
    assert (assets(example) / "Resources/ui/GardenUI.prefab").read_bytes() == before
    assert plan["windows"][0]["new"]["windowName"] == "garden.garden"
    assert any(row["assetGuid"] == GUID and row["gameObjectFileId"] == "3" for row in plan["nodes"])
    assert any(row["constant"] == "Path" and row["new"] == "Tools/WaterButton"
               for row in plan["codeReferences"] if "constant" in row)
    assert next(row for row in plan["selectors"] if row["pointer"] == "/steps/2/within")["new"] == "WaterButton(Clone)"
    receipt = rewrite(**args, apply=True)
    assert receipt["published"], receipt
    assert all(result["passed"] for result in receipt["compilation"].values())
    assert not (assets(example) / "Resources/ui/GardenUI.prefab").exists()
    prefab = assets(example) / "Resources/ui/GardenWindow.prefab"
    assert "m_Name: WaterButton" in prefab.read_text()
    assert "m_Name: GardenWindow" in prefab.read_text()
    assert GUID in Path(str(prefab) + ".meta").read_text()
    assert not Path(str(prefab.with_name("GardenUI.prefab")) + ".meta").exists()
    assert not (assets(example) / "GardenUI.cs").exists()
    assert "00000000000000000000000000000003" in (assets(example) / "GardenWindow.cs.meta").read_text()
    assert 'resourceKey: "UI/GardenWindow"' in (assets(example) / "Catalog.asset").read_text()
    assert "m_Name: Town" in (assets(example) / "Town.unity").read_text()
    assert "m_Name: EnterButton" in (assets(example) / "Town.unity").read_text()
    code = (assets(example) / "GardenWindow.cs").read_text()
    assert "MovedFromAttribute(true" in code
    assert "typeof(Other.GardenUI)" in code
    assert "typeof(Sample.GardenWindow)" in code
    assert 'const string Path = "Tools/WaterButton";' in code
    assert 'transform.Find("Tools/WaterButton")' in code
    assert 'RegisterWindow("garden.garden", "UI/GardenWindow")' in code
    assert "class GardenWindow" in code and "typeof(GardenWindow)" in code
    assert '"m_btnWater is a button"' in code and '// FindChild("m_missing");' in code
    step = json.loads((example["scenario_root"] / "scene.json").read_bytes())["steps"][1]
    assert step["root"] == "garden.garden" and step["waitClick"] == "Tools/WaterButton"
    assert step["textTarget"] == "DropImage" and step["clickGraphic"] == "DropImage"
    assert receipt["static"]["checkedCodeReferences"] == 5


def test_sibling_collision_uses_component_or_ordinal(example, tmp_path):
    prefab = assets(example) / "Resources/ui/GardenUI.prefab"
    with prefab.open("a") as stream:
        stream.write(yaml_asset([(6, "DropImage", 3)]).split("\n", 2)[2])
    result = rewrite(**example)
    assert result["counts"]["collisionsResolved"] == 1
    plan = json.loads(example["map_path"].read_bytes())
    assert next(row["newPath"][-1] for row in plan["nodes"] if row["gameObjectFileId"] == "6") == "DropImageContainer"


def test_conflicting_window_ids_block(example, tmp_path):
    original_prefab = assets(example) / "Resources/ui/GardenUI.prefab"
    prefab = put(original_prefab.with_name("GardenWindow.prefab"), yaml_asset([(10, "GardenWindow", 0)]))
    put(prefab.with_suffix(".prefab.meta"), "guid: 00000000000000000000000000000005\n")
    scenario = example["scenario_root"] / "scene.json"
    doc = json.loads(scenario.read_bytes())
    doc["steps"].append({"root": "GardenWindow"})
    put_json(scenario, doc)
    result = rewrite(**example)
    assert result["staticIssueCounts"]["WINDOW_ID_COLLISION"] == 1
    dotnet = _dotnet8()
    if not dotnet:
        pytest.skip("requires a local .NET 8 SDK for verified apply")
    original = original_prefab.read_bytes()
    result = rewrite(**example, apply=True, compilation=compile_inputs(example, tmp_path), dotnet=dotnet)
    assert result["status"] == "blocked" and not result["published"]
    assert result["static"]["issues"]
    assert original_prefab.read_bytes() == original


def test_short_selector_uses_path_when_new_leaf_is_ambiguous(example):
    prefab = assets(example) / "Resources/ui/GardenUI.prefab"
    with prefab.open("a") as stream:
        stream.write(yaml_asset([(6, "Another", 1), (7, "DropImage", 6)]).split("\n", 2)[2])
    rewrite(**example)
    plan = json.loads(example["map_path"].read_bytes())
    selected = next(row for row in plan["selectors"] if row["pointer"] == "/steps/1/hidden/0")
    assert selected["new"] == "Tools/WaterButton/DropImage"


def test_clone_leaf_avoids_another_prefab_template_name(example):
    prefab = assets(example) / "Resources/ui/GardenUI.prefab"
    with prefab.open("a") as stream:
        stream.write(yaml_asset([(6, "m_itemWater", 2)]).split("\n", 2)[2])
    other = put(prefab.with_name("WaterItem.prefab"), yaml_asset([(10, "WaterItem", 0)]))
    put(other.with_suffix(".prefab.meta"), "guid: 00000000000000000000000000000006\n")
    scenario = example["scenario_root"] / "scene.json"
    doc = json.loads(scenario.read_bytes())
    doc["steps"].append({"root": "GardenUI", "click": "m_itemWater(Clone)"})
    put_json(scenario, doc)
    rewrite(**example)
    plan = json.loads(example["map_path"].read_bytes())
    selected = next(row for row in plan["selectors"] if row["pointer"] == "/steps/4/click")
    assert selected["new"] == "WaterItemTemplate(Clone)"
    assert selected["gameObjectFileId"] == "6"


def test_scenario_drift_rejected_before_compilation(example):
    rewrite(**example)
    scenario = example["scenario_root"] / "scene.json"
    scenario.write_bytes(scenario.read_bytes() + b"\n")
    with pytest.raises(DevelopmentError, match="digests differ"):
        rewrite(**example, apply=True)


def test_command_declares_plan_and_apply():
    rows = inventory("code", "rewrite-rename")["commands"]
    assert len(rows) == 1
    assert any(set(group["options"]) == {"plan", "apply"} and group["required"] for group in rows[0]["exclusiveGroups"])


def test_roles_callbacks_and_grouped_review(example, tmp_path):
    prefab = assets(example) / "Resources/ui/GardenUI.prefab"
    extension = yaml_asset([(6, "m_img", 2), (7, "m_img", 2), (8, "GameObject", 2), (9, "Unnamed", 2)])
    with prefab.open("a") as stream:
        stream.write(extension.split("\n", 2)[2])
        stream.write("--- !u!114 &230\nMonoBehaviour:\n"
                     "  m_GameObject: {fileID: 8}\n"
                     "  m_Script: {fileID: 11500000, guid: 4e29b1a8efbd4b44bb3f3716e73f07ff, type: 3}\n"
                     "      m_MethodName: OnClickClose\n")
    scenario = example["scenario_root"] / "scene.json"
    doc = json.loads(scenario.read_bytes())
    doc["steps"].extend([{"root": "GardenUI", "click": "GameObject"}, {"root": "GardenUI", "observe": "GardenUI",
                                                                       "visible": ["Unnamed"]}])
    put_json(scenario, doc)
    receipt = rewrite(**example)
    plan = json.loads(example["map_path"].read_bytes())
    names = {row["gameObjectFileId"]: row["newPath"][-1] for row in plan["nodes"] if row["newPath"]}
    assert [names[str(file_id)] for file_id in range(6, 10)] == ["Image", "Image2", "CloseButton", "Unnamed"]
    assert receipt["counts"]["nodeNeedsReview"] == 1
    review = json.loads(Path(receipt["review"]).read_bytes())["windows"]["garden.garden"][0]
    assert review["fileId"] == "9"
    assert review["references"][0]["pointer"] == "/steps/5/visible/0"
    dotnet = _dotnet8()
    if not dotnet:
        pytest.skip("requires a local .NET 8 SDK for verified apply")
    outcome = rewrite(**example, apply=True, allow_review=True, compilation=compile_inputs(example, tmp_path), dotnet=dotnet)
    assert outcome["published"] and outcome["static"]["passed"], outcome
    renamed = (assets(example) / "Resources/ui/GardenWindow.prefab").read_text()
    assert "m_Name: CloseButton" in renamed and "m_Name: Unnamed" in renamed


def test_localization_uses_key_instead_of_display_text(example):
    prefab = assets(example) / "Resources/ui/GardenUI.prefab"
    with prefab.open("a") as stream:
        stream.write(yaml_asset([(6, "Unnamed", 2)]).split("\n", 2)[2])
        stream.write("--- !u!114 &230\nMonoBehaviour:\n"
                     "  m_GameObject: {fileID: 6}\n"
                     "  m_Text: Water the garden\n"
                     "  TextId: 4242\n")
    put(assets(example) / "TextKeys.cs", "enum TextKeys { ID_LABEL_WATER_CONFIRMATION = 4242 }")
    scenario = example["scenario_root"] / "scene.json"
    doc = json.loads(scenario.read_bytes())
    doc["steps"].append({"root": "GardenUI", "visible": ["Unnamed"]})
    put_json(scenario, doc)
    rewrite(**example)
    plan = json.loads(example["map_path"].read_bytes())
    node = next(row for row in plan["nodes"] if row["gameObjectFileId"] == "6")
    assert node["newPath"] == ["Tools", "WaterConfirmationLabel"]
    assert not node["needsReview"]


def test_pending_selector_is_grouped_under_its_effective_root(example):
    scenario = example["scenario_root"] / "scene.json"
    doc = json.loads(scenario.read_bytes())
    doc["steps"].append({"root": "GardenUI", "observe": "m_rectTown", "click": "Missing"})
    put_json(scenario, doc)
    receipt = rewrite(**example)
    groups = json.loads(Path(receipt["review"]).read_bytes())["windows"]
    assert list(groups) == ["garden.garden"]
    assert groups["garden.garden"][0]["references"][0]["pointer"] == "/steps/4/click"


def test_typed_navigation_bridge():
    from grea.development.rewrite.rename import patch_text
    from grea.development.rewrite.rename_navigation import navigation_edits

    original = b'''class Navigation<TWindow> {
    public static string LegacyName(Type value) => value.Name;
    public void RegisterResourcePath(string name, string path) => paths[name] = path;
    public TWindow Find(string name) => byName.TryGetValue(name, out var entry) ? entry.Window : null;
    void Load(Entry entry) {
        string path = paths.TryGetValue(entry.Name, out var registered) ? registered : "UI/" + entry.Name;
    }
}'''
    windows = [dict(id="garden.shop", aliases=["GardenShop"], needsReview=False,
                    old=dict(typeName="GardenShop"),
                    new=dict(rootName="GardenShopWindow", typeName="GardenShopWindow", contentKey="UI/GardenShopWindow"))]
    edits, issues = navigation_edits("Navigation.cs", original.decode(), windows)
    assert not issues
    result = patch_text(original, edits, "Navigation.cs").decode()
    assert 'LegacyName(Type value) => RewriteWindowNames.Id(value.Name)' in result
    assert '["GardenShopWindow"] = "garden.shop"' in result
    assert '["garden.shop"] = "UI/GardenShopWindow"' in result
    assert 'RewriteWindowNames.Key(entry.Name, "UI/" + entry.Name)' in result


def test_cold_start_template_factory_and_owned_animation(example, tmp_path):
    import zlib

    project_assets = assets(example)
    window = project_assets / "Resources/ui/GardenUI.prefab"
    clip_guid = "00000000000000000000000000000007"
    tray = put(window.with_name("Tray.prefab"), yaml_asset([(10, "Tray", 0), (11, "m_btnCollect", 10)]))
    put(tray.with_suffix(".prefab.meta"), "guid: 00000000000000000000000000000006\n")
    clip = put(project_assets / "Water.anim", "%YAML 1.1\nAnimationClip:\n"
               "  m_FloatCurves:\n  - serializedVersion: 2\n    path: m_rectTools/m_btnWater\n"
               f"  m_ClipBindingConstant:\n    - serializedVersion: 2\n      path: {zlib.crc32(b'm_rectTools/m_btnWater')}\n")
    put(clip.with_suffix(".anim.meta"), f"guid: {clip_guid}\n")
    with window.open("a") as stream:
        stream.write("--- !u!111 &225\nAnimation:\n  m_GameObject: {fileID: 1}\n"
                     f"  m_Animation: {{fileID: 7400000, guid: {clip_guid}, type: 2}}\n")
    source = project_assets / "GardenUI.cs"
    source.write_text(source.read_text() + """
namespace Sample {
    class RuntimeFactory {
        UnityEngine.GameObject Build() => new UnityEngine.GameObject("FloatingPrompt");
    }
}
namespace UnityEngine {
    class GameObject { public GameObject(string name) { } }
}
""")
    suite = json.loads(example["suite"].read_bytes())
    suite["cases"][0]["cold"] = {"scenario": "cold.json"}
    put_json(example["suite"], suite)
    cold = put_json(example["scenario_root"] / "cold.json", {"steps": [
        {"root": "GardenUI", "click": "Tray(Clone)/m_btnCollect"},
        {"root": "FloatingPrompt", "click": "@text:42"},
    ]})
    outcome = rewrite(**example)
    assert outcome["counts"]["needsReview"] == 0
    plan = json.loads(example["map_path"].read_bytes())
    rows = [row for row in plan["selectors"] if row["scenarioPath"] == cold.name]
    assert rows[1]["new"] == "Tray(Clone)/CollectButton"
    assert rows[2]["factorySources"] == ["Assets/GardenUI.cs"]
    dotnet = _dotnet8()
    if not dotnet:
        pytest.skip("requires a local .NET 8 SDK for verified apply")
    outcome = rewrite(**example, apply=True, compilation=compile_inputs(example, tmp_path), dotnet=dotnet)
    assert outcome["published"] and outcome["static"]["checkedSerializedPaths"] == 1, outcome
    assert 'path: "Tools/WaterButton"' in clip.read_text()
    assert str(zlib.crc32(b"Tools/WaterButton")) in clip.read_text()


def test_loaded_template_selector_keeps_unproven_instance_name(example):
    project_assets = assets(example)
    tray = put(project_assets / "Resources/ui/Tray2.prefab",
               yaml_asset([(10, "Tray2", 0), (11, "m_btnCollect", 10)]))
    put(tray.with_suffix(".prefab.meta"), "guid: 00000000000000000000000000000006\n")
    source = project_assets / "GardenUI.cs"
    source.write_text(source.read_text().replace("GardenUI() { }", """GardenUI() { LoadAsset("UI/Tray2"); }
        static object LoadAsset(string path) => null;"""))
    suite = json.loads(example["suite"].read_bytes())
    suite["cases"][0]["cold"] = {"scenario": "resource.json"}
    put_json(example["suite"], suite)
    put_json(example["scenario_root"] / "resource.json", {"steps": [
        {"root": "GardenUI", "click": "Tray2/m_btnCollect", "visible": ["Tray2"]},
    ]})

    rewrite(**example)
    plan = json.loads(example["map_path"].read_bytes())
    row = next(row for row in plan["selectors"] if row["scenarioPath"] == "resource.json" and row["field"] == "click")
    assert row["new"] == "Tray2/m_btnCollect"
    assert row["needsReview"] and row["reviewClassification"] == "selector requires runtime context"
    assert row["assetPath"] == "Assets/Resources/ui/Tray2.prefab" and row["gameObjectFileId"] == "11"
    root = next(row for row in plan["selectors"] if row["scenarioPath"] == "resource.json" and row["field"] == "visible")
    assert root["new"] == "Tray2" and root["needsReview"] and root["gameObjectFileId"] == "10"


def test_infers_node_path_parameters_across_assembly_and_base_class(example, tmp_path):
    dotnet = _dotnet8()
    if not dotnet:
        pytest.skip("requires a local .NET 8 SDK for Roslyn path inference")
    put(assets(example) / "LookupBase.cs", """
namespace UnityEngine { public class Object { } }
public class LookupBase : UnityEngine.Component {
    protected object Forward(string path) {
        var alias = path;
        return transform.Find(alias);
    }
    protected T CreateWidget<T>(string path, bool visible) {
        Forward(path);
        return default;
    }
    protected object CreateWidget(string caption, int style) => null;
    protected object Wrap(int style, string path) => CreateWidget<object>(path, true);
}
""" + UNITY_COMPONENT)
    file = assets(example) / "GardenUI.cs"
    code = file.read_text().replace("    public class Object { }", "").replace(": UnityEngine.Object", ": LookupBase")
    code = code.replace("        GardenUI() { }", '''        GardenUI() { }
        object Widget() => base.CreateWidget<object>(visible: true, path: @"m_rectTools/m_btnWater");
        object Wrapped() => Wrap(path: "m_rectTools/Viewport", style: 1);
        void WithLocal(bool water) {
            var path = water ? "m_rectTools/m_btnWater" : "m_rectTools/Viewport";
            Wrap(1, path);
            Wrap(2, path);
        }
        object Caption() => CreateWidget("m_btnWater", 1);
        object AlreadyMissing() => Wrap(1, "m_rectTools/Absent");''')
    file.write_text(code)
    compilation = [
        f"{profile}={put_json(tmp_path / (profile + '.json'), {'assemblies': [
            {'name': 'Base', 'sourceFiles': ['Assets/LookupBase.cs']},
            {'name': 'Sample', 'sourceFiles': ['Assets/GardenUI.cs', 'Assets/Other.cs'],
             'projectReferences': ['Base'], 'defines': [profile.upper()]}]})}"
        for profile in ("Standalone", "Editor")
    ]

    rewrite(**example, compilation=compilation, dotnet=dotnet)
    plan = json.loads(example["map_path"].read_bytes())
    semantic = [row for row in plan["codeReferences"] if row.get("sink")]
    assert any(row["api"] == "CreateWidget" and row["new"] == "Tools/WaterButton" for row in semantic)
    assert any(row["api"] == "Wrap" and row["new"] == "Tools/Viewport" for row in semantic)
    assert not any(row["old"] == "m_btnWater" for row in semantic)
    assert {row["new"] for row in semantic if row.get("localUses") == 2} == {"Tools/WaterButton", "Tools/Viewport"}
    assert not any(row["needsReview"] for row in semantic if row.get("localUses") == 2)
    result = rewrite(**example, apply=True, allow_review=True, compilation=compilation, dotnet=dotnet)
    assert result["published"], result
    assert result["static"]["pathLiteralAudit"]["introducedMismatches"] == 0
    assert any(row["old"] == "m_rectTools/Absent"
               for row in result["static"]["pathLiteralAudit"]["baselineUnresolved"])


def test_receiver_audit_rejects_path_that_only_resolves_on_another_prefab(example, tmp_path, monkeypatch):
    from importlib import import_module

    dotnet = _dotnet8()
    if not dotnet:
        pytest.skip("requires a local .NET 8 SDK")
    add_component_lookups(example, 'object Read() => transform.Find("m_rectTools/m_btnWater");')
    other = put(assets(example) / "Resources/ui/Other.prefab",
                yaml_asset([(11, "Other", 0), (12, "m_rectTools", 11), (13, "m_btnWater", 12)])
                + "--- !u!114 &213\nMonoBehaviour:\n  m_GameObject: {fileID: 13}\n"
                + "  m_MethodName: OnClickDecoy\n")
    put(other.with_suffix(".prefab.meta"), "guid: 00000000000000000000000000000022\n")
    scenario = example["scenario_root"] / "scene.json"
    doc = json.loads(scenario.read_bytes())
    doc["steps"].append({"root": "Other", "click": "m_rectTools/m_btnWater"})
    put_json(scenario, doc)
    args = dict(**example, compilation=compile_inputs(example, tmp_path), dotnet=dotnet)
    rewrite(**args)
    module = import_module("grea.development.rewrite.rename")
    stage = module.stage

    def stage_wrong_path(*args):
        payload, *rest = stage(*args)
        path = "Assets/GardenUI.cs"
        assert b"m_Name: DecoyButton" in payload["Assets/Resources/ui/Other.prefab"][1]
        assert b"m_Name: Tools" in payload["Assets/Resources/ui/Other.prefab"][1]
        target, content = payload[path]
        payload[path] = target, content.replace(b'"Tools/WaterButton"', b'"Tools/DecoyButton"')
        return payload, *rest

    monkeypatch.setattr(module, "stage", stage_wrong_path)
    result = rewrite(**args, apply=True, allow_review=True)
    assert not result["published"], result
    assert (assets(example) / "Resources/ui/GardenUI.prefab").is_file()
    assert any(row["code"] == "RENAME_INTRODUCED_LITERAL_MISMATCH" and row["assetGuid"] == GUID
               for row in result["static"]["issues"])


def test_effect_dynamic_receiver_and_owned_widget(example, tmp_path):
    dotnet = _dotnet8()
    if not dotnet:
        pytest.skip("requires a local .NET 8 SDK")
    project_assets = assets(example)
    effect = put(project_assets / "Resources/effect/Transition.prefab",
                 yaml_asset([(11, "Transition", 0), (12, "m_rectTools", 11), (13, "m_btnWater", 12)]))
    effect_guid = "00000000000000000000000000000023"
    put(effect.with_suffix(".prefab.meta"), f"guid: {effect_guid}\n")
    dynamic_resource = put(project_assets / "Resources/ui/DynamicWidget.prefab",
                           yaml_asset([(31, "DynamicWidget", 0), (32, "m_rectDynamic", 31), (33, "m_imgIcon", 32)]))
    put(dynamic_resource.with_suffix(".prefab.meta"), "guid: 00000000000000000000000000000026\n")
    add_component_lookups(example, """
        object Owned() => transform.Find("m_rectTools").Find("m_btnWater");
        object Effect() {
            var instance = UnityEngine.Object.Instantiate(UnityEngine.Resources.Load<UnityEngine.GameObject>("effect/Transition"));
            var transform = instance.transform;
            return transform.Find("m_rectTools/m_btnWater");
        }
        object LoadDynamic(string key) =>
            UnityEngine.Resources.Load<UnityEngine.GameObject>(key).transform.Find("m_rectDynamic/m_imgIcon");
        object Unknown(UnityEngine.Transform transform) => transform.Find("m_rectDynamic/m_imgIcon");
        object ArbitraryField() => effectRoot.Find("m_rectDynamic/m_imgIcon");
        UnityEngine.Transform effectRoot;
    """)
    put(project_assets / "Other.cs", """
namespace Other { class GardenUI { } }
namespace UnityEngine {
    public partial class Object {
        public static T Instantiate<T>(T original) where T : Object => null;
    }
    public class GameObject : Object { public Transform transform => null; }
    public static class Resources {
        public static T Load<T>(string key) where T : Object => null;
    }
}
""")
    file = project_assets / "GardenUI.cs"
    file.write_text(file.read_text().replace("class Object { }", "partial class Object { }"))
    widget_script = "00000000000000000000000000000024"
    widget = put(project_assets / "Resources/ui/SmallWidget.prefab",
                 yaml_asset([(21, "SmallWidget", 0), (22, "m_goInner", 21), (23, "m_btnApply", 22)]))
    put(widget.with_suffix(".prefab.meta"), "guid: 00000000000000000000000000000025\n")
    attach_script(widget, 22, widget_script)
    put(project_assets / "SmallWidget.cs.meta", f"guid: {widget_script}\n")
    put(project_assets / "SmallWidget.cs",
        'class SmallWidget : UnityEngine.Component { object Apply() => transform.Find("m_btnApply"); }')
    args = dict(**example, compilation=compile_inputs(example, tmp_path, "Assets/SmallWidget.cs"), dotnet=dotnet)
    rewrite(**args)
    plan = json.loads(example["map_path"].read_bytes())
    rows = [r for r in plan["codeReferences"] if r["kind"] == "nodePath" and r.get("old")]
    effect_row, = [r for r in rows if r["old"] == "m_rectTools/m_btnWater"]
    assert effect_row["old"] == effect_row["new"]
    assert effect_row["receiverAnchors"][0]["assetGuid"] == effect_guid
    review = [r for r in rows if r["old"] == "m_rectDynamic/m_imgIcon"]
    assert len(review) == 3 and all(r["needsReview"] and r["new"] == r["old"] for r in review)
    assert next(r for r in rows if r["sourceFile"] == "Assets/SmallWidget.cs")["relativeToFileId"] == "22"
    initial_effect = effect.read_bytes()
    result = rewrite(**args, apply=True, allow_review=True)
    assert result["published"], result
    rewritten = (project_assets / "GardenWindow.cs").read_text()
    assert 'transform.Find("Tools").Find("WaterButton")' in rewritten
    assert 'return transform.Find("m_rectTools/m_btnWater");' in rewritten
    assert 'transform.Find("ApplyButton")' in (project_assets / "SmallWidget.cs").read_text()
    assert effect.read_bytes() == initial_effect


def test_window_name_literals_in_lookups_comparisons_and_collections(example, tmp_path):
    dotnet = _dotnet8()
    if not dotnet:
        pytest.skip("requires a local .NET 8 SDK")
    file = assets(example) / "GardenUI.cs"
    file.write_text(file.read_text().replace("public class Object { }", "public class Object { public string name { get; set; } }"))
    code = '''
using UnityEngine;
namespace UnityEngine {
    public class GameObject : Object { public static GameObject Find(string value) => null; }
}
namespace Other {
    class GardenUI {
        GameObject Find(string name) => GameObject.Find(name);
        GameObject Find(int number) => null;
        GameObject Wrap(string name) => Find(name);
        GameObject ByName(GameObject target, string name) => target.name == name ? target : null;
        object Q(GameObject obj) => Wrap(@"GardenUI(Clone)") ?? GameObject.Find("GardenUI") ??
            ByName(obj, "GardenUI");
        GameObject AlreadyRewritten() => GameObject.Find("GardenWindow");
        GameObject UsesRuntimeId() => GameObject.Find("garden.garden");
        GameObject Child() => GameObject.Find("/GardenUI/m_rectTools/m_btnWater");
        bool HasName(GameObject obj) => "GardenUI" != obj.name &&
            obj.name.Equals("GardenUI") && obj.name.StartsWith("GardenUI");
        bool HasType(object obj) => obj.GetType().Name == "GardenUI";
        bool HasDeclaredType() => typeof(Sample.GardenUI).Name == "GardenUI";
        int Case(GameObject obj) { switch (obj.name) { case "GardenUI": return 1; default: return 0; } }
        readonly string[] names = { "GardenUI", "GardenUI(Clone)", "GardenUI Help" };
    }
}
'''
    put(assets(example) / "Other.cs", code)
    put(assets(example) / "Navigation.cs", '''
using System;
using System.Collections.Generic;
using UnityEngine;
interface IPrefab<T> { void Bind(T window, string objectName, float depth); }
class Prefab<T> : IPrefab<T> {
    readonly GameObject instance = new GameObject();
    public void Bind(T window, string objectName, float depth) => Place(instance, objectName);
    static void Place(GameObject root, string name) => root.name = name;
}
class Navigation<TWindow> where TWindow : class {
    class Entry {
        public string Name;
        public TWindow Window;
        public Entry(string name, TWindow window) { Name = name; Window = window; }
    }
    readonly Dictionary<string, string> paths = new();
    readonly Dictionary<string, Entry> byName = new();
    const string Compatibility = "GardenUI";
    static string LegacyName(Type value) => value.Name;
    void RegisterResourcePath(string name, string path) => paths[name] = path;
    TWindow Find(string name) => byName.TryGetValue(name, out var entry) ? entry.Window : null;
    void Open<T>() where T : TWindow, new() {
        string name = LegacyName(typeof(T));
        Load(Begin(name, () => new T()));
    }
    Entry Begin(string name, Func<TWindow> factory) { return new Entry(name, factory()); }
    void Load(Entry entry) {
        string key = paths.TryGetValue(entry.Name, out var registered) ? registered : "UI/" + entry.Name;
        IPrefab<TWindow> prefab = new Prefab<TWindow>();
        prefab.Bind(entry.Window, entry.Name, 0);
    }
}
''')
    compilation = compile_inputs(example, tmp_path, "Assets/Navigation.cs")
    args = dict(**example, compilation=compilation, dotnet=dotnet, navigation_source="Assets/Navigation.cs")
    rewrite(**args)
    plan = json.loads(example["map_path"].read_bytes())
    assert any(row["kind"] == "typeName" and row["new"] == "GardenWindow" for row in plan["codeReferences"])
    assert any(row["api"] == "ByName" and row["kind"] == "runtimeName" for row in plan["codeReferences"])
    assert plan["runtimeWindowNameRule"]["origin"] == "inferred"
    review = [row for row in plan["codeReferences"] if row["kind"] == "unclassifiedNameLiteral"]
    assert len(review) == 2 and all(row["api"] == "name collection" for row in review)
    plan["nameLiteralDecisions"] = [
        {**{field: row[field] for field in ("sourceFile", "span", "old")},
         "classification": "typeName", "reason": "These collection entries describe CLR names"}
        for row in review
    ]
    put_json(example["map_path"], plan)
    outcome = rewrite(**args, apply=True)
    assert outcome["published"], outcome
    assert outcome["static"]["nameLiteralAudit"]["remainingLiterals"] == 0
    rewritten = (assets(example) / "Other.cs").read_text()
    assert outcome["runtimeWindowNameRule"]["kind"] == "windowId"
    assert outcome["static"]["nameLiteralAudit"]["checkedRuntimeNames"] == 10
    assert 'Wrap("garden.garden") ?? GameObject.Find("garden.garden")' in rewritten
    assert 'ByName(obj, "garden.garden")' in rewritten
    assert 'case "garden.garden":' in rewritten
    assert 'AlreadyRewritten() => GameObject.Find("garden.garden")' in rewritten
    assert 'UsesRuntimeId() => GameObject.Find("garden.garden")' in rewritten
    assert 'GameObject.Find("/garden.garden/Tools/WaterButton")' in rewritten
    assert 'obj.GetType().Name == "GardenWindow"' in rewritten
    assert 'typeof(Sample.GardenWindow).Name == "GardenWindow"' in rewritten
    assert 'names = { "GardenWindow", "GardenWindow(Clone)", "GardenUI Help" }' in rewritten
    assert 'Compatibility = "GardenUI"' in (assets(example) / "Navigation.cs").read_text()


def test_exact_name_literals_block_unclassified_reviews_even_in_inactive_code(example, tmp_path):
    dotnet = _dotnet8()
    if not dotnet:
        pytest.skip("requires a local .NET 8 SDK")
    put(assets(example) / "Other.cs", r'''
namespace Other {
    class GardenUI {
        string Echo(string text) => text;
        string Active() => $"{Echo(@"GardenUI")}";
#if OTHER_PROFILE
        string Inactive() => "GardenU\u0049";
#endif
        // "GardenUI" in a comment is ignored.
    }
}
''')
    args = dict(**example, compilation=compile_inputs(example, tmp_path), dotnet=dotnet)
    plan_reply = rewrite(**args)
    assert plan_reply["unclassifiedReviewItems"] == 2
    result = rewrite(**args, apply=True, allow_review=True)
    assert not result["published"]
    assert result["static"]["nameLiteralAudit"]["remainingLiterals"] == 2
    assert sum(issue["code"] == "UNCLASSIFIED_RENAME_REVIEW" for issue in result["static"]["issues"]) == 2
    assert (assets(example) / "GardenUI.cs").exists()

    plan = json.loads(example["map_path"].read_bytes())
    plan["nameLiteralDecisions"] = [
        {**{field: row[field] for field in ("sourceFile", "span", "old")},
         "classification": "persistentKey", "reason": "Preserve the externally supplied key"}
        for row in plan["codeReferences"] if row["kind"] == "unclassifiedNameLiteral"
    ]
    put_json(example["map_path"], plan)
    outcome = rewrite(**args, apply=True, allow_review=True)
    assert outcome["published"], outcome
    assert outcome["static"]["nameLiteralAudit"]["remainingLiterals"] == 0
    assert (assets(example) / "Other.cs").read_text().count('("Garden" + "UI")') == 2


def test_unproven_runtime_window_host_and_wrong_staged_name_block_publish(example, tmp_path, monkeypatch):
    from importlib import import_module

    dotnet = _dotnet8()
    if not dotnet:
        pytest.skip("requires a local .NET 8 SDK")
    put(assets(example) / "Other.cs", '''
namespace UnityEngine {
    class GameObject : Object { public static GameObject Find(string name) => null; }
}
namespace Other { class GardenUI { } }
class Lookup {
    object Find() => UnityEngine.GameObject.Find("GardenWindow");
}
''')
    args = dict(**example, compilation=compile_inputs(example, tmp_path), dotnet=dotnet)
    assert rewrite(**args)["unclassifiedReviewItems"] == 1
    result = rewrite(**args, apply=True, allow_review=True)
    assert not result["published"]

    mapping = json.loads(example["map_path"].read_bytes())
    mapping["rules"]["runtimeWindowNames"] = {"kind": "windowId", "reason": "Custom host assigns its registered ID"}
    put_json(example["map_path"], mapping)
    module = import_module("grea.development.rewrite.rename")
    stage = module.stage

    def stage_wrong_name(*args):
        payload, *rest = stage(*args)
        path = "Assets/Other.cs"
        target, content = payload[path]
        payload[path] = target, content.replace(b'"garden.garden"', b'"GardenWindow"')
        return payload, *rest

    with monkeypatch.context() as patch:
        patch.setattr(module, "stage", stage_wrong_name)
        failed = rewrite(**args, apply=True)
    assert not failed["published"]
    assert failed["static"]["nameLiteralAudit"]["remainingLiterals"] == 0
    assert any(row["code"] == "RUNTIME_WINDOW_NAME_AFTER" and row["expected"] == "garden.garden"
               and row["actual"] == "GardenWindow" for row in failed["static"]["issues"])
    success = rewrite(**args, apply=True)
    assert success["published"]
    assert success["runtimeWindowNameRule"] == {
        "kind": "windowId", "origin": "rules", "reason": "Custom host assigns its registered ID",
    }
    assert 'GameObject.Find("garden.garden")' in (assets(example) / "Other.cs").read_text()
