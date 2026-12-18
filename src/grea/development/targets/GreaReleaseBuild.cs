// GREA release build. Runs only inside the temporary project copy that `grea build release-build` creates.
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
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
        public string output, report, assets, contentBuild;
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

    // grea-release-assets/1: the source assets in each serialized file of the data file, and the scenes that use them.
    [Serializable] class Asset { public string path, type; public long bytes; }
    [Serializable] class Packed { public string file; public long overhead; public Asset[] assets; }
    [Serializable] class Usage { public string asset; public string[] scenes; }
    [Serializable] class Assets { public string contract = "grea-release-assets/1"; public Packed[] files; public Usage[] scenes; }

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
                // The detailed report adds which scenes use each asset; it does not change the built files.
                options = BuildOptions.DetailedBuildReport | (job.development ? BuildOptions.Development : BuildOptions.None)
            });
            report.result = result.summary.result.ToString();
            report.errors = result.summary.totalErrors;
            report.warnings = result.summary.totalWarnings;
            succeeded = result.summary.result == BuildResult.Succeeded && result.summary.totalErrors == 0;
            if (succeeded && !String.IsNullOrEmpty(job.assets))
            {
                report.stage = "assets";
                File.WriteAllText(job.assets, JsonUtility.ToJson(Describe(result)));
            }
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

    static Assets Describe(BuildReport result)
    {
        // One row per source asset and type in each file: objects of one asset are summed.
        var files = result.packedAssets.Select(packed => new Packed
        {
            file = packed.shortPath,
            overhead = (long)packed.overhead,
            assets = packed.contents
                .GroupBy(item => new KeyValuePair<string, string>(item.sourceAssetPath ?? "", item.type != null ? item.type.Name : "Object"))
                .Select(group => new Asset { path = group.Key.Key, type = group.Key.Value, bytes = group.Sum(item => (long)item.packedSize) })
                .OrderByDescending(item => item.bytes).ThenBy(item => item.path, StringComparer.Ordinal).ToArray()
        }).OrderBy(packed => packed.file, StringComparer.Ordinal).ToArray();
        var scenes = (result.scenesUsingAssets ?? new ScenesUsingAssets[0]).SelectMany(usage => usage.list)
            .Select(usage => new Usage { asset = usage.assetPath, scenes = usage.scenePaths.OrderBy(s => s, StringComparer.Ordinal).ToArray() })
            .OrderBy(usage => usage.asset, StringComparer.Ordinal).ToArray();
        return new Assets { files = files, scenes = scenes };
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
