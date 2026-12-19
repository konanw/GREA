// Render interface Prefabs of a project copy to transparent PNG files, in batch mode, without a window.
// Copied into a disposable project copy by `grea analyze prefab-shots`; never into the user's own project.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.UI;

public static class GreaAnalyzePrefabShots
{
    [Serializable] internal class Spec { public string output; public int width, height; public float referenceWidth, referenceHeight, match; public string[] prefabs; }
    [Serializable] class Row { public int index; public string prefab, image, status, error; public int nodes, missingScripts; public long milliseconds; public float[] bounds; public string[] texts; }

    public static void Run()
    {
        int code = 0;
        try { Shoot(Load()); }
        catch (Exception error) { Debug.LogError("GREA_ANALYZE_SHOTS_FAILED " + error); code = 1; }
        EditorApplication.Exit(code);
    }

    static Spec Load()
    {
        var args = Environment.GetCommandLineArgs();
        int at = Array.IndexOf(args, "-greaAnalyzeSpec");
        if (at < 0 || at + 1 >= args.Length) throw new InvalidOperationException("-greaAnalyzeSpec is required");
        return JsonUtility.FromJson<Spec>(File.ReadAllText(args[at + 1]));
    }

    internal static void Shoot(Spec spec)
    {
        Directory.CreateDirectory(Path.Combine(spec.output, "shots"));
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var target = new RenderTexture(spec.width, spec.height, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
        target.Create();
        var camera = new GameObject("GreaShotCamera").AddComponent<Camera>();
        camera.orthographic = true;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(0, 0, 0, 0);
        camera.targetTexture = target;
        camera.transform.position = new Vector3(0, 0, -100);
        var canvasObject = new GameObject("GreaShotCanvas", typeof(RectTransform));
        var canvas = canvasObject.AddComponent<Canvas>();
        canvas.renderMode = RenderMode.ScreenSpaceCamera;
        canvas.worldCamera = camera;
        canvas.planeDistance = 50;
        var scaler = canvasObject.AddComponent<CanvasScaler>();
        scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
        scaler.referenceResolution = new Vector2(spec.referenceWidth, spec.referenceHeight);
        scaler.screenMatchMode = CanvasScaler.ScreenMatchMode.MatchWidthOrHeight;
        scaler.matchWidthOrHeight = spec.match;
        var picture = new Texture2D(spec.width, spec.height, TextureFormat.RGBA32, false);
        var rows = Path.Combine(spec.output, "shots.jsonl");
        for (int i = 0; i < spec.prefabs.Length; i++)
        {
            var row = new Row { index = i, prefab = spec.prefabs[i], status = "failed" };
            var watch = System.Diagnostics.Stopwatch.StartNew();
            GameObject instance = null;
            try
            {
                var asset = AssetDatabase.LoadAssetAtPath<GameObject>(row.prefab);
                if (asset == null) throw new InvalidOperationException("Prefab not found or not imported");
                instance = UnityEngine.Object.Instantiate(asset, canvasObject.transform, false);
                instance.SetActive(true);
                // A root Canvas is saved with scale zero and scaled at run time; under the shot canvas it is nested.
                if (instance.transform.localScale == Vector3.zero) instance.transform.localScale = Vector3.one;
                // A window is opened in the middle of the screen. A root anchored at one point (for converted Cocos
                // Prefabs that point is the design origin, bottom-left) is centred; a stretched root keeps its anchors.
                if (instance.transform is RectTransform placed && placed.anchorMin == placed.anchorMax)
                {
                    if (placed.sizeDelta == Vector2.zero)
                    {
                        // A root of zero size is a screen container: it fills the screen so stretched children show.
                        placed.anchorMin = Vector2.zero;
                        placed.anchorMax = Vector2.one;
                        placed.sizeDelta = Vector2.zero;
                        placed.anchoredPosition = Vector2.zero;
                    }
                    else
                    {
                        placed.anchorMin = placed.anchorMax = new Vector2(0.5f, 0.5f);
                        placed.anchoredPosition = (placed.pivot - new Vector2(0.5f, 0.5f)) * placed.rect.size;
                    }
                }
                Canvas.ForceUpdateCanvases();
                if (instance.transform is RectTransform rect) LayoutRebuilder.ForceRebuildLayoutImmediate(rect);
                Canvas.ForceUpdateCanvases();
                camera.Render();
                var previous = RenderTexture.active;
                RenderTexture.active = target;
                picture.ReadPixels(new Rect(0, 0, spec.width, spec.height), 0, 0);
                picture.Apply();
                RenderTexture.active = previous;
                row.image = "shots/" + i.ToString("D5") + ".png";
                File.WriteAllBytes(Path.Combine(spec.output, row.image), picture.EncodeToPNG());
                row.nodes = instance.GetComponentsInChildren<Transform>(true).Length;
                row.missingScripts = instance.GetComponentsInChildren<Transform>(true)
                    .Sum(t => GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(t.gameObject));
                row.texts = instance.GetComponentsInChildren<MonoBehaviour>(true)
                    .Select(Text).Where(t => !string.IsNullOrEmpty(t)).Take(50).ToArray();
                if (instance.transform is RectTransform root) row.bounds = Bounds(root, camera, spec);
                row.status = "ok";
            }
            catch (Exception error) { row.error = error.GetType().Name + ": " + error.Message; }
            finally { if (instance != null) UnityEngine.Object.DestroyImmediate(instance); }
            row.milliseconds = watch.ElapsedMilliseconds;
            File.AppendAllText(rows, JsonUtility.ToJson(row) + "\n");
        }
        target.Release();
    }

    // The text a Text or TextMeshPro component shows, read by property name so no package is required.
    static string Text(MonoBehaviour component)
    {
        if (component == null) return null;
        var type = component.GetType();
        if (!(component is UnityEngine.UI.Text) && type.Name != "TextMeshProUGUI" && type.Name != "TextMeshPro") return null;
        try { return type.GetProperty("text")?.GetValue(component) as string; } catch { return null; }
    }

    // Root rectangle on the picture as fractions (left, top, right, bottom) from the top-left corner.
    static float[] Bounds(RectTransform root, Camera camera, Spec spec)
    {
        var corners = new Vector3[4];
        root.GetWorldCorners(corners);
        var points = corners.Select(c => camera.WorldToScreenPoint(c)).ToArray();
        float left = points.Min(p => p.x) / spec.width, right = points.Max(p => p.x) / spec.width;
        float top = 1 - points.Max(p => p.y) / spec.height, bottom = 1 - points.Min(p => p.y) / spec.height;
        return new[] { left, top, right, bottom };
    }
}
