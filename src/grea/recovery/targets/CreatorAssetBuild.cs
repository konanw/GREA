using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Grea;
using UnityEditor;
using UnityEditor.Build;
using UnityEditor.Build.Reporting;
using UnityEngine;
using YooAsset;
using YooAsset.Editor;

// Player builds ship the runtime content, images included, as an offline YooAsset package in StreamingAssets/yoo.
// Run BuildContent for the target before building the Player; the preprocess step refuses a missing package.
public sealed class CreatorAssetBuild : IPreprocessBuildWithReport
{
    public const string ContentRoot="Assets/Game/Content/";
    // Folders the source asset manager loads from at runtime, each packed per directory. Images are the textures and
    // Sprites the full import made; nothing is copied to StreamingAssets besides the content package itself.
    static readonly string[] Collected={
        "Prefabs","Audio","Animations","Fonts","Spine","Images",
        "Config","Data","Text","Materials","Atlases","Shaders"
    };
    public int callbackOrder => -100;

    public void OnPreprocessBuild(UnityEditor.Build.Reporting.BuildReport report)
    {
        string version = Path.Combine(BundleBuilderHelper.GetStreamingAssetsRoot(), CreatorContent.PackageName);
        if (!Directory.Exists(version) || Directory.GetFiles(version).Length == 0)
            throw new BuildFailedException("Missing content package " + version +
                "; run CreatorAssetBuild.BuildContent for " + report.summary.platform + " first");
    }

    // Folders actually present in this project; a folder with nothing to load gets no collector.
    public static string[] CollectedFolders() =>
        Collected.Select(name => ContentRoot + name).Where(AssetDatabase.IsValidFolder).ToArray();

    public static bool IsCollected(string assetPath) =>
        !String.IsNullOrEmpty(assetPath) && CollectedFolders().Any(folder => assetPath.StartsWith(folder + "/", StringComparison.Ordinal));

    // Locations are full asset paths: addressing stays off so a source request maps to exactly one file.
    // An Editor-only asset: kept out of the collected content folders. YooAsset finds it by type.
    public const string CollectorSettingPath="Assets/Game/Editor/ResourcePackages/GreaBundleCollectorSetting.asset";

    public static void ConfigureCollector()
    {
        if (!BundleCollectorSettingData.HasSettingAsset()) {
            Directory.CreateDirectory(Path.GetDirectoryName(CollectorSettingPath));
            AssetDatabase.CreateAsset(ScriptableObject.CreateInstance<BundleCollectorSetting>(), CollectorSettingPath);
            AssetDatabase.SaveAssets();
        }
        var setting = BundleCollectorSettingData.Setting;
        setting.UniqueBundleName = true;
        setting.Packages.RemoveAll(p => p.PackageName == CreatorContent.PackageName);
        var package = new BundleCollectorPackage {
            PackageName = CreatorContent.PackageName,
            PackageDesc = "Runtime content requested by the source asset manager",
            EnableAddressable = false, LocationToLower = false, SupportExtensionless = false,
            IncludeAssetGUID = false, AutoCollectShaders = true };
        var group = new BundleCollectorGroup { GroupName = "Content", GroupDesc = "Assets/Game/Content" };
        foreach (string folder in CollectedFolders())
            group.Collectors.Add(new BundleCollector {
                CollectPath = folder, CollectorGUID = AssetDatabase.AssetPathToGUID(folder),
                CollectorType = ECollectorType.MainAssetCollector,
                AddressRuleName = nameof(AddressDisable), PackRuleName = nameof(PackDirectory),
                FilterRuleName = nameof(CollectAll) });
        package.Groups.Add(group);
        setting.Packages.Add(package);
        BundleCollectorSettingData.SaveFile();
    }

    // Builds the content package for one target and copies it into StreamingAssets/yoo for the offline Player.
    public static void BuildContent(BuildTarget target)
    {
        ConfigureCollector();
        var parameters = new ScriptableBuildParameters {
            BuildOutputRoot = BundleBuilderHelper.GetDefaultBuildOutputRoot(),
            BundledFileRoot = BundleBuilderHelper.GetStreamingAssetsRoot(),
            BuildPipeline = nameof(EBuildPipeline.ScriptableBuildPipeline),
            BuildBundleType = (int)EBundleType.AssetBundle,
            BuildTarget = target,
            PackageName = CreatorContent.PackageName,
            PackageVersion = DateTime.UtcNow.ToString("yyyyMMddHHmmss"),
            EnableSharePackRule = true,
            VerifyBuildingResult = true,
            FileNameStyle = EFileNameStyle.HashName,
            BundledCopyOption = EBundledCopyOption.ClearAndCopyAll,
            CompressOption = ECompressOption.LZ4,
            BuiltinShadersBundleName = DefaultBundlePackRule.CreateShadersPackRuleResult()
                .GetBundleName(CreatorContent.PackageName, BundleCollectorSettingData.Setting.UniqueBundleName),
        };
        var result = new ScriptableBuildPipeline().Run(parameters, true);
        if (!result.Success) throw new BuildFailedException("Content package build failed at " + result.FailedTask + ": " + result.ErrorInfo);
        AssetDatabase.Refresh();
        Debug.Log("GREA content package " + CreatorContent.PackageName + " built for " + target + " at " + result.OutputPackageDirectory);
    }

    // Batchmode entry: -executeMethod Grea.CreatorAssetBuild.BuildContentForActiveTarget (exports wrap it in namespace Grea)
    public static void BuildContentForActiveTarget() => BuildContent(EditorUserBuildSettings.activeBuildTarget);
}
