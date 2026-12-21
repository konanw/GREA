"""A web build made for this test whose only content is the framework's save store: it writes, runs on, and finds the save after the page is loaded again.

The same page with ?raw writes with FileStream.Flush(true) instead, which Unity 6000.7 cannot do on the web; the start check must say so.
Runs only with GREA_RUN_UNITY_PLAYER_TESTS=1, Unity's WebGL module and a Chromium browser; the build takes a few minutes.
"""
import json
import os
import shutil
from pathlib import Path

import pytest

from grea.development.release import smoke
from grea.development.release.build import build
from grea.features.workflow.editors import find_editor
from grea.host.browser import Browser, find_browser
from grea.kernel.unity_version import UNITY_EDITOR

pytestmark = pytest.mark.skipif(os.environ.get("GREA_RUN_UNITY_PLAYER_TESTS") != "1", reason="native Player gate")

FRAMEWORK = Path(__file__).parents[2] / "tools/unity/framework/packages/com.grea.framework"
GAME = r"""
using System.Collections.Generic; using System.IO; using System.Linq; using UnityEngine; using Grea.Foundation.Runtime;
public sealed class SaveGame : MonoBehaviour
{
    [RuntimeInitializeOnLoadMethod] static void Begin()
    {
        new GameObject("Camera", typeof(Camera));
        new GameObject("Game").AddComponent<SaveGame>();
    }
    int frame; bool raw; FileSaveStore store;
    void Start()
    {
        raw = Application.absoluteURL.Contains("?raw"); store = new FileSaveStore(Application.persistentDataPath, "player", "qa", false);
        int visits = int.Parse(store.Read() ?? "0") + 1; Write(visits.ToString()); Debug.Log("visit " + visits);
    }
    void Update()
    {
        if (++frame <= 40) Write((store.Read() ?? "1"));
        if (frame == 60) Debug.Log("still running");
    }
    // A frame that comes in between destroys the list or its loop. It only comes when the browser needs longer than a frame, so the file is large.
    void Write(string text)
    {
        var numbers = Enumerable.Range(0, 200).ToList(); long sum = 0;
        if (raw) using (var file = new FileStream(Path.Combine(Application.persistentDataPath, "raw.txt"), FileMode.Create)) { file.Write(new byte[8 << 20], 0, 8 << 20); file.Flush(true); }
        else store.Write(text);
        foreach (int number in numbers) sum += number;
        if (sum != 19900) Debug.LogError("the list was destroyed: " + sum);
    }
}
"""
SCENE = "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!29 &1\nOcclusionCullingSettings:\n  serializedVersion: 2\n"


@pytest.fixture(scope="module")
def player(tmp_path_factory):
    editor, folder = find_editor(), tmp_path_factory.mktemp("web")
    if not editor or not find_browser():
        pytest.skip("needs the supported Unity and a browser")
    project = folder / "project"
    for name in ("Assets", "ProjectSettings", "Packages"):
        (project / name).mkdir(parents=True)
    shutil.copytree(FRAMEWORK, project / "Packages/com.grea.framework", ignore=shutil.ignore_patterns("Tests", "Tests.meta"))
    (project / "Packages/manifest.json").write_text(json.dumps(dict(dependencies={})))
    (project / "ProjectSettings/ProjectVersion.txt").write_text(f"m_EditorVersion: {UNITY_EDITOR}\n")
    (project / "Assets/Main.unity").write_text(SCENE)
    (project / "Assets/Game.asmdef").write_text(json.dumps(dict(name="Game", references=["Grea.Foundation.Runtime", "Grea.Foundation.Contracts"])))
    (project / "Assets/SaveGame.cs").write_text(GAME)
    build(project, folder / "build", editor, scenes=["Assets/Main.unity"])
    return folder / "build/player"


def visits(player, folder, addresses):
    """Load the pages one after the other in one browser; what the console said, and the reasons of the start check."""
    with smoke.served(player, smoke.page(player)) as server, (folder / "console.log").open("w+", encoding="utf-8") as log:
        watch = smoke.Watch(log)
        with Browser(find_browser(), str(folder / "profile"), (750, 1334), watch) as browser:
            watch.browser = browser
            for domain in ("Runtime", "Page", "Network"):
                browser.call(domain + ".enable")
            for address in addresses:
                browser.call("Page.navigate", url=server + smoke.PAGE + address)
                browser.wait(8)
        log.seek(0)
        return log.read(), smoke.judge(dict(state="ready", message="", issues=watch.issues(), screenshots=[]), 60)


def test_the_save_store_works_on_the_web_and_the_save_is_kept(player, tmp_path):
    text, reasons = visits(player, tmp_path, ["", "", ""])
    assert reasons == [] and [f"visit {number}\n" in text for number in (1, 2, 3)] == [True] * 3 and text.count("still running") == 3


def test_the_start_check_names_a_flush_to_the_disk(player, tmp_path):
    reasons = visits(player, tmp_path, ["?raw"])[1]
    assert any("Flush(true)" in reason for reason in reasons), reasons
