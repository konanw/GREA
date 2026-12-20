using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using Game.Presentation;
using TMPro;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.Events;
using UnityEditor.SceneManagement;
using UnityEditor.U2D;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.TextCore;
using UnityEngine.TextCore.LowLevel;
using UnityEngine.U2D;
using UnityEngine.UI;
using Object = UnityEngine.Object;

namespace Grea
{
    /// <summary>Builds the Prefabs, fonts, atlases and animations listed in interface-plan.json. All values were worked out before;
    /// this script only creates what the plan says. It is not needed afterwards and can be deleted with its folder.</summary>
    public static class InterfaceImporter
    {
        const string PlanPath = "Assets/Game/Editor/Conversion/interface-plan.json";
        const string Readback = "Analysis/Readback/interface-import.json";
        const string Verification = "Analysis/Readback/interface-verification.json";
        const string TmpSettings = "Assets/TextMesh Pro/Resources/TMP Settings.asset";
        const float Hold = 1e29f;

        // The plan ------------------------------------------------------------------------------------------------------

        [Serializable] sealed class Plan { public Prefab[] prefabs; public SpriteRow[] sprites; public AtlasRow[] atlases; public FrameClip[] clips; public FontRow[] fonts; public PictureFont[] pictureFonts; public StyleRow[] materials; public string gray; }
        [Serializable] sealed class SpriteRow { public string path; }
        [Serializable] sealed class AtlasRow { public string path, folder; }
        [Serializable] sealed class Frame { public float time; public string sprite; }
        [Serializable] sealed class FrameClip { public string path, controller; public float length; public Frame[] frames; }
        [Serializable] sealed class FontRow { public string key, path, source, characters; public string[] families; }
        [Serializable] sealed class GlyphRow { public int @char; public int[] rect; public float left, up, advance; }
        [Serializable] sealed class PictureFont { public string key, path, texture, blank; public float size, ascent; public GlyphRow[] glyphs; }
        [Serializable] sealed class StyleRow { public string path, font, outlineColor, shadowColor; public float outline; public float[] shadow; }
        [Serializable] sealed class Place { public float[] anchorMin, anchorMax, pivot, position, size; }
        [Serializable] sealed class Target { public int node = -1; public int[] way; }
        [Serializable] sealed class ImageRow { public string sprite, color, type; public bool aspect, visible, touch; public float[] fill; }
        [Serializable] sealed class ShapeRow { public string kind, color, lineColor, fillColor; public float line, startAngle; public float[] corners, points, distances; public int sides; public bool touch; }
        [Serializable] sealed class TextRow { public string text, font, color, align, valign, auto, material; public bool rich, wrap, cut, bold, italic, underline, strike; public float size, letterGap, lineGap, widest; }
        [Serializable] sealed class ClipRow { public float[] padding; public int[] softness; }
        [Serializable] sealed class GroupRow { public float alpha; public bool touchable; }
        [Serializable] sealed class SlotRow { public string fit; public float ratio; public bool shrink; }
        [Serializable] sealed class GrayRow { public bool on; }
        [Serializable] sealed class FlowRow { public bool vertical; public float gap, across; }
        [Serializable] sealed class ScrollRow { public int viewport, content; public bool horizontal, vertical, elastic, inertia, drag; }
        [Serializable] sealed class RowsRow { public string layout; public float[] gap, cell, align; public int columns, lines, along; public bool stretch; }
        [Serializable] sealed class ItemsRow { public int content; public string prefab; }
        [Serializable] sealed class InputRow { public int area, text, placeholder, limit; public bool password, multiline; }
        [Serializable] sealed class ButtonRow { public string mode, sound; public int group; public int[] pages, dark; public float scale, darkness, volume; public Target title, icon; }
        [Serializable] sealed class BarRow { public int fill, handle; public bool vertical, reverse, whole, interactive; public Target title; public string style; public float[] numbers; }
        [Serializable]
        sealed class Node
        {
            public string name, prefab, controller, mask;
            public int parent;
            public bool active, hit, single;
            public bool[] ownSize;
            public float rotation;
            public float[] scale;
            public Place rect;
            public ImageRow[] image;
            public ShapeRow[] shape;
            public TextRow[] text;
            public ClipRow[] clip;
            public GroupRow[] canvasGroup;
            public SlotRow[] slot;
            public GrayRow[] gray;
            public FlowRow[] flow;
            public ScrollRow[] scroll;
            public RowsRow[] rows;
            public ItemsRow[] items;
            public InputRow[] input;
            public ButtonRow[] button;
            public BarRow[] bar;
        }
        [Serializable] sealed class StateGroup { public string name; public string[] pages; public int page; }
        [Serializable] sealed class Rule { public int node, first, second; public bool[] firstPages, secondPages; public bool any, shown; }
        [Serializable] sealed class ValueRow { public int node, group; public int[] way; public string kind; public float[] numbers; public string[] texts, sprites, colors; }
        [Serializable] sealed class CurveRow { public int node, part; public int[] way; public string property; public float[] keys; }
        [Serializable] sealed class EventRow { public float time, number; public string function, asset, text; public int node = -1; }
        [Serializable] sealed class MotionRow { public string name, clip; public float length, delay; public bool loop, auto; public int times; public CurveRow[] curves; public EventRow[] events; }
        [Serializable] sealed class PageMotionRow { public int group, times; public int[] before, after; public string motion; public float delay; public bool stop; }
        [Serializable] sealed class PageLinkRow { public int group, node, other; public int[] before, after, pages; }
        [Serializable] sealed class ToggleRow { public int node, group, page; }
        [Serializable] sealed class FollowerRow { public int source, target, axis; public float low, high; public bool whole; }
        [Serializable] sealed class ChangeRow { public int node, number, value; public int[] way; public string kind, text, sprite, color, sound; public bool rich; public float amount; public float[] numbers; }
        [Serializable]
        sealed class Prefab
        {
            public string path, name;
            public Node[] nodes;
            public StateGroup[] groups;
            public Rule[] rules;
            public ValueRow[] values;
            public MotionRow[] motions;
            public PageMotionRow[] pageMotions;
            public PageLinkRow[] pageLinks;
            public ToggleRow[] toggles;
            public FollowerRow[] followers;
            public ChangeRow[] changes;
        }

        [Serializable] sealed class Problem { public string asset, message; }
        [Serializable] sealed class Result { public string status; public string unity; public int prefabs, nodes, sprites, animations, missingScripts, missingReferences; public List<Problem> problems = new(); }

        // Running -------------------------------------------------------------------------------------------------------

        static bool batch;

        [MenuItem("Tools/Convert/Import interface")]
        public static void Import() => Begin();

        /// <summary>For the command line. The Editor closes by itself; do not pass -quit.</summary>
        public static void ImportBatch()
        {
            batch = true;
            Begin();
        }

