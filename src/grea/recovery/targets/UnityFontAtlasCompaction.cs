// Isolated Editor runner for an exact crop of a generated static TMP atlas.
// It neither resolves a substitute font nor populates new characters.
#if UNITY_EDITOR
#pragma warning disable CS0649 // Exact pinned request fields are populated by JsonUtility.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using TMPro;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.TextCore;
using UnityEngine.UI;

namespace GreaRecovery.NativeEditor
{
    public static class UnityFontAtlasCompaction
    {
        const string Schema = "grea-recovery-font-atlas-compaction/1";
        [Serializable] sealed class FilePin { public string path, sha256; public long bytes; }
        [Serializable] sealed class RenderPolicy { public int maxChannelDelta, maxDifferentPixels; }
        [Serializable] sealed class Request
        {
            public string schema, status, projectRoot, requestSha256, fontPath, fontGuid, fontSha256Before;
            public string generationReceiptSha256, metricsPath, metricsSha256, originalAtlasPath, originalAtlasSha256;
            public string croppedAtlasPath, croppedAtlasSha256, retainedPixelsSha256, readbackPath, baselinePath;
            public int width, height, renderWidth, renderHeight; public FilePin[] files, helperFiles; public string[] prefabs;
            public RenderPolicy renderComparison;
        }
        [Serializable] sealed class Metrics
        {
            public string schema, family, styleName, postScriptName, fontFileSha256, atlasOrigin, textureFormat;
            public int atlasWidth, atlasHeight, glyphPadding, requiredGlyphCount; public float pointSize;
            public GlyphRow[] glyphs;
        }
        [Serializable] sealed class GlyphRow { public uint unicode, glyphIndex; public GlyphBox rect; public GlyphSize metrics; }
        [Serializable] sealed class GlyphBox { public int x, y, width, height; }
        [Serializable] sealed class GlyphSize { public float width, height, bearingX, bearingY, advance; }
        [Serializable] sealed class ObjectIdentity { public string guid, type; public long localId; }
        [Serializable] sealed class Probe
        {
            public string name, sha256, fontMeshSha256; public int nonzeroPixels, nodes, textCount;
            public int characterCount, meshVertices; public bool cameraSceneBound, shaderSupported;
        }
        [Serializable] sealed class TextureState
        {
            public string format, graphicsFormat, filterMode, wrapU, wrapV, wrapW;
            public int mipmapCount, anisotropy; public bool readable;
        }
        [Serializable] sealed class RenderDifference
        {
            public string name, beforePixelsSha256, afterPixelsSha256;
            public int differentPixels, maxChannelDelta, pixelCount, maxAllowedChannelDelta, maxAllowedDifferentPixels;
            public bool exactPixels, renderComparisonPassed;
        }
        [Serializable] sealed class Baseline
        {
            public string schema, status, nativeRequestSha256, fontProperties, materialProperties, textureProperties;
            public string fontSha256After; public ObjectIdentity[] objects; public Probe[] probes;
            public TextureState texture;
            public int glyphCount, editorProcessId;
        }
        [Serializable] sealed class PropertyObservation
        {
            public string font, material, texture, fontHash, materialHash; public ObjectIdentity[] objects;
        }
        [Serializable] sealed class Readback
        {
            public string schema, status, phase, nativeRequestSha256, baselineSha256, fontPath, fontGuid, fontSha256After, error;
            public bool glyphPixelsPreserved, glyphMetricsPreserved, nativeUvTransformVerified, fontIdentityPreserved;
            public bool fontPropertiesPreserved, materialPropertiesPreserved, prefabBytesPreserved, sameFramePixelsPreserved;
            public int glyphCount, width, height, editorProcessId; public Probe[] probes;
            public TextureState textureBefore, textureAfter;
            public bool exactPixels, renderComparisonPassed; public RenderDifference[] renderDifferences;
        }

        public static void Run()
        {
            Request request = null; string requestSha = null;
            try
            {
                var args = Environment.GetCommandLineArgs();
                string path = Argument(args, "-greaRecoveryFontAtlasRequest");
                requestSha = Argument(args, "-greaRecoveryFontAtlasRequestSha256");
                string phase = Argument(args, "-greaRecoveryFontAtlasPhase");
                Require(phase == "apply" || phase == "verify", "Explicit apply or verify phase required");
                Require(Hash(path) == requestSha && Regex.IsMatch(requestSha, "^[0-9a-f]{64}$"), "Native request SHA mismatch");
                request = JsonUtility.FromJson<Request>(File.ReadAllText(path));
                Require(request != null && request.schema == Schema && request.status == "prepared", "Unsupported native request");
                Require(Directory.GetParent(Path.GetFullPath(request.projectRoot)).FullName == Path.GetDirectoryName(Path.GetFullPath(path)), "Request must be beside the new project");
                Require(Path.GetFullPath(Path.Combine(Application.dataPath, "..")) == Path.GetFullPath(request.projectRoot), "Native project mismatch");
                Require(!EditorApplication.isPlaying && SystemInfo.graphicsDeviceType != GraphicsDeviceType.Null, "Graphical Editor required for same-frame pixel proof");
                Require(!File.Exists(request.readbackPath), "Readback already exists; do not retry an old stage");
                Require(Hash(request.metricsPath) == request.metricsSha256 && Hash(request.originalAtlasPath) == request.originalAtlasSha256
                        && Hash(request.croppedAtlasPath) == request.croppedAtlasSha256, "Atlas or metrics pin changed");
                var metrics = JsonUtility.FromJson<Metrics>(File.ReadAllText(request.metricsPath));
                Validate(request, metrics);
                if (phase == "apply") Apply(request, requestSha, metrics);
                else Verify(request, requestSha, metrics);
                EditorApplication.Exit(0);
            }
            catch (Exception error)
            {
                if (request != null && !String.IsNullOrEmpty(request.readbackPath) && !File.Exists(request.readbackPath))
                    WriteNew(request.readbackPath, JsonUtility.ToJson(new Readback { schema = Schema, status = "failed",
                        nativeRequestSha256 = requestSha, error = error.ToString() }, true));
                Debug.LogException(error); EditorApplication.Exit(1);
            }
        }

