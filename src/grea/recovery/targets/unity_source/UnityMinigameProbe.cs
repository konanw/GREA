// Opens the assets of a converted project once and writes what the Editor could not use; removed after the import.
namespace Grea.Recovery
{
    // Inside the namespace these names win over a class of the game that has no namespace.
    using System;
    using System.Collections.Generic;
    using System.IO;
    using System.Linq;
    using UnityEditor;
    using UnityEditor.Rendering;
    using UnityEditor.SceneManagement;
    using UnityEngine;
    using UnityEngine.Rendering;

    public static class MinigameProbe
    {
        [Serializable] class Request { public string output, previews; public int previewCount, width, height; public bool universal; public Scaler scaler; public List<Row> scenes; }
        // The fields of uGUI's CanvasScaler; pixelsPerUnit 0 stands for no scaler.
        [Serializable] class Scaler { public int mode, match; public float pixelsPerUnit, scale, width, height, weight; }
        [Serializable] class Row { public string path, detail, kind; public int count; }
        [Serializable]
        class Result
        {
            public string error;
            public int prefabs, components, missingScripts, images, imagesWithoutSprite, scenes, textures, sprites, materials, shaders;
            public int animationClips, audioClips, fonts, models;
            public List<Row> unloadable = new List<Row>(), missing = new List<Row>(), shaderErrors = new List<Row>(), unusable = new List<Row>(), previews = new List<Row>();
        }

        public static void Run()
        {
            var request = JsonUtility.FromJson<Request>(File.ReadAllText(Environment.GetEnvironmentVariable("GREA_MINIGAME_PROBE")));
            var result = new Result();
            try
            {
                if (request.universal) Pipeline();
                Count(result);
                Shaders(result);
                Unusable(request, result);
                var drawn = Prefabs(result);
                Previews(request, result, drawn);
            }
            catch (Exception error) { result.error = error.ToString(); }
            File.WriteAllText(request.output, JsonUtility.ToJson(result, true));
        }

        // The package is found by name, so that this file also compiles in a project without it.
        static void Pipeline()
        {
            const string folder = "Assets/Game/Settings", renderer = folder + "/RecoveredRenderer.asset", pipeline = folder + "/RecoveredPipeline.asset";
            if (AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>(pipeline) == null)
            {
                var assembly = AppDomain.CurrentDomain.GetAssemblies().First(a => a.GetName().Name == "Unity.RenderPipelines.Universal.Runtime");
                var data = assembly.GetType("UnityEngine.Rendering.Universal.UniversalRendererData");
                var asset = assembly.GetType("UnityEngine.Rendering.Universal.UniversalRenderPipelineAsset");
                Directory.CreateDirectory(folder);
                var created = ScriptableObject.CreateInstance(data);
                AssetDatabase.CreateAsset(created, renderer);
                var create = asset.GetMethods().First(m => m.Name == "Create" && m.IsStatic && m.GetParameters().Length == 1);
                AssetDatabase.CreateAsset((UnityEngine.Object)create.Invoke(null, new object[] { created }), pipeline);
                AssetDatabase.SaveAssets();
            }
            GraphicsSettings.defaultRenderPipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>(pipeline);
            AssetDatabase.SaveAssets();
        }

        static string[] Find(string type) =>
            AssetDatabase.FindAssets("t:" + type, new[] { "Assets" }).Distinct().Select(AssetDatabase.GUIDToAssetPath).OrderBy(p => p, StringComparer.Ordinal).ToArray();

        static void Count(Result result)
        {
            result.scenes = Find("Scene").Length; result.textures = Find("Texture2D").Length; result.sprites = Find("Sprite").Length;
            result.materials = Find("Material").Length; result.animationClips = Find("AnimationClip").Length; result.audioClips = Find("AudioClip").Length;
            result.fonts = Find("Font").Length; result.models = Find("Mesh").Length;
        }