        static void Begin()
        {
            if (File.Exists(TmpSettings))
            {
                Guarded(Run, Readback);
                return;
            }
            AssetDatabase.importPackageCompleted += _ => EditorApplication.delayCall += () => Guarded(Run, Readback);
            AssetDatabase.importPackageFailed += (_, message) => Finish(new Result { status = "failed", problems = { new Problem { asset = TmpSettings, message = message } } }, Readback);
            AssetDatabase.ImportPackage(Path.Combine(EditorApplication.applicationContentsPath, "Resources/PackageManager/BuiltInPackages/com.unity.ugui/Package Resources/TMP Essential Resources.unitypackage"), false);
        }

        static void Guarded(Func<Result> work, string path)
        {
            Result result;
            var problems = new List<Problem>();
            Application.LogCallback listen = (message, _, type) =>
            {
                if (type is LogType.Error or LogType.Exception or LogType.Assert && problems.Count < 200) problems.Add(new Problem { message = message });
            };
            Application.logMessageReceived += listen;
            try { result = work(); }
            catch (Exception error)
            {
                Debug.LogException(error);
                result = new Result { status = "failed" };
            }
            Application.logMessageReceived -= listen;
            result.problems.AddRange(problems);
            if (result.status != "failed") result.status = result.problems.Count == 0 && result.missingScripts + result.missingReferences == 0 ? "completed" : "completed_with_problems";
            Finish(result, path);
        }

        static void Finish(Result result, string path)
        {
            result.unity = Application.unityVersion;
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllText(path, JsonUtility.ToJson(result, true).Replace("\r\n", "\n") + "\n");
            if (batch) EditorApplication.Exit(result.status == "failed" ? 1 : 0);
        }

        static Plan Read()
        {
            var plan = JsonUtility.FromJson<Plan>(File.ReadAllText(PlanPath));
            Complete(plan);
            return plan;
        }

        /// <summary>The plan leaves out what a node does not have; turns those gaps into empty lists and texts.</summary>
        static void Complete(object value)
        {
            foreach (var field in value.GetType().GetFields())
            {
                var type = field.FieldType;
                var content = field.GetValue(value);
                if (content == null && type.IsArray) field.SetValue(value, Array.CreateInstance(type.GetElementType()!, 0));
                else if (content == null && type == typeof(string)) field.SetValue(value, "");
                else if (content is Array rows && type.GetElementType()!.IsNested)
                    foreach (var row in rows) Complete(row);
                else if (content != null && type.IsNested && type.IsClass) Complete(content);
            }
        }

        static Result Run()
        {
            var plan = Read();
            if (plan.prefabs.Any(prefab => File.Exists(prefab.path))) throw new InvalidOperationException("Some of these Prefabs exist already. Import into a new project, or delete them first.");
            new Importer(plan).Run();
            return new Result { prefabs = plan.prefabs.Length, nodes = plan.prefabs.Sum(prefab => prefab.nodes.Length), sprites = plan.sprites.Length, animations = plan.prefabs.Sum(prefab => prefab.motions.Length) + plan.clips.Length };
        }

        /// <summary>Opens every asset of the plan again and looks for scripts and references that were lost.</summary>
        public static void VerifyBatch()
        {
            batch = true;
            Guarded(Verify, Verification);
        }

        static Result Verify()
        {
            var plan = Read();
            var result = new Result { sprites = plan.sprites.Length };
            void Missing(string asset, string message) => result.problems.Add(new Problem { asset = asset, message = message });
            foreach (var sprite in plan.sprites)
                if (!AssetDatabase.LoadAssetAtPath<Sprite>(sprite.path)) Missing(sprite.path, "Sprite is missing");
            foreach (var clip in plan.clips.Select(clip => clip.path).Concat(plan.prefabs.SelectMany(prefab => prefab.motions.Select(motion => motion.clip))))
            {
                var loaded = AssetDatabase.LoadAssetAtPath<AnimationClip>(clip);
                if (!loaded || loaded.empty && AnimationUtility.GetAnimationEvents(loaded).Length == 0 && AnimationUtility.GetObjectReferenceCurveBindings(loaded).Length == 0) Missing(clip, "Animation is missing or empty");
                else result.animations++;
            }
            foreach (var row in plan.prefabs)
            {
                var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(row.path);
                if (!prefab)
                {
                    Missing(row.path, "Prefab is missing");
                    continue;
                }
                result.prefabs++;
                foreach (var part in prefab.GetComponentsInChildren<Transform>(true))
                {
                    result.nodes++;
                    var lost = GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(part.gameObject);
                    if (lost > 0) Missing(row.path, $"{part.name}: {lost} scripts are missing");
                    result.missingScripts += lost;
                    foreach (var component in part.GetComponents<Component>())
                    {
                        if (!component) continue;
                        var property = new SerializedObject(component).GetIterator();
                        while (property.NextVisible(true))
                        {
                            if (property.propertyType != SerializedPropertyType.ObjectReference || property.objectReferenceValue || property.objectReferenceEntityIdValue == EntityId.None) continue;
                            result.missingReferences++;
                            Missing(row.path, $"{part.name}/{component.GetType().Name}.{property.propertyPath} points to nothing");
                        }
                    }
                }
            }
            return result;
        }

        // Building ------------------------------------------------------------------------------------------------------

        sealed class Importer
        {
            readonly Plan plan;
            readonly Dictionary<string, TMP_FontAsset> fonts = new();
            readonly Dictionary<string, Sprite> sprites = new();
            readonly Dictionary<string, Material> materials = new();
            RectTransform stage;

            public Importer(Plan plan) => this.plan = plan;

            public void Run()
            {
                foreach (var folder in plan.prefabs.Select(prefab => prefab.path).Concat(plan.atlases.Select(atlas => atlas.path)).Concat(plan.fonts.Select(font => font.path)).Concat(plan.pictureFonts.Select(font => font.path))
                             .Concat(plan.materials.Select(material => material.path)).Concat(plan.clips.Select(clip => clip.path)).Concat(plan.prefabs.SelectMany(prefab => prefab.motions.Select(motion => motion.clip)))
                             .Select(Path.GetDirectoryName).Distinct())
                    Directory.CreateDirectory(folder);
                AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
                foreach (var font in plan.fonts) fonts[font.key] = TypeFont(font);
                foreach (var font in plan.pictureFonts) fonts[font.key] = Pictures(font);
                if (plan.gray.Length > 0)
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(plan.gray)!);
                    AssetDatabase.CreateAsset(Gray = new Material(Shader.Find("Game/UI/Grayscale")), plan.gray);
                }
                foreach (var style in plan.materials) materials[style.path] = Style(style);
                foreach (var clip in plan.clips) Frames(clip);
                EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
                var canvas = new GameObject("Stage", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
                canvas.GetComponent<Canvas>().renderMode = RenderMode.WorldSpace;
                stage = (RectTransform)canvas.transform;
                stage.sizeDelta = new Vector2(2000, 2000);
                for (var index = 0; index < plan.prefabs.Length; index++)
                {
                    if (index % 50 == 0) Debug.Log($"Prefab {index + 1} of {plan.prefabs.Length}");
                    try { new Build(this, plan.prefabs[index]).Run(); }
                    catch (Exception error) { throw new InvalidOperationException("Cannot build " + plan.prefabs[index].path, error); }
                }
                EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
                foreach (var atlas in plan.atlases) Atlas(atlas);
                AssetDatabase.SaveAssets();
            }

