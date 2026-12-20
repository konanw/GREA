using System;
using UnityEditor;
using UnityEditor.Build;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

public static class BattleFixtureBuild
{
    // A background macOS Player; FIXTURE_IL2CPP=1 compiles the scripts ahead of time, as phones do.
    public static void Run()
    {
        var scene = EditorSceneManager.NewScene(NewSceneSetup.DefaultGameObjects, NewSceneMode.Single);
        var screen = new GameObject("Battle").AddComponent<BattleScreen>();
        TextAsset Load(string name) => AssetDatabase.LoadAssetAtPath<TextAsset>("Assets/BattleFixture/Config/" + name + ".json");
        screen.texts = new BattleScreen.Texts { heroes = Load("heroes"), levels = Load("levels") };
        EditorSceneManager.SaveScene(scene, "Assets/BattleFixture/Battle.unity");
        PlayerSettings.productName = "Battle"; PlayerSettings.SetApplicationIdentifier(NamedBuildTarget.Standalone, "org.grea.fixture.battle"); PlayerSettings.runInBackground = true;
        PlayerSettings.SetScriptingBackend(NamedBuildTarget.Standalone, Environment.GetEnvironmentVariable("FIXTURE_IL2CPP") == "1" ? ScriptingImplementation.IL2CPP : ScriptingImplementation.Mono2x);
        var report = BuildPipeline.BuildPlayer(new[] { "Assets/BattleFixture/Battle.unity" }, Environment.GetEnvironmentVariable("FIXTURE_OUT"), BuildTarget.StandaloneOSX, BuildOptions.None);
        EditorApplication.Exit(report.summary.result == BuildResult.Succeeded ? 0 : 1);
    }
}