        static void Shaders(Result result)
        {
            foreach (var path in Find("Shader"))
            {
                result.shaders++;
                var shader = AssetDatabase.LoadAssetAtPath<Shader>(path);
                if (shader == null) { result.shaderErrors.Add(new Row { path = path, detail = "not loaded", count = 1 }); continue; }
                var errors = ShaderUtil.GetShaderMessages(shader).Where(m => m.severity == ShaderCompilerMessageSeverity.Error).ToArray();
                if (errors.Length > 0) result.shaderErrors.Add(new Row { path = path, detail = shader.name + ": " + errors[0].message, count = errors.Length });
            }
        }

        // The files Unity imports. A search by type would leave out the ones whose import failed. Unity copies StreamingAssets as it is, and knows nothing
        // of the files inside a plugin folder.
        static string[] Files() => Directory.GetFiles("Assets", "*", SearchOption.AllDirectories).Select(p => p.Replace('\\', '/'))
            .Where(p => !p.EndsWith(".meta") && !p.Split('/').Any(part => part.StartsWith(".") || part.EndsWith("~")))
            .Where(p => !p.StartsWith("Assets/StreamingAssets/", StringComparison.OrdinalIgnoreCase) && AssetDatabase.AssetPathToGUID(p, AssetPathToGUIDOptions.OnlyExistingAssets).Length > 0)
            .OrderBy(p => p, StringComparer.Ordinal).ToArray();

        static string Kind(string path)
        {
            switch (Path.GetExtension(path).ToLowerInvariant())
            {
                case ".wav": case ".ogg": case ".mp3": case ".aif": case ".aiff": case ".flac": return "sound";
                case ".png": case ".jpg": case ".jpeg": case ".tga": case ".bmp": case ".psd": case ".gif": case ".tif": case ".tiff": case ".exr": case ".hdr": return "picture";
                case ".ttf": case ".otf": case ".ttc": return "font";
                case ".fbx": case ".obj": case ".dae": case ".3ds": case ".blend": return "model";
                case ".prefab": return "prefab";
                case ".unity": return "scene";
                case ".shader": case ".cs": return "code";
                default: return "other";
            }
        }

        // Unity reports a finished import also when it could not read a file, so every asset is judged by what the import left.
        static void Unusable(Request request, Result result)
        {
            int number = 0;
            foreach (var path in Files())
            {
                string kind = Kind(path), found = null;
                try { found = kind == "scene" ? Scene(path, request.scenes.FirstOrDefault(row => row.path == path)) : Problem(path, kind); }
                catch (Exception error) { found = error.GetType().Name + ": " + error.Message; }
                if (found != null) result.unusable.Add(new Row { path = path, kind = kind, detail = found, count = 1 });
                if (++number % 500 == 0) EditorUtility.UnloadUnusedAssetsImmediate();
            }
        }

        // Prefabs, Shaders and scripts have checks of their own; an asset or a component without its script is counted there too.
        static string Problem(string path, string kind)
        {
            if (kind == "prefab" || kind == "code") return null;
            var type = AssetDatabase.GetMainAssetTypeAtPath(path);
            // What Unity could not read becomes a DefaultAsset; so does a file of an unknown kind, but that one can be loaded.
            if (type == typeof(DefaultAsset) && (kind != "other" || AssetDatabase.LoadMainAssetAtPath(path) == null)) return Reason(path) ?? "Unity could not read this file";
            if (kind == "sound")
            {
                var clip = Main(path, "AudioClip");
                return clip == null ? Reason(path) ?? "no AudioClip" : (int)Value(clip, "samples") == 0 ? "the AudioClip is empty" : null;
            }
            if (kind == "picture") return type != null && typeof(Texture).IsAssignableFrom(type) ? null : Reason(path) ?? "no Texture";
            if (kind == "font")
            {
                var font = Main(path, "Font");
                if (font == null) return Reason(path) ?? "no Font";
                bool empty = (int)Value(font, "lineHeight") == 0 && ((Array)Value(font, "fontNames")).Length == 0 && ((Array)Value(font, "characterInfo")).Length == 0;
                return empty ? "the Font has no characters" : null;
            }
            if (kind == "model")
            {
                var root = AssetDatabase.LoadAssetAtPath<GameObject>(path);
                if (root == null) return Reason(path) ?? "no model";
                bool empty = root.transform.childCount == 0 && !AssetDatabase.LoadAllAssetsAtPath(path).Any(one => one is Mesh || one != null && (one.GetType().Name == "AnimationClip" || one.GetType().Name == "Avatar"));
                return empty ? Reason(path) ?? "the model is empty" : null;
            }
            return null;
        }

