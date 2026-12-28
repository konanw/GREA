using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using UnityEngine.Rendering;

[assembly: UnityEngine.Scripting.AlwaysLinkAssembly]

namespace GreaDevelopment.Tools {
    /// <summary>
    /// Emulated screen for background QA Players. A batch-mode Player reports a fixed 640x480 Screen whatever size
    /// is requested, so portrait layouts are laid out landscape. With GREA_VIEWPORT=WIDTHxHEIGHT every camera renders
    /// into one off-screen texture of that size and overlay canvases are drawn by a viewport camera, so canvases lay
    /// out at the requested size. `grea qa viewport player` retargets the game's Screen.width/height/safeArea reads to
    /// these getters in a test Player copy; without the variable they return the real Screen values.
    /// </summary>
    public static class GreaViewportScreen {
        public const string Variable = "GREA_VIEWPORT";
        /// <summary>Optional insets of the safe area in pixels: "left,top,right,bottom".</summary>
        public const string SafeVariable = "GREA_VIEWPORT_SAFE";
        static bool parsed;
        static int requestedWidth, requestedHeight;
        static Rect requestedSafe;

        public static bool Active { get { Parse(); return requestedWidth > 0; } }
        public static int width => Active ? requestedWidth : Screen.width;
        public static int height => Active ? requestedHeight : Screen.height;
        public static Rect safeArea => Active ? requestedSafe : Screen.safeArea;
        /// <summary>The texture all redirected cameras draw into; null when the viewport is not active.</summary>
        public static RenderTexture Target => GreaDevelopmentViewport.Texture;

        /// <summary>Accepts "750x1334"; anything else leaves the real Screen in effect.</summary>
        public static bool TryParse(string value, out int parsedWidth, out int parsedHeight) {
            parsedWidth = parsedHeight = 0;
            if (string.IsNullOrEmpty(value)) return false;
            var parts = value.Trim().ToLowerInvariant().Split('x');
            if (parts.Length != 2 || !int.TryParse(parts[0], out var w) || !int.TryParse(parts[1], out var h)) return false;
            if (w < 16 || h < 16 || w > 8192 || h > 8192) return false;
            parsedWidth = w; parsedHeight = h;
            return true;
        }

        static void Parse() {
            if (parsed) return;
            parsed = true;
            if (TryParse(Environment.GetEnvironmentVariable(Variable), out var w, out var h)) {
                requestedWidth = w; requestedHeight = h;
                requestedSafe = TryParseSafe(Environment.GetEnvironmentVariable(SafeVariable), w, h, out var safe) ? safe : new Rect(0f, 0f, w, h);
            }
        }

        /// <summary>Accepts "0,88,0,68"; insets that leave no room are refused.</summary>
        public static bool TryParseSafe(string value, int w, int h, out Rect safe) {
            safe = default;
            var parts = (value ?? "").Split(',');
            var insets = new float[4];
            if (parts.Length != 4) return false;
            for (var i = 0; i < 4; i++)
                if (!float.TryParse(parts[i].Trim(), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out insets[i]) ||
                    insets[i] < 0f) return false;
            safe = new Rect(insets[0], insets[3], w - insets[0] - insets[2], h - insets[1] - insets[3]);
            return safe.width > 0f && safe.height > 0f;
        }

        /// <summary>Become another screen while the game runs, as a foldable device does: the game sees the new size and safe
        /// area (origin at the lower left) from the next read on. False when the viewport is not active.</summary>
        public static bool Set(int w, int h, Rect safe) {
            if (Texture == null || w < 16 || h < 16 || w > 8192 || h > 8192) return false;
            requestedWidth = w; requestedHeight = h; requestedSafe = safe;
            GreaDevelopmentViewport.Resize(w, h);
            return true;
        }

        static RenderTexture Texture => GreaDevelopmentViewport.Texture;
    }

