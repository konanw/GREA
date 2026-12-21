using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

namespace Grea
{
    // A world-space UI plane preserves unequal X/Y scales. Creator 2 clips to its
    // content viewport; Creator 3's default screen-aligned camera sees the window.
    // Custom source camera rects and source RenderTextures require separate handling.
    public static class CreatorCanvasProjection
    {
        static readonly Dictionary<Canvas,Camera> cameras = new Dictionary<Canvas,Camera>();
        static int extraLayers;
        // The camera that shows the interface, and the part of the screen the source viewport covers in pixels.
        public static Camera InterfaceCamera { get { foreach (var camera in cameras.Values) if (camera) return camera; return null; } }
        public static Rect? PixelViewport { get; private set; }
        public static void ShowLayers(int layers)
        {
            extraLayers = layers;
            foreach (var pair in cameras) if (pair.Key && pair.Value) pair.Value.cullingMask = 1 << pair.Key.gameObject.layer | layers;
        }
        // A canvas shown by another camera than the interface's, in packages that have such cameras.
        public static System.Func<Canvas,bool> HasOwnCamera;
        static readonly HashSet<Transform> roots = new HashSet<Transform>();
        static Rect viewport;
        static Vector2 scale;
        static bool fullWindow;
        // A host may present the source Canvas in a render texture instead of the main display.
        public static void SetOutput(RenderTexture target)
        {
            CreatorRenderOutput.Target = target;
            foreach (var root in roots) if (root) ApplyScene(root);
        }

        public static Rect SourceViewport => scale.x > 0 && scale.y > 0
            ? new Rect(0, 0, viewport.width / scale.x, viewport.height / scale.y)
            : new Rect(0, 0, CreatorRenderOutput.Width, CreatorRenderOutput.Height);

        public static void Apply(float sx, float sy, float x, float y, float w, float h)
            => Configure(sx, sy, x, y, w, h, false);

        public static void ApplyCreator3(float sx, float sy, float x, float y, float w, float h)
            => Configure(sx, sy, x, y, w, h, true);

        static void Configure(float sx, float sy, float x, float y, float w, float h, bool useFullWindow)
        {
            if (sx <= 0 || sy <= 0 || w <= 0 || h <= 0) return;
            fullWindow = useFullWindow;
            scale = new Vector2(sx, sy);
            viewport = new Rect(x, y, w, h);
            roots.RemoveWhere(root => !root);
            foreach (var root in roots) ApplyScene(root);
        }

        public static void Attach(Transform root)
        {
            if(!EventSystem.current && root.GetComponentInChildren<Canvas>(true)) EnsureInputSystem(root.gameObject.scene);
            roots.Add(root);
            ApplyScene(root);
        }

        static void EnsureInputSystem(Scene scene)
        {
            foreach(var root in scene.GetRootGameObjects())
                if(root.GetComponentInChildren<EventSystem>(true)) return;
            var system=new GameObject("Source EventSystem",typeof(EventSystem),typeof(StandaloneInputModule));
            SceneManager.MoveGameObjectToScene(system,scene);
        }

        static void ApplyScene(Transform root)
        {
            if (scale.x <= 0 || scale.y <= 0) return;
            // Unity rasterizes the camera rectangle at integer pixel boundaries. Compute its
            // projection from those same boundaries so source UI coordinates retain subpixels.
            var clip = fullWindow ? new Rect(0, 0, CreatorRenderOutput.Width, CreatorRenderOutput.Height)
                : Rect.MinMaxRect(Mathf.Max(0, Mathf.Round(viewport.xMin)), Mathf.Max(0, Mathf.Round(viewport.yMin)),
                    Mathf.Min(CreatorRenderOutput.Width, Mathf.Round(viewport.xMax)), Mathf.Min(CreatorRenderOutput.Height, Mathf.Round(viewport.yMax)));
            if (clip.width <= 0 || clip.height <= 0) return;
            PixelViewport = clip;
            foreach (var canvas in root.GetComponentsInChildren<Canvas>(true)) {
                if (!canvas.isRootCanvas || HasOwnCamera?.Invoke(canvas) == true) continue;
                if (!cameras.TryGetValue(canvas, out var camera) || !camera) {
                    var go = new GameObject("Creator viewport camera", typeof(Camera));
                    go.hideFlags = HideFlags.DontSave;
                    SceneManager.MoveGameObjectToScene(go, root.gameObject.scene);
                    // Widgets can move the Canvas after the viewport has been applied.
                    go.transform.SetParent(canvas.transform, false);
                    camera = go.GetComponent<Camera>();
                    camera.orthographic = true;
                    camera.clearFlags = CameraClearFlags.Depth;
                    camera.depth = 100;
                    camera.cullingMask = 1 << canvas.gameObject.layer | extraLayers;
                    cameras[canvas] = camera;
                }
                canvas.renderMode = RenderMode.WorldSpace;
                canvas.worldCamera = camera;
                var scaler = canvas.GetComponent<CanvasScaler>();
                if (scaler) scaler.enabled = false;
                var rect = (RectTransform)canvas.transform;
                rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal, viewport.width / scale.x);
                rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Vertical, viewport.height / scale.y);
                var center = rect.rect.min + new Vector2((clip.center.x-viewport.x)/scale.x, (clip.center.y-viewport.y)/scale.y);
                camera.transform.rotation = rect.rotation;
                camera.transform.position = rect.TransformPoint(center) - rect.forward * 100f;
                camera.targetTexture = CreatorRenderOutput.Target;
                camera.pixelRect = clip;
                float viewHeight = clip.height / scale.y * Mathf.Abs(rect.lossyScale.y);
                float viewWidth = clip.width / scale.x * Mathf.Abs(rect.lossyScale.x);
                camera.orthographicSize = viewHeight / 2f;
                camera.aspect = viewWidth / viewHeight;
            }
        }
    }
}
