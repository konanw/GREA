// GREA release build. Runs only inside the temporary project copy that `grea build release-build` creates.
#if UNITY_EDITOR
using System;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEngine;

public static class GreaReleaseBuild
{
    [Serializable]
    class Job
    {
        public string output, report, contentBuild;
        public string[] scenes;
        public bool development;
    }

    [Serializable]
    class Report
    {
        public string stage = "start", error = "", result = "";
        public int errors, warnings;
        public string[] missingScenes = new string[0];
    }

    public static void Run()
    {
        var report = new Report();
        Job job = null;
        bool succeeded = false;
        try
        {
            var encoded = Environment.GetEnvironmentVariable("GREA_DEVELOPMENT_RELEASE_JOB_BASE64");
            var path = new System.Text.UTF8Encoding(false,true).GetString(Convert.FromBase64String(encoded));
            job = JsonUtility.FromJson<Job>(File.ReadAllText(path));
            if (EditorUserBuildSettings.activeBuildTarget != BuildTarget.WebGL)
                throw new InvalidOperationException("Expected the WebGL build target, got " + EditorUserBuildSettings.activeBuildTarget);
            if (!String.IsNullOrEmpty(job.contentBuild))
            {
                report.stage = "content";
                BuildContent(job.contentBuild);
                AssetDatabase.Refresh();
            }
            report.stage = "scenes";
            report.missingScenes = job.scenes.Where(s => AssetDatabase.LoadAssetAtPath<SceneAsset>(s) == null).ToArray();
            if (report.missingScenes.Length > 0)
                throw new InvalidOperationException("Missing scenes: " + String.Join(", ", report.missingScenes));
            report.stage = "player";
            // Plain files: sizes stay readable and any static server can deliver them.
            PlayerSettings.WebGL.compressionFormat = WebGLCompressionFormat.Disabled;
            PlayerSettings.WebGL.nameFilesAsHashes = false;
            var result = BuildPipeline.BuildPlayer(new BuildPlayerOptions
            {
                scenes = job.scenes,
                locationPathName = job.output,
                target = BuildTarget.WebGL,
                targetGroup = BuildTargetGroup.WebGL,
                options = job.development ? BuildOptions.Development : BuildOptions.None
            });
            report.result = result.summary.result.ToString();
            report.errors = result.summary.totalErrors;
            report.warnings = result.summary.totalWarnings;
            succeeded = result.summary.result == BuildResult.Succeeded && result.summary.totalErrors == 0;
            if (succeeded) report.stage = "done";
            else report.error = "BuildPlayer returned " + report.result + " with " + report.errors + " errors";
        }
        catch (Exception error)
        {
            report.error = (error is TargetInvocationException && error.InnerException != null ? error.InnerException : error).ToString();
        }
        if (job != null) File.WriteAllText(job.report, JsonUtility.ToJson(report, true));
        else Debug.LogError(report.error);
        EditorApplication.Exit(succeeded ? 0 : 1);
    }

    static void BuildContent(string name)
    {
        int split = name.LastIndexOf('.');
        string type = name.Substring(0, split), method = name.Substring(split + 1);
        var owner = AppDomain.CurrentDomain.GetAssemblies().Select(a => a.GetType(type, false)).FirstOrDefault(t => t != null);
        if (owner == null) throw new MissingMethodException("contentBuild type not found: " + type);
        var entry = owner.GetMethod(method, BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic, null, Type.EmptyTypes, null);
        if (entry == null) throw new MissingMethodException("contentBuild needs a static method without parameters: " + name);
        entry.Invoke(null, null);
    }
}
#endif