        // Sounds, fonts and animations belong to modules a project may leave out, so this file does not name their types.
        static UnityEngine.Object Main(string path, string type)
        {
            var asset = AssetDatabase.LoadMainAssetAtPath(path);
            return asset != null && asset.GetType().Name == type ? asset : null;
        }

        static object Value(object owner, string property) => owner.GetType().GetProperty(property).GetValue(owner);

        // At its import Unity replaces a scene file it cannot read by an empty scene, so the request says what was in the file before: count is the
        // number of objects, or -1 for no content at all.
        static string Scene(string path, Row before)
        {
            if (before != null && before.count < 0) return "the scene file has no content";
            var scene = EditorSceneManager.OpenScene(path, OpenSceneMode.Additive);
            try
            {
                if (!scene.IsValid() || !scene.isLoaded) return "the scene does not open";
                return scene.rootCount == 0 && before != null && before.count > 0 ? "the scene opens without its objects" : null;
            }
            finally { EditorSceneManager.CloseScene(scene, true); }
        }

        // The first error Unity noted for this file, in the language of the Editor.
        static string Reason(string path)
        {
            var log = AssetImporter.GetImportLog(path);
            var entry = log == null ? null : log.logEntries.Where(e => (e.flags & UnityEditor.AssetImporters.ImportLogFlags.Error) != 0).Select(e => e.message).FirstOrDefault();
            if (string.IsNullOrEmpty(entry)) return null;
            entry = string.Join(" ", entry.Replace(Directory.GetCurrentDirectory().Replace('\\', '/') + "/", "").Split((char[])null, StringSplitOptions.RemoveEmptyEntries));
            return entry.Length > 300 ? entry.Substring(0, 300) : entry;
        }

        static List<KeyValuePair<string, int>> Prefabs(Result result)
        {
            var drawn = new List<KeyValuePair<string, int>>();
            // A Prefab file that Unity cannot read is no Prefab to a search by type.
            foreach (var path in Find("Prefab").Union(Files().Where(p => Kind(p) == "prefab")).OrderBy(p => p, StringComparer.Ordinal))
            {
                result.prefabs++;
                var root = AssetDatabase.LoadAssetAtPath<GameObject>(path);
                if (root == null) { result.unloadable.Add(new Row { path = path, detail = Reason(path) ?? "not loaded", count = 1 }); continue; }
                var missing = root.GetComponentsInChildren<Transform>(true).Sum(t => GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(t.gameObject));
                var components = root.GetComponentsInChildren<Component>(true);
                result.components += components.Length;
                result.missingScripts += missing;
                if (missing > 0) result.missing.Add(new Row { path = path, count = missing });
                var score = root.GetComponentsInChildren<Renderer>(true).Length;
                // uGUI is read by its serialized fields, so that this file does not need the package.
                foreach (var component in components.OfType<MonoBehaviour>())
                {
                    var data = new SerializedObject(component);
                    var sprite = data.FindProperty("m_Sprite");
                    if (sprite != null && sprite.propertyType == SerializedPropertyType.ObjectReference)
                    {
                        result.images++;
                        if (sprite.objectReferenceValue == null) result.imagesWithoutSprite++; else score += 3;
                    }
                    else if (data.FindProperty("m_FontData") != null || data.FindProperty("m_fontAsset") != null) score += 1;
                }
                if (score > 0) drawn.Add(new KeyValuePair<string, int>(path, score));
            }
            result.missing = result.missing.OrderByDescending(r => r.count).ToList();
            return drawn;
        }

