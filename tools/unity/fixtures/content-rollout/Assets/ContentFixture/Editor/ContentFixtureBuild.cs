using System;
using System.IO;
using UnityEditor;
using UnityEditor.Build;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using YooAsset;
using YooAsset.Editor;

public static class ContentFixtureBuild
{
    const string Folder = "Assets/ContentFixture/", Setting = Folder + "Editor/Collector.asset";

    // contentBuild of Release/release.json: the entry scene and the content that ships inside the app.
    public static void App()
    {
        var scene = EditorSceneManager.NewScene(NewSceneSetup.DefaultGameObjects, NewSceneMode.Single);
        Camera.main.clearFlags = CameraClearFlags.SolidColor;
        new GameObject("Game").AddComponent<ContentGame>();
        EditorSceneManager.SaveScene(scene, Folder + "Boot.unity");
        // The content server of this test is a plain local one.
        PlayerSettings.insecureHttpOption = InsecureHttpOption.AlwaysAllowed;
        Build(EBundledCopyOption.ClearAndCopyAll);
    }

    // Only the content, for a version that installed apps download.
    public static void Content()
    {
        try { Build(EBundledCopyOption.None); EditorApplication.Exit(0); }
        catch (Exception error) { Debug.LogException(error); EditorApplication.Exit(1); }
    }

    static void Build(EBundledCopyOption copy)
    {
        var setting = AssetDatabase.LoadAssetAtPath<BundleCollectorSetting>(Setting);
        if (!setting)
        {
            setting = ScriptableObject.CreateInstance<BundleCollectorSetting>();
            var package = new BundleCollectorPackage { PackageName = "Main", EnableAddressable = false };
            var group = new BundleCollectorGroup { GroupName = "Content" };
            foreach (var asset in new[] { "message.txt", "shared.txt" })
                group.Collectors.Add(new BundleCollector {
                    CollectPath = Folder + "Content/" + asset, CollectorGUID = AssetDatabase.AssetPathToGUID(Folder + "Content/" + asset),
                    AddressRuleName = nameof(AddressDisable), PackRuleName = nameof(PackSeparately) });
            package.Groups.Add(group);
            setting.Packages.Add(package);
            AssetDatabase.CreateAsset(setting, Setting);
            AssetDatabase.SaveAssets();
        }
        string version = File.ReadAllText(Folder + "version.txt").Trim();
        var result = new ScriptableBuildPipeline().Run(new ScriptableBuildParameters {
            BuildOutputRoot = BundleBuilderHelper.GetDefaultBuildOutputRoot(), BundledFileRoot = BundleBuilderHelper.GetStreamingAssetsRoot(),
            BuildPipeline = nameof(EBuildPipeline.ScriptableBuildPipeline), BuildBundleType = (int)EBundleType.AssetBundle,
            BuildTarget = EditorUserBuildSettings.activeBuildTarget, PackageName = "Main", PackageVersion = version, FileNameStyle = EFileNameStyle.HashName,
            BundledCopyOption = copy, CompressOption = ECompressOption.LZ4, VerifyBuildingResult = true }, true);
        if (!result.Success) throw new BuildFailedException("Content build failed at " + result.FailedTask + ": " + result.ErrorInfo);
        Debug.Log("CONTENT-FIXTURE built " + version + " in " + result.OutputPackageDirectory);
        AssetDatabase.Refresh();
    }
}