            public RectTransform Stage => stage;
            public TMP_FontAsset Font(string key) => fonts.TryGetValue(key, out var font) && font ? font : fonts["default"];
            public Material Material(string path) => materials[path];
            public Material Gray { get; private set; }

            public Sprite Sprite(string path)
            {
                if (string.IsNullOrEmpty(path)) return null;
                if (!sprites.TryGetValue(path, out var sprite))
                {
                    sprite = AssetDatabase.LoadAssetAtPath<Sprite>(path);
                    if (!sprite) Debug.LogError("Sprite was not imported: " + path);
                    sprites[path] = sprite;
                }
                return sprite;
            }

            static TMP_FontAsset TypeFont(FontRow row)
            {
                TMP_FontAsset font = null;
                if (!string.IsNullOrEmpty(row.source))
                    font = TMP_FontAsset.CreateFontAsset(AssetDatabase.LoadAssetAtPath<Font>(row.source), 90, 16, GlyphRenderMode.SDFAA, 2048, 2048);
                else
                {
                    foreach (var family in row.families)
                        foreach (var style in new[] { "Regular", "W3", "Normal", "" })
                            if (!font) font = TMP_FontAsset.CreateFontAsset(family, style, 90);
                }
                if (!font) throw new InvalidOperationException("No usable font for " + row.path + ". Give one with --font.");
                font.name = Path.GetFileNameWithoutExtension(row.path);
                var data = new SerializedObject(font);
                // Wide enough for the outlines of small texts; has to be set before the first character is added.
                data.FindProperty("m_AtlasPadding").intValue = 16;
                data.FindProperty("m_AtlasWidth").intValue = data.FindProperty("m_AtlasHeight").intValue = 2048;
                data.FindProperty("m_IsMultiAtlasTexturesEnabled").boolValue = true;
                data.ApplyModifiedPropertiesWithoutUndo();
                font.material.SetFloat(ShaderUtilities.ID_GradientScale, 17);
                font.material.SetFloat(ShaderUtilities.ID_TextureWidth, 2048);
                font.material.SetFloat(ShaderUtilities.ID_TextureHeight, 2048);
                var face = font.faceInfo;
                // The source's line: as high above the baseline as the font size, a quarter of it below.
                face.ascentLine = face.pointSize;
                face.descentLine = -0.25f * face.pointSize;
                face.lineHeight = 1.25f * face.pointSize;
                font.faceInfo = face;
                font.boldSpacing = 0;
                font.boldStyle = 0.5f;
                Save(font, row.path);
                if (!string.IsNullOrEmpty(row.characters)) font.TryAddCharacters(row.characters, out _);
                foreach (var texture in font.atlasTextures)
                    if (texture && !AssetDatabase.Contains(texture)) AssetDatabase.AddObjectToAsset(texture, font);
                EditorUtility.SetDirty(font);
                return font;
            }

            static void Save(TMP_FontAsset font, string path)
            {
                AssetDatabase.CreateAsset(font, path);
                font.material.name = font.name + " Material";
                AssetDatabase.AddObjectToAsset(font.material, font);
                foreach (var texture in font.atlasTextures)
                {
                    if (AssetDatabase.Contains(texture)) continue;
                    texture.name = font.name + " Atlas";
                    AssetDatabase.AddObjectToAsset(texture, font);
                }
            }

            static TMP_FontAsset Pictures(PictureFont row)
            {
                var atlas = AssetDatabase.LoadAssetAtPath<Texture2D>(row.texture);
                var font = ScriptableObject.CreateInstance<TMP_FontAsset>();
                font.name = Path.GetFileNameWithoutExtension(row.path);
                var material = new Material(Shader.Find("TextMeshPro/Bitmap Custom Atlas")) { name = font.name + " Material", mainTexture = atlas };
                font.faceInfo = new FaceInfo
                {
                    familyName = font.name, styleName = "Regular", pointSize = row.size, scale = 1, lineHeight = row.ascent, ascentLine = row.ascent, capLine = row.ascent, meanLine = row.ascent / 2, baseline = 0, descentLine = 0
                };
                font.atlasPopulationMode = AtlasPopulationMode.Static;
                var data = new SerializedObject(font);
                data.FindProperty("m_Version").stringValue = "1.1.0";
                data.FindProperty("m_AtlasWidth").intValue = atlas.width;
                data.FindProperty("m_AtlasHeight").intValue = atlas.height;
                data.FindProperty("m_AtlasPadding").intValue = 0;
                data.FindProperty("m_AtlasRenderMode").intValue = (int)GlyphRenderMode.RASTER;
                data.FindProperty("m_Material").objectReferenceValue = material;
                data.ApplyModifiedPropertiesWithoutUndo();
                font.atlasTextures = new[] { atlas };
                font.material = material;
                uint number = 1;
                foreach (var glyph in row.glyphs)
                {
                    var made = new Glyph(number++, new GlyphMetrics(glyph.rect[2], glyph.rect[3], glyph.left, glyph.up, glyph.advance), new GlyphRect(glyph.rect[0], glyph.rect[1], glyph.rect[2], glyph.rect[3]), 1, 0);
                    font.glyphTable.Add(made);
                    font.characterTable.Add(new TMP_Character((uint)glyph.@char, font, made));
                }
                if (row.glyphs.All(glyph => glyph.@char != ' '))
                {
                    var space = new Glyph(number, new GlyphMetrics(0, 0, 0, 0, Mathf.Round(row.size / 2)), new GlyphRect(0, 0, 0, 0), 1, 0);
                    font.glyphTable.Add(space);
                    font.characterTable.Add(new TMP_Character(' ', font, space));
                }
                foreach (var character in row.blank)
                {
                    var nothing = new Glyph(++number, new GlyphMetrics(0, 0, 0, 0, 0), new GlyphRect(0, 0, 0, 0), 1, 0);
                    font.glyphTable.Add(nothing);
                    font.characterTable.Add(new TMP_Character(character, font, nothing));
                }
                AssetDatabase.CreateAsset(font, row.path);
                AssetDatabase.AddObjectToAsset(material, font);
                font.ReadFontAssetDefinition();
                EditorUtility.SetDirty(font);
                return font;
            }

            Material Style(StyleRow row)
            {
                var font = Font(row.font);
                var material = new Material(font.material) { name = Path.GetFileNameWithoutExtension(row.path) };
                // The field runs from 0 to 1 over twice the GradientScale, in pixels of the sampled size.
                var unit = font.faceInfo.pointSize / material.GetFloat(ShaderUtilities.ID_GradientScale) / 2;
                if (row.outline > 0)
                {
                    material.EnableKeyword(ShaderUtilities.Keyword_Outline);
                    material.SetColor(ShaderUtilities.ID_OutlineColor, Tint(row.outlineColor));
                    var width = Mathf.Min(1, row.outline * unit);
                    // The border grows on both sides of the edge; moving the edge out by the same amount keeps the letter as it is.
                    material.SetFloat(ShaderUtilities.ID_OutlineWidth, width);
                    material.SetFloat(ShaderUtilities.ID_FaceDilate, width);
                }
                if (row.shadow[0] != 0 || row.shadow[1] != 0)
                {
                    material.EnableKeyword(ShaderUtilities.Keyword_Underlay);
                    material.SetColor(ShaderUtilities.ID_UnderlayColor, Tint(row.shadowColor));
                    material.SetFloat(ShaderUtilities.ID_UnderlayOffsetX, Mathf.Clamp(row.shadow[0] * unit, -1, 1));
                    material.SetFloat(ShaderUtilities.ID_UnderlayOffsetY, Mathf.Clamp(-row.shadow[1] * unit, -1, 1));
                }
                AssetDatabase.CreateAsset(material, row.path);
                return material;
            }

