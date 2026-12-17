// GREA development play probe: runtime half. Compiled only inside the Unity Editor (asmdef define constraint
// UNITY_EDITOR), so it never reaches a Player build. It feeds uGUI input modules that read the legacy Input
// Manager through BaseInput, without touching the OS pointer, keyboard or focus.
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using UnityEngine.EventSystems;

namespace GreaDevelopment.PlayProbe
{
    /// Pointer state seen by every BaseInputModule while the probe owns input.
    public sealed class GreaPlayInput : BaseInput
    {
        public static Vector2 Position { get; internal set; }
        public static bool Pressed { get; internal set; }
        public static bool WasPressed { get; internal set; }

        public override bool mousePresent => true;
        public override Vector2 mousePosition => Position;
        public override Vector2 mouseScrollDelta => Vector2.zero;
        public override bool touchSupported => false;
        public override int touchCount => 0;
        public override Touch GetTouch(int index) => default;
        public override bool GetMouseButtonDown(int button) => button == 0 && Pressed && !WasPressed;
        public override bool GetMouseButtonUp(int button) => button == 0 && !Pressed && WasPressed;
        public override bool GetMouseButton(int button) => button == 0 && Pressed;
        public override float GetAxisRaw(string axisName) => 0f;
        public override bool GetButtonDown(string buttonName) => false;
        public override string compositionString => string.Empty;
        public override IMECompositionMode imeCompositionMode { get => IMECompositionMode.Auto; set { } }
        public override Vector2 compositionCursorPos { get => Vector2.zero; set { } }
    }

    /// Advances one queued pointer state per frame before the EventSystem runs, and captures frames.
    [DefaultExecutionOrder(-32000)]
    public sealed class GreaPlayDriver : MonoBehaviour
    {
        public struct PointerState { public Vector2 position; public bool pressed; }

        readonly Queue<PointerState> queue = new Queue<PointerState>();
        GreaPlayInput input;
        public int AppliedStates { get; private set; }
        public int RoutedModules { get; private set; }
        public bool Idle => queue.Count == 0 && settleFrames <= 0;
        /// Pointer states queued and not applied yet.
        public int Pending => queue.Count;
        int settleFrames;

        public static GreaPlayDriver Ensure()
        {
            var existing = FindAnyObjectByType<GreaPlayDriver>();
            if (existing != null) return existing;
            var host = new GameObject("GreaDevelopmentPlayProbe") { hideFlags = HideFlags.HideInHierarchy };
            DontDestroyOnLoad(host);
            var driver = host.AddComponent<GreaPlayDriver>();
            driver.input = host.AddComponent<GreaPlayInput>();
            return driver;
        }

        public void Enqueue(IEnumerable<PointerState> states)
        {
            foreach (var state in states) queue.Enqueue(state);
            settleFrames = 2; // Let the EventSystem and the handlers it calls run after the last state.
        }

        void Update()
        {
            GreaPlayInput.WasPressed = GreaPlayInput.Pressed;
            if (queue.Count > 0)
            {
                var state = queue.Dequeue();
                GreaPlayInput.Position = state.position;
                GreaPlayInput.Pressed = state.pressed;
                AppliedStates++;
            }
            else if (settleFrames > 0) settleFrames--;
            Route();
        }

        void Route()
        {
            // The Editor drops uGUI events while the application has no focus; a batch Editor never gains it.
            var system = EventSystem.current;
            if (system != null && !system.isFocused) system.SendMessage("OnApplicationFocus", true, SendMessageOptions.DontRequireReceiver);
            int routed = 0;
            foreach (var module in FindObjectsByType<BaseInputModule>(FindObjectsSortMode.None))
            {
                if (module.inputOverride != input) module.inputOverride = input;
                routed++;
            }
            RoutedModules = routed;
        }

        /// Renders the current frame off-screen at the screen size. Safe outside the player loop: a batch Editor has
        /// no end-of-frame for coroutines to wait on.
        public Texture2D Capture()
        {
            try { var size = ViewSize(); return Render(size.x, size.y); }
            catch (Exception error) { Debug.LogWarning("GREA play probe capture failed: " + error.Message); return null; }
        }

        /// Pixel size the game renders at. A batch Editor with a Play Mode rendering resolution reports its host
        /// window in Screen, while the cameras render at the requested resolution.
        public static Vector2Int ViewSize()
        {
            var viewport = ViewportTexture();
            if (viewport != null) return new Vector2Int(viewport.width, viewport.height);
            int width = 0, height = 0;
            foreach (var camera in Camera.allCameras)
            {
                if (camera.targetTexture != null) continue;
                width = Mathf.Max(width, Mathf.RoundToInt(camera.pixelRect.xMax));
                height = Mathf.Max(height, Mathf.RoundToInt(camera.pixelRect.yMax));
            }
            return width > 0 && height > 0 ? new Vector2Int(width, height) : new Vector2Int(Screen.width, Screen.height);
        }

