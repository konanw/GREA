// GREA release build. Runs only inside the temporary project copy that `grea build release-build` creates.
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEditor.Build;
using UnityEditor.Build.Reporting;
using UnityEngine;

public static class GreaReleaseBuild
{
    [Serializable]
    class Job
    {
        public string output, report, assets, contentBuild, target, bundleManifest;
        public string[] scenes;
        public bool development;
        // Android and iOS. Empty or 0: the project's own setting.
        public string applicationId, version, package, buildGuid;
        public string[] architectures;
        public int buildNumber;
        // A web Player that a mini-game converter works on afterwards.
        public string emscriptenArgs;
        public string[] defines;
    }

    [Serializable]
    class Report
    {
        public string stage = "start", error = "", result = "";
        public int errors, warnings;
        public string[] missingScenes = new string[0];
        public string applicationId = "", version = "", buildNumber = "";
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
            job = ReadJob();
            var target = (BuildTarget)Enum.Parse(typeof(BuildTarget), job.target);
            if (EditorUserBuildSettings.activeBuildTarget != target)
                throw new InvalidOperationException("Expected the " + target + " build target, got " + EditorUserBuildSettings.activeBuildTarget);
            if (!String.IsNullOrEmpty(job.contentBuild))
            {
                report.stage = "content";
                BuildContent(job.contentBuild);
                AssetDatabase.Refresh();
            }
            // An absent manifest would only be ignored by Unity, and the game would miss code while it runs.
            if (!String.IsNullOrEmpty(job.bundleManifest) && !File.Exists(job.bundleManifest))
                throw new FileNotFoundException("bundleManifest was not made by contentBuild: " + job.bundleManifest);
            report.stage = "scenes";
            report.missingScenes = job.scenes.Where(s => AssetDatabase.LoadAssetAtPath<SceneAsset>(s) == null).ToArray();
            if (report.missingScenes.Length > 0)
                throw new InvalidOperationException("Missing scenes: " + String.Join(", ", report.missingScenes));
            report.stage = "player";
            if (target == BuildTarget.WebGL)
            {
                // Plain files: sizes stay readable and any static server can deliver them.
                PlayerSettings.WebGL.compressionFormat = WebGLCompressionFormat.Disabled;
                PlayerSettings.WebGL.nameFilesAsHashes = false;
                if (!String.IsNullOrEmpty(job.emscriptenArgs)) MiniGame(job);
            }
            else Mobile(job, target, report);
            var result = BuildPipeline.BuildPlayer(new BuildPlayerOptions
            {
                scenes = job.scenes,
                locationPathName = job.output,
                target = target,
                targetGroup = BuildPipeline.GetBuildTargetGroup(target),
                extraScriptingDefines = job.defines ?? new string[0],
                assetBundleManifestPath = String.IsNullOrEmpty(job.bundleManifest) ? null : job.bundleManifest,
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

    static Job ReadJob()
    {
        var encoded = Environment.GetEnvironmentVariable("GREA_DEVELOPMENT_RELEASE_JOB_BASE64");
        var path = new System.Text.UTF8Encoding(false,true).GetString(Convert.FromBase64String(encoded));
        return JsonUtility.FromJson<Job>(File.ReadAllText(path));
    }

    // The converter only sees the finished files, so what it needs has to be set before the build.
    static void MiniGame(Job job)
    {
        PlayerSettings.runInBackground = false;
        PlayerSettings.WebGL.dataCaching = false;
        PlayerSettings.WebGL.threadsSupport = false;
        PlayerSettings.WebGL.wasm2023 = false;
        PlayerSettings.WebGL.debugSymbolMode = WebGLDebugSymbolMode.External;
        PlayerSettings.SetUseDefaultGraphicsAPIs(BuildTarget.WebGL, false);
        PlayerSettings.SetGraphicsAPIs(BuildTarget.WebGL, new[] { UnityEngine.Rendering.GraphicsDeviceType.OpenGLES3 });
        PlayerSettings.WebGL.emscriptenArgs = job.emscriptenArgs;
    }

    // Every change here is made in the project copy only.
    static void Mobile(Job job, BuildTarget target, Report report)
    {
        var named = target == BuildTarget.iOS ? NamedBuildTarget.iOS : NamedBuildTarget.Android;
        if (!String.IsNullOrEmpty(job.applicationId)) PlayerSettings.SetApplicationIdentifier(named, job.applicationId);
        if (!String.IsNullOrEmpty(job.version)) PlayerSettings.bundleVersion = job.version;
        // Both stores accept 64-bit code only, and Unity builds it with IL2CPP.
        PlayerSettings.SetScriptingBackend(named, ScriptingImplementation.IL2CPP);
        if (target == BuildTarget.iOS)
        {
            PlayerSettings.iOS.sdkVersion = iOSSdkVersion.DeviceSDK;
            if (job.buildNumber > 0) PlayerSettings.iOS.buildNumber = job.buildNumber.ToString();
            report.buildNumber = PlayerSettings.iOS.buildNumber;
        }
        else
        {
            if (job.buildNumber > 0) PlayerSettings.Android.bundleVersionCode = job.buildNumber;
            PlayerSettings.Android.targetArchitectures = job.architectures
                .Select(name => name == "armeabi-v7a" ? AndroidArchitecture.ARMv7 : AndroidArchitecture.ARM64)
                .Aggregate(AndroidArchitecture.None, (all, one) => all | one);
            // The test key signs here. The release key is never given to Unity: release-package signs with it later.
            PlayerSettings.Android.useCustomKeystore = false;
            EditorUserBuildSettings.buildAppBundle = job.package == "aab";
            EditorUserBuildSettings.exportAsGoogleAndroidProject = false;
            if (job.package == "apk") PlayerSettings.Android.splitApplicationBinary = false; // One file that can be installed.
            report.buildNumber = PlayerSettings.Android.bundleVersionCode.ToString();
#if UNITY_ANDROID
            UnityEditor.Android.UserBuildSettings.DebugSymbols.level = Unity.Android.Types.DebugSymbolLevel.SymbolTable;
            UnityEditor.Android.UserBuildSettings.DebugSymbols.format = Unity.Android.Types.DebugSymbolFormat.Zip;
#endif
        }
        report.applicationId = PlayerSettings.GetApplicationIdentifier(named);
        report.version = PlayerSettings.bundleVersion;
    }

#if UNITY_ANDROID
    // Unity writes two random GUIDs into every build. They have to be replaced before Gradle packs and signs the files.
    class PinGuid : UnityEditor.Android.IPostGenerateGradleAndroidProject
    {
        public int callbackOrder { get { return Int32.MaxValue; } }

        public void OnPostGenerateGradleAndroidProject(string path)
        {
            string guid = ReadJob().buildGuid;
            string root = Directory.GetParent(path).FullName;
            foreach (var file in Directory.GetFiles(root, "unity_app_guid", SearchOption.AllDirectories))
                File.WriteAllText(file, new Guid(guid).ToString("D"));
            foreach (var file in Directory.GetFiles(root, "boot.config", SearchOption.AllDirectories))
                File.WriteAllText(file, System.Text.RegularExpressions.Regex.Replace(File.ReadAllText(file), "build-guid=[0-9a-f]{32}", "build-guid=" + guid));
        }
    }
#endif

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