            void Frames(FrameClip row)
            {
                var clip = new AnimationClip { frameRate = 60 };
                var keys = row.frames.Where(frame => !string.IsNullOrEmpty(frame.sprite)).Select(frame => new ObjectReferenceKeyframe { time = frame.time, value = Sprite(frame.sprite) }).ToList();
                // A clip of pictures ends one frame after its last key.
                keys.Add(new ObjectReferenceKeyframe { time = Mathf.Max(keys[^1].time + 0.001f, row.length - 1f / 60), value = keys[^1].value });
                AnimationUtility.SetObjectReferenceCurve(clip, EditorCurveBinding.PPtrCurve("", typeof(Image), "m_Sprite"), keys.ToArray());
                var settings = AnimationUtility.GetAnimationClipSettings(clip);
                settings.loopTime = true;
                AnimationUtility.SetAnimationClipSettings(clip, settings);
                AssetDatabase.CreateAsset(clip, row.path);
                AnimatorController.CreateAnimatorControllerAtPathWithClip(row.controller, clip);
            }

            static void Atlas(AtlasRow row)
            {
                var atlas = new SpriteAtlasAsset();
                atlas.Add(new[] { AssetDatabase.LoadAssetAtPath<Object>(row.folder) });
                SpriteAtlasAsset.Save(atlas, row.path);
                AssetDatabase.ImportAsset(row.path, ImportAssetOptions.ForceSynchronousImport);
                if (AssetImporter.GetAtPath(row.path) is not SpriteAtlasImporter importer) return;
                // Whole rectangles, unturned: sliced pictures and pictures used by a mask need them.
                var packing = importer.packingSettings;
                packing.enableRotation = packing.enableTightPacking = false;
                packing.padding = 4;
                importer.packingSettings = packing;
                // As sharp as the source. Choose compression per platform when the size matters.
                var settings = importer.GetPlatformSettings("DefaultTexturePlatform");
                settings.textureCompression = TextureImporterCompression.Uncompressed;
                importer.SetPlatformSettings(settings);
                importer.SaveAndReimport();
            }
        }

        /// <summary>One Prefab.</summary>
        sealed class Build
        {
            readonly Importer assets;
            readonly Prefab plan;
            readonly RectTransform[] nodes;
            readonly HashSet<GameObject> touched = new();

            public Build(Importer assets, Prefab plan)
            {
                this.assets = assets;
                this.plan = plan;
                nodes = new RectTransform[plan.nodes.Length];
            }

            public void Run()
            {
                for (var index = 0; index < nodes.Length; index++) Make(index);
                for (var index = 0; index < nodes.Length; index++) Connect(index);
                var states = States();
                Motions();
                States(states);
                foreach (var row in plan.toggles)
                    Fill(Need<PageToggle>(nodes[row.node]), ("states", states), ("group", row.group), ("page", row.page), ("radio", IsRadio(nodes[row.node])));
                Followers();
                if (states) states.ApplyAll();
                foreach (var row in plan.changes) Apply(row);
                foreach (var look in nodes[0].GetComponentsInChildren<ButtonStates>(true)) if (look.TryGetComponent(out Toggle _) || look.Dimmed) Refreshed(look, look.Refresh);
                foreach (var effect in plan.nodes.Select((row, index) => (row, index)).Where(entry => entry.row.gray.Length > 0).Select(entry => nodes[entry.index].GetComponent<GrayEffect>()))
                {
                    if (effect.Gray) effect.Apply();
                    foreach (Transform part in effect.GetComponentsInChildren<Transform>(true)) Touch(part);
                }
                foreach (var row in plan.toggles) Refreshed(nodes[row.node].GetComponent<PageToggle>(), nodes[row.node].GetComponent<PageToggle>().Refresh);
                foreach (var label in nodes[0].GetComponentsInChildren<ValueLabel>(true)) Refreshed(label, label.Refresh);
                for (var index = 1; index < nodes.Length; index++)
                    if (!plan.nodes[index].active && plan.rules.All(rule => rule.node != index)) nodes[index].gameObject.SetActive(false);
                Arrange();
                foreach (var instance in plan.nodes.Select((node, index) => (node, index)).Where(entry => !string.IsNullOrEmpty(entry.node.prefab)).Select(entry => nodes[entry.index].gameObject))
                    Record(instance, touched.Contains(instance));
                PrefabUtility.SaveAsPrefabAsset(nodes[0].gameObject, plan.path, out var saved);
                if (!saved) throw new InvalidOperationException("Prefab was not saved");
                Object.DestroyImmediate(nodes[0].gameObject);
            }

            static bool IsRadio(Component node) =>
                node.TryGetComponent(out ButtonStates look) && (bool)typeof(ButtonStates).GetField("radio", BindingFlags.NonPublic | BindingFlags.Instance)!.GetValue(look);

            static void Record(GameObject instance, bool everything)
            {
                if (!everything)
                {
                    PrefabUtility.RecordPrefabInstancePropertyModifications(instance);
                    foreach (var component in instance.GetComponents<Component>()) PrefabUtility.RecordPrefabInstancePropertyModifications(component);
                    return;
                }
                foreach (var part in instance.GetComponentsInChildren<Transform>(true))
                {
                    PrefabUtility.RecordPrefabInstancePropertyModifications(part.gameObject);
                    foreach (var component in part.GetComponents<Component>())
                        if (component) PrefabUtility.RecordPrefabInstancePropertyModifications(component);
                }
            }

            void Refreshed(Component component, Action refresh)
            {
                if (component.TryGetComponent(out Selectable control) && control.enabled) refresh();
                Touch(component.transform);
            }

            void Touch(Transform part)
            {
                for (; part && part != nodes[0].parent; part = part.parent)
                    if (Array.IndexOf(nodes, part as RectTransform) is var index && index >= 0 && !string.IsNullOrEmpty(plan.nodes[index].prefab)) touched.Add(part.gameObject);
            }

            static T Need<T>(Component node) where T : Component => node.TryGetComponent(out T found) ? found : node.gameObject.AddComponent<T>();

            // Nodes -----------------------------------------------------------------------------------------------------