        static void Validate(Request r, Metrics m)
        {
            Require(m != null && m.schema == "grea-recovery-coretext-static-sdf-glyph-metrics/1"
                    && m.atlasOrigin == "top-left" && m.textureFormat == "RGBA32-premultiplied-distance-in-alpha", "Unsupported source metrics");
            Require(r.files != null && r.files.Length > 0 && r.files.Length <= 100000 && r.prefabs != null && r.prefabs.Length > 0 && r.prefabs.Length <= 16, "Unbounded native scope");
            Require(r.renderWidth >= 64 && r.renderHeight >= 64 && r.renderWidth <= 4096 && r.renderHeight <= 4096
                    && (long)r.renderWidth * r.renderHeight <= 8000000, "Invalid explicit native render dimensions");
            Require(r.renderComparison != null && r.renderComparison.maxChannelDelta >= 0 && r.renderComparison.maxChannelDelta <= 3
                    && r.renderComparison.maxDifferentPixels >= 0 && r.renderComparison.maxDifferentPixels <= (long)r.renderWidth * r.renderHeight / 10000,
                    "Explicit raster quantization must be delta 0..3 and at most 0.01% of the fixed viewport");
            Require(r.fontPath.StartsWith("Assets/", StringComparison.Ordinal) && r.fontPath.EndsWith(".asset", StringComparison.Ordinal), "Invalid font asset path");
            Require(r.width > 0 && r.height > 0 && r.width <= m.atlasWidth && r.height <= m.atlasHeight
                    && (r.width < m.atlasWidth || r.height < m.atlasHeight) && PowerOfTwo(r.width) && PowerOfTwo(r.height), "Only a smaller power-of-two top-left crop is supported");
            Require(m.glyphs != null && m.glyphs.Length == m.requiredGlyphCount && m.glyphs.Length > 0 && m.glyphs.Length <= 4096, "Invalid source glyph count");
            Require(m.glyphs.Select(x => x.unicode).Distinct().Count() == m.glyphs.Length
                    && m.glyphs.Select(x => x.glyphIndex).Distinct().Count() == m.glyphs.Length, "Duplicate source glyph identity");
            foreach (var row in m.glyphs) Require(row.rect.x >= 0 && row.rect.y >= 0
                && row.rect.width > 2 * m.glyphPadding && row.rect.height > 2 * m.glyphPadding
                && row.rect.x + row.rect.width <= r.width && row.rect.y + row.rect.height <= r.height, "Crop clips source glyph padding");
        }

        static TMP_FontAsset Font(Request r)
        {
            var font = AssetDatabase.LoadAssetAtPath<TMP_FontAsset>(r.fontPath);
            Require(font != null && font.atlasPopulationMode == AtlasPopulationMode.Static && font.sourceFontFile == null, "Exact static font asset without exported font source required");
            Require(AssetDatabase.AssetPathToGUID(r.fontPath) == r.fontGuid, "Font GUID changed");
            Require(font.atlasTextures != null && font.atlasTextures.Length == 1 && font.atlasTextures[0] != null && font.material != null, "Single static atlas and material required");
            Require(AssetDatabase.GetAssetPath(font.atlasTextures[0]) == r.fontPath && AssetDatabase.GetAssetPath(font.material) == r.fontPath, "Only owned native font subassets can be compacted");
            var atlas = font.atlasTextures[0];
            // LoadImage can persist the identical four decoded channels as
            // ARGB32. Both are lossless 8-bit storage; the original native
            // format and all sampling properties must still survive exactly.
            Require((atlas.format == TextureFormat.RGBA32 || atlas.format == TextureFormat.ARGB32)
                    && atlas.isReadable && atlas.mipmapCount == 1 && atlas.wrapMode == TextureWrapMode.Clamp,
                    "Readable nonmipped clamp RGBA32/ARGB32 atlas required; actual=" + TextureProperties(atlas));
            Require(font.material.shader != null && font.material.shader.name == "TextMeshPro/Mobile/Distance Field"
                    && font.material.mainTexture == atlas && font.material.HasProperty("_TextureWidth")
                    && font.material.HasProperty("_TextureHeight"), "Exact supported SDF material required");
            font.ReadFontAssetDefinition();
            return font;
        }

