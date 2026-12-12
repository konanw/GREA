using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using UnityEditor;
using UnityEngine;
using Grea;

public static partial class GreaRecoveryImporter
{
    [Serializable] sealed class NamedAtlasPlan { public NamedAtlas[] atlases; }
    [Serializable] sealed class NamedAtlas { public string sourceId, bundle, key, path; public NamedFrame[] frames; }
    [Serializable] sealed class NamedFrame { public string name, path, sourceUuid; }
    [Serializable] sealed class NamedAtlasReceipt { public int atlases, frames; public string manifestSha256; }

    static partial void ImportNamedSpriteAtlases()
    {
        const string path = "Assets/Game/Editor/Conversion/named-sprite-atlases.json";
        if (!File.Exists(path)) return;
        var raw = File.ReadAllBytes(path);
        var plan = JsonUtility.FromJson<NamedAtlasPlan>(Encoding.UTF8.GetString(raw));
        using var hash = SHA256.Create();
        var result = new NamedAtlasReceipt {
            manifestSha256 = BitConverter.ToString(hash.ComputeHash(raw)).Replace("-", "").ToLowerInvariant()
        };
        foreach (var row in plan.atlases) {
            EnsureNativeDirectory(Path.GetDirectoryName(row.path).Replace('\\','/'));
            var frames = row.frames.Select(frame => new CreatorNamedSpriteAtlas.Frame {
                name = frame.name,
                sprite = AssetDatabase.LoadAssetAtPath<Sprite>(frame.path),
                sourceUuid = frame.sourceUuid
            }).ToArray();
            if (frames.Any(frame => !frame.sprite)) throw new InvalidDataException("Missing named Sprite in " + row.sourceId);
            var asset = AssetDatabase.LoadAssetAtPath<CreatorNamedSpriteAtlas>(row.path);
            if (!asset) {
                var created = ScriptableObject.CreateInstance<CreatorNamedSpriteAtlas>();
                PublishNativeAsset(row.path,GeneratedAssetGuid("named-atlas",row.sourceId),draft=>AssetDatabase.CreateAsset(created,draft));
                asset=AssetDatabase.LoadAssetAtPath<CreatorNamedSpriteAtlas>(row.path);
            }
            asset.sourceId = row.sourceId;
            asset.bundle = row.bundle;
            asset.logicalKey = row.key;
            asset.frames = frames;
            EditorUtility.SetDirty(asset);
            AssetDatabase.SaveAssetIfDirty(asset);
            Resources.UnloadAsset(asset);

            var saved = AssetDatabase.LoadAssetAtPath<CreatorNamedSpriteAtlas>(row.path);
            if (!saved || saved.sourceId != row.sourceId || saved.bundle != row.bundle || saved.logicalKey != row.key
                    || saved.frames.Length != frames.Length)
                throw new InvalidDataException("Saved atlas table differs: " + row.sourceId);
            foreach (var frame in frames) {
                if (saved.GetSpriteFrame(frame.name) != frame.sprite) throw new InvalidDataException(row.sourceId + "/" + frame.name);
                result.frames++;
            }
            result.atlases++;
        }
        Directory.CreateDirectory("Analysis/Readback");
        File.WriteAllText("Analysis/Readback/named-sprite-atlases.json", JsonUtility.ToJson(result, true));
    }
}
