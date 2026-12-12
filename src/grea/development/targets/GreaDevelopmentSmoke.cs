// QA-only macOS Player runtime. Compile beside GreaDevelopmentPlayInput and the project adapter.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using GreaDevelopment.PlayProbe;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.Rendering;

namespace GreaDevelopment.Smoke
{
    public abstract class SmokeAdapter
    {
        public abstract bool IsReady { get; }
        public virtual UnityEngine.UI.Button NextEntryButton() => null;
        public virtual IEnumerable<SmokeCase> Buttons() => Array.Empty<SmokeCase>();
        public virtual IEnumerable<SmokeCase> Windows() => Array.Empty<SmokeCase>();
        public abstract IEnumerable<string> ActiveWindows();
        public abstract void RestoreBaseline(IReadOnlyList<string> opened);
        public virtual float EntryTimeoutSeconds => 600;
        public virtual float SettleSeconds => 3;
        public virtual float BetweenCasesSeconds => 1;
        // Called on a Unity log thread. Return an ID only for a recognized diagnostic.
        public virtual string MissingResource(string message) => null;
    }

    public sealed class SmokeCase
    {
        public string Id { get; }
        internal Func<UnityEngine.UI.Button> Button { get; }
        internal Action Open { get; }

        public SmokeCase(string id, Func<UnityEngine.UI.Button> button) { Id = id; Button = button; }
        public SmokeCase(string id, Action open) { Id = id; Open = open; }
    }

    public sealed class SmokeRunner : MonoBehaviour
    {
        const string Contract = "grea-qa-player-smoke/1";

        [Serializable] sealed class Command { public string op; public string[] excludedIds, expectedIds; }
        [Serializable] sealed class Hello
        {
            public string status = "ok", contract = Contract, graphics, persistentDataPath, buildGUID;
            public bool batchMode;
            public int[] screen;
            public int pid, frontmostPid;
            public float dpi;
        }
        [Serializable] sealed class Ack { public string status = "ok"; }
        [Serializable] sealed class Plan { public string[] ids; }
        [Serializable] sealed class Completion { public string status, error; }
        [Serializable] sealed class CaseResult
        {
            public string id, kind, status = "observed", reason, startUtc, endUtc, screenshot;
            public string[] opened = Array.Empty<string>(), errors = Array.Empty<string>(), missing = Array.Empty<string>();
            public int pointerStates, frontmostPid, frontmostPidAfter;
            public bool unityFocused;
        }

        static SmokeAdapter adapter;
        public static void Register(SmokeAdapter value)
        {
            if (adapter != null || value == null) throw new InvalidOperationException("Register exactly one smoke adapter");
            adapter = value;
        }

        string stage, kind;
        int processId;
        GreaPlayDriver pointer;
        readonly object logGate = new object();
        readonly List<string> errors = new List<string>(), missing = new List<string>();
        bool recording;

#if UNITY_STANDALONE_OSX && !UNITY_EDITOR
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Boot()
        {
            var stage = Environment.GetEnvironmentVariable("GREA_DEVELOPMENT_PLAY_PROBE");
            var mode = Environment.GetEnvironmentVariable("GREA_QA_SMOKE_MODE");
            if (string.IsNullOrEmpty(stage) || (mode != "entry" && mode != "windows")) return;
            Application.runInBackground = true;
            var host = new GameObject("GreaSmokeRunner") { hideFlags = HideFlags.HideAndDontSave };
            DontDestroyOnLoad(host);
            var runner = host.AddComponent<SmokeRunner>();
            runner.stage = stage;
            runner.kind = mode == "entry" ? "button" : "window";
        }
#endif