        static void Apply(Request r, string requestSha, Metrics m)
        {
            Require(!File.Exists(r.baselinePath), "Baseline already exists");
            GuardFiles(r, r.fontSha256Before);
            var font = Font(r); var atlas = font.atlasTextures[0];
            Require(Hash(Absolute(r, r.fontPath)) == r.fontSha256Before, "Native font bytes changed before crop");
            CheckGlyphs(font, m, m.atlasWidth, m.atlasHeight);
            CheckPixels(atlas, r.originalAtlasPath, m.atlasWidth, m.atlasHeight);
            var baseline = new Baseline { schema = Schema, status = "applied_pending_reopen", nativeRequestSha256 = requestSha,
                fontProperties = FontProperties(font), materialProperties = MaterialProperties(font.material),
                textureProperties = TextureProperties(atlas), objects = Objects(r.fontPath), glyphCount = font.glyphTable.Count,
                editorProcessId = System.Diagnostics.Process.GetCurrentProcess().Id, texture = ObserveTexture(atlas) };
            SavePropertyObservation(r, "before", font);
            baseline.probes = CaptureProbes(r, font, "before", m);
            var cropped = Decode(r.croppedAtlasPath);
            try
            {
                var originalPixels = atlas.GetPixels32(); var retainedPixels = cropped.GetPixels32();
                Require(cropped.width == r.width && cropped.height == r.height, "Prepared crop dimensions changed");
                int offset = m.atlasHeight - r.height;
                for (int y = 0; y < m.atlasHeight; y++) for (int x = 0; x < m.atlasWidth; x++)
                {
                    var pixel = originalPixels[y * m.atlasWidth + x];
                    if (x < r.width && y >= offset)
                        Require(pixel.Equals(retainedPixels[(y - offset) * r.width + x]), "Retained RGBA pixel changed");
                    else Require(pixel.Equals(new Color32(0, 0, 0, 0)), "Crop would remove a nonzero RGBA pixel");
                }
                Require(PixelHash(cropped) == r.retainedPixelsSha256, "Retained pixel proof differs");
            }
            finally { UnityEngine.Object.DestroyImmediate(cropped); }
            var filter = atlas.filterMode; var wrap = atlas.wrapMode; var anisotropy = atlas.anisoLevel;
            Require(ImageConversion.LoadImage(atlas, File.ReadAllBytes(r.croppedAtlasPath), false), "Native crop PNG decode failed");
            atlas.filterMode = filter; atlas.wrapMode = wrap; atlas.anisoLevel = anisotropy;
            int dy = m.atlasHeight - r.height;
            foreach (var glyph in font.glyphTable)
            {
                var rect = glyph.glyphRect;
                glyph.glyphRect = new GlyphRect(rect.x, rect.y - dy, rect.width, rect.height);
            }
            var serialized = new SerializedObject(font); serialized.Update();
            Required(serialized, "m_AtlasWidth").intValue = r.width;
            Required(serialized, "m_AtlasHeight").intValue = r.height;
            serialized.ApplyModifiedPropertiesWithoutUndo();
            font.material.SetFloat("_TextureWidth", r.width); font.material.SetFloat("_TextureHeight", r.height);
            font.ReadFontAssetDefinition();
            CheckGlyphs(font, m, r.width, r.height); CheckPixels(atlas, r.croppedAtlasPath, r.width, r.height);
            SavePropertyObservation(r, "after", font);
            Require(FontProperties(font) == baseline.fontProperties && MaterialProperties(font.material) == baseline.materialProperties
                    && TextureProperties(atlas) == baseline.textureProperties && SameObjects(baseline.objects, Objects(r.fontPath)), "Nongeometry native font property or identity changed");
            var after = CaptureProbes(r, font, "after", m);
            CompareProbes(r, baseline.probes, after, "after");
            EditorUtility.SetDirty(atlas); EditorUtility.SetDirty(font.material); EditorUtility.SetDirty(font);
            AssetDatabase.SaveAssetIfDirty(atlas); AssetDatabase.SaveAssetIfDirty(font.material); AssetDatabase.SaveAssetIfDirty(font);
            AssetDatabase.ImportAsset(r.fontPath, ImportAssetOptions.ForceSynchronousImport | ImportAssetOptions.ForceUpdate);
            baseline.fontSha256After = Hash(Absolute(r, r.fontPath));
            GuardFiles(r, baseline.fontSha256After);
            WriteNew(r.baselinePath, JsonUtility.ToJson(baseline, true));
            Debug.Log("FONT_ATLAS_COMPACTION_APPLIED_PENDING_INDEPENDENT_REOPEN");
        }

