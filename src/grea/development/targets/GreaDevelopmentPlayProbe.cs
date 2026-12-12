// GREA development play probe: Editor half. Started with -executeMethod GreaDevelopment.PlayProbe.Editor.Probe.Run in a
// batch Editor that keeps its graphics device. It enters Play Mode on one scene and serves numbered JSON commands from
// <stage>/commands, answering each in <stage>/responses: observe named hierarchy paths, queue pointer states, feed bounded
// key events to a selected uGUI InputField through GreaDevelopmentLegacyUiText, capture the frame and write a hierarchy
// snapshot. It never edits assets or scenes and is inert without GREA_DEVELOPMENT_PLAY_PROBE.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

namespace GreaDevelopment.PlayProbe.Editor
{
    [InitializeOnLoad]
    public static class Probe
    {
        const string Key = "GreaDevelopmentPlayProbe";
        const string Contract = "grea-development-play-probe/1";

        [Serializable] class PointerStep { public float x, y; public bool pressed; }
        [Serializable] class TextAction { public string operation; public string text; }
        [Serializable] class TextRequest { public int schemaVersion; public string contract; public string backend; public string expectedEntityId; public TextAction[] actions; }
        [Serializable] class Command
        {
            public string op; public string name; public string[] targets; public PointerStep[] steps; public string entityId; public TextRequest uiText;
            // capture-sequence: frames per second of game time, frame count, optional screen crop [xMin,yMin,xMax,yMax]
            // (the screen space of inspect-tree `r`), optional node path that must be active before the first frame.
            public int fps; public int frames; public float[] crop; public string start; public int startFrames;
            // Node states per frame (state-NNNNN.json beside frame-NNNNN.png): hierarchy paths whose subtree is recorded
            // ("=<path>" records the node alone), extra component members "Type.member.member", no PNGs, a fixed
            // Time.timeScale during capture, real-time pacing to 1/fps per frame and an optional pseudo-unscaled clock.
            public string[] track; public string[] members; public bool noImages; public float timeScale; public bool pace;
            public string unscaledClock;
            // Instead of a click, a project QA hook (as op invoke) called on the frame before the first captured frame.
            public string invoke; public string[] invokeArgs;
        }

        static string stage;
        static int next = 1, errors, exceptions;
        static readonly List<string> firstErrors = new List<string>();
        static readonly HashSet<string> seenErrors = new HashSet<string>();
        static Command pending; static int pendingId;
        static System.Threading.Tasks.Task invokeTask; static string invokeResult, invokeError;
        static double lastCommand;

        static Probe()
        {
            stage = Environment.GetEnvironmentVariable("GREA_DEVELOPMENT_PLAY_PROBE");
            if (string.IsNullOrEmpty(stage)) return;
            Application.logMessageReceivedThreaded += Log;
            EditorApplication.update += Tick;
            EditorApplication.quitting += ReleaseCompilation;
            if (SessionState.GetBool(Key + ".waiting", false)) EditorApplication.update += EnterWhenSettled;
        }

        public static void Run()
        {
            if (string.IsNullOrEmpty(stage)) { ExitEditor(2); return; }
            Directory.CreateDirectory(Path.Combine(stage, "commands"));
            Directory.CreateDirectory(Path.Combine(stage, "responses"));
            var scene = Environment.GetEnvironmentVariable("GREA_DEVELOPMENT_PLAY_SCENE");
            if (string.IsNullOrEmpty(scene)) scene = EditorBuildSettings.scenes.FirstOrDefault(s => s.enabled)?.path;
            if (string.IsNullOrEmpty(scene) || !File.Exists(scene)) { Fatal("No scene to play: " + scene); return; }
            SessionState.SetString(Key + ".scene", scene);
            SessionState.SetInt(Key + ".next", 1);
            // Play only once imports and compilation have settled: a recompile inside Play Mode reloads the domain.
            AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
            settledSince = 0;
            SessionState.SetBool(Key + ".waiting", true);
            EditorApplication.update += EnterWhenSettled;
        }

        static double settledSince;

        static void EnterWhenSettled()
        {
            var now = EditorApplication.timeSinceStartup;
            if (EditorApplication.isCompiling || EditorApplication.isUpdating) { settledSince = 0; return; }
            if (settledSince == 0) { settledSince = now; return; }
            if (now - settledSince < 2) return;
            EditorApplication.update -= EnterWhenSettled;
            SessionState.SetBool(Key + ".waiting", false);
            EditorSceneManager.OpenScene(SessionState.GetString(Key + ".scene", ""), OpenSceneMode.Single);
            SessionState.SetBool(Key, true);
            Viewport();
            HoldCompilation();
            EditorApplication.EnterPlaymode();
        }

        // Editor scripts that change define symbols on load (some tween packages do it on every domain reload)
        // can start a recompile inside Play Mode, which reloads the domain and wipes the running game. While the
        // probe runs, script changes wait until Play Mode ends; the user's own setting comes back on exit.
        const string DuringPlay = "ScriptCompilationDuringPlay";

        static void HoldCompilation()
        {
            if (!SessionState.GetBool(Key + ".held", false))
            {
                SessionState.SetInt(Key + ".duringPlay", EditorPrefs.GetInt(DuringPlay, 0));
                SessionState.SetBool(Key + ".held", true);
            }
            EditorPrefs.SetInt(DuringPlay, 1); // RecompileAfterFinishedPlaying
        }

        static void ExitEditor(int code)
        {
            ReleaseCompilation();
            EditorApplication.Exit(code);
        }

        static void ReleaseCompilation()
        {
            if (!SessionState.GetBool(Key + ".held", false)) return;
            EditorPrefs.SetInt(DuringPlay, SessionState.GetInt(Key + ".duringPlay", 0));
            SessionState.SetBool(Key + ".held", false);
        }

        // The batch Editor has no Game view and plays at 640x480 unless a rendering resolution is set for Play Mode.
        static void Viewport()
        {
            var text = Environment.GetEnvironmentVariable("GREA_DEVELOPMENT_PLAY_VIEWPORT");
            if (string.IsNullOrEmpty(text)) return;
            var parts = text.Split('x');
            if (parts.Length != 2 || !uint.TryParse(parts[0], out var width) || !uint.TryParse(parts[1], out var height) || width == 0 || height == 0)
            { Fatal("Viewport must be <width>x<height>: " + text); return; }
            PlayModeWindow.SetViewType(PlayModeWindow.PlayModeViewTypes.GameView);
            PlayModeWindow.SetCustomRenderingResolution(width, height, "GREA " + text);
            PlayModeWindow.SetPlayModeFocused(true);
        }

        static void Fatal(string message)
        {
            File.WriteAllText(Path.Combine(stage, "fatal.json"), "{\"contract\":\"" + Contract + "\",\"error\":" + Json.Str(message) + "}\n");
            ExitEditor(2);
        }

        static void Log(string message, string stack, LogType type)
        {
            if (!(type == LogType.Error || type == LogType.Exception || type == LogType.Assert)) return;
            lock (firstErrors)
            {
                if (type == LogType.Exception) exceptions++; else errors++;
                var line = message.Split('\n')[0];
                if (line.Length > 300) line = line.Substring(0, 300);
                if (firstErrors.Count < 50 && seenErrors.Add(line)) firstErrors.Add(line);
            }
        }

        static void Tick()
        {
            if (!SessionState.GetBool(Key, false) || !EditorApplication.isPlaying) return;
            var now = EditorApplication.timeSinceStartup;
            if (lastCommand == 0) lastCommand = now;
            var driver = GreaPlayDriver.Ensure();
            if (pending != null) { Continue(driver); return; }
            // A domain reload clears statics; the next command number lives in SessionState.
            next = Math.Max(next, SessionState.GetInt(Key + ".next", 1));
            var file = Path.Combine(stage, "commands", next.ToString("D6") + ".json");
            if (!File.Exists(file))
            {
                if (now - lastCommand > IdleLimit()) { Write(next, "{\"status\":\"idle-timeout\"}"); ExitEditor(3); }
                return;
            }
            lastCommand = now;
            Command command;
            try { command = JsonUtility.FromJson<Command>(File.ReadAllText(file)); }
            catch (Exception error) { Answer(next++, "rejected", "\"error\":" + Json.Str(error.Message)); SessionState.SetInt(Key + ".next", next); return; }
            pending = command; pendingId = next++;
            SessionState.SetInt(Key + ".next", next);
            Start(driver, command);
        }

        static double IdleLimit()
        {
            var text = Environment.GetEnvironmentVariable("GREA_DEVELOPMENT_PLAY_IDLE_SECONDS");
            return double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out var value) && value > 0 ? value : 600;
        }

        static void Start(GreaPlayDriver driver, Command command)
        {
            switch (command.op)
            {
                case "pointer":
                    driver.Enqueue((command.steps ?? new PointerStep[0]).Select(s => new GreaPlayDriver.PointerState { position = new Vector2(s.x, s.y), pressed = s.pressed }));
                    break;
                case "invoke":
                    // A project QA hook: public static method "Namespace.Type.Method" taking the given strings and
                    // returning void, a value or a Task. Answered when the task finishes; the result is its string form.
                    CallHook(command.name, command.targets);
                    break;
                case "capture-sequence":
                    if (!BeginSequence(driver, command, out var refused))
                    {
                        Answer(pendingId, "failed", "\"error\":" + Json.Str(refused)); pending = null;
                    }
                    break;
                case "capture":
                case "snapshot":
                    var name = Safe(command.name);
                    var frame = driver.Capture();
                    string image = "null", size = "null";
                    if (frame != null)
                    {
                        File.WriteAllBytes(Path.Combine(stage, name + ".png"), frame.EncodeToPNG());
                        image = Json.Str(name + ".png"); size = "[" + frame.width + "," + frame.height + "]";
                        UnityEngine.Object.Destroy(frame);
                    }
                    var extra = "\"image\":" + image + ",\"imageSize\":" + size;
                    if (command.op == "snapshot")
                    {
                        File.WriteAllText(Path.Combine(stage, name + ".json"), Snapshot(name));
                        extra += ",\"snapshot\":" + Json.Str(name + ".json");
                    }
                    Answer(pendingId, "ok", extra);
                    pending = null;
                    break;
            }
        }

