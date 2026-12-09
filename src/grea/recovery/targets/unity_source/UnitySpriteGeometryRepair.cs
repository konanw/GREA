// Geometry-only execution for already adopted source Sprites. This entry does
// not invoke source game methods, change textures/import settings or reverify pixels.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using UnityEditor;
using UnityEngine;

namespace GreaRecoveryUnitySource
{
    public static class UnitySpriteGeometryRepair
    {
        [Serializable] public sealed class Job
        {
            public int schemaVersion;
            public string contract, targetUnityVersion, projectRoot;
            public Entry[] assets;
        }
        [Serializable] public sealed class Entry
        {
            public UnityPrefabEmbeddedAssets.AssetSpec spec;
            public string textureGuid, textureSha256, textureMetaSha256;
        }
        [Serializable] public sealed class Report
        {
            public string status = "failed", error = "", jobSha256, phase;
            public string sourceCodeExecution = "not_invoked";
            public string pixelIdentity = "not-reverified-existing-texture-files-and-bindings-preserved";
            public Row[] assets = new Row[0];
        }
        [Serializable] public sealed class Row
        {
            public string sourceId, spritePath, spriteGuid, spriteLocalId, beforeSha256, afterSha256, textureGuid;
            public Rect rect, textureRect;
            public Vector2 pivot, trimOffset;
            public Vector4 padding;
            public bool verified;
        }
        static string Required(string name)
        {
            var value = Environment.GetEnvironmentVariable(name);
            if (String.IsNullOrWhiteSpace(value)) throw new InvalidOperationException("Missing " + name);
            return value;
        }
        static byte[] Read(string path, int maximum)
        {
            var file = new FileInfo(path);
            if (!file.Exists || file.Length > maximum) throw new IOException("Missing/oversized pinned file: " + path);
            return File.ReadAllBytes(path);
        }
        static string Hash(byte[] bytes)
        {using (var sha = SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();}
        static string FileHash(string path) {return Hash(Read(path, 128 * 1024 * 1024));}
        static void CheckPath(string root, string full)
        {
            full = Path.GetFullPath(full); root = Path.GetFullPath(root);
            if (!full.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.Ordinal))
                throw new InvalidOperationException("Path escapes its declared owner");
            for (var current = new FileInfo(full) as FileSystemInfo; current != null && current.FullName != root;)
            {
                if (current.Exists && (current.Attributes & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidOperationException("Symbolic link in native geometry input/output");
                current = current is FileInfo ? (FileSystemInfo)((FileInfo)current).Directory : ((DirectoryInfo)current).Parent;
            }
        }
        static string AssetFile(string root, string relative)
        {
            if (String.IsNullOrEmpty(relative) || !relative.StartsWith("Assets/", StringComparison.Ordinal) ||
                relative.Contains("\\") || relative.Split('/').Any(p => p == "" || p == "." || p == ".."))
                throw new InvalidOperationException("Canonical Assets path required");
            string path = Path.GetFullPath(Path.Combine(root, relative)); CheckPath(root, path); return path;
        }

        public static void Run()
        {
            var report = new Report(); string output = null; int exit = 1;
            try
            {
                string jobPath = Path.GetFullPath(Required("GREA_SPRITE_GEOMETRY_JOB"));
                string owner = Path.GetDirectoryName(jobPath); CheckPath(owner, jobPath);
                byte[] bytes = Read(jobPath, 16 * 1024 * 1024); report.jobSha256 = Hash(bytes);
                if (report.jobSha256 != Required("GREA_SPRITE_GEOMETRY_JOB_SHA256")) throw new InvalidOperationException("Geometry job changed");
                string proposedOutput = Path.GetFullPath(Required("GREA_SPRITE_GEOMETRY_REPORT")); CheckPath(owner, proposedOutput);
                if (File.Exists(proposedOutput) || !Directory.Exists(Path.GetDirectoryName(proposedOutput))) throw new IOException("Fresh existing report directory required");
                output = proposedOutput;
                report.phase = Required("GREA_SPRITE_GEOMETRY_PHASE");
                if (report.phase != "apply" && report.phase != "read") throw new InvalidOperationException("Expected apply/read phase");
                var job = JsonUtility.FromJson<Job>(new UTF8Encoding(false, true).GetString(bytes));
                string project = Path.GetFullPath(Path.Combine(Application.dataPath, ".."));
                if (job == null || job.schemaVersion != 1 || job.contract != "grea-recovery-unity-sprite-geometry-job/1" ||
                    job.targetUnityVersion != "6000.6.2f1" || Application.unityVersion != job.targetUnityVersion ||
                    Path.GetFullPath(job.projectRoot) != project || job.assets == null || job.assets.Length < 1 || job.assets.Length > 64)
                    throw new InvalidOperationException("Geometry job/project/Editor identity differs");
                bool cold = report.phase == "read";
                Report prior = null;
                if (cold)
                {
                    string path = Path.GetFullPath(Required("GREA_SPRITE_GEOMETRY_PRIOR")); CheckPath(owner, path);
                    byte[] priorBytes = Read(path, 16 * 1024 * 1024);
                    if (Hash(priorBytes) != Required("GREA_SPRITE_GEOMETRY_PRIOR_SHA256")) throw new InvalidOperationException("Apply receipt changed");
                    prior = JsonUtility.FromJson<Report>(Encoding.UTF8.GetString(priorBytes));
                    if (prior.status != "completed" || prior.phase != "apply" || prior.jobSha256 != report.jobSha256 ||
                        prior.assets.Length != job.assets.Length || prior.assets.Any(row => !row.verified))
                        throw new InvalidOperationException("Completed exact-job apply receipt required");
                }
                var paths = new HashSet<string>(StringComparer.Ordinal);
                // Validate every before-image, texture and source mesh before any edit.
                foreach (var entry in job.assets)
                {
                    var spec = entry.spec;
                    if (!paths.Add(spec.spritePath)) throw new InvalidOperationException("Duplicate Sprite target");
                    string asset = AssetFile(project, spec.spritePath);
                    string wanted = cold ? prior.assets.Single(row => row.sourceId == spec.sourceId).afterSha256 : spec.sourceBeforeAssetSha256;
                    if (FileHash(asset) != wanted || FileHash(AssetFile(project, spec.spritePath + ".meta")) != spec.sourceBeforeMetaSha256 ||
                        FileHash(AssetFile(project, spec.texturePath)) != entry.textureSha256 ||
                        FileHash(AssetFile(project, spec.texturePath + ".meta")) != entry.textureMetaSha256 ||
                        AssetDatabase.AssetPathToGUID(spec.texturePath) != entry.textureGuid)
                        throw new InvalidOperationException("Sprite/texture preimage or metadata changed: " + spec.sourceId);
                    UnityPrefabEmbeddedAssets.VerifyExistingSourceGeometry(AssetDatabase.LoadAssetAtPath<Sprite>(spec.spritePath), spec, cold);
                }
                if (!cold)
                    foreach (var entry in job.assets)
                        UnityPrefabEmbeddedAssets.RestoreExistingSourceGeometry(AssetDatabase.LoadAssetAtPath<Sprite>(entry.spec.spritePath), entry.spec);
                var rows = new List<Row>();
                foreach (var entry in job.assets)
                {
                    var spec = entry.spec;
                    var sprite = AssetDatabase.LoadAssetAtPath<Sprite>(spec.spritePath); Resources.UnloadAsset(sprite);
                    sprite = AssetDatabase.LoadAssetAtPath<Sprite>(spec.spritePath);
                    UnityPrefabEmbeddedAssets.VerifyExistingSourceGeometry(sprite, spec, true);
                    if (FileHash(AssetFile(project, spec.spritePath + ".meta")) != spec.sourceBeforeMetaSha256 ||
                        FileHash(AssetFile(project, spec.texturePath)) != entry.textureSha256 ||
                        FileHash(AssetFile(project, spec.texturePath + ".meta")) != entry.textureMetaSha256)
                        throw new InvalidOperationException("Geometry repair changed metadata or texture bytes");
                    string guid; long localId;
                    if (!AssetDatabase.TryGetGUIDAndLocalFileIdentifier(sprite, out guid, out localId) || guid != spec.expectedSpriteGuid ||
                        localId.ToString(System.Globalization.CultureInfo.InvariantCulture) != spec.expectedSpriteLocalId)
                        throw new InvalidOperationException("Sprite persistent identity changed");
                    rows.Add(new Row {sourceId=spec.sourceId, spritePath=spec.spritePath, spriteGuid=guid, spriteLocalId=spec.expectedSpriteLocalId,
                        beforeSha256=spec.sourceBeforeAssetSha256, afterSha256=FileHash(AssetFile(project, spec.spritePath)), textureGuid=entry.textureGuid,
                        rect=sprite.rect, textureRect=sprite.textureRect, pivot=sprite.pivot, trimOffset=sprite.textureRectOffset,
                        padding=UnityEngine.Sprites.DataUtility.GetPadding(sprite), verified=true});
                }
                report.assets = rows.ToArray(); report.status = "completed"; exit = 0;
            }
            catch (Exception error) {report.error = error.ToString(); Debug.LogException(error);}
            finally
            {
                if (output != null && !File.Exists(output))
                    using (var stream = new FileStream(output, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    {var data = Encoding.UTF8.GetBytes(JsonUtility.ToJson(report, true)); stream.Write(data, 0, data.Length);}
                EditorApplication.Exit(exit);
            }
        }
    }
}
