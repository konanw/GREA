"""The replacement loop through a real Unity Editor, and the pictures a real Player shows. Everything is drawn here.
Runs only with GREA_RUN_UNITY_PLAYER_TESTS=1 and the supported Editor: the loop opens Unity four times, about three
minutes; the Player needs macOS and about two minutes."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from grea.features.workflow.editors import find_editor
from grea.kernel.io import sha
from grea.kernel.unity_version import PROJECT_VERSION_TEXT, UGUI_VERSION, UNITY_EDITOR

from . import replacement as kit, samples

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tools/unity/fixtures/step-runner"
EDITOR = find_editor() if os.environ.get("GREA_RUN_UNITY_PLAYER_TESTS") == "1" else None
MODULES = ("ui", "imgui", "uielements", "jsonserialize", "screencapture", "imageconversion")

PREPARE = """using System.IO;
using UnityEditor;
using UnityEngine;
using UnityEngine.UI;

public class KitImport : AssetPostprocessor
{
    void OnPreprocessTexture()
    {
        var importer = (TextureImporter)assetImporter;
        if (!assetPath.StartsWith("Assets/Game/Art/") || !importer.importSettingsMissing) return;
        importer.textureType = TextureImporterType.Sprite;
        importer.spriteImportMode = SpriteImportMode.Single;
        if (assetPath.EndsWith("/panel.png")) importer.spriteBorder = new Vector4(20, 20, 20, 20);
        if (assetPath.EndsWith("/icon.png"))
        {
            var settings = new TextureImporterSettings();
            importer.ReadTextureSettings(settings);
            settings.spriteAlignment = (int)SpriteAlignment.Custom;
            settings.spritePivot = new Vector2(0.25f, 0.75f);
            importer.SetTextureSettings(settings);
        }
    }
}

public static class Kit
{
    static Sprite Load(string name) => AssetDatabase.LoadAssetAtPath<Sprite>("Assets/Game/Art/" + name + ".png");

    static Image Add(Transform parent, string name, Vector2 at, Vector2 size)
    {
        var image = new GameObject(name, typeof(RectTransform), typeof(Image)).GetComponent<Image>();
        image.transform.SetParent(parent, false);
        image.sprite = Load(name);
        image.rectTransform.anchoredPosition = at;
        image.rectTransform.sizeDelta = size;
        if (name == "panel") image.type = Image.Type.Sliced;
        return image;
    }

    static void Window(string path, System.Action<Transform> fill)
    {
        var root = new GameObject(Path.GetFileNameWithoutExtension(path), typeof(RectTransform));
        ((RectTransform)root.transform).sizeDelta = new Vector2(600, 800);
        fill(root.transform);
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        PrefabUtility.SaveAsPrefabAsset(root, path);
        Object.DestroyImmediate(root);
    }

    public static void Prepare()
    {
        PlayerSettings.productName = "Derived";
        Window("Assets/Game/UI/Mail/MailWindow.prefab", root =>
        {
            Add(root, "panel", Vector2.zero, new Vector2(560, 700));
            Add(root, "icon", new Vector2(0, 200), new Vector2(96, 96));
            var image = Add(root, "button", new Vector2(0, -250), new Vector2(160, 80));
            var button = image.gameObject.AddComponent<Button>();
            button.targetGraphic = image;
            button.transition = Selectable.Transition.SpriteSwap;
            button.spriteState = new SpriteState { pressedSprite = Load("button_down") };
        });
        Window("Assets/Game/UI/Shop/ShopWindow.prefab", root =>
        {
            Add(root, "panel", Vector2.zero, new Vector2(400, 300));
            Add(root, "back", new Vector2(0, 300), new Vector2(200, 100));
        });
        AssetDatabase.SaveAssets();
    }
}
"""

# Shows two pictures that no Prefab or scene names: one on the window, one on a Prefab-like copy beside it.
LOADED = """using UnityEngine;
using UnityEngine.UI;

public static class LoadedPictures
{
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void Show()
    {
        var canvas = Object.FindObjectsByType<Canvas>(FindObjectsInactive.Include)[0].transform;
        Add(canvas.Find("ShopWindow"), "loaded_goods");
        var toast = new GameObject("ToastWindow(Clone)", typeof(RectTransform));
        toast.transform.SetParent(canvas, false);
        Add(toast.transform, "loaded_toast");
        Add(toast.transform, "loaded_hidden").color = new Color(1, 1, 1, 0);
    }