        IEnumerator Start()
        {
            Application.logMessageReceivedThreaded += OnLog;
            using (var process = Process.GetCurrentProcess()) processId = process.Id;
            var commandFile = Path.Combine(stage, "commands", "000001.json");
            while (!File.Exists(commandFile)) yield return null;
            if (JsonUtility.FromJson<Command>(File.ReadAllText(commandFile)).op != "hello")
            { Finish("Expected hello"); yield break; }
            var viewport = GreaPlayDriver.ViewSize();
            Write("responses/000001.json", new Hello
            {
                graphics = SystemInfo.graphicsDeviceType.ToString(), batchMode = Application.isBatchMode,
                screen = new[] { viewport.x, viewport.y }, dpi = Screen.dpi, buildGUID = Application.buildGUID,
                persistentDataPath = Application.persistentDataPath, pid = processId, frontmostPid = FrontmostPid()
            });
            commandFile = Path.Combine(stage, "commands", "000002.json");
            while (!File.Exists(commandFile)) yield return null;
            var request = JsonUtility.FromJson<Command>(File.ReadAllText(commandFile));
            if (request.op != "smoke-start")
            { Finish("Expected smoke-start"); yield break; }
            Write("responses/000002.json", new Ack());
            yield return Guard(Run(request.excludedIds ?? Array.Empty<string>(), request.expectedIds));
        }

        IEnumerator Guard(IEnumerator routine)
        {
            // Yield only Unity wait instructions or null so exceptions return a terminal receipt.
            try
            {
                while (true)
                {
                    bool next;
                    try { next = routine.MoveNext(); }
                    catch (Exception error) { Finish(Describe(error)); yield break; }
                    if (!next) break;
                    yield return routine.Current;
                }
                Finish(null);
            }
            finally { (routine as IDisposable)?.Dispose(); }
        }