            void Make(int index)
            {
                var row = plan.nodes[index];
                var parent = index == 0 ? assets.Stage : nodes[row.parent];
                GameObject made;
                if (string.IsNullOrEmpty(row.prefab))
                {
                    made = new GameObject(row.name, typeof(RectTransform)) { layer = 5 };
                    made.transform.SetParent(parent, false);
                }
                else
                {
                    var source = AssetDatabase.LoadAssetAtPath<GameObject>(row.prefab);
                    if (!source) throw new InvalidOperationException("Nested Prefab is missing: " + row.prefab);
                    made = (GameObject)PrefabUtility.InstantiatePrefab(source, parent);
                    made.name = row.name;
                }
                var rect = nodes[index] = (RectTransform)made.transform;
                rect.pivot = Pair(row.rect.pivot);
                rect.anchorMin = Pair(row.rect.anchorMin);
                rect.anchorMax = Pair(row.rect.anchorMax);
                var size = Pair(row.rect.size);
                // A view that takes the size of its text was measured when its own Prefab was made.
                for (var axis = 0; axis < 2; axis++)
                    if (row.ownSize.Length > 0 && row.ownSize[axis] && row.rect.anchorMin[axis] == row.rect.anchorMax[axis]) size[axis] = rect.sizeDelta[axis];
                rect.sizeDelta = size;
                rect.anchoredPosition = Pair(row.rect.position);
                rect.localScale = new Vector3(row.scale[0], row.scale[1], 1);
                if (row.rotation != 0) rect.localEulerAngles = new Vector3(0, 0, row.rotation);
                if (row.canvasGroup.Length > 0)
                {
                    var group = Need<CanvasGroup>(rect);
                    group.alpha = row.canvasGroup[0].alpha;
                    group.blocksRaycasts = row.canvasGroup[0].touchable;
                }
                if (row.image.Length > 0) Picture(rect, row.image[0]);
                if (row.shape.Length > 0) Shape(rect, row.shape[0], row.rect);
                if (row.text.Length > 0) Text(rect, row.text[0]);
                if (row.hit && !rect.GetComponent<Graphic>()) rect.gameObject.AddComponent<HitArea>();
                if (!string.IsNullOrEmpty(row.controller))
                    rect.gameObject.AddComponent<Animator>().runtimeAnimatorController = AssetDatabase.LoadAssetAtPath<RuntimeAnimatorController>(row.controller);
                if (row.slot.Length > 0 && !row.slot[0].shrink && row.slot[0].fit is "scale-no-border" or "scale-match-width" or "scale-match-height")
                {
                    var fitter = rect.gameObject.AddComponent<AspectRatioFitter>();
                    fitter.aspectRatio = row.slot[0].ratio;
                    fitter.aspectMode = row.slot[0].fit switch { "scale-no-border" => AspectRatioFitter.AspectMode.EnvelopeParent, "scale-match-width" => AspectRatioFitter.AspectMode.WidthControlsHeight, _ => AspectRatioFitter.AspectMode.HeightControlsWidth };
                }
                if (row.slot.Length > 0) Fill(rect.gameObject.AddComponent<IconSlot>(), 
                    ("fit", row.slot[0].fit switch { "none" => IconSlot.Fit.OwnSize, "scale" => IconSlot.Fit.Inside, "scale-no-border" => IconSlot.Fit.Cover, "scale-match-width" => IconSlot.Fit.MatchWidth, "scale-match-height" => IconSlot.Fit.MatchHeight, _ => IconSlot.Fit.Fill }),
                    ("shrinkOnly", row.slot[0].shrink));
                if (row.gray.Length > 0) Fill(rect.gameObject.AddComponent<GrayEffect>(), ("material", assets.Gray), ("gray", row.gray[0].on));
                if (row.clip.Length > 0)
                {
                    var window = rect.gameObject.AddComponent<RectMask2D>();
                    window.padding = new Vector4(row.clip[0].padding[0], row.clip[0].padding[1], row.clip[0].padding[2], row.clip[0].padding[3]);
                    window.softness = new Vector2Int(row.clip[0].softness[0], row.clip[0].softness[1]);
                }
                switch (row.mask)
                {
                    case "shape":
                        if (rect.TryGetComponent(out Graphic shape)) shape.gameObject.AddComponent<Mask>().showMaskGraphic = false;
                        break;
                    case "frame":
                        rect.gameObject.AddComponent<Image>().raycastTarget = false;
                        rect.gameObject.AddComponent<Mask>().showMaskGraphic = false;
                        break;
                    case "hole":
                        if (rect.TryGetComponent(out Graphic hole))
                        {
                            hole.raycastTarget = false;
                            hole.gameObject.AddComponent<MaskHole>();
                        }
                        break;
                }
                if (row.flow.Length > 0) Flow(rect, row.flow[0]);
                if (row.rows.Length > 0) Rows(rect, row.rows[0]);
                if (row.single) rect.gameObject.AddComponent<ToggleGroup>().allowSwitchOff = true;
            }

            void Picture(RectTransform rect, ImageRow row)
            {
                var image = rect.gameObject.AddComponent<Image>();
                image.sprite = assets.Sprite(row.sprite);
                image.color = Tint(row.color);
                image.raycastTarget = row.touch;
                image.preserveAspect = row.aspect;
                image.enabled = row.visible;
                image.type = row.type switch { "sliced" => Image.Type.Sliced, "tiled" => Image.Type.Tiled, "filled" => Image.Type.Filled, _ => Image.Type.Simple };
                if (image.type != Image.Type.Filled) return;
                image.fillMethod = (Image.FillMethod)(int)row.fill[0];
                image.fillOrigin = (int)row.fill[1];
                image.fillClockwise = row.fill[2] > 0;
                image.fillAmount = row.fill[3];
            }

            static void Shape(RectTransform rect, ShapeRow row, Place place)
            {
                var shape = rect.gameObject.AddComponent<ShapeGraphic>();
                shape.raycastTarget = row.touch;
                var points = new Vector2[row.points.Length / 2];
                for (var index = 0; index < points.Length; index++) points[index] = new Vector2(row.points[index * 2], row.points[index * 2 + 1]);
                Fill(shape, ("kind", row.kind switch { "ellipse" => ShapeGraphic.Kind.Ellipse, "polygon" => ShapeGraphic.Kind.Polygon, "regular-polygon" => ShapeGraphic.Kind.RegularPolygon, _ => ShapeGraphic.Kind.Rectangle }),
                    ("lineWidth", row.line), ("lineColor", Tint(row.lineColor)), ("fillColor", Tint(row.fillColor)), ("corners", new Vector4(row.corners[0], row.corners[1], row.corners[2], row.corners[3])),
                    ("points", points), ("sides", Mathf.Max(3, row.sides)), ("startAngle", row.startAngle), ("distances", row.distances), ("drawnSize", rect.rect.size));
                shape.color = Tint(row.color);
            }

