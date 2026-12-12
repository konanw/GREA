using System;
using System.Collections.Generic;
using Grea.Game.Contracts;
using Grea.Game.Runtime;
using UnityEngine;
using Object = UnityEngine.Object;
#if !UNITY_EDITOR
using YooAsset;
#endif

namespace Grea
{
    // Content the source asset manager requests at runtime, addressed by asset path under Assets/Game/Content:
    // native assets, configuration and data files, and translated shaders. The Editor reads them from the AssetDatabase; a Player
    // loads them from the YooAsset package built into StreamingAssets, so only what is requested is loaded.
    // Loaded content and who holds it are the standard framework's AssetLeases (com.grea.framework): the source asset cache
    // holds what it keeps, and everything stays loaded for the session (KeepForSession), as the source asset cache did.
    public static class CreatorContent
    {
        public const string PackageName = "GameContent";
        // The source asset manager's configuration: package settings, bundle manifests and the asset index.
        public const string PackageConfig = "Assets/Game/Content/Config/ResourcePackages/";
        public const string Shaders = "Assets/Game/Content/Shaders/";

        static AssetLeases leases;
        static AssetLeases Leases => leases ??= new AssetLeases(
#if UNITY_EDITOR
            new EditorContentSource(),
#else
            new PackageContent(),
#endif
            AssetRetention.KeepForSession);

        public static Shader Shader(string path) => Load<Shader>(path);

        // The cached asset at a location, as the type asked for (null when the location holds another type).
        public static T Load<T>(string location) where T : Object
        {
            if (String.IsNullOrEmpty(location)) return null;
            // Configuration and shaders are never released.
            if (location.StartsWith(PackageConfig, StringComparison.Ordinal) || location.StartsWith(Shaders, StringComparison.Ordinal))
                Leases.Pin(location);
            return Leases.Load(location, typeof(T)) as T;
        }

        // The source asset cache keeps an asset at this location, or lets it go. Only content loaded here is counted:
        // loading it for the count would cache it as another type than its users ask for. Returns whether it counted.
        public static bool Hold(string location)
        {
            if (String.IsNullOrEmpty(location) || !Leases.IsLoaded(location)) return false;
            Leases.Acquire(location);
            return true;
        }
        public static void LetGo(string location)
        {
            if (!String.IsNullOrEmpty(location)) Leases.Return(location);
        }
        // Source code used the native asset behind a location.
        public static void NoteUse(string location) => leases?.NoteUse(location);
        public static void Advance() => leases?.Advance();

        // What the leases show: loaded, held, idle (what ReleaseAtZero would release), and the counters.
        public static string Report()
        {
            if (leases == null) return "{}";
            var idle = leases.Idle();
            return "{\"loaded\":" + leases.Loaded + ",\"idle\":" + idle.Count + ",\"released\":" + leases.Released +
                   ",\"idleUses\":" + leases.IdleUses + ",\"extraReturns\":" + leases.ExtraReturns + "}";
        }

#if UNITY_EDITOR
        public static bool Exists(string location) =>
            !String.IsNullOrEmpty(location) && !String.IsNullOrEmpty(UnityEditor.AssetDatabase.AssetPathToGUID(location)) &&
            System.IO.File.Exists(location);
#else
        static ResourcePackage package;

        static ResourcePackage Package
        {
            get
            {
                if (package != null) return package;
                if (!YooAssets.IsInitialized) YooAssets.Initialize();
                var opened = YooAssets.TryGetPackage(PackageName, out var existing) ? existing : YooAssets.CreatePackage(PackageName);
                // The source package needs its content before the launch scene starts. YooAsset 3.0.6 advances package
                // initialization only from its per-frame scheduler, and a desktop Player's built-in file system reads
                // the version, hash and manifest synchronously within those steps, so the scheduler is stepped here.
                var init = opened.InitializePackageAsync(new OfflinePlayModeOptions {
                    BuiltinFileSystemParameters = FileSystemParameters.CreateDefaultBuiltinFileSystemParameters() });
                Complete(init, "initialize");
                var version = opened.RequestPackageVersionAsync();
                Complete(version, "version");
                var manifest = opened.LoadPackageManifestAsync(new LoadPackageManifestOptions(version.PackageVersion, 60));
                Complete(manifest, "manifest");
                package = opened;
                return package;
            }
        }

        static System.Reflection.MethodInfo schedulerStep;

        static void Complete(AsyncOperationBase operation, string name)
        {
            // Pinned YooAsset 3.0.6: YooAssets.Update runs one scheduler pass (the work its driver does each frame).
            schedulerStep ??= typeof(YooAssets).GetMethod("Update", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static)
                ?? throw new InvalidOperationException("YooAsset scheduler step unavailable; GREA pins YooAsset 3.0.6");
            var clock = System.Diagnostics.Stopwatch.StartNew();
            while (!operation.IsDone) {
                schedulerStep.Invoke(null, null);
                if (!operation.IsDone && clock.ElapsedMilliseconds > 30000)
                    throw new InvalidOperationException("GREA content package " + PackageName + " " + name +
                        " did not finish synchronously; this platform needs an asynchronous startup");
            }
            Require(operation.Status, operation.Error, name);
        }

        static void Require(EOperationStatus status, string error, string step)
        {
            if (status != EOperationStatus.Succeeded)
                throw new InvalidOperationException("GREA content package " + PackageName + " " + step + " failed: " + error);
        }

        public static bool Exists(string location) => !String.IsNullOrEmpty(location) && Package.IsLocationValid(location);

        // The YooAsset package as the framework's content source: one asset handle per location, released with it.
        sealed class PackageContent : IContentSource
        {
            public IContentHandle Load(string location, Type type)
            {
                if (!Package.IsLocationValid(location)) return null;
                var handle = Package.LoadAssetSync(location, type);
                if (handle.Status != EOperationStatus.Succeeded) { handle.Release(); return null; }
                var asset = handle.AssetObject;
                if (!asset) { handle.Release(); return null; }
                return new UnityContentHandle(asset, handle.Release);
            }
        }
#endif
    }
}