        static void CallHook(string target, string[] args)
        {
            invokeTask = null; invokeResult = null; invokeError = null;
            target = target ?? ""; args = args ?? new string[0];
            try
            {
                var dot = target.LastIndexOf('.');
                var typeName = dot > 0 ? target.Substring(0, dot) : "";
                var methodName = dot > 0 ? target.Substring(dot + 1) : target;
                var type = AppDomain.CurrentDomain.GetAssemblies().Select(a => a.GetType(typeName, false)).FirstOrDefault(t => t != null);
                var method = type?.GetMethods(BindingFlags.Public | BindingFlags.Static).FirstOrDefault(m =>
                    m.Name == methodName && m.GetParameters().Length == args.Length && m.GetParameters().All(p => p.ParameterType == typeof(string)));
                if (method == null) invokeError = "No public static " + target + "(" + args.Length + " strings)";
                else
                {
                    var value = method.Invoke(null, args.Cast<object>().ToArray());
                    if (value is System.Threading.Tasks.Task task) invokeTask = task; else invokeResult = value?.ToString();
                }
            }
            catch (TargetInvocationException error) { invokeError = (error.InnerException ?? error).ToString(); }
            catch (Exception error) { invokeError = error.ToString(); }
        }

        static void Continue(GreaPlayDriver driver)
        {
            var command = pending;
            switch (command.op)
            {
                case "hello":
                    Answer(pendingId, "ok", Hello()); pending = null; return;
                case "inspect":
                    Answer(pendingId, "ok", "\"nodes\":" + Inspect(command.name, command.targets ?? new string[0])); pending = null; return;
                case "inspect-tree":
                    var screen = GreaPlayDriver.ViewSize();
                    Answer(pendingId, "ok", "\"nodes\":" + InspectTree(command.name) + ",\"screen\":[" + screen.x + "," + screen.y + "]"); pending = null; return;
                case "capture-sequence":
                    ContinueSequence(driver); return;
                case "raycheck":
                    Answer(pendingId, "ok", "\"checks\":[" + string.Join(",", (command.targets ?? new string[0]).Select(RayCheck)) + "]"); pending = null; return;
                case "set-active":
                    // Diagnosis only: toggles named nodes to test a hypothesis. Never part of a recorded scenario.
                    var nodes = Index(false).Where(n => (command.targets ?? new string[0]).Contains(n.path)).ToList();
                    foreach (var node in nodes) node.go.SetActive(command.name == "true");
                    Answer(pendingId, "ok", "\"changed\":" + nodes.Count); pending = null; return;
                case "observe":
                    Answer(pendingId, "ok", "\"targets\":" + Observe(command.targets ?? new string[0])); pending = null; return;
                case "ui-text-field":
                case "ui-text":
                case "ui-text-end":
                    // Key events wait for queued pointer states, so a click that focuses the field lands first.
                    if (command.op != "ui-text-field" && !driver.Idle) return;
                    string edit;
                    try { edit = command.op == "ui-text-field" ? "\"field\":" + TextField(command.name) : command.op == "ui-text" ? TextInput(command) : TextEnd(command); }
                    catch (Exception error) { Answer(pendingId, "failed", "\"error\":" + Json.Str(error.Message)); pending = null; return; }
                    Answer(pendingId, "ok", edit); pending = null; return;
                case "pointer":
                    if (!driver.Idle) return;
                    Answer(pendingId, "ok", "\"appliedStates\":" + driver.AppliedStates + ",\"routedModules\":" + driver.RoutedModules + "," + InputState()); pending = null; return;
                case "invoke":
                    if (invokeTask != null && !invokeTask.IsCompleted) return;
                    if (invokeTask != null)
                    {
                        if (invokeTask.IsFaulted) invokeError = (invokeTask.Exception?.InnerException ?? invokeTask.Exception)?.ToString();
                        else if (invokeTask.IsCanceled) invokeError = "canceled";
                        else
                        {
                            var result = invokeTask.GetType().GetProperty("Result")?.GetValue(invokeTask);
                            invokeResult = result == null || result.GetType().Name == "VoidTaskResult" ? null : result.ToString();
                        }
                    }
                    Answer(pendingId, invokeError == null ? "ok" : "failed",
                        invokeError == null ? "\"result\":" + (invokeResult == null ? "null" : Json.Str(invokeResult)) : "\"error\":" + Json.Str(invokeError));
                    invokeTask = null; pending = null; return;
                case "quit":
                    Answer(pendingId, "ok", ""); pending = null;
                    SessionState.SetBool(Key, false);
                    ExitEditor(0); return;
                default:
                    Answer(pendingId, "rejected", "\"error\":" + Json.Str("unknown op " + command.op)); pending = null; return;
            }
        }

        static string Safe(string name) => string.IsNullOrEmpty(name) || name.Any(c => !(char.IsLetterOrDigit(c) || c == '-' || c == '_')) ? "capture" : name;

        static void Answer(int id, string status, string body)
        {
            string log;
            lock (firstErrors) log = "\"errors\":" + errors + ",\"exceptions\":" + exceptions;
            var text = "{\"contract\":\"" + Contract + "\",\"id\":" + id + ",\"status\":\"" + status + "\",\"frame\":" + Time.frameCount
                       + ",\"time\":" + Json.Num(Time.realtimeSinceStartup) + "," + log + (body.Length > 0 ? "," + body : "") + "}\n";
            Write(id, text);
        }

        static void Write(int id, string text)
        {
            var path = Path.Combine(stage, "responses", id.ToString("D6") + ".json");
            File.WriteAllText(path + ".tmp", text);
            if (File.Exists(path)) File.Delete(path);
            File.Move(path + ".tmp", path);
        }

        static string Hello()
        {
            var b = new StringBuilder();
            b.Append("\"unity\":").Append(Json.Str(Application.unityVersion));
            b.Append(",\"scene\":").Append(Json.Str(SessionState.GetString(Key + ".scene", "")));
            var view = GreaPlayDriver.ViewSize();
            b.Append(",\"screen\":[").Append(view.x).Append(',').Append(view.y).Append(']');
            b.Append(",\"hostScreen\":[").Append(Screen.width).Append(',').Append(Screen.height).Append(']');
            b.Append(",\"route\":").Append(Json.Str(GreaPlayRoute.Status));
            b.Append(",\"routeCounts\":[").Append(GreaPlayRoute.Requests).Append(',').Append(GreaPlayRoute.Sockets).Append(',').Append(GreaPlayRoute.Refused).Append(']');
            b.Append(",\"dpi\":").Append(Json.Num(Screen.dpi));
            b.Append(",\"batchMode\":").Append(Application.isBatchMode ? "true" : "false");
            b.Append(",\"focused\":").Append(Application.isFocused ? "true" : "false");
            b.Append(",\"graphics\":").Append(Json.Str(SystemInfo.graphicsDeviceType.ToString()));
            b.Append(",\"persistentDataPath\":").Append(Json.Str(Application.persistentDataPath));
            b.Append(",\"cameras\":[").Append(string.Join(",", Camera.allCameras.Select(c =>
                "{\"name\":" + Json.Str(c.name) + ",\"depth\":" + Json.Num(c.depth) + ",\"pixelRect\":" + Json.Rect(c.pixelRect) + ",\"targetTexture\":" + (c.targetTexture ? "true" : "false") + "}"))).Append(']');
            b.Append(",\"canvases\":[").Append(string.Join(",", UnityEngine.Object.FindObjectsByType<Canvas>(FindObjectsSortMode.None).Where(c => c.isRootCanvas).Select(c =>
                "{\"name\":" + Json.Str(c.name) + ",\"renderMode\":" + Json.Str(c.renderMode.ToString()) + ",\"scaleFactor\":" + Json.Num(c.scaleFactor) + ",\"pixelRect\":" + Json.Rect(c.pixelRect) + "}"))).Append(']');
            b.Append(",\"inputModules\":[").Append(string.Join(",", UnityEngine.Object.FindObjectsByType<BaseInputModule>(FindObjectsSortMode.None).Select(m => Json.Str(m.GetType().FullName)))).Append(']');
            b.Append(",\"scenes\":[").Append(string.Join(",", Enumerable.Range(0, SceneManager.sceneCount).Select(i => Json.Str(SceneManager.GetSceneAt(i).path)))).Append(']');
            lock (firstErrors) b.Append(",\"firstErrors\":[").Append(string.Join(",", firstErrors.Select(Json.Str))).Append(']');
            return b.ToString();
        }

        // ---- Text input --------------------------------------------------------------------------------------
        // The InputField at a hierarchy path receives key events through its own ProcessEvent, by the shared helper
        // GreaDevelopmentLegacyUiText (grea-development-legacy-ui-text-input/1). The helper is bound by reflection so
        // the probe still compiles where it is left out; text commands then fail. Answers never carry field text.