            void Text(RectTransform rect, TextRow row)
            {
                var text = rect.gameObject.AddComponent<TextMeshProUGUI>();
                text.font = assets.Font(row.font);
                if (!string.IsNullOrEmpty(row.material)) text.fontSharedMaterial = assets.Material(row.material);
                text.richText = row.rich;
                text.text = row.text;
                text.fontSize = row.size;
                text.color = Tint(row.color);
                text.raycastTarget = false;
                text.margin = new Vector4(2, 2, 2, 2);
                text.textWrappingMode = row.wrap ? TextWrappingModes.Normal : TextWrappingModes.NoWrap;
                text.horizontalAlignment = row.align switch { "center" => HorizontalAlignmentOptions.Center, "right" => HorizontalAlignmentOptions.Right, _ => HorizontalAlignmentOptions.Left };
                text.verticalAlignment = row.valign switch { "middle" => VerticalAlignmentOptions.Middle, "bottom" => VerticalAlignmentOptions.Bottom, _ => VerticalAlignmentOptions.Top };
                text.overflowMode = row.auto == "ellipsis" ? TextOverflowModes.Ellipsis : row.cut ? TextOverflowModes.Truncate : TextOverflowModes.Overflow;
                text.fontStyle = (row.bold ? FontStyles.Bold : 0) | (row.italic ? FontStyles.Italic : 0) | (row.underline ? FontStyles.Underline : 0) | (row.strike ? FontStyles.Strikethrough : 0);
                // TMP counts spacing in hundredths of the font size.
                text.characterSpacing = row.letterGap * 100 / row.size;
                text.lineSpacing = row.lineGap * 100 / row.size;
                if (row.auto == "shrink")
                {
                    text.enableAutoSizing = true;
                    text.fontSizeMin = 1;
                    text.fontSizeMax = row.size;
                }
                if (row.auto is not ("both" or "height")) return;
                var fitter = rect.gameObject.AddComponent<ContentSizeFitter>();
                fitter.verticalFit = ContentSizeFitter.FitMode.PreferredSize;
                if (row.auto != "both") return;
                fitter.horizontalFit = ContentSizeFitter.FitMode.PreferredSize;
                if (row.widest <= 0) return;
                text.textWrappingMode = TextWrappingModes.NoWrap;
                if (text.GetPreferredValues(row.text).x <= row.widest) return;
                text.textWrappingMode = TextWrappingModes.Normal;
                rect.gameObject.AddComponent<LayoutElement>().preferredWidth = row.widest;
            }

            static void Flow(RectTransform rect, FlowRow row)
            {
                var layout = rect.gameObject.AddComponent(row.vertical ? typeof(VerticalLayoutGroup) : typeof(HorizontalLayoutGroup)) as HorizontalOrVerticalLayoutGroup;
                layout!.spacing = row.gap;
                layout.childControlWidth = layout.childControlHeight = layout.childForceExpandWidth = layout.childForceExpandHeight = false;
                var part = Mathf.RoundToInt(row.across * 2);
                layout.childAlignment = row.vertical ? (TextAnchor)part : (TextAnchor)(part * 3);
                var fitter = rect.gameObject.AddComponent<ContentSizeFitter>();
                if (row.vertical) fitter.verticalFit = ContentSizeFitter.FitMode.PreferredSize;
                else fitter.horizontalFit = ContentSizeFitter.FitMode.PreferredSize;
            }

            static void Rows(RectTransform rect, RowsRow row)
            {
                var corner = (TextAnchor)(Mathf.RoundToInt(row.align[0] * 2) + 3 * Mathf.RoundToInt(row.align[1] * 2));
                if (row.layout is "single-column" or "single-row")
                {
                    var column = row.layout == "single-column";
                    var line = rect.gameObject.AddComponent(column ? typeof(VerticalLayoutGroup) : typeof(HorizontalLayoutGroup)) as HorizontalOrVerticalLayoutGroup;
                    line!.spacing = row.gap[column ? 1 : 0];
                    line.childAlignment = corner;
                    line.childControlWidth = line.childForceExpandWidth = column && row.stretch;
                    line.childControlHeight = line.childForceExpandHeight = !column && row.stretch;
                }
                else
                {
                    var grid = rect.gameObject.AddComponent<GridLayoutGroup>();
                    grid.cellSize = new Vector2(row.cell[0], row.cell[1]);
                    grid.spacing = Pair(row.gap);
                    grid.childAlignment = corner;
                    grid.startAxis = row.layout == "flow-vertical" ? GridLayoutGroup.Axis.Vertical : GridLayoutGroup.Axis.Horizontal;
                    var count = row.layout == "flow-vertical" ? row.lines : row.columns;
                    if (count > 0)
                    {
                        grid.constraint = row.layout == "flow-vertical" ? GridLayoutGroup.Constraint.FixedRowCount : GridLayoutGroup.Constraint.FixedColumnCount;
                        grid.constraintCount = count;
                    }
                }
                var fitter = rect.gameObject.AddComponent<ContentSizeFitter>();
                if (row.along == 0) fitter.horizontalFit = ContentSizeFitter.FitMode.PreferredSize;
                else fitter.verticalFit = ContentSizeFitter.FitMode.PreferredSize;
            }

            // Controls --------------------------------------------------------------------------------------------------

            void Connect(int index)
            {
                var row = plan.nodes[index];
                var node = nodes[index];
                if (row.scroll.Length > 0)
                {
                    var scroll = node.gameObject.AddComponent<ScrollRect>();
                    scroll.viewport = nodes[row.scroll[0].viewport];
                    scroll.content = nodes[row.scroll[0].content];
                    scroll.horizontal = row.scroll[0].horizontal;
                    scroll.vertical = row.scroll[0].vertical;
                    scroll.inertia = row.scroll[0].inertia;
                    scroll.movementType = row.scroll[0].elastic ? ScrollRect.MovementType.Elastic : ScrollRect.MovementType.Clamped;
                    scroll.scrollSensitivity = 25;
                    scroll.enabled = row.scroll[0].drag;
                }
                if (row.items.Length > 0)
                    Fill(node.gameObject.AddComponent<ItemList>(), ("content", nodes[row.items[0].content]), ("itemPrefab", AssetDatabase.LoadAssetAtPath<GameObject>(row.items[0].prefab)));
                if (row.input.Length > 0) Input(node, row.input[0]);
                if (row.bar.Length > 0) Bar(node, row.bar[0]);
                if (row.single)
                    foreach (Transform child in node)
                        if (child.TryGetComponent(out Toggle toggle)) toggle.group = node.GetComponent<ToggleGroup>();
            }

            void Input(RectTransform node, InputRow row)
            {
                var content = nodes[row.text].GetComponent<TMP_Text>().text;
                var input = node.gameObject.AddComponent<TMP_InputField>();
                input.textViewport = nodes[row.area];
                input.textComponent = nodes[row.text].GetComponent<TMP_Text>();
                input.placeholder = nodes[row.placeholder].GetComponent<Graphic>();
                input.fontAsset = input.textComponent.font;
                input.pointSize = input.textComponent.fontSize;
                input.characterLimit = row.limit;
                input.lineType = row.multiline ? TMP_InputField.LineType.MultiLineNewline : TMP_InputField.LineType.SingleLine;
                if (row.password) input.contentType = TMP_InputField.ContentType.Password;
                input.transition = Selectable.Transition.None;
                input.text = content;
            }