    /// <summary>Redirects cameras and overlay canvases into the emulated viewport; created only when it is active.</summary>
    public sealed class GreaDevelopmentViewport : MonoBehaviour {
        internal static RenderTexture Texture;
        static GreaDevelopmentViewport instance;
        Camera overlay;
        int cameras, canvases;
        bool reported;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void Boot() {
            if (!GreaViewportScreen.Active || Texture != null) return;
            var host = new GameObject("GreaDevelopmentViewport") { hideFlags = HideFlags.HideAndDontSave };
            DontDestroyOnLoad(host);
            host.AddComponent<GreaDevelopmentViewport>();
        }

        void Awake() {
            instance = this;
            Texture = new RenderTexture(GreaViewportScreen.width, GreaViewportScreen.height, 24, RenderTextureFormat.ARGB32) {
                name = "GreaDevelopmentViewport"
            };
            Texture.Create();
            overlay = gameObject.AddComponent<Camera>();
            overlay.clearFlags = CameraClearFlags.Depth;
            overlay.cullingMask = 0;
            overlay.orthographic = true;
            overlay.depth = 1000000f;
            overlay.nearClipPlane = 0.1f;
            overlay.farClipPlane = 1000f;
            overlay.targetTexture = Texture;
            Canvas.preWillRenderCanvases += Redirect;
            RenderPipelineManager.beginCameraRendering += Emit;
            Redirect();
        }

        /// <summary>A Player without a window draws only when told to, and then a scriptable pipeline leaves the interface out.</summary>
        static void Emit(ScriptableRenderContext context, Camera camera) {
            if (Application.isBatchMode && camera.targetTexture == Texture) ScriptableRenderContext.EmitGeometryForCamera(camera);
        }

        // ---------- Universal Render Pipeline ----------

        const string Universal = "UnityEngine.Rendering.Universal.UniversalAdditionalCameraData";
        Camera below;

        /// <summary>The Universal pipeline clears the picture for every camera of its own, so the camera of the interface has to
        /// ride on the last camera of the scene. The pipeline is an optional package and is only reached by name.</summary>
        void Stack() {
            var pipeline = GraphicsSettings.currentRenderPipeline;
            var kind = pipeline == null ? null : pipeline.GetType().Assembly.GetType(Universal, false);
            if (kind == null) return;
            var type = kind.GetProperty("renderType");
            bool IsBase(Camera camera) => !camera.TryGetComponent(kind, out var data) || (int)type.GetValue(data) == 0;
            var last = Array.FindAll(Camera.allCameras, camera => camera != overlay && camera.targetTexture == Texture && camera.cullingMask != 0 && IsBase(camera))
                .OrderByDescending(camera => camera.depth).FirstOrDefault();
            if (last == below) return;
            List<Camera> StackOf(Camera camera) => kind.GetProperty("cameraStack").GetValue(Data(camera, kind)) as List<Camera>;
            if (below != null) StackOf(below)?.Remove(overlay);
            below = last;
            type.SetValue(Data(overlay, kind), Enum.ToObject(type.PropertyType, last == null ? 0 : 1));
            if (last != null) StackOf(last)?.Add(overlay);
        }

        static Component Data(Camera camera, Type kind) => camera.TryGetComponent(kind, out var data) ? data : camera.gameObject.AddComponent(kind);

        /// <summary>The cameras keep the texture, so only its size changes.</summary>
        internal static void Resize(int width, int height) {
            if (Texture.width == width && Texture.height == height) return;
            Texture.Release();
            Texture.width = width; Texture.height = height;
            Texture.Create();
            // A camera takes its aspect from the texture only when it is told to look again.
            foreach (var camera in Camera.allCameras)
                if (camera.targetTexture == Texture) { camera.targetTexture = null; camera.targetTexture = Texture; }
        }

        void OnDestroy() {
            Canvas.preWillRenderCanvases -= Redirect;
            RenderPipelineManager.beginCameraRendering -= Emit;
            if (Texture != null) { Texture.Release(); Destroy(Texture); Texture = null; }
            if (instance == this) instance = null;
        }