        const string TextContract = "grea-development-legacy-ui-text-input/1";
        const string TextBackend = "unity-ugui-key-event/1";
        const string TextHelper = "GreaDevelopment.LegacyUiText.GreaDevelopmentLegacyUiText";
        static Type textHelper; static bool textHelperSearched;

        static MethodInfo TextMethod(string name, params Type[] parameters)
        {
            if (!textHelperSearched)
            {
                textHelperSearched = true;
                textHelper = typeof(GreaPlayDriver).Assembly.GetType(TextHelper, false)
                             ?? AppDomain.CurrentDomain.GetAssemblies().Select(a => a.GetType(TextHelper, false)).FirstOrDefault(t => t != null);
            }
            return textHelper?.GetMethod(name, BindingFlags.Public | BindingFlags.Static, null, parameters, null);
        }

        static GameObject NodeAt(string path) => Index(false).FirstOrDefault(n => n.path == path).go;

        static bool HasTmpField(GameObject go) => go.GetComponents<Component>().Any(c => c != null && c.GetType().Name == "TMP_InputField");

        static string Identity(GameObject go)
        {
            var identity = TextMethod("TargetIdentity", typeof(GameObject));
            return identity == null ? null : identity.Invoke(null, new object[] { go }) as string;
        }

        // Read-only: whether the node holds an InputField, its complete EntityId and editing state; never its text.
        static string TextField(string path)
        {
            var go = NodeAt(path);
            var b = new StringBuilder("{\"path\":" + Json.Str(path) + ",\"exists\":" + (go ? "true" : "false"));
            if (go)
            {
                var field = go.GetComponent<InputField>();
                var system = EventSystem.current;
                b.Append(",\"inputField\":").Append(field ? "true" : "false");
                b.Append(",\"tmpInputField\":").Append(HasTmpField(go) ? "true" : "false");
                b.Append(",\"selected\":").Append(system && system.currentSelectedGameObject == go ? "true" : "false");
                b.Append(",\"adapter\":").Append(TextMethod("TargetIdentity", typeof(GameObject)) != null ? "true" : "false");
                if (field)
                {
                    b.Append(",\"entityId\":").Append(Json.Str(Identity(go)));
                    b.Append(",\"focused\":").Append(field.isFocused ? "true" : "false");
                    b.Append(",\"interactable\":").Append(field.isActiveAndEnabled && field.IsInteractable() ? "true" : "false");
                    b.Append(",\"readOnly\":").Append(field.readOnly ? "true" : "false");
                    b.Append(",\"password\":").Append(field.inputType == InputField.InputType.Password ? "true" : "false");
                    b.Append(",\"characterLimit\":").Append(field.characterLimit);
                    b.Append(",\"contentType\":").Append(Json.Str(field.contentType.ToString()));
                }
            }
            return b.Append('}').ToString();
        }

        static GameObject TextTarget(string path)
        {
            var go = NodeAt(path);
            if (!go) throw new ArgumentException("No node at " + path);
            if (!go.GetComponent<InputField>())
                throw new ArgumentException(HasTmpField(go) ? "TMP_InputField is not supported, only UnityEngine.UI.InputField: " + path : "No InputField at " + path);
            return go;
        }

        static string TextInput(Command command)
        {
            var request = command.uiText;
            if (request == null || request.schemaVersion != 1 || request.contract != TextContract || request.backend != TextBackend || request.actions == null)
                throw new ArgumentException("ui-text needs a " + TextContract + " request");
            if (GreaPlayInput.Pressed) throw new InvalidOperationException("POINTER_MUST_BE_RELEASED");
            var go = TextTarget(command.name);
            var process = TextMethod("ProcessTarget", typeof(GameObject), typeof(string), typeof(string[]), typeof(string[]));
            if (process == null) throw new InvalidOperationException("This probe build lacks " + TextHelper);
            var receipt = process.Invoke(null, new object[] { go, request.expectedEntityId,
                request.actions.Select(a => a?.operation).ToArray(), request.actions.Select(a => a?.text).ToArray() }) as string;
            return "\"inputBackend\":" + Json.Str(TextBackend) + ",\"targetRoute\":\"UnityEngine.UI.InputField.ProcessEvent\",\"uiTextReceipt\":" + receipt;
        }

        // Ends editing the way a click elsewhere does: the EventSystem deselects the field, whose OnDeselect
        // deactivates it and raises onEndEdit with its current value.
        static string TextEnd(Command command)
        {
            var go = TextTarget(command.name);
            var field = go.GetComponent<InputField>();
            var system = EventSystem.current;
            var identity = Identity(go);
            if (identity == null) throw new InvalidOperationException("This probe build lacks " + TextHelper);
            string error = null;
            if (identity.Length == 0) error = "ENTITY_ID_UNAVAILABLE";
            else if (identity != command.entityId) error = "ENTITY_IDENTITY_MISMATCH";
            else if (!system || system.currentSelectedGameObject != go) error = "FIELD_NOT_SELECTED";
            else if (!field.isFocused) error = "FIELD_NOT_FOCUSED";
            if (error == null) system.SetSelectedGameObject(null);
            return "\"endEdit\":{\"status\":" + Json.Str(error == null ? "ended" : "blocked") + ",\"errorCode\":" + Json.Str(error ?? "")
                   + ",\"fieldEntityId\":" + Json.Str(identity) + ",\"focused\":" + (field.isFocused ? "true" : "false")
                   + ",\"selected\":" + (system && system.currentSelectedGameObject == go ? "true" : "false") + "}";
        }

        // ---- Frame sequences ---------------------------------------------------------------------------------
        // capture-sequence fixes the game clock (Time.captureDeltaTime = 1/fps): every frame advances game time by
        // exactly one step however long the off-screen render and PNG encoding take, so the same start state and
        // input give the same frames. An optional click is queued through the probe's own pointer (never the OS
        // pointer); capture starts on the frame its release is handled, or once a named node is active. The clock
        // setting is restored when the sequence ends or fails.

        sealed class Sequence
        {
            public string name, folder, start, click, unscaledClock, invoke;
            public int fps, frames, waitLimit, waited, lastFrame = -1, firstFrame, stateNodes;
            public float[] crop; public float previous, previousTimeScale; public bool begun, images = true, pace; public Vector2 point;
            public double realStart, lastReal;
            public string[] track, members; public float timeScale;
            public readonly Dictionary<string, GameObject> roots = new Dictionary<string, GameObject>();
            public object dotweenSmooth, dotweenMaxUnscaled;
            public readonly List<string> rows = new List<string>();
        }

        static Sequence sequence;

        static bool BeginSequence(GreaPlayDriver driver, Command command, out string refused)
        {
            refused = null;
            sequence = null;
            var fps = command.fps > 0 ? command.fps : 60;
            if (fps > 240 || command.frames < 1 || command.frames > 3600) { refused = "capture-sequence needs fps 1..240 and frames 1..3600"; return false; }
            if (command.crop != null && command.crop.Length != 0 && (command.crop.Length != 4 || command.crop[2] <= command.crop[0] || command.crop[3] <= command.crop[1]))
            { refused = "crop must be [xMin,yMin,xMax,yMax] in screen pixels"; return false; }
            var s = new Sequence { name = Safe(command.name), fps = fps, frames = command.frames, start = command.start,
                                   crop = command.crop != null && command.crop.Length == 4 ? command.crop : null,
                                   waitLimit = command.startFrames > 0 ? command.startFrames : 600, previous = Time.captureDeltaTime,
                                   track = command.track != null && command.track.Length > 0 ? command.track : null,
                                   members = command.members ?? new string[0], images = !command.noImages, pace = command.pace,
                                   timeScale = command.timeScale, previousTimeScale = Time.timeScale, unscaledClock = command.unscaledClock };
            if (!s.images && s.track == null) { refused = "capture-sequence without images needs track paths"; return false; }
            if (!string.IsNullOrEmpty(s.unscaledClock) && s.unscaledClock != "dotween") { refused = "unscaledClock is dotween or empty"; return false; }
            s.folder = Path.Combine(stage, s.name);
            if (Directory.Exists(s.folder)) { refused = "sequence folder exists: " + s.name; return false; }
            var click = command.targets != null && command.targets.Length > 0 ? command.targets[0] : null;
            if (!string.IsNullOrEmpty(click))
            {
                var go = NodeAt(click);
                var rect = go && go.activeInHierarchy ? ScreenRect(go) : null;
                if (!rect.HasValue) { refused = "click target is not an active node on screen: " + click; return false; }
                s.click = click; s.point = rect.Value.center;
            }
            Directory.CreateDirectory(s.folder);
            Time.captureDeltaTime = 1f / fps;
            if (s.timeScale > 0) Time.timeScale = s.timeScale;
            if (s.unscaledClock == "dotween") PseudoUnscaledClock(s, true);
            if (!string.IsNullOrEmpty(command.invoke))
            {
                CallHook(command.invoke, command.invokeArgs);
                s.invoke = command.invoke;
                if (invokeError != null)
                {
                    Time.captureDeltaTime = s.previous;
                    if (s.timeScale > 0) Time.timeScale = s.previousTimeScale;
                    if (s.unscaledClock == "dotween") PseudoUnscaledClock(s, false);
                    refused = "invoke failed: " + invokeError; return false;
                }
            }
            if (s.click != null)
                driver.Enqueue(new[] { false, true, true, false }.Select(down => new GreaPlayDriver.PointerState { position = s.point, pressed = down }));
            s.realStart = s.lastReal = Time.realtimeSinceStartupAsDouble;
            sequence = s;
            return true;
        }

