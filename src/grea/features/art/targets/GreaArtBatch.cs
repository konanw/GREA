// Apply or roll back prepared theme bundles in one Editor session, through GREA's ThemeAssetApply.
// Copied into Assets/GreaArt/Editor by `grea art import`, `rollback` and `compare`, and removed when Unity has ended.
using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEngine;

namespace GreaArtTools
{
    public static class GreaArtBatch
    {
        [Serializable] public sealed class Job { public string action, reports; public string[] bundles; }

        public static void Run()
        {
            int code = 0;
            try { Apply(JsonUtility.FromJson<Job>(File.ReadAllText(Argument("-greaArtJob")))); }
            catch (Exception error) { Debug.LogError("GREA_ART_FAILED " + error); code = 1; }
            EditorApplication.Exit(code);
        }

        internal static string Argument(string name)
        {
            var args = Environment.GetCommandLineArgs();
            int at = Array.IndexOf(args, name);
            if (at < 0 || at + 1 >= args.Length) throw new InvalidOperationException(name + " is required");
            return args[at + 1];
        }

        // All bundles or none: when one fails, those already applied go back to the originals.
        internal static void Apply(Job job)
        {
            for (int i = 0; i < job.bundles.Length; i++)
            {
                try { ThemeAssetApply.Run(job.bundles[i], job.action, Report(job, i, job.action)); }
                catch (Exception)
                {
                    if (job.action == "apply") RollBack(job, i);
                    throw;
                }
            }
        }

        static void RollBack(Job job, int last)
        {
            for (int i = last; i >= 0; i--)
            {
                try { ThemeAssetApply.Run(job.bundles[i], "rollback", Report(job, i, "undo")); }
                catch (Exception error) { Debug.LogError("GREA_ART_UNDO_FAILED " + job.bundles[i] + " " + error.Message); }
            }
        }

        static string Report(Job job, int index, string action) =>
            Path.Combine(job.reports, (index + 1).ToString("D3") + "-" + action + ".json");
    }
}
