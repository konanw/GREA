using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using Grea.Foundation.Runtime;
using Grea.Game.Contracts;
using UnityEngine;
using UnityEngine.Networking;
using YooAsset;

// A game whose only content is one coloured message. It starts the way a released game does: use the version that worked,
// ask the channel, download another version when there is one, and confirm once something is on the screen.
// Several "players" share one device: the profile comes from the start command and has its own save and its own cache.
public sealed class ContentGame : MonoBehaviour
{
    [Serializable] sealed class Settings { public string server, builtin; public int build; }

    sealed class Remote : IRemoteService
    {
        readonly string root;
        public Remote(string root) { this.root = root; }
        public IReadOnlyList<string> GetRemoteUrls(string fileName) => new[] { root + "/" + fileName };
    }

    const string Location = "Assets/ContentFixture/Content/message.txt";
    string text = "";
    long downloaded;

    IEnumerator Start()
    {
        var settings = JsonUtility.FromJson<Settings>(Resources.Load<TextAsset>("fixture").text);
        string profile = Profile(), home = Path.Combine(Application.persistentDataPath, profile);
        var store = new FileSaveStore(home, "content", "qa", false);
        try { store.Recover(); } catch (InvalidDataException) { }
        var rollout = new ContentRollout(new KeyValueStore(store), settings.build, settings.builtin);
        string version = rollout.Begin(), source = version == settings.builtin ? "builtin" : "active";
        if (rollout.Rejected != null) source = "gave-up-" + rollout.Rejected;

        YooAssets.Initialize();
        var package = YooAssets.CreatePackage("Main");
        yield return Done(package.InitializePackageAsync(new HostPlayModeOptions
        {
            BuiltinFileSystemParameters = FileSystemParameters.CreateDefaultBuiltinFileSystemParameters(null),
            CacheFileSystemParameters = FileSystemParameters.CreateDefaultSandboxFileSystemParameters(new Remote(settings.server + "/files/android"), Path.Combine(home, "bundles"))
        }));

        string channel = null;
        using (var request = UnityWebRequest.Get(settings.server + "/channels/android/stable.json"))
        {
            request.timeout = 5;
            yield return request.SendWebRequest();
            if (request.result == UnityWebRequest.Result.Success) channel = request.downloadHandler.text;
        }
        string next = rollout.Choose(channel);
        if (next != null)
        {
            var manifest = package.LoadPackageManifestAsync(new LoadPackageManifestOptions(next, 30));
            yield return manifest;
            var files = manifest.Status == EOperationStatus.Succeeded ? package.CreateResourceDownloader(new ResourceDownloaderOptions(4, 3)) : null;
            if (files != null && files.TotalDownloadCount > 0)
            {
                files.StartDownload();
                yield return files;
                downloaded = files.TotalDownloadBytes;
            }
            if (files != null && (files.TotalDownloadCount == 0 || files.Status == EOperationStatus.Succeeded))
            {
                rollout.Activate(version = next);
                source = "channel";
                rollout.Begin(); // The new version is started now, so it counts as a start.
            }
            else Debug.Log("CONTENT-FIXTURE could not get " + next);
        }
        yield return Done(package.LoadPackageManifestAsync(new LoadPackageManifestOptions(version, 30)));
        var asset = package.LoadAssetAsync<TextAsset>(Location);
        yield return asset;
        text = ((TextAsset)asset.AssetObject).text;
        Debug.Log("CONTENT-FIXTURE profile=" + profile + " install=" + rollout.InstallId + " version=" + version + " source=" + source + " online=" + (channel != null) +
                  " downloaded=" + downloaded + " text=" + text.Trim().Replace(' ', '_'));
        if (text.Contains("broken")) throw new InvalidOperationException("This content breaks the start");
        Camera.main.backgroundColor = ColorUtility.TryParseHtmlString(text.Split(' ')[0], out var color) ? color : Color.magenta;
        rollout.Confirm();
        Debug.Log("CONTENT-FIXTURE playable version=" + version);
    }

    static IEnumerator Done(AsyncOperationBase operation)
    {
        yield return operation;
        if (operation.Status != EOperationStatus.Succeeded) throw new InvalidOperationException(operation.GetType().Name + ": " + operation.Error);
    }

    static string Profile()
    {
#if UNITY_ANDROID && !UNITY_EDITOR
        using (var player = new AndroidJavaClass("com.unity3d.player.UnityPlayer"))
        using (var activity = player.GetStatic<AndroidJavaObject>("currentActivity"))
        using (var intent = activity.Call<AndroidJavaObject>("getIntent"))
            return intent.Call<string>("getStringExtra", "profile") ?? "player";
#else
        return "player";
#endif
    }

    void OnGUI()
    {
        GUI.skin.label.fontSize = Screen.width / 16;
        GUI.Label(new Rect(20, Screen.height / 3, Screen.width - 40, Screen.height / 3), text);
    }
}
