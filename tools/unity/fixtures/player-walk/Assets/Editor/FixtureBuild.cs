using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class FixtureBuild
{
    public static void Run()
    {
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        new GameObject("Game", typeof(NewcomerGame));
        new GameObject("Camera", typeof(Camera)).GetComponent<Camera>().clearFlags = CameraClearFlags.SolidColor;
        EditorSceneManager.SaveScene(scene, "Assets/Fixture/Newcomer.unity");
        PlayerSettings.companyName = "GreaFixture";
        PlayerSettings.productName = "PlayerWalk";
        PlayerSettings.defaultScreenWidth = 750;
        PlayerSettings.defaultScreenHeight = 1334;
        PlayerSettings.fullScreenMode = FullScreenMode.Windowed;
        PlayerSettings.runInBackground = true;
        var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { "Assets/Fixture/Newcomer.unity" },
            locationPathName = System.Environment.GetEnvironmentVariable("FIXTURE_OUT"),
            target = BuildTarget.StandaloneOSX,
            options = BuildOptions.Development,
        });
        if (report.summary.result != UnityEditor.Build.Reporting.BuildResult.Succeeded)
            EditorApplication.Exit(1);
    }
}
