using System;
using System.Collections;
using System.IO;
using Ferry.Presentation;
using NUnit.Framework;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.TestTools;

namespace Ferry.Tests
{
    // The whole game in the Editor, as after pressing Play: once without any save and once with the files of the first time.
    public sealed class StartTests
    {
        const string Folder = "FERRY_HOME";

        [UnityTest]
        public IEnumerator The_game_starts_in_the_editor_twice()
        {
            Environment.SetEnvironmentVariable(Folder, Path.Combine(Path.GetTempPath(), "ferry-start-" + Guid.NewGuid().ToString("N")));
            for (int time = 0; time < 2; time++)
            {
                EditorSceneManager.OpenScene("Assets/Game/Scenes/Main.unity"); yield return new EnterPlayMode();
                FerryBootstrap Boot() => UnityEngine.Object.FindFirstObjectByType<FerryBootstrap>();
                for (int frame = 0; frame < 300 && Boot().App == null && !Boot().failure.gameObject.activeSelf; frame++) yield return null;
                Assert.IsNotNull(Boot().App, "the game did not start"); for (int frame = 0; frame < 30; frame++) yield return null;
                Assert.IsTrue(Boot().App.IsOpen(WindowName.Home)); Assert.AreEqual(200, Boot().App.Session.State.coins); Assert.IsTrue(Boot().App.Offers.Store.Open); Assert.AreEqual(0, Boot().App.Offers.Store.Waiting);
                yield return new ExitPlayMode();
            }
        }

        [UnityTearDown]
        public IEnumerator TearDown()
        {
            if (EditorApplication.isPlaying) yield return new ExitPlayMode();
            var folder = Environment.GetEnvironmentVariable(Folder); Environment.SetEnvironmentVariable(Folder, null);
            if (folder != null && Path.GetFileName(folder).StartsWith("ferry-start-") && Directory.Exists(folder)) Directory.Delete(folder, true);
        }
    }
}