            void Bar(RectTransform node, BarRow row)
            {
                var bar = node.gameObject.AddComponent<Slider>();
                bar.transition = Selectable.Transition.None;
                bar.interactable = row.interactive;
                bar.navigation = new Navigation { mode = Navigation.Mode.None };
                bar.direction = row.vertical ? row.reverse ? Slider.Direction.BottomToTop : Slider.Direction.TopToBottom : row.reverse ? Slider.Direction.RightToLeft : Slider.Direction.LeftToRight;
                bar.minValue = row.numbers[0];
                bar.maxValue = row.numbers[1];
                bar.wholeNumbers = row.whole;
                bar.fillRect = nodes[row.fill];
                if (row.handle >= 0) bar.handleRect = nodes[row.handle];
                bar.SetValueWithoutNotify(row.numbers[2]);
                if (row.title.node < 0) return;
                var style = row.style switch { "value-max" => ValueLabel.Style.ValueAndMax, "value" => ValueLabel.Style.Value, "max" => ValueLabel.Style.Max, _ => ValueLabel.Style.Percent };
                Fill(node.gameObject.AddComponent<ValueLabel>(), ("label", Find(row.title).GetComponent<TMP_Text>()), ("style", style));
            }

            void Button(RectTransform node, ButtonRow row, ViewStates states)
            {
                Selectable control;
                if (row.mode == "common") control = node.gameObject.AddComponent<Button>();
                else
                {
                    var toggle = node.gameObject.AddComponent<Toggle>();
                    toggle.SetIsOnWithoutNotify(false);
                    toggle.toggleTransition = Toggle.ToggleTransition.None;
                    control = toggle;
                }
                control.transition = Selectable.Transition.None;
                control.navigation = new Navigation { mode = Navigation.Mode.None };
                control.targetGraphic = node.GetComponent<Graphic>();
                var title = row.title.node < 0 ? null : Find(row.title).GetComponent<TMP_Text>();
                Fill(node.gameObject.AddComponent<ButtonStates>(), ("states", states), ("group", row.group), ("pages", row.pages), ("downScale", row.scale), ("downBrightness", row.darkness), ("radio", row.mode == "radio"),
                    ("darkened", row.dark.Select(index => nodes[index].GetComponent<Graphic>()).Where(graphic => graphic).ToArray()), ("title", title), ("icon", row.icon.node < 0 ? null : Find(row.icon).GetComponent<IconSlot>()),
                    ("sound", Sound(row.sound)), ("volume", row.volume));
            }

            static AudioClip Sound(string path) => string.IsNullOrEmpty(path) ? null : AssetDatabase.LoadAssetAtPath<AudioClip>(path);

            Transform Find(Target target) => Find(target.node, target.way);

            Transform Find(int node, int[] way)
            {
                Transform part = nodes[node];
                foreach (var index in way) part = part.GetChild(index);
                return part;
            }

            // States and animations ---------------------------------------------------------------------------------------

            ViewStates States()
            {
                var states = plan.groups.Length > 0 ? nodes[0].gameObject.AddComponent<ViewStates>() : null;
                if (plan.nodes[0].button.Length > 0) Button(nodes[0], plan.nodes[0].button[0], states);
                return states;
            }

            void States(ViewStates states)
            {
                if (!states) return;
                var visibility = plan.rules.Select(row => new ViewStates.Visibility
                {
                    target = nodes[row.node].gameObject, first = row.first, firstPages = row.shown ? row.firstPages : row.firstPages.Select(_ => false).ToArray(), second = row.second,
                    secondPages = row.shown ? row.secondPages : row.secondPages.Select(_ => false).ToArray(), either = row.any
                }).ToArray();
                var changes = new List<ViewStates.Change>();
                foreach (var row in plan.values)
                {
                    var part = Find(row.node, row.way);
                    var pages = plan.groups[row.group].pages.Length;
                    if (pages == 0) continue;
                    Component target = row.kind switch
                    {
                        "look" => Need<CanvasGroup>(part), "color" => part.GetComponent<Graphic>(), "text" or "fontsize" => part.GetComponent<TMP_Text>(), "icon" => part.GetComponent<IconSlot>(), _ => part
                    };
                    if (!target)
                    {
                        Debug.LogError($"{plan.path}: nothing to change on {part.name} for {row.kind}");
                        continue;
                    }
                    var each = row.numbers.Length / pages;
                    changes.Add(new ViewStates.Change
                    {
                        target = target, group = row.group,
                        kind = row.kind switch { "xy" => ViewStates.Kind.Position, "size" => ViewStates.Kind.Size, "look" => ViewStates.Kind.Look, "color" => ViewStates.Kind.Color, "text" => ViewStates.Kind.Text, "icon" => ViewStates.Kind.Icon, _ => ViewStates.Kind.FontSize },
                        values = row.numbers.Length == 0 ? Array.Empty<Vector4>() : Enumerable.Range(0, pages).Select(page => new Vector4(row.numbers[page * each], each > 1 ? row.numbers[page * each + 1] : 0, each > 2 ? row.numbers[page * each + 2] : 0, each > 3 ? row.numbers[page * each + 3] : 0)).ToArray(),
                        colors = row.colors.Select(Tint).ToArray(), texts = row.texts, sprites = row.sprites.Select(assets.Sprite).ToArray()
                    });
                }
                var motion = nodes[0].GetComponent<ViewMotion>();
                Fill(states, ("groups", plan.groups.Select(row => new ViewStates.Group { name = row.name, pages = row.pages, page = row.page }).ToArray()), ("visibility", visibility), ("changes", changes.ToArray()),
                    ("motions", plan.pageMotions.Where(_ => motion).Select(row => new ViewStates.PageMotion { group = row.group, before = row.before, after = row.after, motion = motion, name = row.motion, times = row.times, delay = row.delay, stopOnExit = row.stop }).ToArray()),
                    ("links", plan.pageLinks.Select(row => new ViewStates.PageLink { group = row.group, before = row.before, after = row.after, other = nodes[row.node].GetComponent<ViewStates>(), otherGroup = row.other, pages = row.pages }).ToArray()));
            }

            void Motions()
            {
                if (plan.motions.Length == 0) return;
                var player = nodes[0].gameObject.AddComponent<Animation>();
                player.playAutomatically = false;
                var motions = new List<ViewMotion.Motion>();
                foreach (var row in plan.motions)
                {
                    var clip = new AnimationClip { legacy = true, frameRate = 60, wrapMode = row.loop ? WrapMode.Loop : WrapMode.Once };
                    foreach (var curve in row.curves) Curve(clip, curve, row.length);
                    AnimationUtility.SetAnimationEvents(clip, row.events.Select(entry => new AnimationEvent
                    {
                        time = entry.time, functionName = entry.function, floatParameter = entry.number, objectReferenceParameter = Sound(entry.asset),
                        stringParameter = entry.node >= 0 ? AnimationUtility.CalculateTransformPath(nodes[entry.node], nodes[0]) + "\n" + entry.text : entry.text
                    }).ToArray());
                    AssetDatabase.CreateAsset(clip, row.clip);
                    player.AddClip(clip, clip.name);
                    motions.Add(new ViewMotion.Motion { name = row.name, clip = clip, playOnEnable = row.auto, times = row.times, delay = row.delay });
                }
                Fill(nodes[0].gameObject.AddComponent<ViewMotion>(), ("motions", motions.ToArray()));
            }

