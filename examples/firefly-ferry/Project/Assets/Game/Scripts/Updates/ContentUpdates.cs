using System;
using System.Collections.Generic;
using System.Globalization;
using System.Threading.Tasks;
using Ferry.Services;
using Grea.Game.Contracts;
using UnityEngine;
using UnityEngine.Networking;
using YooAsset;

namespace Ferry.Updates
{
    // Gets the content from bundles: those inside the app or a newer version from the content server. The framework's ContentRollout decides which version
    // this install uses, YooAsset downloads and loads it. Whatever goes wrong on the way, the game starts with the version it has.
    public sealed class ContentUpdates
    {
        public const string Package = "Ferry", Entry = "Assets/Game/Content/ContentIndex.asset";
        public enum News { None, Updated, Later, Broken }

        readonly ContentRollout rollout;
        public ContentIndex Index { get; private set; }
        public string Version { get; private set; }
        public News What { get; private set; }

        ContentUpdates(ContentRollout rollout) { this.rollout = rollout; }

        // The game can be played with this version. One that never gets here is given up after a few starts.
        public void Confirm() => rollout.Confirm();

        sealed class Remote : IRemoteService
        {
            readonly string root;
            public Remote(string root) { this.root = root; }
            public IReadOnlyList<string> GetRemoteUrls(string fileName) => new[] { root + "/" + fileName };
        }

        static string Platform => Application.platform == RuntimePlatform.Android ? "android" : Application.platform == RuntimePlatform.IPhonePlayer ? "ios" : "osx";

        // settings.server may be a file:// address of a local folder.
        public static async Task<ContentUpdates> Load(ContentSettings settings, KeyValueStore store, ILoadingScreen screen)
        {
            var rollout = new ContentRollout(store, settings.build, settings.builtin); var result = new ContentUpdates(rollout);
            string before = rollout.Active; result.Version = rollout.Begin();
            if (result.Version != before) result.What = News.Broken;

            YooAssets.Initialize();
            var package = YooAssets.CreatePackage(Package);
            // The list of the content inside the app must be where YooAsset looks for lists, or a first start without a network finds nothing.
            var inside = FileSystemParameters.CreateDefaultBuiltinFileSystemParameters();
            inside.AddParameter(EFileSystemParameter.CopyBuiltinPackageManifest, true);
            await Done(package.InitializePackageAsync(new HostPlayModeOptions
            {
                BuiltinFileSystemParameters = inside,
                CacheFileSystemParameters = FileSystemParameters.CreateDefaultSandboxFileSystemParameters(new Remote(settings.server + "/files/" + Platform)),
            }));

            screen.Say("update.checking");
            string next = rollout.Choose(await Read(settings.server + "/channels/" + Platform + "/" + settings.channel + ".json", 3));
            if (next != null)
            {
                if (await Download(package, next, screen)) { rollout.Activate(result.Version = next); rollout.Begin(); result.What = News.Updated; }
                else if (result.What == News.None) result.What = News.Later;
            }

            screen.Say("update.starting"); screen.Progress(-1);
            await Done(package.LoadPackageManifestAsync(new LoadPackageManifestOptions(result.Version, 30)));
            var entry = package.LoadAssetAsync<ContentIndex>(Entry);
            await Done(entry);
            result.Index = (ContentIndex)entry.AssetObject;     // The handle is kept, and with it everything the index refers to.
            return result;
        }

        // False: not complete. What was loaded stays in the cache, so the next start goes on from there.
        static async Task<bool> Download(ResourcePackage package, string version, ILoadingScreen screen)
        {
            var manifest = package.LoadPackageManifestAsync(new LoadPackageManifestOptions(version, 10));
            await Wait(manifest);
            if (manifest.Status != EOperationStatus.Succeeded) return false;
            var files = package.CreateResourceDownloader(new ResourceDownloaderOptions(4, 2));
            if (files.TotalDownloadCount == 0) return true;
            files.StartDownload();
            string Size(long bytes) => (bytes / 1048576f).ToString("0.0", CultureInfo.InvariantCulture);
            while (!files.IsDone)
            {
                if (screen.Skipped) { files.CancelDownload(); return false; }
                screen.Say("update.loading", Size(files.CurrentDownloadBytes), Size(files.TotalDownloadBytes)); screen.Progress(files.Progress);
                await Awaitable.NextFrameAsync();
            }
            return files.Status == EOperationStatus.Succeeded;
        }

        static async Task<string> Read(string address, int seconds)
        {
            using (var request = UnityWebRequest.Get(address))
            {
                request.timeout = seconds;
                var sent = request.SendWebRequest();
                while (!sent.isDone) await Awaitable.NextFrameAsync();
                return request.result == UnityWebRequest.Result.Success ? request.downloadHandler.text : null;
            }
        }

        static async Task Wait(AsyncOperationBase operation) { while (!operation.IsDone) await Awaitable.NextFrameAsync(); }
        static async Task Done(AsyncOperationBase operation) { await Wait(operation); if (operation.Status != EOperationStatus.Succeeded) throw new InvalidOperationException(operation.GetType().Name + ": " + operation.Error); }
        static async Task Done(AssetHandle handle) { while (!handle.IsDone) await Awaitable.NextFrameAsync(); if (handle.Status != EOperationStatus.Succeeded) throw new InvalidOperationException("The content has no " + Entry); }
    }
}
