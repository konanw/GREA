using System;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace WindowVisual
{
    // Makes the one-scene player: -executeMethod WindowVisual.BuildWindowVisual.Build with GREA_WINDOW_VISUAL_BUILD as the .app path.
    public static class BuildWindowVisual
    {
        public static void Build()
        {
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            new GameObject("WindowVisual").AddComponent<WindowVisualRun>();
            EditorSceneManager.SaveScene(scene, "Assets/WindowVisual/WindowVisual.unity");
            PlayerSettings.runInBackground = true;
            PlayerSettings.fullScreenMode = FullScreenMode.Windowed;
            PlayerSettings.defaultScreenWidth = 750;
            PlayerSettings.defaultScreenHeight = 1334;
            PlayerSettings.resizableWindow = false;
            PlayerSettings.productName = "GreaWindowVisual";
            PlayerSettings.SetApplicationIdentifier(UnityEditor.Build.NamedBuildTarget.Standalone, "com.grea.windowvisual");
            var result = BuildPipeline.BuildPlayer(new BuildPlayerOptions
            {
                scenes = new[] { "Assets/WindowVisual/WindowVisual.unity" },
                locationPathName = Environment.GetEnvironmentVariable("GREA_WINDOW_VISUAL_BUILD"),
                target = BuildTarget.StandaloneOSX,
                options = BuildOptions.None,
            });
            Debug.Log("GREA window visual build: " + result.summary.result + " " + result.summary.totalSize);
            EditorApplication.Exit(result.summary.result == BuildResult.Succeeded ? 0 : 1);
        }
    }
}