        static void Verify(Request r, string requestSha, Metrics m)
        {
            var baseline = JsonUtility.FromJson<Baseline>(File.ReadAllText(r.baselinePath));
            Require(baseline != null && baseline.schema == Schema && baseline.status == "applied_pending_reopen"
                    && baseline.nativeRequestSha256 == requestSha, "Applied native baseline mismatch");
            Require(baseline.editorProcessId != System.Diagnostics.Process.GetCurrentProcess().Id, "Verify must run in an independent Editor process");
            GuardFiles(r, baseline.fontSha256After);
            var font = Font(r); var atlas = font.atlasTextures[0];
            CheckGlyphs(font, m, r.width, r.height); CheckPixels(atlas, r.croppedAtlasPath, r.width, r.height);
            SavePropertyObservation(r, "reopen", font);
            bool fontSame = FontProperties(font) == baseline.fontProperties;
            bool materialSame = MaterialProperties(font.material) == baseline.materialProperties;
            bool textureSame = TextureProperties(atlas) == baseline.textureProperties;
            bool identitySame = SameObjects(baseline.objects, Objects(r.fontPath));
            Require(fontSame && materialSame && textureSame && identitySame, "Independent native property/identity readback changed: font="
                + fontSame + " material=" + materialSame + " texture=" + textureSame + " identity=" + identitySame);
            var probes = CaptureProbes(r, font, "reopen", m);
            var differences = CompareProbes(r, baseline.probes, probes, "reopen");
            bool exactPixels = differences.All(x => x.exactPixels);
            GuardFiles(r, baseline.fontSha256After);
            var result = new Readback { schema = Schema, status = "verified", phase = "independent_reopen",
                nativeRequestSha256 = requestSha, baselineSha256 = Hash(r.baselinePath), fontPath = r.fontPath, fontGuid = r.fontGuid,
                fontSha256After = baseline.fontSha256After, glyphCount = font.glyphTable.Count, width = r.width, height = r.height,
                glyphPixelsPreserved = true, glyphMetricsPreserved = true, nativeUvTransformVerified = true, fontIdentityPreserved = true,
                fontPropertiesPreserved = true, materialPropertiesPreserved = true, prefabBytesPreserved = true, sameFramePixelsPreserved = exactPixels,
                exactPixels = exactPixels, renderComparisonPassed = differences.All(x => x.renderComparisonPassed), renderDifferences = differences,
                probes = probes, editorProcessId = System.Diagnostics.Process.GetCurrentProcess().Id,
                textureBefore = baseline.texture, textureAfter = ObserveTexture(atlas) };
            WriteNew(r.readbackPath, JsonUtility.ToJson(result, true));
            Debug.Log("FONT_ATLAS_COMPACTION_INDEPENDENT_REOPEN_VERIFIED");
        }

        static void CheckGlyphs(TMP_FontAsset font, Metrics m, int width, int height)
        {
            Require(font.faceInfo.familyName == m.family && font.faceInfo.styleName == m.styleName
                    && font.faceInfo.pointSize == m.pointSize, "Native font face/point size differs");
            Require(font.glyphTable.Count == m.glyphs.Length && font.characterTable.Count == m.glyphs.Length, "Native glyph set differs");
            Require(font.atlasTextures[0].width == width && font.atlasTextures[0].height == height
                    && font.atlasWidth == width && font.atlasHeight == height
                    && font.material.GetFloat("_TextureWidth") == width && font.material.GetFloat("_TextureHeight") == height,
                    "Native atlas/material geometry differs");
            foreach (var row in m.glyphs)
            {
                TMP_Character character;
                Require(font.characterLookupTable.TryGetValue(row.unicode, out character)
                        && character.glyphIndex == row.glyphIndex && character.glyph != null, "Native Unicode/glyph mapping changed");
                var glyph = character.glyph; int pad = m.glyphPadding;
                var expected = new GlyphRect(row.rect.x + pad, height - row.rect.y - row.rect.height + pad,
                                             row.rect.width - 2 * pad, row.rect.height - 2 * pad);
                var size = new GlyphMetrics(row.metrics.width, row.metrics.height, row.metrics.bearingX, row.metrics.bearingY, row.metrics.advance);
                Require(glyph.glyphRect.Equals(expected) && glyph.metrics.Equals(size) && glyph.atlasIndex == 0 && glyph.scale == 1f,
                    "Native glyph metrics or pixel-to-UV transform changed: U+" + row.unicode.ToString("X"));
                // Both origin conventions resolve to the identical source pixel.
                Require(height - glyph.glyphRect.y - glyph.glyphRect.height == row.rect.y + pad, "Top-left/bottom-left UV transformation differs");
            }
        }