        // DOTween tweens set to ignore time scale advance by real time (Time.realtimeSinceStartup), which runs faster
        // than the fixed capture clock while frames are encoded. With DOTween's smooth delta time on, its unscaled
        // step is capped at maxSmoothUnscaledTime; capping it at 1/fps (with pacing keeping every real frame at least
        // that long) gives those tweens one capture step per frame. Scaled tweens then read Time.smoothDeltaTime,
        // which settles on the fixed step. Both settings come back when the sequence ends.
        static void PseudoUnscaledClock(Sequence s, bool on)
        {
            var type = AppDomain.CurrentDomain.GetAssemblies().Select(a => a.GetType("DG.Tweening.DOTween", false)).FirstOrDefault(t => t != null);
            var smooth = type?.GetField("useSmoothDeltaTime", BindingFlags.Public | BindingFlags.Static);
            var cap = type?.GetField("maxSmoothUnscaledTime", BindingFlags.Public | BindingFlags.Static);
            if (smooth == null || cap == null) { s.unscaledClock = "unavailable"; return; }
            if (on)
            {
                s.dotweenSmooth = smooth.GetValue(null); s.dotweenMaxUnscaled = cap.GetValue(null);
                smooth.SetValue(null, true); cap.SetValue(null, 1f / s.fps); s.pace = true;
            }
            else if (s.dotweenSmooth != null)
            {
                smooth.SetValue(null, s.dotweenSmooth); cap.SetValue(null, s.dotweenMaxUnscaled);
            }
        }

        // ---- Node states per frame ---------------------------------------------------------------------------
        // Local and anchored position, screen point of the pivot (pixels, origin bottom-left), scale, Z rotation,
        // own alpha (the node's CanvasGroup, else its graphic or sprite colour), effective alpha (graphic alpha times
        // the CanvasGroup chain), active flags, size, sprite, colour, fill, legacy Animation and Animator playback,
        // DOTween tweens targeting the node and requested component members. Inactive nodes are recorded too.

        static Type dotween, tweenType;
        static MethodInfo totalPlaying, totalActive, playingTweens;
        static FieldInfo tweenTarget;
        static bool dotweenSearched;

        static void BindTweens()
        {
            if (dotweenSearched) return;
            dotweenSearched = true;
            dotween = AppDomain.CurrentDomain.GetAssemblies().Select(a => a.GetType("DG.Tweening.DOTween", false)).FirstOrDefault(t => t != null);
            if (dotween == null) return;
            totalPlaying = dotween.GetMethod("TotalPlayingTweens", BindingFlags.Public | BindingFlags.Static, null, Type.EmptyTypes, null);
            totalActive = dotween.GetMethod("TotalActiveTweens", BindingFlags.Public | BindingFlags.Static, null, Type.EmptyTypes, null);
            playingTweens = dotween.GetMethods(BindingFlags.Public | BindingFlags.Static).FirstOrDefault(m => m.Name == "PlayingTweens" && m.GetParameters().Length <= 1);
            tweenType = dotween.Assembly.GetType("DG.Tweening.Tween", false);
            tweenTarget = tweenType?.GetField("target", BindingFlags.Public | BindingFlags.Instance);
        }

        static Dictionary<GameObject, int> TweenTargets(out string counts)
        {
            BindTweens();
            counts = "null";
            var targets = new Dictionary<GameObject, int>();
            if (dotween == null) return targets;
            try
            {
                counts = "[" + (totalPlaying?.Invoke(null, null) ?? -1) + "," + (totalActive?.Invoke(null, null) ?? -1) + "]";
                if (playingTweens == null || tweenTarget == null) return targets;
                var list = playingTweens.Invoke(null, playingTweens.GetParameters().Length == 1 ? new object[] { null } : null) as System.Collections.IEnumerable;
                if (list == null) return targets;
                foreach (var tween in list)
                {
                    var target = tween == null ? null : tweenTarget.GetValue(tween);
                    var go = target is GameObject g ? g : target is Component c && c ? c.gameObject : null;
                    if (!go) continue;
                    targets.TryGetValue(go, out var n); targets[go] = n + 1;
                }
            }
            catch (Exception) { counts = "null"; }
            return targets;
        }

        static string FrameState(Sequence s)
        {
            var tweens = TweenTargets(out var counts);
            var nodes = new List<Node>();
            foreach (var entry in s.track)
            {
                var alone = entry.StartsWith("=");
                var path = alone ? entry.Substring(1) : entry;
                s.roots.TryGetValue(path, out var root);
                if (!root) { root = NodeAt(path); if (root) s.roots[path] = root; }
                if (!root) continue;
                nodes.Add(new Node { path = path, go = root });
                if (!alone)
                {
                    var children = new List<Transform>();
                    foreach (Transform c in root.transform) children.Add(c);
                    Walk(children, path + "/", false, nodes);
                }
                if (nodes.Count > 2000) break;
            }
            var b = new StringBuilder("{\"index\":" + s.rows.Count + ",\"frame\":" + Time.frameCount + ",\"time\":" + Json.Num6(Time.time)
                                      + ",\"unscaledTime\":" + Json.Num6(Time.unscaledTime) + ",\"real\":" + Json.Num6(Time.realtimeSinceStartupAsDouble)
                                      + ",\"timeScale\":" + Json.Num6(Time.timeScale) + ",\"tweens\":" + counts + ",\"nodes\":[");
            var first = true;
            foreach (var node in nodes.Take(2000))
            {
                if (!first) b.Append(",\n"); first = false;
                try { AppendState(b, node, tweens, s.members); }
                catch (Exception error) { b.Append("{\"p\":").Append(Json.Str(node.path)).Append(",\"stateError\":").Append(Json.Str(error.GetType().Name + ": " + error.Message)).Append('}'); }
            }
            s.stateNodes = Math.Max(s.stateNodes, nodes.Count);
            return b.Append("]}\n").ToString();
        }

        static void AppendState(StringBuilder b, Node node, Dictionary<GameObject, int> tweens, string[] members)
        {
            var go = node.go; var t = go.transform;
            b.Append("{\"p\":").Append(Json.Str(node.path)).Append(",\"on\":").Append(go.activeSelf ? "true" : "false")
             .Append(",\"vis\":").Append(go.activeInHierarchy ? "true" : "false");
            var p = t.localPosition; var k = t.localScale; var z = t.localEulerAngles.z;
            if (z > 180) z -= 360;
            b.Append(",\"lp\":[").Append(Json.Num4(p.x)).Append(',').Append(Json.Num4(p.y)).Append(',').Append(Json.Num4(p.z)).Append(']');
            var rect = t as RectTransform;
            if (rect) b.Append(",\"ap\":[").Append(Json.Num4(rect.anchoredPosition.x)).Append(',').Append(Json.Num4(rect.anchoredPosition.y)).Append(']')
                       .Append(",\"sz\":[").Append(Json.Num4(rect.rect.width)).Append(',').Append(Json.Num4(rect.rect.height)).Append(']');
            b.Append(",\"s\":[").Append(Json.Num4(k.x)).Append(',').Append(Json.Num4(k.y)).Append(',').Append(Json.Num4(k.z)).Append(']')
             .Append(",\"rz\":").Append(Json.Num4(z));
            var screen = ScreenPoint(go);
            if (screen.HasValue) b.Append(",\"sc\":[").Append(Json.Num(screen.Value.x)).Append(',').Append(Json.Num(screen.Value.y)).Append(']');
            var group = go.GetComponent<CanvasGroup>();
            var graphic = go.GetComponent<Graphic>();
            var sprite = go.GetComponent<SpriteRenderer>();
            Color? color = graphic ? graphic.color : sprite ? sprite.color : (Color?)null;
            var own = group && group.enabled ? group.alpha : color.HasValue ? color.Value.a : 1f;
            var effective = InheritedGroupAlpha(t) * (color.HasValue ? color.Value.a : 1f);
            b.Append(",\"a\":").Append(Json.Num4(own)).Append(",\"ea\":").Append(Json.Num4(effective));
            if (group) b.Append(",\"cg\":").Append(Json.Num4(group.enabled ? group.alpha : 1));
            if (color.HasValue) b.Append(",\"col\":").Append(ColorJson4(color.Value));
            var image = graphic as Image;
            var spriteName = image ? (image.sprite ? image.sprite.name : null) : sprite ? (sprite.sprite ? sprite.sprite.name : null) : null;
            if (image || sprite) b.Append(",\"spr\":").Append(Json.Str(spriteName));
            if (image && image.type == Image.Type.Filled) b.Append(",\"fill\":").Append(Json.Num4(image.fillAmount));
            var animation = go.GetComponent<Animation>();
            if (animation)
            {
                AnimationState playing = null;
                foreach (AnimationState state in animation) if (animation.IsPlaying(state.name) && (playing == null || state.weight > playing.weight)) playing = state;
                b.Append(",\"anim\":{\"clip\":").Append(Json.Str(playing != null ? playing.name : null));
                if (playing != null) b.Append(",\"t\":").Append(Json.Num4(playing.normalizedTime)).Append(",\"time\":").Append(Json.Num4(playing.time));
                b.Append('}');
            }
            var animator = go.GetComponent<Animator>();
            if (animator && animator.isActiveAndEnabled && animator.runtimeAnimatorController && animator.layerCount > 0)
            {
                var info = animator.GetCurrentAnimatorStateInfo(0);
                var clips = animator.GetCurrentAnimatorClipInfo(0);
                b.Append(",\"ctrl\":{\"clip\":").Append(Json.Str(clips.Length > 0 && clips[0].clip ? clips[0].clip.name : null))
                 .Append(",\"state\":").Append(info.shortNameHash).Append(",\"t\":").Append(Json.Num4(info.normalizedTime))
                 .Append(",\"update\":").Append(Json.Str(animator.updateMode.ToString())).Append('}');
            }
            var count = 0;
            if (tweens.Count > 0) tweens.TryGetValue(go, out count);
            if (count > 0) b.Append(",\"tw\":").Append(count);
            if (members.Length > 0)
            {
                var values = new List<string>();
                foreach (var member in members)
                {
                    var dot = member.IndexOf('.');
                    if (dot <= 0) continue;
                    var typeName = member.Substring(0, dot);
                    var component = go.GetComponents<Component>().FirstOrDefault(c => c != null && (c.GetType().Name == typeName || c.GetType().FullName == typeName));
                    if (!component) continue;
                    values.Add(Json.Str(member) + ":" + MemberJson(component, member.Substring(dot + 1)));
                }
                if (values.Count > 0) b.Append(",\"m\":{").Append(string.Join(",", values)).Append('}');
            }
            b.Append('}');
        }