        // An emulated viewport (GreaViewport assembly, GREA_VIEWPORT) already draws every camera and canvas into one
        // texture; found by name so builds without that assembly are unaffected.
        static Func<RenderTexture> viewportTexture;
        static RenderTexture ViewportTexture()
        {
            if (viewportTexture == null)
            {
                var property = Type.GetType("GreaDevelopment.Tools.GreaViewportScreen, GreaViewport")?.GetProperty("Target");
                viewportTexture = property != null
                    ? (Func<RenderTexture>)(() => property.GetValue(null) as RenderTexture)
                    : () => null;
            }
            return viewportTexture();
        }

        static Texture2D ReadViewport(RenderTexture viewport, int width, int height)
        {
            var target = RenderTexture.GetTemporary(width, height, 0, RenderTextureFormat.ARGB32);
            var previous = RenderTexture.active;
            try
            {
                Graphics.Blit(viewport, target);
                RenderTexture.active = target;
                var frame = new Texture2D(width, height, TextureFormat.RGB24, false);
                frame.ReadPixels(new Rect(0, 0, width, height), 0, 0);
                frame.Apply();
                return frame;
            }
            finally
            {
                RenderTexture.active = previous;
                RenderTexture.ReleaseTemporary(target);
            }
        }

        // Off-screen frame: the scene cameras in depth order, then the overlay canvases, which no camera draws, lent
        // to a capture camera for this one render and handed back. Does not need the ScreenCapture module.
        public static Texture2D Render(int width, int height)
        {
            if (width <= 0 || height <= 0) return null;
            var viewport = ViewportTexture();
            if (viewport != null)
            {
                // A batch-mode Player does not present frames, so the redirected cameras have not drawn into the
                // viewport; render them (overlay camera last, by depth) before reading it.
                Canvas.ForceUpdateCanvases();
                foreach (var camera in Camera.allCameras.Where(c => c.targetTexture == viewport).OrderBy(c => c.depth))
                    camera.Render();
                return ReadViewport(viewport, width, height);
            }
            var target = RenderTexture.GetTemporary(width, height, 24, RenderTextureFormat.ARGB32);
            var previous = RenderTexture.active;
            var lent = new List<(Canvas canvas, Camera camera, float plane)>();
            var host = new GameObject("GreaDevelopmentPlayCapture") { hideFlags = HideFlags.HideAndDontSave };
            try
            {
                RenderTexture.active = target;
                GL.Clear(true, true, Color.black);
                foreach (var camera in Camera.allCameras.Where(c => c.enabled && c.targetTexture == null).OrderBy(c => c.depth))
                {
                    camera.targetTexture = target;
                    try { camera.Render(); } finally { camera.targetTexture = null; }
                }
                var overlays = FindObjectsByType<Canvas>(FindObjectsSortMode.None)
                    .Where(c => c.isRootCanvas && c.isActiveAndEnabled && c.renderMode == RenderMode.ScreenSpaceOverlay).ToList();
                if (overlays.Count > 0)
                {
                    var capture = host.AddComponent<Camera>();
                    capture.enabled = false;
                    capture.clearFlags = CameraClearFlags.Nothing;
                    capture.orthographic = true;
                    capture.cullingMask = overlays.Aggregate(0, (mask, c) => mask | 1 << c.gameObject.layer);
                    capture.nearClipPlane = 0.1f; capture.farClipPlane = 1000f;
                    capture.targetTexture = target;
                    foreach (var canvas in overlays)
                    {
                        lent.Add((canvas, canvas.worldCamera, canvas.planeDistance));
                        canvas.renderMode = RenderMode.ScreenSpaceCamera;
                        canvas.worldCamera = capture;
                        canvas.planeDistance = 100f;
                    }
                    Canvas.ForceUpdateCanvases();
                    capture.Render();
                }
                var frame = new Texture2D(width, height, TextureFormat.RGB24, false);
                frame.ReadPixels(new Rect(0, 0, width, height), 0, 0);
                frame.Apply();
                return frame;
            }
            finally
            {
                foreach (var (canvas, camera, plane) in lent)
                {
                    if (canvas == null) continue;
                    canvas.renderMode = RenderMode.ScreenSpaceOverlay;
                    canvas.worldCamera = camera;
                    canvas.planeDistance = plane;
                }
                if (lent.Count > 0) Canvas.ForceUpdateCanvases();
                RenderTexture.active = previous;
                RenderTexture.ReleaseTemporary(target);
                DestroyImmediate(host);
            }
        }
    }
}