            void Curve(AnimationClip clip, CurveRow row, float length)
            {
                var part = Find(row.node, row.way);
                var path = AnimationUtility.CalculateTransformPath(part, nodes[0]);
                var channel = "xyzw"[row.part];
                var (type, property) = row.property switch
                {
                    "position" => (typeof(RectTransform), "m_AnchoredPosition." + channel),
                    "size" => (typeof(RectTransform), "m_SizeDelta." + channel),
                    "scale" => (typeof(Transform), "m_LocalScale." + channel),
                    "rotation" => (typeof(Transform), "localEulerAnglesRaw.z"),
                    "alpha" => (typeof(CanvasGroup), "m_Alpha"),
                    "active" => (typeof(GameObject), "m_IsActive"),
                    "textColor" => (typeof(TextMeshProUGUI), "m_fontColor." + "rgba"[row.part]),
                    _ => (part.GetComponent<Graphic>() ? part.GetComponent<Graphic>().GetType() : typeof(Image), "m_Color." + "rgba"[row.part])
                };
                var keys = new List<Keyframe>();
                for (var index = 0; index < row.keys.Length; index += 4)
                    keys.Add(new Keyframe(row.keys[index], row.keys[index + 1], row.keys[index + 2] > Hold ? float.PositiveInfinity : row.keys[index + 2], row.keys[index + 3] > Hold ? float.PositiveInfinity : row.keys[index + 3]));
                // The clip lasts as long as its last key.
                if (keys[^1].time < length - 0.0005f) keys.Add(new Keyframe(length, keys[^1].value, 0, 0));
                AnimationUtility.SetEditorCurve(clip, EditorCurveBinding.FloatCurve(path, type, property), new AnimationCurve(keys.ToArray()));
                // Scale and rotation are written as a whole: give the parts that do not move their resting value.
                if (row.property == "scale" && row.part == 0) AnimationUtility.SetEditorCurve(clip, EditorCurveBinding.FloatCurve(path, type, "m_LocalScale.z"), AnimationCurve.Constant(0, length, 1));
                if (row.property != "rotation") return;
                foreach (var other in "xy") AnimationUtility.SetEditorCurve(clip, EditorCurveBinding.FloatCurve(path, type, "localEulerAnglesRaw." + other), AnimationCurve.Constant(0, length, 0));
            }

            void Followers()
            {
                foreach (var source in plan.followers.GroupBy(row => row.source))
                    Fill(nodes[source.Key].gameObject.AddComponent<SizeFollowers>(), ("size", nodes[source.Key].rect.size),
                        ("followers", source.Select(row => new SizeFollowers.Follower { target = nodes[row.target], axis = (RectTransform.Axis)row.axis, near = row.low, far = row.high, whole = row.whole }).ToArray()));
            }

            // What an instance shows --------------------------------------------------------------------------------------

            void Apply(ChangeRow row)
            {
                var part = Find(row.node, row.way);
                Touch(part);
                switch (row.kind)
                {
                    case "text":
                    case "selectedText":
                    {
                        var text = part.GetComponent<TMP_Text>();
                        // A button with two titles keeps both and chooses by its state.
                        var owner = Owner(row.node, part);
                        if (row.kind == "text")
                        {
                            text.richText = row.rich;
                            text.text = row.text;
                            if (owner) Fill(owner, ("normalTitle", row.text));
                        }
                        else if (owner) Fill(owner, ("hasSelectedTitle", true), ("selectedTitle", row.text), ("normalTitle", text.text));
                        break;
                    }
                    case "sprite":
                    case "selectedSprite":
                    {
                        var sprite = assets.Sprite(row.sprite);
                        var owner = Owner(row.node, part);
                        if (row.kind == "sprite")
                        {
                            if (part.TryGetComponent(out IconSlot slot)) slot.Show(sprite);
                            if (owner) Fill(owner, ("normalIcon", sprite));
                        }
                        else if (owner) Fill(owner, ("selectedIcon", sprite), ("normalIcon", part.GetComponent<Image>().sprite));
                        break;
                    }
                    case "color": part.GetComponent<Graphic>().color = Tint(row.color); break;
                    case "fontSize":
                    {
                        var text = part.GetComponent<TMP_Text>();
                        text.characterSpacing *= text.fontSize / row.amount;
                        text.lineSpacing *= text.fontSize / row.amount;
                        text.fontSize = row.amount;
                        if (text.enableAutoSizing) text.fontSizeMax = row.amount;
                        break;
                    }
                    case "page": part.GetComponent<ViewStates>().SetPage(row.number, row.value); break;
                    case "selected":
                        if (part.TryGetComponent(out Toggle toggle)) toggle.SetIsOnWithoutNotify(true);
                        break;
                    case "disabled": Fill(part.GetComponent<ButtonStates>(), ("dimmed", true)); break;
                    case "sound":
                        if (part.TryGetComponent(out ButtonStates look) && Sound(row.sound) is { } clip) Fill(look, ("sound", clip), ("volume", row.amount));
                        break;
                    case "bar":
                        if (!part.TryGetComponent(out Slider bar)) break;
                        bar.minValue = row.numbers[0];
                        bar.maxValue = row.numbers[1];
                        bar.SetValueWithoutNotify(row.numbers[2]);
                        break;
                    default: throw new InvalidOperationException("Unknown change " + row.kind);
                }
            }

            /// <summary>The button this title or icon belongs to, when it is the one that was customized.</summary>
            ButtonStates Owner(int node, Transform part)
            {
                var look = part.GetComponentInParent<ButtonStates>(true);
                return look && (look.transform == nodes[node] || look.transform.IsChildOf(nodes[node])) ? look : null;
            }

            /// <summary>Lets texts and layout groups take their size, the inner ones first.</summary>
            void Arrange()
            {
                for (var round = 0; round < 2; round++)
                    foreach (var fitter in nodes[0].GetComponentsInChildren<ContentSizeFitter>(false).Reverse())
                    {
                        LayoutRebuilder.ForceRebuildLayoutImmediate((RectTransform)fitter.transform);
                        if (fitter.TryGetComponent(out SizeFollowers followers)) followers.Follow();
                        Touch(fitter.transform);
                    }
                LayoutRebuilder.ForceRebuildLayoutImmediate(nodes[0]);
            }
        }

        // Helpers -------------------------------------------------------------------------------------------------------

        static Vector2 Pair(float[] values) => new(values[0], values[1]);

        static Color Tint(string value) => ColorUtility.TryParseHtmlString(value, out var color) ? color : throw new InvalidOperationException("Not a color: " + value);

        /// <summary>Sets serialized fields that only the Inspector shows.</summary>
        static void Fill(Component component, params (string name, object value)[] fields)
        {
            foreach (var (name, value) in fields)
            {
                var field = component.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic) ?? throw new MissingFieldException(component.GetType().Name, name);
                field.SetValue(component, value is Object reference && !reference ? null : value);
            }
            EditorUtility.SetDirty(component);
        }
    }
}