        static readonly Dictionary<string, MemberInfo> memberCache = new Dictionary<string, MemberInfo>();

        static string MemberJson(object target, string path)
        {
            try
            {
                foreach (var name in path.Split('.'))
                {
                    if (target == null) return "null";
                    var type = target.GetType();
                    var key = type.FullName + "." + name;
                    if (!memberCache.TryGetValue(key, out var member))
                    {
                        const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
                        member = (MemberInfo)type.GetProperty(name, flags) ?? type.GetField(name, flags);
                        memberCache[key] = member;
                    }
                    if (member == null) return "null";
                    target = member is PropertyInfo property ? property.GetValue(target) : ((FieldInfo)member).GetValue(target);
                }
                switch (target)
                {
                    case null: return "null";
                    case bool flag: return flag ? "true" : "false";
                    case float f: return Json.Num6(f);
                    case double d: return Json.Num6(d);
                    case int i: return i.ToString(CultureInfo.InvariantCulture);
                    case long l: return l.ToString(CultureInfo.InvariantCulture);
                    case UnityEngine.Object o: return o ? Json.Str(o.name) : "null";
                    default: return Json.Str(target.ToString());
                }
            }
            catch (Exception error) { return Json.Str("error: " + error.GetType().Name); }
        }

        static Vector2? ScreenPoint(GameObject go)
        {
            if (go.transform is RectTransform)
            {
                var canvas = go.GetComponentInParent<Canvas>(true);
                var camera = canvas == null || canvas.rootCanvas.renderMode == RenderMode.ScreenSpaceOverlay ? null : canvas.rootCanvas.worldCamera;
                return RectTransformUtility.WorldToScreenPoint(camera, go.transform.position);
            }
            var main = Camera.main;
            if (!main) return null;
            var point = main.WorldToScreenPoint(go.transform.position);
            return new Vector2(point.x, point.y);
        }

        static string ColorJson4(Color c) => "[" + Json.Num4(c.r) + "," + Json.Num4(c.g) + "," + Json.Num4(c.b) + "," + Json.Num4(c.a) + "]";

        static void ContinueSequence(GreaPlayDriver driver)
        {
            var s = sequence;
            if (s == null) { Answer(pendingId, "failed", "\"error\":\"no sequence\""); pending = null; return; }
            if (Time.frameCount == s.lastFrame) return; // One frame per player-loop frame, also where the update loop ticks faster.
            s.lastFrame = Time.frameCount;
            try
            {
                if (!s.begun)
                {
                    if (driver.Pending > 0) return;
                    if (!string.IsNullOrEmpty(s.start))
                    {
                        var node = NodeAt(s.start);
                        if (!node || !node.activeInHierarchy)
                        {
                            if (++s.waited > s.waitLimit) EndSequence("failed", "start node not active within " + s.waitLimit + " frames: " + s.start);
                            return;
                        }
                    }
                    s.begun = true; s.firstFrame = Time.frameCount;
                }
                Canvas.ForceUpdateCanvases();
                string file = null, imageSize = "null";
                var size = GreaPlayDriver.ViewSize();
                if (s.track != null)
                    File.WriteAllText(Path.Combine(s.folder, "state-" + s.rows.Count.ToString("D5") + ".json"), FrameState(s));
                if (s.images)
                {
                    var frame = driver.Capture();
                    if (frame == null) { EndSequence("failed", "frame capture unavailable"); return; }
                    size = new Vector2Int(frame.width, frame.height);
                    if (s.crop != null)
                    {
                        var x0 = Mathf.Clamp(Mathf.FloorToInt(s.crop[0]), 0, frame.width - 1); var y0 = Mathf.Clamp(Mathf.FloorToInt(s.crop[1]), 0, frame.height - 1);
                        var x1 = Mathf.Clamp(Mathf.CeilToInt(s.crop[2]), x0 + 1, frame.width); var y1 = Mathf.Clamp(Mathf.CeilToInt(s.crop[3]), y0 + 1, frame.height);
                        var cut = new Texture2D(x1 - x0, y1 - y0, TextureFormat.RGB24, false);
                        cut.SetPixels(frame.GetPixels(x0, y0, x1 - x0, y1 - y0)); cut.Apply();
                        UnityEngine.Object.Destroy(frame); frame = cut;
                    }
                    file = "frame-" + s.rows.Count.ToString("D5") + ".png";
                    File.WriteAllBytes(Path.Combine(s.folder, file), frame.EncodeToPNG());
                    imageSize = "[" + frame.width + "," + frame.height + "]";
                    UnityEngine.Object.Destroy(frame);
                }
                s.rows.Add("{\"index\":" + s.rows.Count + ",\"frame\":" + Time.frameCount + ",\"time\":" + Json.Num6(Time.time)
                           + ",\"unscaledTime\":" + Json.Num6(Time.unscaledTime) + ",\"deltaTime\":" + Json.Num6(Time.deltaTime)
                           + ",\"unscaledDeltaTime\":" + Json.Num6(Time.unscaledDeltaTime) + ",\"file\":" + Json.Str(file)
                           + ",\"size\":" + imageSize + ",\"screen\":[" + size.x + "," + size.y + "]"
                           + ",\"timeScale\":" + Json.Num6(Time.timeScale) + ",\"real\":" + Json.Num6(Time.realtimeSinceStartupAsDouble) + "}");
                if (s.rows.Count >= s.frames) { EndSequence("ok", null); return; }
                if (s.pace)
                {
                    // Hold each real frame to at least 1/fps so unscaled-time consumers advance about one step per frame.
                    var until = s.lastReal + 1.0 / s.fps;
                    while (Time.realtimeSinceStartupAsDouble < until - 0.002) System.Threading.Thread.Sleep(1);
                    while (Time.realtimeSinceStartupAsDouble < until) { }
                    s.lastReal = Time.realtimeSinceStartupAsDouble;
                }
            }
            catch (Exception error) { EndSequence("failed", error.Message); }
        }

        static void EndSequence(string status, string error)
        {
            var s = sequence;
            Time.captureDeltaTime = s.previous;
            if (s.timeScale > 0) Time.timeScale = s.previousTimeScale;
            if (s.unscaledClock == "dotween") PseudoUnscaledClock(s, false);
            var b = new StringBuilder("{\"name\":" + Json.Str(s.name) + ",\"fps\":" + s.fps + ",\"requestedFrames\":" + s.frames
                                      + ",\"click\":" + Json.Str(s.click) + ",\"start\":" + Json.Str(s.start) + ",\"waitedFrames\":" + s.waited
                                      + ",\"firstFrame\":" + s.firstFrame + ",\"restoredCaptureDeltaTime\":" + Json.Num6(Time.captureDeltaTime)
                                      + ",\"realSeconds\":" + Json.Num(Time.realtimeSinceStartupAsDouble - s.realStart));
            if (s.click != null) b.Append(",\"point\":[").Append(Json.Num(s.point.x)).Append(',').Append(Json.Num(s.point.y)).Append(']');
            if (s.crop != null) b.Append(",\"crop\":[").Append(string.Join(",", s.crop.Select(v => Json.Num(v)))).Append(']');
            if (s.track != null) b.Append(",\"track\":[").Append(string.Join(",", s.track.Select(Json.Str))).Append("],\"members\":[")
                                  .Append(string.Join(",", s.members.Select(Json.Str))).Append("],\"stateNodes\":").Append(s.stateNodes);
            if (s.invoke != null)
            {
                var done = invokeTask == null || invokeTask.IsCompleted;
                var value = invokeTask != null && invokeTask.IsCompleted && !invokeTask.IsFaulted && !invokeTask.IsCanceled
                    ? invokeTask.GetType().GetProperty("Result")?.GetValue(invokeTask) : invokeResult;
                b.Append(",\"invoke\":").Append(Json.Str(s.invoke)).Append(",\"invokeCompleted\":").Append(done ? "true" : "false")
                 .Append(",\"invokeResult\":").Append(Json.Str(value == null || value.GetType().Name == "VoidTaskResult" ? null : value.ToString()));
            }
            b.Append(",\"images\":").Append(s.images ? "true" : "false").Append(",\"pace\":").Append(s.pace ? "true" : "false")
             .Append(",\"timeScale\":").Append(s.timeScale > 0 ? Json.Num6(s.timeScale) : "null")
             .Append(",\"restoredTimeScale\":").Append(Json.Num6(Time.timeScale)).Append(",\"unscaledClock\":").Append(Json.Str(s.unscaledClock));
            b.Append(",\"frames\":[").Append(string.Join(",\n", s.rows)).Append("]}");
            var manifest = b.ToString();
            File.WriteAllText(Path.Combine(s.folder, "sequence.json"), manifest + "\n");
            sequence = null;
            Answer(pendingId, status, status == "ok" ? "\"sequence\":" + manifest : "\"error\":" + Json.Str(error) + ",\"sequence\":" + manifest);
            pending = null;
        }