    static Image Add(Transform parent, string name)
    {
        var image = new GameObject(name + "_node", typeof(RectTransform), typeof(Image)).GetComponent<Image>();
        image.transform.SetParent(parent, false);
        image.sprite = Resources.Load<Sprite>("Pictures/" + name);
        image.raycastTarget = false;
        image.rectTransform.anchoredPosition = new Vector2(-250, 600);
        return image;
    }
}
"""


def grea(*argv):
    process = subprocess.run([sys.executable, "-m", "grea.cli", *map(str, argv)], capture_output=True, text=True, encoding="utf-8",
                             env=dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONUTF8="1"), timeout=3600)
    receipt = json.loads(process.stdout)
    return receipt.get("result") or receipt, process.returncode


def unity(project, method, log, *options, **env):
    process = subprocess.run([EDITOR, "-batchmode", "-quit", "-projectPath", str(project), "-executeMethod", method, "-logFile", str(log), *options],
                             env=dict(os.environ, **env), capture_output=True, timeout=1800)
    if process.returncode:
        raise AssertionError(f"Unity exited with {process.returncode}: " + log.read_text(encoding="utf-8", errors="replace")[-3000:])


def new_project(root, files):
    modules = {f"com.unity.modules.{name}": "1.0.0" for name in MODULES}
    for path, text in {"ProjectSettings/ProjectVersion.txt": PROJECT_VERSION_TEXT,
                       "Packages/manifest.json": json.dumps({"dependencies": {"com.unity.ugui": UGUI_VERSION, **modules}}), **files}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8", newline="\n")
    return root


def content(project):
    return {path.relative_to(project).as_posix(): sha(path.read_bytes()) for top in ("Assets", "ProjectSettings") for path in sorted((project / top).rglob("*"))
            if path.is_file()}


@unittest.skipUnless(EDITOR, "needs GREA_RUN_UNITY_PLAYER_TESTS=1 and the Unity Editor")
class RealEditor(unittest.TestCase):
    def setUp(self):
        self.temp = Path(os.environ.get("GREA_ART_TEST_DIR") or tempfile.mkdtemp()).resolve() / self._testMethodName[:24]
        self.temp.mkdir(parents=True)
        if "GREA_ART_TEST_DIR" not in os.environ:
            self.addCleanup(shutil.rmtree, self.temp.parent)

    def run_grea(self, *argv, code=0):
        result, got = grea(*argv)
        self.assertEqual(got, code, result)
        return result

    def test_one_window_goes_from_the_list_to_the_project_and_back(self):
        temp = self.temp
        project = new_project(temp / "project", {"Assets/Editor/Kit.cs": PREPARE})
        (project / "Assets/Game/Art").mkdir(parents=True)
        for name, image in {"icon": samples.draw("original icon"), "panel": kit.panel(), "button": kit.button((240, 170, 40, 255)),
                            "button_down": kit.button((180, 110, 20, 255)), "back": samples.draw("original back", (200, 100)).convert("RGB")}.items():
            image.save(project / f"Assets/Game/Art/{name}.png")
        unity(project, "Kit.Prepare", temp / "prepare.log")
        (temp / "style.md").write_text("Blue and sand.", encoding="utf-8")
        kit.contract(temp / "contract.json")
        self.run_grea("art", "inventory", "--project", project, "--output", temp / "inventory")
        self.run_grea("art", "library", "--inventory", temp / "inventory", "--output", temp / "library")
        self.run_grea("art", "request", "--inventory", temp / "inventory", "--interface", kit.WINDOW, "--style", temp / "style.md", "--output", temp / "request")
        ids = kit.ids(json.loads((temp / "inventory/inventory.json").read_text(encoding="utf-8")))
        asked = {row["id"] for row in json.loads((temp / "request/request.json").read_text(encoding="utf-8"))["items"]}
        names = ("icon", "panel", "button", "button_down")
        self.assertEqual(asked, {ids[name] for name in names})
        kit.answer(temp / "result", "request", {ids[name]: kit.new_art(name) for name in names})
        self.run_grea("art", "check", "--inventory", temp / "inventory", "--library", temp / "library", "--request", temp / "request", "--result", temp / "result",
                      "--output", temp / "check")
        before = content(project)
        self.run_grea("art", "compare", "--check", temp / "check", "--contract", temp / "contract.json", "--interface", kit.WINDOW, "--output", temp / "compare")
        document = json.loads((temp / "compare/compare.json").read_text(encoding="utf-8"))
        shown = {row["prefab"]: row for row in document["interfaces"]}
        self.assertEqual(set(shown), {kit.WINDOW, kit.OTHER})
        self.assertGreater(shown[kit.WINDOW]["changed"], .3)
        self.assertGreater(shown[kit.OTHER]["changed"], .05)
        self.assertEqual(content(project), before)
        review = temp / "review.json"
        review.write_text(json.dumps(dict(contract="grea-art-review/1", compareSha256=sha((temp / "compare/compare.json").read_bytes()), confirmedBy="Test",
                                          rows=[dict(prefab=kit.WINDOW, verdict="pass"), dict(item=ids["button_down"], verdict="pass")])), encoding="utf-8")
        self.run_grea("art", "confirm", "--compare", temp / "compare", "--review", review, "--output", temp / "confirmed")
        result = self.run_grea("art", "import", "--check", temp / "check", "--confirmed", temp / "confirmed", "--contract", temp / "contract.json", "--output", temp / "import")
        self.assertEqual((result["pictures"], result["states"]), (4, {"verified": 4}))
        after = content(project)
        self.assertEqual({path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}, {f"Assets/Game/Art/{name}.png" for name in names})
        # The Editor refuses a picture somebody changed, and puts the ones before it back.
        with Image.open(project / kit.ICON) as image:
            image.convert("RGBA").rotate(90).save(project / kit.ICON)
        result, code = grea("art", "rollback", "--import", temp / "import", "--output", temp / "refused")
        self.assertEqual((code, result["error"]["code"]), (2, "ART_ROLLBACK_FAILED"))
        shutil.copyfile(next((temp / "check/accepted").glob(ids["icon"] + ".png")), project / kit.ICON)
        self.run_grea("art", "rollback", "--import", temp / "import", "--output", temp / "back")
        self.assertEqual(content(project), before)

    @unittest.skipUnless(sys.platform == "darwin", "the Player fixture is a macOS app")
    def test_pictures_loaded_by_name_are_found_in_the_windows_that_show_them(self):
        temp = self.temp
        project = new_project(temp / "Project", {"Assets/Game/Code/LoadedPictures.cs": LOADED})
        shutil.copytree(FIXTURE / "Assets", project / "Assets", dirs_exist_ok=True)
        shutil.copyfile(FIXTURE / "manifest.json", project / "Packages/manifest.json")
        pictures = project / "Assets/Game/Resources/Pictures"
        pictures.mkdir(parents=True)
        for name in ("loaded_goods", "loaded_toast", "loaded_hidden", "never_loaded"):
            samples.draw(name).save(pictures / f"{name}.png")
        (project / "Assets/Editor/Sprites.cs").write_text(PREPARE.split("public static class Kit\n")[0].replace("Assets/Game/Art/", "Assets/Game/Resources/"), encoding="utf-8")
        for action, name, part in (("steps-stage", "stage", "QA"), ("viewport-stage", "viewport", "GreaViewport")):
            self.run_grea("qa", action, "--project", project, "--out", temp / name, *(("--directory", "Assets/QA") if part == "QA" else ()))
            shutil.copytree(temp / name / "Assets" / part, project / "Assets" / part)
        app = temp / "Build/Fixture.app"
        unity(project, "FixtureBuild.Run", temp / "build.log", "-buildTarget", "OSXUniversal", FIXTURE_OUT=str(app))
        run = temp / "suite/runs/shop"
        run.mkdir(parents=True)
        scenario = temp / "shop.json"
        scenario.write_text(json.dumps(dict(id="shop", phase="look", steps=[dict(root="MainWindow", label="open", click="ShopButton"), dict(root="ShopWindow", label="look")])),
                            encoding="utf-8")
        executable = next((app / "Contents/MacOS").iterdir())
        done = subprocess.run([str(executable), "-batchmode", "-force-metal", "-logFile", str(run / "player.log")], timeout=150, capture_output=True,
                              env=dict(os.environ, GREA_STEPS_SCENARIO=str(scenario), GREA_STEPS_PICTURES="1", GREA_STEPS_RESULT=str(temp / "result.json"),
                                       CFFIXED_USER_HOME=str(temp / "home")))
        log = (run / "player.log").read_text(encoding="utf-8", errors="replace")
        self.assertEqual(done.returncode, 0, log[-3000:])
        (temp / "suite/results.json").write_text(json.dumps(dict(contract="grea-qa-progression-results/1", cases=[dict(id="shop", runDir="runs/shop", scenario=str(scenario))])),
                                                 encoding="utf-8")
        for window in ("Shop/ShopWindow", "Toast/ToastWindow"):
            samples.put(project, f"Assets/Game/UI/{window}.prefab", samples.prefab("Assets/Game/Resources/Pictures/never_loaded.png"))
        self.run_grea("art", "inventory", "--project", project, "--shown", temp / "suite", "--output", temp / "inventory")
        items = {Path(item["files"][0]["path"]).stem: item for item in json.loads((temp / "inventory/inventory.json").read_text(encoding="utf-8"))["items"]}
        self.assertEqual(items["loaded_goods"]["use"]["windows"], ["ShopWindow"], [line for line in log.splitlines() if " pictures window=" in line])
        self.assertEqual(items["loaded_toast"]["use"]["windows"], ["ToastWindow"])
        self.assertEqual((items["loaded_toast"]["batch"], items["loaded_toast"]["use"]["features"]), ("feature:Toast", ["Toast"]))
        self.assertNotIn("windows", items["loaded_hidden"]["use"])
        self.assertNotIn("windows", items["never_loaded"]["use"])


if __name__ == "__main__":
    unittest.main()