        IEnumerator Run(string[] excluded, string[] expected)
        {
            if (adapter == null) throw new InvalidOperationException("Smoke adapter was not registered");
            if (SystemInfo.graphicsDeviceType != GraphicsDeviceType.Metal)
                throw new InvalidOperationException("Smoke requires Metal");
            var readyTimeout = adapter.EntryTimeoutSeconds;
            var settle = adapter.SettleSeconds;
            var between = adapter.BetweenCasesSeconds;
            if (!(readyTimeout > 0 && readyTimeout <= 14400 && settle >= 0 && settle <= 60 && between >= 0 && between <= 60))
                throw new InvalidOperationException("Invalid smoke timing");
            BackgroundSample();
            pointer = GreaPlayDriver.Ensure();
            var deadline = Time.realtimeSinceStartupAsDouble + readyTimeout;
            var clicked = new HashSet<UnityEngine.UI.Button>();
            var route = new List<RaycastResult>();
            while (!adapter.IsReady)
            {
                if (Time.realtimeSinceStartupAsDouble >= deadline)
                    throw new TimeoutException("Project entry readiness was not reached");
                var button = adapter.NextEntryButton();
                if (button != null && !clicked.Contains(button) && TryPoint(button, route, out var point))
                {
                    QueueClick(point);
                    clicked.Add(button);
                    while (!pointer.Idle) yield return null;
                }
                yield return null;
            }

            var cases = (kind == "button" ? adapter.Buttons() : adapter.Windows()).ToArray();
            var ids = new HashSet<string>(StringComparer.Ordinal);
            if (cases.Length == 0 || cases.Length > 10000 || cases.Any(item => item == null ||
                string.IsNullOrWhiteSpace(item.Id) || item.Id.Length > 512 || !ids.Add(item.Id) ||
                (kind == "button" ? item.Button == null : item.Open == null)) ||
                excluded.Any(id => !ids.Contains(id)))
                throw new InvalidOperationException("Expected a nonempty smoke plan with unique stable IDs and the requested case kind");
            var ordered = cases.Select(item => item.Id).ToArray();
            if (expected != null && expected.Length != 0 && !expected.SequenceEqual(ordered, StringComparer.Ordinal))
                throw new InvalidOperationException("The project smoke plan changed between attempts");
            Write("plan.json", new Plan { ids = ordered });
            var skip = new HashSet<string>(excluded, StringComparer.Ordinal);
            Directory.CreateDirectory(Path.Combine(stage, "cases"));

            for (int index = 0; index < cases.Length; ++index)
            {
                var item = cases[index];
                if (skip.Contains(item.Id)) continue;
                var file = (index + 1).ToString("D5");
                var row = new CaseResult
                {
                    id = item.Id, kind = kind, startUtc = Utc(), frontmostPid = BackgroundSample(),
                    unityFocused = Application.isFocused
                };
                var before = ActiveWindows();
                var statesBefore = pointer.AppliedStates;
                Write("pending.json", row);
                BeginRecording();
                try
                {
                    if (kind == "window") item.Open();
                    else if (!(EventSystem.current?.currentInputModule is StandaloneInputModule))
                    { row.status = "failed"; row.reason = "Legacy StandaloneInputModule is not active"; }
                    else if (TryPoint(item.Button(), route, out var point)) QueueClick(point);
                    else { row.status = "skipped"; row.reason = "Button absent, disabled, outside viewport or obscured"; }
                }
                catch (Exception error) { row.status = "failed"; row.reason = Describe(error); }

                if (row.status != "skipped")
                {
                    while (!pointer.Idle) yield return null;
                    yield return new WaitForSecondsRealtime(settle);
                    row.opened = ActiveWindows().Except(before, StringComparer.Ordinal).ToArray();
                    if (kind == "window" && !row.opened.Contains(item.Id))
                    {
                        row.status = "failed";
                        if (string.IsNullOrEmpty(row.reason)) row.reason = "Window did not become newly visible";
                    }
                    row.pointerStates = pointer.AppliedStates - statesBefore;
                    try { row.screenshot = Capture(file); }
                    catch (Exception error)
                    {
                        row.status = "failed";
                        row.reason = string.Join("; ", new[] {row.reason, Describe(error)}.Where(value => !string.IsNullOrEmpty(value)));
                    }
                }
                row.endUtc = Utc();
                row.frontmostPidAfter = BackgroundSample();
                EndRecording(row);
                try { adapter.RestoreBaseline(row.opened); }
                catch (Exception error)
                {
                    row.status = "failed";
                    row.errors = row.errors.Concat(new[] { Describe(error) }).ToArray();
                    Write("cases/" + file + ".json", row);
                    File.Delete(Path.Combine(stage, "pending.json"));
                    throw;
                }
                Write("cases/" + file + ".json", row);
                File.Delete(Path.Combine(stage, "pending.json"));
                yield return new WaitForSecondsRealtime(between);
            }
        }

        HashSet<string> ActiveWindows() => new HashSet<string>(adapter.ActiveWindows(), StringComparer.Ordinal);

        static bool TryPoint(UnityEngine.UI.Button button, List<RaycastResult> hits, out Vector2 point)
        {
            point = default;
            if (button == null || !button.isActiveAndEnabled || !button.IsInteractable()) return false;
            var system = EventSystem.current;
            if (system == null || !(system.currentInputModule is StandaloneInputModule module) || !module.isActiveAndEnabled)
                return false;
            var rect = (RectTransform)button.transform;
            var canvas = button.GetComponentInParent<Canvas>()?.rootCanvas;
            if (canvas == null) return false;
            var camera = canvas.renderMode == RenderMode.ScreenSpaceOverlay ? null : canvas.worldCamera;
            if (canvas.renderMode != RenderMode.ScreenSpaceOverlay && camera == null) return false;
            point = RectTransformUtility.WorldToScreenPoint(camera, rect.TransformPoint(rect.rect.center));
            var size = GreaPlayDriver.ViewSize();
            if (!(point.x >= 0 && point.x <= size.x - 1 && point.y >= 0 && point.y <= size.y - 1)) return false;
            system.RaycastAll(new PointerEventData(system) { position = point }, hits);
            return hits.Count != 0 &&
                ExecuteEvents.GetEventHandler<IPointerDownHandler>(hits[0].gameObject) == button.gameObject &&
                ExecuteEvents.GetEventHandler<IPointerClickHandler>(hits[0].gameObject) == button.gameObject;
        }