        // ---- Hierarchy ---------------------------------------------------------------------------------------

        struct Node { public string path; public GameObject go; }

        static List<Node> Index(bool activeOnly)
        {
            var roots = new List<GameObject>();
            for (int i = 0; i < SceneManager.sceneCount; i++)
            {
                var scene = SceneManager.GetSceneAt(i);
                if (scene.isLoaded) roots.AddRange(scene.GetRootGameObjects());
            }
            var marker = new GameObject("GreaDevelopmentPlayProbeMarker");
            UnityEngine.Object.DontDestroyOnLoad(marker);
            roots.AddRange(marker.scene.GetRootGameObjects().Where(g => g != marker && (g.hideFlags & HideFlags.HideInHierarchy) == 0));
            UnityEngine.Object.DestroyImmediate(marker);
            var nodes = new List<Node>();
            Walk(roots.Select(g => g.transform).ToList(), "", activeOnly, nodes);
            return nodes;
        }

        static void Walk(List<Transform> siblings, string prefix, bool activeOnly, List<Node> into)
        {
            var count = new Dictionary<string, int>();
            foreach (var t in siblings)
            {
                count.TryGetValue(t.name, out var k); count[t.name] = k + 1;
                if (activeOnly && !t.gameObject.activeInHierarchy) continue;
                var path = prefix + (k == 0 ? t.name : t.name + "#" + k);
                into.Add(new Node { path = path, go = t.gameObject });
                if (into.Count > 20000) return;
                var children = new List<Transform>();
                foreach (Transform c in t) children.Add(c);
                Walk(children, path + "/", activeOnly, into);
            }
        }

        static string Observe(string[] targets)
        {
            var nodes = Index(false).ToDictionary(n => n.path, n => n.go);
            var parts = new List<string>();
            foreach (var path in targets)
            {
                nodes.TryGetValue(path, out var go);
                var b = new StringBuilder("{\"path\":" + Json.Str(path) + ",\"exists\":" + (go ? "true" : "false"));
                if (go)
                {
                    b.Append(",\"active\":").Append(go.activeInHierarchy ? "true" : "false");
                    var rect = ScreenRect(go);
                    if (rect.HasValue)
                    {
                        var r = rect.Value;
                        b.Append(",\"rect\":").Append(Json.Rect(r));
                        b.Append(",\"x\":").Append(Json.Num(r.center.x)).Append(",\"y\":").Append(Json.Num(r.center.y));
                        b.Append(",\"topHit\":").Append(go.activeInHierarchy && TopHit(go, r.center) ? "true" : "false");
                    }
                    var text = TextOf(go);
                    if (text != null) b.Append(",\"text\":").Append(Json.Str(text));
                    var selectable = go.GetComponent<Selectable>();
                    if (selectable) b.Append(",\"interactable\":").Append(selectable.IsInteractable() ? "true" : "false");
                }
                parts.Add(b.Append('}').ToString());
            }
            return "[" + string.Join(",", parts) + "]";
        }

        // Components of the named nodes, or of every node whose own name equals `name` (hidden ones included).
        static string Inspect(string name, string[] targets)
        {
            var parts = new List<string>();
            IEnumerable<Node> nodes = Index(false);
            if (!string.IsNullOrEmpty(name))
            {
                var all = new List<Node>();
                foreach (var t in Resources.FindObjectsOfTypeAll<Transform>())
                    if (t.name == name && t.gameObject.scene.IsValid()) all.Add(new Node { path = PathOf(t.gameObject), go = t.gameObject });
                nodes = all;
            }
            else nodes = nodes.Where(n => targets.Contains(n.path));
            foreach (var node in nodes.Take(200))
            {
                var components = node.go.GetComponents<Component>().Select(c => c == null ? "(missing script)" : c.GetType().Name + (c is Behaviour behaviour && !behaviour.enabled ? "(disabled)" : ""));
                parts.Add("{\"path\":" + Json.Str(node.path) + ",\"active\":" + (node.go.activeInHierarchy ? "true" : "false")
                          + ",\"hideFlags\":" + Json.Str(node.go.hideFlags.ToString())
                          + ",\"components\":[" + string.Join(",", components.Select(Json.Str)) + "]" + GraphicState(node.go) + "}");
            }
            return "[" + string.Join(",", parts) + "]";
        }

        // Every node under the root with the exact hierarchy path `root` (inactive ones included): active state,
        // components ("(missing script)" for a lost script) and, when the node carries recovered source data, each
        // source component with the Unity component it was converted to. Read by reflection, no assembly reference.
        // Nodes active in the hierarchy also carry what they look like (visual fields, all optional): screen rect
        // `r` (pixels, origin bottom-left), local rect size `sz`, inherited CanvasGroup alpha `ga`, own CanvasGroup
        // alpha `cg`, Image/RawImage state `img` and Text/TextMeshPro state `txt`.
        static string InspectTree(string root)
        {
            var start = Resources.FindObjectsOfTypeAll<Transform>().FirstOrDefault(t => t.gameObject.scene.IsValid() && PathOf(t.gameObject) == root);
            if (!start) return "null";
            var parts = new List<string>();
            var stack = new Stack<KeyValuePair<Transform, float>>();
            stack.Push(new KeyValuePair<Transform, float>(start, InheritedGroupAlpha(start.parent)));
            while (stack.Count > 0 && parts.Count < 5000)
            {
                var entry = stack.Pop();
                var t = entry.Key;
                var go = t.gameObject;
                var b = new StringBuilder("{\"p\":" + Json.Str(PathOf(go)) + ",\"self\":" + (go.activeSelf ? "true" : "false")
                                          + ",\"active\":" + (go.activeInHierarchy ? "true" : "false") + ",\"c\":[");
                var first = true;
                Component source = null, tmp = null;
                Image image = null; RawImage raw = null; Text text = null; CanvasGroup group = null;
                foreach (var c in go.GetComponents<Component>())
                {
                    if (!first) b.Append(','); first = false;
                    if (c == null) { b.Append(Json.Str("(missing script)")); continue; }
                    var type = c.GetType();
                    if (type.Name == "RecoveredSourceNode") source = c;
                    else if (c is Image i) image = image ?? i;
                    else if (c is RawImage r) raw = raw ?? r;
                    else if (c is Text x) text = text ?? x;
                    else if (c is CanvasGroup g) group = group ?? g;
                    else if (tmp == null && c is Graphic && type.Name.StartsWith("TextMeshPro")) tmp = c;
                    b.Append(Json.Str(type.Name + (c is Behaviour behaviour && !behaviour.enabled ? "(disabled)" : "")));
                }
                b.Append(']');
                var alpha = entry.Value;
                if (group && group.enabled) alpha = group.ignoreParentGroups ? group.alpha : alpha * group.alpha;
                for (var i = t.childCount - 1; i >= 0; i--) stack.Push(new KeyValuePair<Transform, float>(t.GetChild(i), alpha));
                var value = TextOf(go);
                if (value != null) b.Append(",\"t\":").Append(Json.Str(value));
                if (image) b.Append(",\"s\":").Append(Json.Str(image.sprite ? image.sprite.name : null));
                if (source) b.Append(",\"src\":").Append(SourceBindings(source));
                if (go.activeInHierarchy)
                {
                    try { AppendVisual(b, go, alpha, group, image, raw, text, tmp); }
                    catch (Exception error) { b.Append(",\"visualError\":").Append(Json.Str(error.GetType().Name + ": " + error.Message)); }
                }
                parts.Add(b.Append('}').ToString());
            }
            return "[" + string.Join(",\n", parts) + "]";
        }

        static float InheritedGroupAlpha(Transform parent)
        {
            float alpha = 1;
            for (var t = parent; t != null; t = t.parent)
            {
                var group = t.GetComponent<CanvasGroup>();
                if (!group || !group.enabled) continue;
                alpha *= group.alpha;
                if (group.ignoreParentGroups) break;
            }
            return alpha;
        }

