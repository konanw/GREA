// GREA release build. Turns the finished web Player into a WeChat mini-game with WeChat's own converter.
// Runs only inside the temporary project copy that `grea build weixin-export` creates; the converter is installed there first.
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEngine;
using WeChatWASM;

public static class GreaReleaseWeixin
{
    const string Unmatched = "UnMatched WXReplaceRules rule: ";

    [Serializable]
    class Job
    {
        public string report, folder, orientation, cdn;
        public int memoryMegabytes;
        public bool development;
    }

    [Serializable]
    class Report
    {
        public bool succeeded;
        public string error = "";
        // The converter's own rules that found nothing in the engine script. It only logs them and goes on.
        public List<string> unmatched = new List<string>();
        public List<string> errors = new List<string>();
    }

    public static void Run()
    {
        var report = new Report();
        Application.LogCallback listen = (text, stack, type) =>
        {
            if (text.StartsWith(Unmatched, StringComparison.Ordinal)) report.unmatched.Add(text.Substring(Unmatched.Length));
            else if (type != LogType.Log && type != LogType.Warning && report.errors.Count < 20) report.errors.Add(text);
        };
        Job job = null;
        try
        {
            var encoded = Environment.GetEnvironmentVariable("GREA_DEVELOPMENT_RELEASE_JOB_BASE64");
            job = JsonUtility.FromJson<Job>(File.ReadAllText(new System.Text.UTF8Encoding(false, true).GetString(Convert.FromBase64String(encoded))));
            Application.logMessageReceived += listen;
            Configure(job);
            var result = WXConvertCore.DoExport(false);
            report.succeeded = result == WXConvertCore.WXExportError.SUCCEED;
            if (!report.succeeded) report.error = "DoExport returned " + result;
        }
        catch (Exception error)
        {
            report.error = error.ToString();
        }
        Application.logMessageReceived -= listen;
        if (job != null) File.WriteAllText(job.report, JsonUtility.ToJson(report, true));
        else Debug.LogError(report.error);
        EditorApplication.Exit(report.succeeded ? 0 : 1);
    }

    // The AppID is not given to Unity: it is written into the finished package, so no Editor log can show it.
    static void Configure(Job job)
    {
        var config = UnityUtil.GetEditorConf();
        config.ProjectConf.projectName = "game";
        config.ProjectConf.Appid = "";
        config.ProjectConf.CDN = job.cdn;
        config.ProjectConf.relativeDST = job.folder;
        config.ProjectConf.assetLoadType = 1; // The data file goes into a subpackage.
        config.ProjectConf.compressDataPackage = true;
        config.ProjectConf.Orientation = (WXScreenOritation)Enum.Parse(typeof(WXScreenOritation), job.orientation);
        config.ProjectConf.MemorySize = job.memoryMegabytes;
        config.CompileOptions.Webgl2 = true;
        config.CompileOptions.DevelopBuild = job.development;
        config.CompileOptions.enableEmscriptenGLX = false;
        config.CompileOptions.enablePerfAnalysis = false;
        config.CompileOptions.showMonitorSuggestModal = false;
        EditorUtility.SetDirty(config);
    }
}
#endif
