// Opens every Prefab and Shader of a converted project once and writes what it found; removed after the import.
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
        [Serializable] class Request { public string output, previews; public int previewCount, width, height; public bool universal; public Scaler scaler; }
        // The fields of uGUI's CanvasScaler; pixelsPerUnit 0 stands for no scaler.
        [Serializable] class Scaler { public int mode, match; public float pixelsPerUnit, scale, width, height, weight; }
        [Serializable] class Row { public string path, detail; public int count; }
        [Serializable]
        class Result
        {
            public string error;
            public int prefabs, components, missingScripts, images, imagesWithoutSprite, scenes, textures, sprites, materials, shaders;
            public int animationClips, audioClips, fonts, models;
            public List<Row> unloadable = new List<Row>(), missing = new List<Row>(), shaderErrors = new List<Row>(), previews = new List<Row>();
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

        static List<KeyValuePair<string, int>> Prefabs(Result result)
        {
            var drawn = new List<KeyValuePair<string, int>>();
            foreach (var path in Find("Prefab"))
            {
                result.prefabs++;
                var root = AssetDatabase.LoadAssetAtPath<GameObject>(path);
                if (root == null) { result.unloadable.Add(new Row { path = path, detail = "not loaded", count = 1 }); continue; }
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