        static string FontProperties(TMP_FontAsset font)
        {
            return Properties(font, FontGeometryProperty);
        }
        static bool FontGeometryProperty(SerializedProperty p) { return p.propertyPath == "m_AtlasWidth" || p.propertyPath == "m_AtlasHeight"
            || Regex.IsMatch(p.propertyPath, "^m_GlyphTable\\.Array\\.data\\[[0-9]+\\]\\.m_GlyphRect\\.m_Y$"); }
        static string MaterialProperties(Material material)
        { var allowed = MaterialGeometryProperties(material); return Properties(material, p => allowed.Contains(p.propertyPath)); }
        static HashSet<string> MaterialGeometryProperties(Material material)
        {
            var allowed = new HashSet<string>(StringComparer.Ordinal);
            var source = new SerializedObject(material); source.Update(); var floats = source.FindProperty("m_SavedProperties.m_Floats");
            Require(floats != null && floats.isArray, "Material float property table missing");
            for (int i = 0; i < floats.arraySize; i++)
            {
                var item = floats.GetArrayElementAtIndex(i);
                string key = item.FindPropertyRelative("first").stringValue;
                if (key == "_TextureWidth" || key == "_TextureHeight") allowed.Add(item.FindPropertyRelative("second").propertyPath);
            }
            Require(allowed.Count == 2, "Material texture geometry fields ambiguous");
            return allowed;
        }
        static string TextureProperties(Texture2D atlas)
        {
            return String.Join("|", new[] { atlas.name, atlas.format.ToString(), atlas.dimension.ToString(), atlas.filterMode.ToString(),
                atlas.wrapModeU.ToString(), atlas.wrapModeV.ToString(), atlas.wrapModeW.ToString(), atlas.anisoLevel.ToString(),
                atlas.mipmapCount.ToString(), atlas.isReadable.ToString(), atlas.graphicsFormat.ToString(), atlas.hideFlags.ToString() });
        }
        static TextureState ObserveTexture(Texture2D atlas)
        {
            return new TextureState { format = atlas.format.ToString(), graphicsFormat = atlas.graphicsFormat.ToString(),
                filterMode = atlas.filterMode.ToString(), wrapU = atlas.wrapModeU.ToString(), wrapV = atlas.wrapModeV.ToString(),
                wrapW = atlas.wrapModeW.ToString(), mipmapCount = atlas.mipmapCount, anisotropy = atlas.anisoLevel, readable = atlas.isReadable };
        }
        static string Properties(UnityEngine.Object obj, Func<SerializedProperty, bool> excluded)
        { return Hash(Encoding.UTF8.GetBytes(PropertySnapshot(obj, excluded))); }
        static void SavePropertyObservation(Request r, string phase, TMP_FontAsset font)
        {
            var allowed = MaterialGeometryProperties(font.material);
            var observation = new PropertyObservation { font = PropertySnapshot(font, FontGeometryProperty),
                material = PropertySnapshot(font.material, p => allowed.Contains(p.propertyPath)), texture = TextureProperties(font.atlasTextures[0]),
                fontHash = FontProperties(font), materialHash = MaterialProperties(font.material), objects = Objects(r.fontPath) };
            WriteNew(Path.Combine(Path.GetDirectoryName(r.readbackPath), "native-properties-" + phase + ".json"), JsonUtility.ToJson(observation, true));
        }
        static string PropertySnapshot(UnityEngine.Object obj, Func<SerializedProperty, bool> excluded)
        {
            var serialized = new SerializedObject(obj); serialized.Update(); var p = serialized.GetIterator(); var text = new StringBuilder();
            bool enterChildren = true;
            while (p.Next(enterChildren))
            {
                // PPtrs are compared by persistent GUID/localID/type below.
                // Their exposed child m_FileID is an Editor memory handle,
                // not another serialized asset identity, and changes on reopen.
                enterChildren = p.propertyType != SerializedPropertyType.ObjectReference;
                if (excluded(p)) continue;
                text.Append(p.propertyPath).Append(':').Append(p.type).Append(':').Append((int)p.propertyType).Append('=');
                switch (p.propertyType)
                {
                    case SerializedPropertyType.Generic: break;
                    case SerializedPropertyType.Integer: text.Append(p.longValue); break;
                    case SerializedPropertyType.ArraySize: case SerializedPropertyType.Character:
                    case SerializedPropertyType.Enum: case SerializedPropertyType.LayerMask: text.Append(p.intValue); break;
                    case SerializedPropertyType.Boolean: text.Append(p.boolValue); break;
                    case SerializedPropertyType.Float: text.Append(p.doubleValue.ToString("R", CultureInfo.InvariantCulture)); break;
                    case SerializedPropertyType.String: text.Append(Convert.ToBase64String(Encoding.UTF8.GetBytes(p.stringValue ?? ""))); break;
                    case SerializedPropertyType.ObjectReference:
                        var reference = p.objectReferenceValue; string guid; long localId;
                        if (reference == null) text.Append("null");
                        else { Require(AssetDatabase.TryGetGUIDAndLocalFileIdentifier(reference, out guid, out localId), "Nonpersistent serialized font reference"); text.Append(guid).Append('/').Append(localId).Append('/').Append(reference.GetType().FullName); }
                        break;
                    case SerializedPropertyType.Color: Add(text, p.colorValue.r, p.colorValue.g, p.colorValue.b, p.colorValue.a); break;
                    case SerializedPropertyType.Vector2: Add(text, p.vector2Value.x, p.vector2Value.y); break;
                    case SerializedPropertyType.Vector3: Add(text, p.vector3Value.x, p.vector3Value.y, p.vector3Value.z); break;
                    case SerializedPropertyType.Vector4: Add(text, p.vector4Value.x, p.vector4Value.y, p.vector4Value.z, p.vector4Value.w); break;
                    case SerializedPropertyType.Rect: Add(text, p.rectValue.x, p.rectValue.y, p.rectValue.width, p.rectValue.height); break;
                    case SerializedPropertyType.Quaternion: Add(text, p.quaternionValue.x, p.quaternionValue.y, p.quaternionValue.z, p.quaternionValue.w); break;
                    case SerializedPropertyType.Hash128: text.Append(p.hash128Value); break;
                    default: throw new InvalidOperationException("Unsupported exact font property snapshot: " + p.propertyPath + " / " + p.propertyType);
                }
                text.Append('\n');
            }
            return text.ToString();
        }

