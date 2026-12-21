using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Ferry.Services;
using Ferry.Updates;
using UnityEditor;
using UnityEditor.Build;
using UnityEngine;
using UnityEngine.SceneManagement;
using YooAsset;
using YooAsset.Editor;
using BuildReport = UnityEditor.Build.Reporting.BuildReport;

namespace Ferry.EditorTools
{
    // Packs the game's content into bundles with YooAsset: once inside the app, later as versions that installed apps download.
    // updates.json beside this file names the version, the content server and the channel.
    public sealed class FerryContentBuild : IProcessSceneWithReport
    {
        const string Root = "Assets/Game/Content/", Here = "Assets/Game/Editor/Updates/", Collectors = Here + "Collectors.asset", Settings = Here + "updates.json";

        [Serializable] sealed class Release { public string version = "", server = "", channel = ""; }
        static Release Read() => JsonUtility.FromJson<Release>(File.ReadAllText(Settings));
        static string Inside => BundleBuilderHelper.GetStreamingAssetsRoot() + "/" + ContentUpdates.Package;

        // Before an app is built: "contentBuild" of Release/release.json.
        public static void App()
        {
            var made = Build(Read().version, true);
            // The scene names no window and no picture any more, so the code they use would be taken for unused. The bundle build lists what it is.
            File.Copy(made + "/link.xml", "Assets/Game/Scripts/Updates/link.xml", true);
            // A phone refuses plain http unless the app asks for it; a real content server has https.
            if (Read().server.StartsWith("http://")) PlayerSettings.insecureHttpOption = InsecureHttpOption.AlwaysAllowed;
            AssetDatabase.Refresh();
        }

        // For apps that are installed already. The bundles are in Bundles/<platform>/Ferry/<version>; grea build content-publish takes them from there.
        [MenuItem("Ferry/Build content for download")]
        public static void Download() => Build(Read().version, false);

        // For acceptance.py: the app's content and then, from the same code, one version for each folder of Rehearsal~ beside this
        // file. The files of such a folder take the place of those in Assets/Game/Content while the version is built.
        public static void Rehearsal()
        {
            App();
            foreach (var folder in Directory.GetDirectories(Here + "Rehearsal~").OrderBy(one => one, StringComparer.Ordinal))
            {
                var kept = new Dictionary<string, byte[]>();
                try
                {
                    foreach (var file in Directory.GetFiles(folder, "*", SearchOption.AllDirectories)) { string place = Root + Path.GetRelativePath(folder, file).Replace('\\', '/'); kept[place] = File.ReadAllBytes(place); File.Copy(file, place, true); }
                    AssetDatabase.Refresh(); Build(Path.GetFileName(folder), false);
                }
                finally { foreach (var one in kept) File.WriteAllBytes(one.Key, one.Value); AssetDatabase.Refresh(); }
            }
        }

        // The folder with the bundles.
        static string Build(string version, bool inside)
        {
            if (string.IsNullOrEmpty(version)) throw new BuildFailedException(Settings + " names no version");
            ContentIndexer.Refresh(); Collect();
            var result = new ScriptableBuildPipeline().Run(new ScriptableBuildParameters
            {
                BuildOutputRoot = BundleBuilderHelper.GetDefaultBuildOutputRoot(), BundledFileRoot = BundleBuilderHelper.GetStreamingAssetsRoot(), BuildPipeline = nameof(EBuildPipeline.ScriptableBuildPipeline),
                BuildBundleType = (int)EBundleType.AssetBundle, BuildTarget = EditorUserBuildSettings.activeBuildTarget, PackageName = ContentUpdates.Package, PackageVersion = version,
                FileNameStyle = EFileNameStyle.HashName, BundledCopyOption = inside ? EBundledCopyOption.ClearAndCopyAll : EBundledCopyOption.None, CompressOption = ECompressOption.LZ4, VerifyBuildingResult = true,
            }, true);
            if (!result.Success) throw new BuildFailedException("Content build failed at " + result.FailedTask + ": " + result.ErrorInfo);
            AssetDatabase.Refresh();
            return result.OutputPackageDirectory;
        }