        static void AppendVisual(StringBuilder b, GameObject go, float groupAlpha, CanvasGroup group, Image image, RawImage raw, Text text, Component tmp)
        {
            var rect = ScreenRect(go);
            if (rect.HasValue) b.Append(",\"r\":").Append(Json.Rect(rect.Value));
            if (go.transform is RectTransform local)
                b.Append(",\"sz\":[").Append(Json.Num(local.rect.width)).Append(',').Append(Json.Num(local.rect.height)).Append(']');
            b.Append(",\"ga\":").Append(Json.Num(groupAlpha));
            if (group) b.Append(",\"cg\":").Append(Json.Num(group.enabled ? group.alpha : 1));
            Graphic picture = image ? (Graphic)image : raw;
            if (picture)
            {
                var texture = picture.mainTexture;
                var material = picture.materialForRendering;
                var shader = material ? material.shader : null;
                bool hasSprite = image && image.overrideSprite;
                var spriteMesh = go.GetComponent("CreatorSpriteMesh") as Behaviour;
                var mask = go.GetComponent<Mask>();
                bool stencilImage = image && mask && !mask.showMaskGraphic && mask.graphic == image;
                bool emptyMesh = image && !hasSprite && spriteMesh && spriteMesh.enabled &&
                    (!mask || !mask.MaskEnabled() || mask.graphic != image);
                b.Append(",\"img\":{\"k\":").Append(Json.Str(picture.GetType().Name))
                 .Append(",\"on\":").Append(picture.enabled ? "true" : "false")
                 .Append(",\"tex\":").Append((image ? hasSprite : raw.texture != null) ? "true" : "false")
                 .Append(",\"emptyMesh\":").Append(emptyMesh ? "true" : "false")
                 .Append(",\"tn\":").Append(Json.Str(texture ? texture.name : null));
                if (stencilImage)
                {
                    bool colorWrites = !material || !material.HasProperty("_ColorMask") || material.GetFloat("_ColorMask") != 0;
                    b.Append(",\"stencilOnly\":true,\"stencilColorWrites\":").Append(colorWrites ? "true" : "false");
                }
                if (texture) b.Append(",\"ts\":[").Append(texture.width).Append(',').Append(texture.height).Append(']');
                b.Append(",\"col\":").Append(ColorJson(picture.color))
                 .Append(",\"mat\":").Append(Json.Str(material ? material.name : null))
                 .Append(",\"sh\":").Append(Json.Str(shader ? shader.name : null))
                 .Append(",\"shOk\":").Append(shader && shader.isSupported ? "true" : "false")
                 .Append(",\"ray\":").Append(picture.raycastTarget ? "true" : "false");
                if (image) b.Append(",\"type\":").Append(Json.Str(image.type.ToString()));
                b.Append('}');
            }
            if (text)
            {
                float size = text.fontSize;
                var units = text.pixelsPerUnit;
                var fitted = size;
                if (text.resizeTextForBestFit && units > 0) fitted = text.cachedTextGenerator.fontSizeUsedForBestFit / units;
                b.Append(",\"txt\":{\"k\":\"Text\",\"on\":").Append(text.enabled ? "true" : "false")
                 .Append(",\"fs\":").Append(Json.Num(size)).Append(",\"rs\":").Append(Json.Num(fitted))
                 .Append(",\"fit\":").Append(text.resizeTextForBestFit ? "true" : "false")
                 .Append(",\"min\":").Append(text.resizeTextMinSize).Append(",\"max\":").Append(text.resizeTextMaxSize)
                 .Append(",\"al\":").Append(Json.Str(text.alignment.ToString()))
                 .Append(",\"ho\":").Append(Json.Str(text.horizontalOverflow.ToString())).Append(",\"vo\":").Append(Json.Str(text.verticalOverflow.ToString()))
                 .Append(",\"pw\":").Append(Json.Num(text.preferredWidth)).Append(",\"ph\":").Append(Json.Num(text.preferredHeight))
                 .Append(",\"rw\":").Append(Json.Num(text.rectTransform.rect.width)).Append(",\"rh\":").Append(Json.Num(text.rectTransform.rect.height))
                 .Append(",\"sp\":").Append(Json.Num(text.lineSpacing)).Append(",\"col\":").Append(ColorJson(text.color))
                 .Append(",\"font\":").Append(Json.Str(text.font ? text.font.name : null)).Append('}');
            }
            else if (tmp)
            {
                var area = ((Graphic)tmp).rectTransform.rect;
                b.Append(",\"txt\":{\"k\":\"TMP\",\"on\":").Append(((Behaviour)tmp).enabled ? "true" : "false")
                 .Append(",\"fs\":").Append(Json.Num(FloatProperty(tmp, "fontSizeBase"))).Append(",\"rs\":").Append(Json.Num(FloatProperty(tmp, "fontSize")))
                 .Append(",\"fit\":").Append(Property(tmp, "enableAutoSizing") is bool auto && auto ? "true" : "false")
                 .Append(",\"min\":").Append(Json.Num(FloatProperty(tmp, "fontSizeMin"))).Append(",\"max\":").Append(Json.Num(FloatProperty(tmp, "fontSizeMax")))
                 .Append(",\"al\":").Append(Json.Str(Property(tmp, "alignment")?.ToString()))
                 .Append(",\"ho\":").Append(Json.Str(Property(tmp, "overflowMode")?.ToString()))
                 .Append(",\"pw\":").Append(Json.Num(FloatProperty(tmp, "preferredWidth"))).Append(",\"ph\":").Append(Json.Num(FloatProperty(tmp, "preferredHeight")))
                 .Append(",\"rw\":").Append(Json.Num(area.width)).Append(",\"rh\":").Append(Json.Num(area.height))
                 .Append(",\"sp\":").Append(Json.Num(FloatProperty(tmp, "characterSpacing"))).Append(",\"col\":").Append(ColorJson(((Graphic)tmp).color))
                 .Append(",\"font\":").Append(Json.Str((Property(tmp, "font") as UnityEngine.Object)?.name)).Append('}');
            }
        }

        static readonly Dictionary<string, PropertyInfo> properties = new Dictionary<string, PropertyInfo>();

        static object Property(object target, string name)
        {
            var type = target.GetType();
            var key = type.FullName + "." + name;
            if (!properties.TryGetValue(key, out var property))
                properties[key] = property = type.GetProperty(name, BindingFlags.Public | BindingFlags.Instance);
            return property?.GetValue(target);
        }

        static double FloatProperty(object target, string name) => Property(target, name) is float value ? value : double.NaN;

        static string ColorJson(Color c) => "[" + Json.Num(c.r) + "," + Json.Num(c.g) + "," + Json.Num(c.b) + "," + Json.Num(c.a) + "]";

        static string SourceBindings(Component source)
        {
            object Read(object target, string field) => target?.GetType().GetField(field, BindingFlags.Public | BindingFlags.Instance)?.GetValue(target);
            var b = new StringBuilder("{\"id\":" + Json.Str(Read(source, "sourceId") as string) + ",\"name\":" + Json.Str(Read(source, "sourceName") as string) + ",\"b\":[");
            var first = true;
            foreach (var binding in (Read(source, "components") as Array) ?? Array.Empty<object>())
            {
                if (!first) b.Append(','); first = false;
                var native = Read(binding, "native") as UnityEngine.Object;
                var known = native != null;
                b.Append("{\"type\":").Append(Json.Str(Read(binding, "type") as string))
                 .Append(",\"enabled\":").Append(Read(binding, "enabled") is bool on && on ? "true" : "false")
                 .Append(",\"native\":").Append(Json.Str(known ? native.GetType().Name : null));
                if (native is Behaviour behaviour) b.Append(",\"nativeEnabled\":").Append(behaviour.enabled ? "true" : "false");
                b.Append('}');
            }
            return b.Append("]}").ToString();
        }

        // Why a node's Graphic does or does not take a ray at its centre: its own Raycast and every ancestor filter.
        static string RayCheck(string path)
        {
            var go = Index(false).FirstOrDefault(n => n.path == path).go;
            if (!go) return "{\"path\":" + Json.Str(path) + ",\"exists\":false}";
            var graphic = go.GetComponent<Graphic>();
            var rect = ScreenRect(go);
            var point = rect.HasValue ? rect.Value.center : Vector2.zero;
            var camera = graphic && graphic.canvas && graphic.canvas.renderMode != RenderMode.ScreenSpaceOverlay ? graphic.canvas.worldCamera : null;
            var b = new StringBuilder("{\"path\":" + Json.Str(path) + ",\"point\":[" + Json.Num(point.x) + "," + Json.Num(point.y) + "]");
            b.Append(",\"camera\":").Append(Json.Str(camera ? camera.name : null));
            if (graphic) b.Append(",\"graphicRaycast\":").Append(graphic.Raycast(point, camera) ? "true" : "false");
            b.Append(",\"filters\":[");
            var first = true;
            for (var t = go.transform; t != null; t = t.parent)
            {
                foreach (var component in t.GetComponents<Component>())
                {
                    string state = null;
                    if (component is CanvasGroup group) state = "blocksRaycasts=" + group.blocksRaycasts + " interactable=" + group.interactable + " alpha=" + group.alpha + " ignoreParent=" + group.ignoreParentGroups;
                    else if (component is ICanvasRaycastFilter filter && component is Behaviour behaviour && behaviour.isActiveAndEnabled)
                        state = "valid=" + filter.IsRaycastLocationValid(point, camera);
                    if (state == null) continue;
                    if (!first) b.Append(','); first = false;
                    b.Append(Json.Str(t.name + ":" + component.GetType().Name + ":" + state));
                }
            }
            return b.Append("]}").ToString();
        }