        static Probe[] CaptureProbes(Request r, TMP_FontAsset font, string phase, Metrics metrics)
        {
            var result = new List<Probe>();
            // Rasterize all exact source glyphs as well as the untouched original
            // Prefabs. A blank/inactive Prefab cannot produce a false visual pass.
            string corpus = String.Concat(metrics.glyphs.OrderBy(x => x.unicode).Select(x => Char.ConvertFromUtf32((int)x.unicode)));
            result.Add(Capture(r, "glyphs", phase, font, corpus, null, metrics));
            foreach (string path in r.prefabs) result.Add(Capture(r, path, phase, font, null, path, metrics));
            return result.ToArray();
        }
        static Probe Capture(Request r, string name, string phase, TMP_FontAsset font, string corpus, string prefab, Metrics metrics)
        {
            var scene = EditorSceneManager.NewPreviewScene(); RenderTexture target = null; Texture2D pixels = null;
            var originalFontMaterial = font.material;
            var probeMaterials = new List<Material>();
            try
            {
                // TMP computes shader ratios during layout. Exercise those
                // runtime calculations on exact transient material copies;
                // rendering must not change the persisted source material.
                var probeFontMaterial = new Material(originalFontMaterial);
                probeMaterials.Add(probeFontMaterial); font.material = probeFontMaterial;
                var cameraObject = new GameObject("FontProbeCamera"); UnityEngine.SceneManagement.SceneManager.MoveGameObjectToScene(cameraObject, scene);
                var camera = cameraObject.AddComponent<Camera>(); camera.clearFlags = CameraClearFlags.SolidColor;
                // Preview-scene membership alone does not bind rendering.
                camera.scene = scene; camera.enabled = false;
                Require(camera.scene == scene, "Probe camera is not explicitly bound to the preview scene");
                camera.aspect = (float)r.renderWidth / r.renderHeight;
                camera.backgroundColor = Color.clear; camera.orthographic = true; camera.orthographicSize = r.renderHeight * .5f;
                camera.transform.position = new Vector3(0, 0, -1000); camera.nearClipPlane = 1; camera.farClipPlane = 2000;
                target = new RenderTexture(r.renderWidth, r.renderHeight, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.Linear);
                target.antiAliasing = 1; target.Create(); camera.targetTexture = target;
                var canvasObject = new GameObject("FontProbeCanvas", typeof(RectTransform)); UnityEngine.SceneManagement.SceneManager.MoveGameObjectToScene(canvasObject, scene);
                var canvas = canvasObject.AddComponent<Canvas>(); canvas.renderMode = RenderMode.ScreenSpaceCamera; canvas.worldCamera = camera; canvas.planeDistance = 100;
                var canvasRect = (RectTransform)canvas.transform; canvasRect.sizeDelta = new Vector2(r.renderWidth, r.renderHeight);
                if (prefab == null)
                {
                    var textObject = new GameObject("ExactSourceGlyphs", typeof(RectTransform)); textObject.transform.SetParent(canvas.transform, false);
                    var rect = (RectTransform)textObject.transform; rect.anchorMin = Vector2.zero; rect.anchorMax = Vector2.one; rect.offsetMin = new Vector2(40, 40); rect.offsetMax = new Vector2(-40, -40);
                    var text = textObject.AddComponent<TextMeshProUGUI>(); text.font = font; text.fontSharedMaterial = font.material;
                    text.text = corpus; text.fontSize = 48; text.color = Color.white; text.richText = false; text.enableAutoSizing = false;
                    text.alignment = TextAlignmentOptions.Center; text.textWrappingMode = TextWrappingModes.Normal;
                }
                else
                {
                    var asset = AssetDatabase.LoadAssetAtPath<GameObject>(prefab); Require(asset != null, "Original Prefab probe missing");
                    var instance = (GameObject)PrefabUtility.InstantiatePrefab(asset, scene); instance.transform.SetParent(canvas.transform, false);
                    // Cocos 2D transforms can legitimately carry zero Z. Only the
                    // disposable probe gets an invertible Z, equally both times.
                    foreach (var rect in instance.GetComponentsInChildren<RectTransform>(true))
                    { var scale = rect.localScale; if (scale.z == 0) { scale.z = 1; rect.localScale = scale; } }
                }
                Canvas.ForceUpdateCanvases();
                var texts = canvas.GetComponentsInChildren<TMP_Text>(true); var mesh = new StringBuilder();
                foreach (var text in texts)
                {
                    var shared = text.fontSharedMaterial;
                    if (shared == originalFontMaterial) text.fontSharedMaterial = probeFontMaterial;
                    else if (shared != null && shared != probeFontMaterial)
                    {
                        var copy = new Material(shared); probeMaterials.Add(copy); text.fontSharedMaterial = copy;
                    }
                    text.ForceMeshUpdate(true, true);
                    mesh.Append(text.text).Append('|');
                    var info = text.textInfo;
                    for (int i = 0; i < info.characterCount; i++)
                    {
                        var c = info.characterInfo[i]; mesh.Append(c.character).Append(':');
                        Add(mesh, c.bottomLeft.x, c.bottomLeft.y, c.topRight.x, c.topRight.y, c.origin, c.xAdvance, c.baseLine);
                    }
                }
                camera.Render();
                var active = RenderTexture.active;
                try { RenderTexture.active = target; pixels = new Texture2D(r.renderWidth, r.renderHeight, TextureFormat.RGBA32, false, true);
                    pixels.ReadPixels(new Rect(0, 0, r.renderWidth, r.renderHeight), 0, 0, false); pixels.Apply(false, false); }
                finally { RenderTexture.active = active; }
                var data = pixels.GetPixels32(); int ink = data.Count(x => x.a != 0);
                string directory = Path.Combine(Path.GetDirectoryName(r.readbackPath), "renders", phase); Directory.CreateDirectory(directory);
                string file = Path.Combine(directory, Hash(Encoding.UTF8.GetBytes(name)).Substring(0, 16) + ".png");
                WriteNewBytes(file, pixels.EncodeToPNG());
                int characterCount = 0, meshVertices = 0;
                foreach (var text in texts)
                {
                    var info = text.textInfo; if (info == null) continue;
                    characterCount += info.characterCount;
                    if (info.meshInfo != null) foreach (var part in info.meshInfo) meshVertices += part.vertexCount;
                }
                var probe = new Probe { name = name, sha256 = PixelHash(pixels), fontMeshSha256 = Hash(Encoding.UTF8.GetBytes(mesh.ToString())),
                    nonzeroPixels = ink, nodes = canvas.GetComponentsInChildren<Transform>(true).Length - 1, textCount = texts.Length,
                    characterCount = characterCount, meshVertices = meshVertices,
                    cameraSceneBound = camera.scene == scene, shaderSupported = probeFontMaterial.shader.isSupported };
                WriteNew(Path.ChangeExtension(file, ".json"), JsonUtility.ToJson(probe, true));
                if (prefab == null) Require(ink > 0 && texts.Length == 1 && probe.characterCount == metrics.glyphs.Length,
                    "Exact source glyph render is empty or incomplete; observation=" + JsonUtility.ToJson(probe));
                return probe;
            }
            finally
            {
                font.material = originalFontMaterial;
                if (pixels != null) UnityEngine.Object.DestroyImmediate(pixels);
                foreach (var camera in scene.GetRootGameObjects().SelectMany(x => x.GetComponentsInChildren<Camera>(true))) camera.targetTexture = null;
                if (target != null) { target.Release(); UnityEngine.Object.DestroyImmediate(target); }
                EditorSceneManager.ClosePreviewScene(scene);
                foreach (var material in probeMaterials) if (material != null) UnityEngine.Object.DestroyImmediate(material);
            }
        }