        void QueueClick(Vector2 point)
        {
            BackgroundSample();
            pointer.Enqueue(new[]
            {
                new GreaPlayDriver.PointerState { position = point },
                new GreaPlayDriver.PointerState { position = point, pressed = true },
                new GreaPlayDriver.PointerState { position = point }
            });
        }

        string Capture(string file)
        {
            var frame = pointer.Capture();
            if (frame == null) throw new InvalidOperationException("Offscreen capture failed");
            try
            {
                var relative = "cases/" + file + ".png";
                File.WriteAllBytes(Path.Combine(stage, relative), frame.EncodeToPNG());
                return relative;
            }
            finally { Destroy(frame); }
        }

        void BeginRecording()
        {
            lock (logGate) { errors.Clear(); missing.Clear(); recording = true; }
        }

        void EndRecording(CaseResult row)
        {
            lock (logGate)
            {
                recording = false;
                row.errors = errors.ToArray();
                row.missing = missing.ToArray();
            }
        }

        void OnLog(string message, string stack, LogType type)
        {
            lock (logGate)
            {
                if (!recording) return;
                if (type == LogType.Error || type == LogType.Assert || type == LogType.Exception)
                    Add(errors, message + " @ " + (stack ?? "").Split('\n').FirstOrDefault(), 32);
                try { Add(missing, adapter.MissingResource(message), 64); }
                catch (Exception error) { Add(errors, Describe(error), 32); }
            }
        }

        static void Add(List<string> list, string value, int limit)
        {
            if (list.Count >= limit || string.IsNullOrEmpty(value)) return;
            value = value.Substring(0, Math.Min(value.Length, 1024));
            if (!list.Contains(value)) list.Add(value);
        }

        void OnDestroy() { Application.logMessageReceivedThreaded -= OnLog; }

        void Write(string relative, object value)
        {
            var path = Path.Combine(stage, relative);
            var temp = path + ".tmp";
            File.WriteAllText(temp, JsonUtility.ToJson(value), new UTF8Encoding(false));
            File.Move(temp, path);
        }

        void Finish(string error)
        {
            Write("smoke-completion.json", new Completion { status = error == null ? "completed" : "failed", error = error });
            Application.Quit(error == null ? 0 : 2);
        }

        static string Utc() => DateTime.UtcNow.ToString("O");
        static string Describe(Exception error) => error.GetType().Name + ": " + error.Message;

        int BackgroundSample()
        {
            var frontmost = FrontmostPid();
            if (frontmost <= 0 || frontmost == processId)
                throw new InvalidOperationException("Could not confirm Player is outside the foreground");
            return frontmost;
        }

        const string ObjC = "/usr/lib/libobjc.A.dylib";
        [DllImport(ObjC, EntryPoint = "objc_getClass")] static extern IntPtr GetClass(string name);
        [DllImport(ObjC, EntryPoint = "sel_registerName")] static extern IntPtr Selector(string name);
        [DllImport(ObjC, EntryPoint = "objc_msgSend")] static extern IntPtr SendId(IntPtr receiver, IntPtr selector);
        [DllImport(ObjC, EntryPoint = "objc_msgSend")] static extern int SendInt(IntPtr receiver, IntPtr selector);

        static int FrontmostPid()
        {
            try
            {
                var workspace = SendId(GetClass("NSWorkspace"), Selector("sharedWorkspace"));
                var application = SendId(workspace, Selector("frontmostApplication"));
                return SendInt(application, Selector("processIdentifier"));
            }
            catch (DllNotFoundException) { return 0; }
            catch (EntryPointNotFoundException) { return 0; }
        }
    }
}