        static string GraphicState(GameObject go)
        {
            var graphic = go.GetComponent<Graphic>();
            var renderer = go.GetComponent<CanvasRenderer>();
            if (!graphic || !renderer) return "";
            return ",\"graphic\":{\"type\":" + Json.Str(graphic.GetType().Name) + ",\"enabled\":" + (graphic.enabled ? "true" : "false")
                   + ",\"depth\":" + graphic.depth + ",\"cull\":" + (renderer.cull ? "true" : "false")
                   + ",\"alpha\":" + Json.Num(graphic.color.a) + ",\"rendererAlpha\":" + Json.Num(renderer.GetAlpha())
                   + ",\"inheritedAlpha\":" + Json.Num(renderer.GetInheritedAlpha()) + ",\"raycastTarget\":" + (graphic.raycastTarget ? "true" : "false")
                   + ",\"canvas\":" + Json.Str(graphic.canvas ? graphic.canvas.name : null) + ",\"material\":" + Json.Str(graphic.materialForRendering ? graphic.materialForRendering.shader.name : null)
                   + ",\"texture\":" + Json.Str(graphic.mainTexture ? graphic.mainTexture.name : null) + FontState(graphic) + "}";
        }

        // TextMeshPro text (read by reflection): font asset, its first atlas size and the texture its material samples.
        static string FontState(Graphic graphic)
        {
            var type = graphic.GetType();
            if (type.GetProperty("font")?.GetValue(graphic) is not UnityEngine.Object font || !type.Name.Contains("TextMeshPro")) return "";
            var atlas = font.GetType().GetProperty("atlasTexture")?.GetValue(font) as Texture;
            var material = type.GetProperty("fontSharedMaterial")?.GetValue(graphic) as Material;
            var sampled = material && material.HasProperty("_MainTex") ? material.GetTexture("_MainTex") : null;
            return ",\"font\":" + Json.Str(font.name) + ",\"atlas\":" + Json.Str(atlas ? atlas.name + " " + atlas.width + "x" + atlas.height : null)
                   + ",\"fontMaterial\":" + Json.Str(material ? material.name : null) + ",\"sampled\":" + Json.Str(sampled ? sampled.name + " " + sampled.width + "x" + sampled.height : null);
        }

        // Where the last pointer state landed, as the input module sees it.
        static string InputState()
        {
            var system = EventSystem.current;
            var b = new StringBuilder("\"eventSystem\":" + (system ? "true" : "false"));
            if (!system) return b.ToString();
            b.Append(",\"module\":").Append(Json.Str(system.currentInputModule ? system.currentInputModule.GetType().Name : null));
            b.Append(",\"systemFocused\":").Append(system.isFocused ? "true" : "false");
            var position = GreaPlayInput.Position;
            var results = new List<RaycastResult>();
            system.RaycastAll(new PointerEventData(system) { position = position }, results);
            b.Append(",\"position\":[").Append(Json.Num(position.x)).Append(',').Append(Json.Num(position.y)).Append(']');
            b.Append(",\"hits\":[").Append(string.Join(",", results.Take(3).Select(r => Json.Str(PathOf(r.gameObject))))).Append(']');
            return b.ToString();
        }

        static string PathOf(GameObject go)
        {
            if (!go) return null;
            var parts = new List<string>();
            for (var t = go.transform; t != null; t = t.parent) parts.Add(t.name);
            parts.Reverse();
            return string.Join("/", parts);
        }

        static bool TopHit(GameObject go, Vector2 point)
        {
            var system = EventSystem.current;
            if (system == null) return false;
            var results = new List<RaycastResult>();
            system.RaycastAll(new PointerEventData(system) { position = point }, results);
            return results.Count > 0 && results[0].gameObject && results[0].gameObject.transform.IsChildOf(go.transform);
        }

        static Rect? ScreenRect(GameObject go)
        {
            if (go.transform is RectTransform rt)
            {
                var canvas = go.GetComponentInParent<Canvas>();
                var camera = canvas == null || canvas.rootCanvas.renderMode == RenderMode.ScreenSpaceOverlay ? null : canvas.rootCanvas.worldCamera;
                var corners = new Vector3[4];
                rt.GetWorldCorners(corners);
                var points = corners.Select(c => RectTransformUtility.WorldToScreenPoint(camera, c)).ToArray();
                return Rect.MinMaxRect(points.Min(p => p.x), points.Min(p => p.y), points.Max(p => p.x), points.Max(p => p.y));
            }
            var renderer = go.GetComponent<Renderer>();
            var main = Camera.main;
            if (renderer && main)
            {
                var b = renderer.bounds;
                var a = main.WorldToScreenPoint(b.min); var c2 = main.WorldToScreenPoint(b.max);
                return Rect.MinMaxRect(Mathf.Min(a.x, c2.x), Mathf.Min(a.y, c2.y), Mathf.Max(a.x, c2.x), Mathf.Max(a.y, c2.y));
            }
            return null;
        }

        static string TextOf(GameObject go)
        {
            var text = go.GetComponent<Text>();
            if (text) return text.text;
            foreach (var component in go.GetComponents<Component>())
            {
                if (component == null) continue;
                var type = component.GetType();
                if (!type.Name.StartsWith("TMP_") && !type.Name.StartsWith("TextMeshPro")) continue;
                var property = type.GetProperty("text", BindingFlags.Public | BindingFlags.Instance);
                if (property != null && property.PropertyType == typeof(string)) return property.GetValue(component) as string;
            }
            return null;
        }

        static float Alpha(GameObject go)
        {
            float alpha = 1;
            var graphic = go.GetComponent<Graphic>();
            if (graphic) alpha *= graphic.enabled ? graphic.color.a : 0;
            for (var t = go.transform; t != null; t = t.parent)
            {
                var group = t.GetComponent<CanvasGroup>();
                if (group) { alpha *= group.alpha; if (group.ignoreParentGroups) break; }
            }
            return alpha;
        }

        static string Snapshot(string name)
        {
            var b = new StringBuilder();
            b.Append("{\"contract\":\"").Append(Contract).Append("\",\"name\":").Append(Json.Str(name));
            b.Append(",\"frame\":").Append(Time.frameCount).Append(",\"time\":").Append(Json.Num(Time.realtimeSinceStartup));
            var view = GreaPlayDriver.ViewSize();
            b.Append(",\"screen\":[").Append(view.x).Append(',').Append(view.y).Append(']');
            b.Append(",\"routeCounts\":[").Append(GreaPlayRoute.Requests).Append(',').Append(GreaPlayRoute.Sockets).Append(',').Append(GreaPlayRoute.Refused).Append(']');
            b.Append(",\"scenes\":[").Append(string.Join(",", Enumerable.Range(0, SceneManager.sceneCount).Select(i => Json.Str(SceneManager.GetSceneAt(i).path)))).Append(']');
            lock (firstErrors)
            {
                b.Append(",\"errors\":").Append(errors).Append(",\"exceptions\":").Append(exceptions);
                b.Append(",\"firstErrors\":[").Append(string.Join(",", firstErrors.Select(Json.Str))).Append(']');
            }
            b.Append(",\"nodes\":[");
            var first = true;
            foreach (var node in Index(true))
            {
                if (!first) b.Append(','); first = false;
                b.Append("\n{\"p\":").Append(Json.Str(node.path));
                var rect = ScreenRect(node.go);
                if (rect.HasValue) b.Append(",\"r\":").Append(Json.Rect(rect.Value));
                var text = TextOf(node.go);
                if (text != null) b.Append(",\"t\":").Append(Json.Str(text));
                var image = node.go.GetComponent<Image>();
                if (image && image.sprite) b.Append(",\"s\":").Append(Json.Str(image.sprite.name));
                var raw = node.go.GetComponent<RawImage>();
                if (raw && raw.texture) b.Append(",\"s\":").Append(Json.Str(raw.texture.name));
                var sprite = node.go.GetComponent<SpriteRenderer>();
                if (sprite && sprite.sprite) b.Append(",\"s\":").Append(Json.Str(sprite.sprite.name));
                if (node.go.GetComponent<Graphic>() || node.go.GetComponent<CanvasGroup>()) b.Append(",\"a\":").Append(Json.Num(Alpha(node.go)));
                var selectable = node.go.GetComponent<Selectable>();
                if (selectable) b.Append(",\"i\":").Append(selectable.IsInteractable() ? "true" : "false");
                b.Append('}');
            }
            return b.Append("]}\n").ToString();
        }
    }

    static class Json
    {
        public static string Num(double value) => double.IsNaN(value) || double.IsInfinity(value) ? "null" : Math.Round(value, 2).ToString("R", CultureInfo.InvariantCulture);
        public static string Num6(double value) => double.IsNaN(value) || double.IsInfinity(value) ? "null" : Math.Round(value, 6).ToString("R", CultureInfo.InvariantCulture);
        public static string Num4(double value) => double.IsNaN(value) || double.IsInfinity(value) ? "null" : Math.Round(value, 4).ToString("R", CultureInfo.InvariantCulture);
        public static string Rect(Rect r) => "[" + Num(r.xMin) + "," + Num(r.yMin) + "," + Num(r.xMax) + "," + Num(r.yMax) + "]";

        public static string Str(string value)
        {
            if (value == null) return "null";
            var b = new StringBuilder("\"");
            foreach (var c in value)
            {
                switch (c)
                {
                    case '"': b.Append("\\\""); break;
                    case '\\': b.Append("\\\\"); break;
                    case '\n': b.Append("\\n"); break;
                    case '\r': b.Append("\\r"); break;
                    case '\t': b.Append("\\t"); break;
                    default:
                        if (c < 0x20 || char.IsSurrogate(c)) b.Append("\\u").Append(((int)c).ToString("x4")); else b.Append(c);
                        break;
                }
            }
            return b.Append('"').ToString();
        }
    }
}
