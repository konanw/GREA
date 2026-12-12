using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Grea.Game.Contracts;
using Grea.Game.UGUI;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace WindowVisual
{
    // Drives the framework's uGUI windows through open, stack, overlay, a pointer tap on the modal, a screen window
    // and close; after each step the camera and the canvas render into one offscreen 750x1334 target, read back as
    // PNG with the window states and pixel samples. Output goes to GREA_WINDOW_VISUAL_OUT (or the persistent data path).
    public sealed class WindowVisualRun : MonoBehaviour
    {
        const int Width = 750, Height = 1334;
        static readonly Color Background = new Color(.92f, .92f, .92f), Grid = new Color(.2f, .2f, .2f);

        sealed class Host : UguiWindowHost
        {
            public WindowNavigator Navigator;
            readonly Font font;
            public Host(RectTransform container, Font font) : base(container) { this.font = font; }
            public override string NameOf(int id) => "Window" + id;
            public override Task<IWindowView> LoadView(WindowDefinition definition)
            {
                var spec = Specs[definition.Id];
                var root = new GameObject("View" + definition.Id, typeof(RectTransform));
                var rect = (RectTransform)root.transform;
                rect.anchorMin = spec.Min; rect.anchorMax = spec.Max; rect.offsetMin = rect.offsetMax = Vector2.zero;
                root.AddComponent<Image>().color = spec.Color;
                var label = new GameObject("Label", typeof(RectTransform)).AddComponent<Text>();
                label.transform.SetParent(root.transform, false);
                var lr = (RectTransform)label.transform; lr.anchorMin = Vector2.zero; lr.anchorMax = Vector2.one; lr.offsetMin = lr.offsetMax = Vector2.zero;
                label.font = font; label.fontSize = 56; label.alignment = TextAnchor.MiddleCenter; label.color = Color.white; label.text = spec.Label;
                var view = root.AddComponent<UguiWindowView>();
                view.Navigator = Navigator;
                view.WindowId = definition.Id;
                return Task.FromResult<IWindowView>(view);
            }
        }

        struct Spec { public string Label; public Color Color; public Vector2 Min, Max; public WindowViewType Type; }
        static readonly Dictionary<int, Spec> Specs = new Dictionary<int, Spec>
        {
            [1] = new Spec { Label = "1 Single", Color = new Color(.15f, .35f, .85f), Min = new Vector2(.1f, .3f), Max = new Vector2(.9f, .7f), Type = WindowViewType.Single },
            [2] = new Spec { Label = "2 Single", Color = new Color(.9f, .5f, .1f), Min = new Vector2(.2f, .35f), Max = new Vector2(.8f, .65f), Type = WindowViewType.Single },
            [3] = new Spec { Label = "3 Upon", Color = new Color(.1f, .65f, .3f), Min = new Vector2(.25f, .72f), Max = new Vector2(.75f, .88f), Type = WindowViewType.Upon },
            [4] = new Spec { Label = "4 Screen", Color = new Color(.75f, .1f, .15f), Min = Vector2.zero, Max = Vector2.one, Type = WindowViewType.Screen },
        };

        [Serializable] public sealed class Sample { public string name; public int x, y; public string rgb; }
        [Serializable] public sealed class Frame
        {
            public string step, file; public List<string> open = new List<string>(); public bool modalActive; public float modalAlpha;
            public string modalBelow; public List<Sample> samples = new List<Sample>(); public string hit;
        }
        [Serializable] public sealed class Report
        {
            public string graphicsDevice, unity, platform; public bool batchMode, focusedAtStart, focusedAtEnd, runInBackground;
            public int width = Width, height = Height; public List<Frame> frames = new List<Frame>(); public List<string> errors = new List<string>();
        }

        readonly Report report = new Report();
        Camera view;
        RenderTexture target;
        WindowNavigator nav;
        GameObject modalObject;
        string output;

        static readonly (string name, int x, int y)[] Points =
        {
            ("corner", 20, 20), ("center", 375, 667), ("upon", 375, 1067), ("window1-edge", 110, 667),
        };

        void Awake()
        {
            Application.runInBackground = true;
            Application.logMessageReceived += (text, stack, type) => { if (type == LogType.Error || type == LogType.Exception) report.errors.Add(text.Split('\n')[0]); };
        }

        IEnumerator Start()
        {
            output = Environment.GetEnvironmentVariable("GREA_WINDOW_VISUAL_OUT");
            if (string.IsNullOrEmpty(output)) output = Path.Combine(Application.persistentDataPath, "window-visual");
            Directory.CreateDirectory(output);
            report.graphicsDevice = SystemInfo.graphicsDeviceType.ToString();
            report.unity = Application.unityVersion; report.platform = Application.platform.ToString();
            report.batchMode = Application.isBatchMode; report.focusedAtStart = Application.isFocused; report.runInBackground = Application.runInBackground;

            target = new RenderTexture(Width, Height, 24, RenderTextureFormat.ARGB32);
            view = new GameObject("Camera").AddComponent<Camera>();
            view.clearFlags = CameraClearFlags.SolidColor; view.backgroundColor = Background; view.targetTexture = target; view.orthographic = true;
            new GameObject("EventSystem", typeof(EventSystem));
            var canvasObject = new GameObject("Canvas", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
            var canvas = canvasObject.GetComponent<Canvas>();
            canvas.renderMode = RenderMode.ScreenSpaceCamera; canvas.worldCamera = view; canvas.planeDistance = 10;
            var scaler = canvasObject.GetComponent<CanvasScaler>();
            scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize; scaler.referenceResolution = new Vector2(Width, Height);
            // A grid under the windows, so the modal's dimming shows.
            for (int i = 0; i < 10; i++)
            {
                var line = new GameObject("Grid" + i, typeof(RectTransform)).AddComponent<Image>();
                line.transform.SetParent(canvas.transform, false); line.color = Grid; line.raycastTarget = false;
                var lr = (RectTransform)line.transform; lr.anchorMin = new Vector2(i / 10f, 0); lr.anchorMax = new Vector2(i / 10f, 1); lr.sizeDelta = new Vector2(6, 0);
            }
            var container = new GameObject("Windows", typeof(RectTransform));
            container.transform.SetParent(canvas.transform, false);
            var cr = (RectTransform)container.transform; cr.anchorMin = Vector2.zero; cr.anchorMax = Vector2.one; cr.offsetMin = cr.offsetMax = Vector2.zero;
            var host = new Host(cr, Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf"));
            nav = new WindowNavigator(host);
            host.Navigator = nav;
            foreach (var pair in Specs)
                nav.RegistView(pair.Key, null, .75, null, true, pair.Value.Type, false, null, WindowOptions.Default);

            yield return Capture("0-empty");
            yield return Step(nav.AddView(1), "1-open-single");
            yield return Step(nav.AddView(2), "2-second-single");
            yield return Step(nav.AddView(3), "3-upon-over-single");
            // A tap on the modal, outside the windows, through the event system: it reaches what is on top there.
            var tap = Tap(new Vector2(375, 120));
            yield return Settle();
            yield return Capture("4-tap-modal", tap);
            yield return Step(nav.AddView(4), "5-screen");
            yield return Step(nav.HideView(4), "6-closed");
            report.focusedAtEnd = Application.isFocused;
            File.WriteAllText(Path.Combine(output, "window-visual.json"), JsonUtility.ToJson(report, true));
            Application.Quit();
        }

        string Tap(Vector2 position)
        {
            var data = new PointerEventData(EventSystem.current) { position = position, button = PointerEventData.InputButton.Left };
            var hits = new List<RaycastResult>();
            EventSystem.current.RaycastAll(data, hits);
            if (hits.Count == 0) return "nothing";
            var hit = hits[0].gameObject;
            data.pointerPress = ExecuteEvents.GetEventHandler<IPointerClickHandler>(hit);
            ExecuteEvents.ExecuteHierarchy(hit, data, ExecuteEvents.pointerDownHandler);
            ExecuteEvents.ExecuteHierarchy(hit, data, ExecuteEvents.pointerUpHandler);
            ExecuteEvents.ExecuteHierarchy(hit, data, ExecuteEvents.pointerClickHandler);
            return hit.name;
        }

        IEnumerator Settle() { yield return new WaitForSecondsRealtime(.6f); yield return null; }

        IEnumerator Step(Task task, string name)
        {
            for (int i = 0; i < 600 && !task.IsCompleted; i++) yield return null;
            if (!task.IsCompleted) report.errors.Add(name + ": step did not finish");
            else if (task.IsFaulted) report.errors.Add(name + ": " + task.Exception.GetBaseException().Message);
            yield return Settle();
            yield return Capture(name);
        }

        IEnumerator Capture(string name, string hit = null)
        {
            yield return null;
            view.Render();
            var previous = RenderTexture.active;
            RenderTexture.active = target;
            var image = new Texture2D(Width, Height, TextureFormat.RGB24, false);
            image.ReadPixels(new Rect(0, 0, Width, Height), 0, 0);
            image.Apply();
            RenderTexture.active = previous;
            var frame = new Frame { step = name, file = name + ".png", hit = hit };
            File.WriteAllBytes(Path.Combine(output, frame.file), image.EncodeToPNG());
            foreach (var id in Specs.Keys) if (nav.IsOpen(id)) frame.open.Add("Window" + id);
            if (!modalObject && nav.ModalBlocker != null) modalObject = ((UguiWindowNode)nav.ModalBlocker).GameObject;
            if (modalObject)
            {
                frame.modalActive = modalObject.activeInHierarchy;
                frame.modalAlpha = modalObject.GetComponent<CanvasGroup>() ? modalObject.GetComponent<CanvasGroup>().alpha : -1;
                var parent = modalObject.transform.parent;
                if (parent && frame.modalActive && modalObject.transform.GetSiblingIndex() + 1 < parent.childCount)
                    frame.modalBelow = parent.GetChild(modalObject.transform.GetSiblingIndex() + 1).name;
            }
            foreach (var (pointName, x, y) in Points)
            {
                var c = image.GetPixel(x, y);
                frame.samples.Add(new Sample { name = pointName, x = x, y = y, rgb = ((int)(c.r * 255)) + "," + ((int)(c.g * 255)) + "," + ((int)(c.b * 255)) });
            }
            Destroy(image);
            report.frames.Add(frame);
        }
    }
}