        // What changes together shares a bundle. The index is the only entry; everything else is found through it.
        static void Collect()
        {
            var package = new BundleCollectorPackage { PackageName = ContentUpdates.Package, EnableAddressable = false };
            void Group(string name, string rule, ECollectorType type, params string[] places)
            {
                var group = new BundleCollectorGroup { GroupName = name };
                foreach (var place in places.Select(one => Root + one)) group.Collectors.Add(new BundleCollector { CollectPath = place, CollectorGUID = AssetDatabase.AssetPathToGUID(place), CollectorType = type, AddressRuleName = nameof(AddressDisable), PackRuleName = rule });
                package.Groups.Add(group);
            }
            string[] Files(string folder, Func<string, bool> wanted) => Directory.GetFiles(Root + folder).Select(one => folder + "/" + Path.GetFileName(one)).Where(one => !one.EndsWith(".meta") && !Path.GetFileName(one).StartsWith(".") && wanted(Path.GetFileName(one))).OrderBy(one => one, StringComparer.Ordinal).ToArray();
            Group("index", nameof(PackSeparately), ECollectorType.MainAssetCollector, "ContentIndex.asset");
            Group("tables", nameof(PackGroup), ECollectorType.StaticAssetCollector, "Config", "Labels");
            Group("windows", nameof(PackGroup), ECollectorType.StaticAssetCollector, "Prefabs");
            Group("fonts", nameof(PackGroup), ECollectorType.StaticAssetCollector, Files("Fonts", name => name.EndsWith(".ttf")));
            // The pictures of one sprite atlas must stay with it.
            Group("interface", nameof(PackGroup), ECollectorType.StaticAssetCollector, "Images/Interface.spriteatlasv2", "Images/Battle", "Images/Boons", "Images/Controls", "Images/Gear", "Images/Icons", "Images/Mists", "Images/Shapes", "Images/Skills", "Images/Ui");
            Group("light", nameof(PackGroup), ECollectorType.StaticAssetCollector, "Effects", "Images/Effects.spriteatlasv2", "Images/Fx");
            Group("pictures", nameof(PackSeparately), ECollectorType.StaticAssetCollector, "Images/Backgrounds", "Images/Crew", "Images/Logo");
            Group("music", nameof(PackSeparately), ECollectorType.StaticAssetCollector, Files("Audio", name => name.StartsWith("music-")));
            Group("effects", nameof(PackGroup), ECollectorType.StaticAssetCollector, Files("Audio", name => !name.StartsWith("music-")));
            AssetDatabase.DeleteAsset(Collectors);
            var setting = ScriptableObject.CreateInstance<BundleCollectorSetting>(); setting.Packages.Add(package); AssetDatabase.CreateAsset(setting, Collectors); AssetDatabase.SaveAssets();
        }

        public int callbackOrder => 0;

        // In an app that has bundles the scene must not bring the same content once more.
        public void OnProcessScene(Scene scene, BuildReport report)
        {
            if (report == null || !Directory.Exists(Inside)) return;
            foreach (var root in scene.GetRootGameObjects())
                foreach (var boot in root.GetComponentsInChildren<FerryBootstrap>(true))
                {
                    var release = Read(); var target = report.summary.platform;
                    int build = target == BuildTarget.Android ? PlayerSettings.Android.bundleVersionCode : int.TryParse(target == BuildTarget.iOS ? PlayerSettings.iOS.buildNumber : PlayerSettings.macOS.buildNumber, out int number) ? Math.Max(1, number) : 1;
                    boot.content = null; boot.updates = new ContentSettings { server = release.server, channel = release.channel, builtin = release.version, build = build };
                }
        }
    }
}
