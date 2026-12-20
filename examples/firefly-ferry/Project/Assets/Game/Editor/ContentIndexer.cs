using System.Collections.Generic;
using System.IO;
using System.Linq;
using Ferry.Services;
using UnityEditor;
using UnityEngine;

namespace Ferry.EditorTools
{
    // Import settings of the content folders, and the index the game finds its content in.
    public sealed class ContentIndexer : AssetPostprocessor
    {
        const string Root = "Assets/Game/Content/", IndexPath = Root + "ContentIndex.asset";
        // Pictures that stretch: left, bottom, right, top.
        static readonly Dictionary<string, Vector4> Borders = new Dictionary<string, Vector4>
        {
            ["panel"] = new Vector4(96, 96, 96, 96), ["card"] = new Vector4(30, 30, 30, 30), ["slot"] = new Vector4(34, 34, 34, 34), ["title"] = new Vector4(150, 40, 150, 40),
            ["button-amber"] = new Vector4(80, 74, 80, 74), ["button-teal"] = new Vector4(80, 74, 80, 74), ["button-coral"] = new Vector4(80, 74, 80, 74),
            ["bar"] = new Vector4(16, 15, 16, 15), ["round"] = new Vector4(22, 22, 22, 22), ["outline"] = new Vector4(24, 24, 24, 24), ["softbox"] = new Vector4(40, 40, 40, 40),
        };

        void OnPreprocessTexture()
        {
            if (!assetPath.StartsWith(Root + "Images/")) return;
            var importer = (TextureImporter)assetImporter; string name = Path.GetFileNameWithoutExtension(assetPath); bool river = name.StartsWith("river-"), background = assetPath.Contains("/Backgrounds/");
            importer.textureType = TextureImporterType.Sprite; importer.spriteImportMode = SpriteImportMode.Single; importer.mipmapEnabled = false; importer.alphaIsTransparency = !background;
            importer.wrapMode = river ? TextureWrapMode.Repeat : TextureWrapMode.Clamp; importer.npotScale = TextureImporterNPOTScale.None;
            importer.textureCompression = background ? TextureImporterCompression.CompressedHQ : TextureImporterCompression.Uncompressed;
            var settings = new TextureImporterSettings(); importer.ReadTextureSettings(settings); settings.spriteMeshType = SpriteMeshType.FullRect; settings.spriteGenerateFallbackPhysicsShape = false; importer.SetTextureSettings(settings);
            if (Borders.TryGetValue(name, out var border)) importer.spriteBorder = border;
        }

        void OnPreprocessAudio()
        {
            if (!assetPath.StartsWith(Root + "Audio/")) return;
            var importer = (AudioImporter)assetImporter; var sample = importer.defaultSampleSettings;
            bool music = Path.GetFileName(assetPath).StartsWith("music-");
            sample.loadType = music ? AudioClipLoadType.CompressedInMemory : AudioClipLoadType.DecompressOnLoad; sample.compressionFormat = music ? AudioCompressionFormat.Vorbis : AudioCompressionFormat.ADPCM; sample.quality = .6f;
            importer.defaultSampleSettings = sample;
        }

        static void OnPostprocessAllAssets(string[] imported, string[] deleted, string[] moved, string[] movedFrom)
        {
            bool Counts(string path) => path.StartsWith(Root) && path != IndexPath && !AssetDatabase.IsValidFolder(path);
            if (imported.Concat(deleted).Concat(moved).Any(Counts) && File.Exists(IndexPath)) EditorApplication.delayCall += Refresh;
        }

        [MenuItem("Ferry/Refresh content index")]
        public static void Refresh()
        {
            var index = AssetDatabase.LoadAssetAtPath<ContentIndex>(IndexPath);
            if (!index) { index = ScriptableObject.CreateInstance<ContentIndex>(); AssetDatabase.CreateAsset(index, IndexPath); }
            var before = EditorJsonUtility.ToJson(index);
            index.pictures = Find<Sprite>("t:Sprite", "Images").Select(one => new ContentIndex.Picture { key = Path.GetFileName(Path.GetDirectoryName(one.path)) + "/" + Path.GetFileNameWithoutExtension(one.path), sprite = one.asset }).ToArray();
            index.sounds = Find<AudioClip>("t:AudioClip", "Audio").Select(one => one.asset).ToArray();
            index.config = Find<TextAsset>("t:TextAsset", "Config").Select(one => one.asset).ToArray();
            index.labels = Find<TextAsset>("t:TextAsset", "Labels").Select(one => one.asset).ToArray();
            index.windows = Find<GameObject>("t:Prefab", "Prefabs/Windows").Select(one => one.asset).ToArray();
            if (EditorJsonUtility.ToJson(index) == before) return;
            EditorUtility.SetDirty(index); AssetDatabase.SaveAssetIfDirty(index);
        }

        static IEnumerable<(string path, T asset)> Find<T>(string filter, string folder) where T : Object
        {
            if (!AssetDatabase.IsValidFolder(Root + folder)) return Enumerable.Empty<(string, T)>();
            return AssetDatabase.FindAssets(filter, new[] { Root + folder }).Select(AssetDatabase.GUIDToAssetPath).Distinct().OrderBy(path => path, System.StringComparer.Ordinal).Select(path => (path, AssetDatabase.LoadAssetAtPath<T>(path)));
        }
    }
}