        void LateUpdate() => Redirect();

        /// <summary>A visible (non-batch) Player shows the viewport letterboxed in its window, so a foreground run
        /// can be watched while layout and captures stay at the requested size.</summary>
        void OnGUI() {
            if (Application.isBatchMode || Texture == null || Event.current.type != EventType.Repaint) return;
            GL.Clear(true, true, Color.black);
            var scale = Mathf.Min((float)Screen.width / Texture.width, (float)Screen.height / Texture.height);
            float w = Texture.width * scale, h = Texture.height * scale;
            GUI.DrawTexture(new Rect((Screen.width - w) * 0.5f, (Screen.height - h) * 0.5f, w, h), Texture,
                ScaleMode.StretchToFill, false);
        }

        void Redirect() {
            if (Texture == null) return;
            foreach (var camera in Camera.allCameras) {
                if (camera == overlay || camera.targetTexture != null) continue;
                camera.targetTexture = Texture;
                cameras++;
            }
            foreach (var canvas in FindObjectsByType<Canvas>(FindObjectsInactive.Exclude, FindObjectsSortMode.None)) {
                if (!canvas.isRootCanvas) continue;
                var drawnByScreen = canvas.renderMode == RenderMode.ScreenSpaceOverlay ||
                    canvas.renderMode == RenderMode.ScreenSpaceCamera && canvas.worldCamera == null;
                if (!drawnByScreen) continue;
                // Overlay canvases draw after every camera; the viewport camera has the highest depth, and canvases
                // sharing it keep their sorting layer and order.
                canvas.renderMode = RenderMode.ScreenSpaceCamera;
                canvas.worldCamera = overlay;
                canvas.planeDistance = 100f;
                overlay.cullingMask |= 1 << canvas.gameObject.layer;
                canvases++;
            }
            Stack();
            if (!reported && (cameras > 0 || canvases > 0)) {
                reported = true;
                Debug.Log("GREA-VIEWPORT " + Status());
            }
        }

        /// <summary>JSON line with the requested and actual sizes, for run receipts.</summary>
        public static string Status() {
            var self = instance;
            return "{\"requested\":[" + GreaViewportScreen.width + "," + GreaViewportScreen.height + "]" +
                ",\"hostScreen\":[" + Screen.width + "," + Screen.height + "]" +
                ",\"dpi\":" + Screen.dpi.ToString(System.Globalization.CultureInfo.InvariantCulture) +
                ",\"active\":" + (GreaViewportScreen.Active ? "true" : "false") +
                ",\"texture\":" + (Texture != null ? "[" + Texture.width + "," + Texture.height + "]" : "null") +
                ",\"redirectedCameras\":" + (self != null ? self.cameras : 0) +
                ",\"redirectedCanvases\":" + (self != null ? self.canvases : 0) + "}";
        }

        /// <summary>Draws the redirected cameras now. A batch-mode Player does not present frames, so without this the
        /// viewport stays empty; a visible Player has already drawn it.</summary>
        public static void Draw() {
            if (Texture == null || !Application.isBatchMode) return;
            Canvas.ForceUpdateCanvases();
            var drawn = Array.FindAll(Camera.allCameras, camera => camera.targetTexture == Texture);
            Array.Sort(drawn, (left, right) => left.depth.CompareTo(right.depth));
            foreach (var camera in drawn) camera.Render();
        }

        /// <summary>Copies the viewport into a new texture; null when the viewport is not active.</summary>
        public static Texture2D Capture() {
            if (Texture == null) return null;
            var previous = RenderTexture.active;
            try {
                RenderTexture.active = Texture;
                var frame = new Texture2D(Texture.width, Texture.height, TextureFormat.RGB24, false);
                frame.ReadPixels(new Rect(0, 0, Texture.width, Texture.height), 0, 0);
                frame.Apply();
                return frame;
            } finally {
                RenderTexture.active = previous;
            }
        }
    }
}