        static void Previews(Request request, Result result, List<KeyValuePair<string, int>> drawn)
        {
            if (request.previewCount <= 0 || SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null) return;
            EditorSceneManager.NewScene(NewSceneSetup.EmptyScene);
            Directory.CreateDirectory(request.previews);
            var camera = new GameObject("Camera").AddComponent<Camera>();
            camera.clearFlags = CameraClearFlags.SolidColor; camera.backgroundColor = new Color(.25f, .3f, .35f, 1);
            camera.orthographic = true; camera.orthographicSize = request.height / 2f;
            camera.transform.position = new Vector3(0, 0, -1000); camera.nearClipPlane = .1f; camera.farClipPlane = 5000;
            var target = new RenderTexture(request.width, request.height, 24);
            camera.targetTexture = target;
            foreach (var row in drawn.OrderByDescending(r => r.Value).Take(request.previewCount))
            {
                GameObject root = null;
                try
                {
                    var asset = AssetDatabase.LoadAssetAtPath<GameObject>(row.Key);
                    GameObject instance;
                    if (asset.GetComponent<Canvas>() != null) root = instance = UnityEngine.Object.Instantiate(asset);
                    else
                    {
                        root = new GameObject("Canvas", typeof(Canvas));
                        Place(root.GetComponent<Canvas>(), camera, request);
                        instance = UnityEngine.Object.Instantiate(asset, root.transform, false);
                    }
                    instance.SetActive(true);
                    foreach (var canvas in instance.GetComponentsInChildren<Canvas>(true)) Place(canvas, camera, request);
                    Canvas.ForceUpdateCanvases();
                    camera.Render();
                    RenderTexture.active = target;
                    var picture = new Texture2D(request.width, request.height, TextureFormat.RGB24, false);
                    picture.ReadPixels(new Rect(0, 0, request.width, request.height), 0, 0);
                    picture.Apply();
                    var name = result.previews.Count.ToString("00") + "_" + Path.GetFileNameWithoutExtension(row.Key) + ".png";
                    File.WriteAllBytes(Path.Combine(request.previews, name), picture.EncodeToPNG());
                    UnityEngine.Object.DestroyImmediate(picture);
                    result.previews.Add(new Row { path = row.Key, detail = name, count = row.Value });
                }
                catch (Exception error) { Debug.Log("GREA preview skipped: " + row.Key + " " + error.Message); }
                finally { if (root != null) UnityEngine.Object.DestroyImmediate(root); }
            }
        }

        // A sliced border is as wide as the canvas says, so each Prefab gets its own scaler, or the one its game shows it in.
        static void Place(Canvas canvas, Camera camera, Request request)
        {
            canvas.renderMode = RenderMode.ScreenSpaceCamera; canvas.worldCamera = camera; canvas.planeDistance = 1000;
            if (!canvas.isRootCanvas) return;
            var scaler = canvas.GetComponents<MonoBehaviour>().Select(Read).FirstOrDefault(s => s != null) ?? request.scaler;
            if (scaler == null || scaler.pixelsPerUnit <= 0) return;
            canvas.referencePixelsPerUnit = scaler.pixelsPerUnit;
            canvas.scaleFactor = Factor(scaler, request.width, request.height);
        }

        static Scaler Read(MonoBehaviour component)
        {
            if (component == null) return null;
            var data = new SerializedObject(component);
            var unit = data.FindProperty("m_ReferencePixelsPerUnit"); var mode = data.FindProperty("m_UiScaleMode");
            if (unit == null || mode == null) return null;
            var size = data.FindProperty("m_ReferenceResolution").vector2Value;
            return new Scaler { mode = mode.intValue, pixelsPerUnit = unit.floatValue, scale = data.FindProperty("m_ScaleFactor").floatValue,
                                width = size.x, height = size.y, match = data.FindProperty("m_ScreenMatchMode").intValue,
                                weight = data.FindProperty("m_MatchWidthOrHeight").floatValue };
        }

        // What CanvasScaler computes. The component itself measures the Editor's window, not the picture.
        static float Factor(Scaler scaler, float width, float height)
        {
            if (scaler.mode == 0) return Mathf.Max(.01f, scaler.scale);
            if (scaler.mode != 1 || scaler.width <= 0 || scaler.height <= 0) return 1;
            float x = width / scaler.width, y = height / scaler.height;
            if (scaler.match == 1) return Mathf.Min(x, y);
            if (scaler.match == 2) return Mathf.Max(x, y);
            return Mathf.Pow(2, Mathf.Lerp(Mathf.Log(x, 2), Mathf.Log(y, 2), scaler.weight));
        }
    }
}