        static RenderDifference[] CompareProbes(Request r, Probe[] before, Probe[] after, string phase)
        {
            Require(before != null && after != null && before.Length == after.Length, "Native probe set differs");
            var results = new List<RenderDifference>();
            for (int i = 0; i < before.Length; i++)
            {
                var a = before[i]; var b = after[i];
                Require(a.name == b.name && a.fontMeshSha256 == b.fontMeshSha256 && a.nodes == b.nodes && a.textCount == b.textCount
                        && a.characterCount == b.characterCount && a.meshVertices == b.meshVertices && a.cameraSceneBound && b.cameraSceneBound
                        && a.shaderSupported && b.shaderSupported, "Native text geometry, completeness, shader or scene binding differs");
                string leaf = Hash(Encoding.UTF8.GetBytes(a.name)).Substring(0, 16) + ".png";
                string renders = Path.Combine(Path.GetDirectoryName(r.readbackPath), "renders");
                var left = Decode(Path.Combine(renders, "before", leaf)); var right = Decode(Path.Combine(renders, phase, leaf));
                try
                {
                    Require(left.width == r.renderWidth && right.width == r.renderWidth && left.height == r.renderHeight && right.height == r.renderHeight,
                        "Native probe fixed viewport changed");
                    var x = left.GetPixels32(); var y = right.GetPixels32(); int different = 0, maximum = 0;
                    for (int p = 0; p < x.Length; p++)
                    {
                        int delta = Math.Max(Math.Max(Math.Abs(x[p].r - y[p].r), Math.Abs(x[p].g - y[p].g)),
                                             Math.Max(Math.Abs(x[p].b - y[p].b), Math.Abs(x[p].a - y[p].a)));
                        if (delta > 0) different++; maximum = Math.Max(maximum, delta);
                    }
                    var row = new RenderDifference { name = a.name, beforePixelsSha256 = PixelHash(left), afterPixelsSha256 = PixelHash(right),
                        differentPixels = different, maxChannelDelta = maximum, pixelCount = x.Length,
                        maxAllowedChannelDelta = r.renderComparison.maxChannelDelta, maxAllowedDifferentPixels = r.renderComparison.maxDifferentPixels,
                        exactPixels = different == 0 };
                    row.renderComparisonPassed = maximum <= row.maxAllowedChannelDelta && different <= row.maxAllowedDifferentPixels
                        && different <= x.Length / 10000;
                    Require(row.beforePixelsSha256 == a.sha256 && row.afterPixelsSha256 == b.sha256, "Native frame pixel hash differs");
                    Require(row.renderComparisonPassed, "Native render exceeds explicit quantization policy: " + JsonUtility.ToJson(row));
                    results.Add(row);
                }
                finally { UnityEngine.Object.DestroyImmediate(left); UnityEngine.Object.DestroyImmediate(right); }
            }
            return results.ToArray();
        }
        [Serializable] sealed class IdentitySet { public ObjectIdentity[] rows; }
        static bool SameObjects(ObjectIdentity[] a, ObjectIdentity[] b) { return JsonUtility.ToJson(new IdentitySet { rows = a }) == JsonUtility.ToJson(new IdentitySet { rows = b }); }
        static ObjectIdentity[] Objects(string path)
        {
            return AssetDatabase.LoadAllAssetsAtPath(path).Where(x => x != null).Select(x => {
                string guid; long id; Require(AssetDatabase.TryGetGUIDAndLocalFileIdentifier(x, out guid, out id), "Missing native subasset identity");
                return new ObjectIdentity { guid = guid, localId = id, type = x.GetType().AssemblyQualifiedName };
            }).OrderBy(x => x.localId).ThenBy(x => x.type, StringComparer.Ordinal).ToArray();
        }
        static void GuardFiles(Request r, string fontSha)
        {
            foreach (var row in r.files)
                Require(Hash(Absolute(r, row.path)) == (row.path == r.fontPath ? fontSha : row.sha256), "Unplanned project change: " + row.path);
            Require(r.helperFiles != null && r.helperFiles.Length == 4, "Helper inventory is missing");
            foreach (var row in r.helperFiles) Require(Hash(Absolute(r, row.path)) == row.sha256, "Native helper changed");
            var allowed = new HashSet<string>(r.files.Concat(r.helperFiles).Select(x => x.path), StringComparer.Ordinal);
            var actual = new HashSet<string>(StringComparer.Ordinal);
            foreach (string root in new[] { "Assets", "Packages", "ProjectSettings" })
            foreach (string file in Directory.GetFiles(Path.Combine(r.projectRoot, root), "*", SearchOption.AllDirectories))
            {
                Require((File.GetAttributes(file) & FileAttributes.ReparsePoint) == 0, "Symbolic project file");
                actual.Add(file.Substring(r.projectRoot.Length + 1).Replace('\\', '/'));
            }
            Require(actual.SetEquals(allowed), "Unplanned native project additions or removals");
        }
        static void CheckPixels(Texture2D atlas, string png, int width, int height)
        {
            var expected = Decode(png);
            try { Require(atlas.width == width && atlas.height == height && expected.width == width && expected.height == height
                && atlas.GetPixels32().SequenceEqual(expected.GetPixels32()), "Native atlas pixels differ from pinned RGBA PNG"); }
            finally { UnityEngine.Object.DestroyImmediate(expected); }
        }
        static string PixelHash(Texture2D image)
        {
            // Pillow hashes top-left RGBA; Unity exposes bottom-left pixels.
            var pixels = image.GetPixels32(); var bytes = new byte[pixels.Length * 4]; int n = 0;
            for (int y = image.height - 1; y >= 0; y--) for (int x = 0; x < image.width; x++)
            { var c = pixels[y * image.width + x]; bytes[n++] = c.r; bytes[n++] = c.g; bytes[n++] = c.b; bytes[n++] = c.a; }
            return Hash(bytes);
        }
        static Texture2D Decode(string path) { var texture = new Texture2D(2, 2, TextureFormat.RGBA32, false, true); Require(ImageConversion.LoadImage(texture, File.ReadAllBytes(path), false), "Pinned PNG cannot be decoded"); return texture; }
        static SerializedProperty Required(SerializedObject value, string name) { var p = value.FindProperty(name); Require(p != null && p.propertyType == SerializedPropertyType.Integer, "Missing integer font field: " + name); return p; }
        static bool PowerOfTwo(int value) { return (value & (value - 1)) == 0; }
        static void Add(StringBuilder text, params float[] values) { foreach (var value in values) text.Append(value.ToString("R", CultureInfo.InvariantCulture)).Append(','); }
        static string Absolute(Request r, string relative)
        {
            Require(!String.IsNullOrEmpty(relative) && !Path.IsPathRooted(relative) && !relative.Contains("\\")
                && relative.Split('/').All(x => x != "" && x != "." && x != ".."), "Unsafe project path");
            string result = Path.GetFullPath(Path.Combine(r.projectRoot, relative));
            Require(result.StartsWith(Path.GetFullPath(r.projectRoot) + Path.DirectorySeparatorChar, StringComparison.Ordinal), "Project path escape");
            return result;
        }
        static string Argument(string[] args, string flag) { int i = Array.IndexOf(args, flag); Require(i >= 0 && i + 1 < args.Length, "Missing argument: " + flag); return args[i + 1]; }
        static string Hash(string path) { using (var stream = File.OpenRead(path)) using (var sha = SHA256.Create()) return Hex(sha.ComputeHash(stream)); }
        static string Hash(byte[] bytes) { using (var sha = SHA256.Create()) return Hex(sha.ComputeHash(bytes)); }
        static string Hex(byte[] bytes) { return String.Concat(bytes.Select(x => x.ToString("x2"))); }
        static void WriteNew(string path, string value) { WriteNewBytes(path, Encoding.UTF8.GetBytes(value + "\n")); }
        static void WriteNewBytes(string path, byte[] bytes) { using (var stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write)) stream.Write(bytes, 0, bytes.Length); }
        static void Require(bool condition, string message) { if (!condition) throw new InvalidOperationException(message); }
    }
}
#endif
