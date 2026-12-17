// Opt-in runtime for reflection-driven uGUI smoke in a background macOS Player.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.CompilerServices;
using GreaDevelopment.PlayProbe;
using UnityEngine;
using UnityEngine.Rendering;

namespace GreaDevelopment.UiSmoke
{
    public sealed class GreaUiSmoke : MonoBehaviour
    {
        const string Contract = "grea-ui-smoke/1";
        const BindingFlags Instance = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        const BindingFlags Static = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.FlattenHierarchy;

        [Serializable] sealed class Binding { public string type; public string[] path; }
        [Serializable] sealed class StackBinding { public string[] path, items; }
        [Serializable] sealed class Argument { public string type, value; public bool isNull; }
        [Serializable] sealed class Call { public string type, method; public string[] target; public Argument[] args; }
        [Serializable] sealed class Context { public string window; public Call[] before, onCreated; public Call entry; }
        [Serializable] sealed class Config
        {
            public string contract, windowBase, root, loading, open, close;
            public Binding manager, ready;
            public StackBinding stacks;
            public string[] windows, exclude, excludeNameContains, only, missingPrefixes, errorPrefixes;
            public bool[] openArgs;
            public Context[] contexts;
            public float startDelay, readySeconds = 180, openSeconds = 6, settleSeconds = 2, cleanupSeconds = 0.5f;
        }

        [Serializable] sealed class Plan { public string buildGuid; public string[] windows; }
        [Serializable] sealed class Pending { public string window, startUtc; public int index; }
        [Serializable] sealed class Completion { public string status, reason; }
        [Serializable] sealed class RuntimeInfo
        {
            public int pid, frontmostPid, width, height, screenWidth, screenHeight;
            public float dpi;
            public bool batchMode, unityFocused;
            public string contract = Contract, graphics, buildGuid, persistentDataPath;
            public string[] baselineErrors;
        }

        [Serializable] sealed class Row
        {
            public string window, status, closePhase, startUtc, endUtc, screenshot, diagnostic;
            public bool created, callbackReceived, hasRoot, baselineRestored;
            public int images, frontmostPid, frontmostPidAfter, captureWidth, captureHeight;
            public string[] emptyImagePaths = Array.Empty<string>(), errors = Array.Empty<string>(),
                cleanupErrors = Array.Empty<string>(), missing = Array.Empty<string>();
            // "path|sprite|texture|ratio|screenWxH|spriteWxH" for Simple/Filled images drawn larger than their texels.
            public string[] magnifiedImages = Array.Empty<string>();
            // "path|text" of the displayed texts; the report looks for raw IDs and unfilled placeholders.
            public string[] texts = Array.Empty<string>();
        }

        sealed class ReferenceComparer : IEqualityComparer<object>
        {
            public static readonly ReferenceComparer Instance = new ReferenceComparer();
            bool IEqualityComparer<object>.Equals(object x, object y) => ReferenceEquals(x, y);
            int IEqualityComparer<object>.GetHashCode(object value) => RuntimeHelpers.GetHashCode(value);
        }

        sealed class Attempt
        {
            public readonly Type type;
            public readonly Row row;
            public readonly Dictionary<object, GameObject> owned = new Dictionary<object, GameObject>(ReferenceComparer.Instance);
            public readonly HashSet<object> baseline;
            public Context context;
            public string phase = "before_open";
            public object target;
            public bool registered, retired, creationFinished;
            public Attempt(Type type, Row row, IEnumerable<object> baseline)
            {
                this.type = type;
                this.row = row;
                this.baseline = new HashSet<object>(baseline, ReferenceComparer.Instance);
            }

            // The closed generic delegate retains its own attempt even if the manager invokes it late.
            public void Callback<T>(T window)
            {
                if (retired) return;
                row.callbackReceived = true;
                target = window;
                if (target == null) return;
                phase = "callback";
                try
                {
                    foreach (var call in context?.onCreated ?? Array.Empty<Call>()) Invoke(call, target);
                }
                catch (Exception error) { row.diagnostic = Describe(error); }
            }
        }

        sealed class SceneObjects
        {
            public readonly HashSet<GameObject> objects = new HashSet<GameObject>();
            public readonly HashSet<Component> components = new HashSet<Component>();

            public SceneObjects(IEnumerable<GameObject> roots)
            {
                foreach (var root in roots.Where(item => item != null))
                    foreach (var component in root.GetComponentsInChildren<Component>(true))
                    {
                        if (component == null) continue;
                        objects.Add(component.gameObject);
                        components.Add(component);
                    }
            }
        }

        static GreaUiSmoke active;
        Attempt attempt;
        Config config;
        string output, processDirectory;
        object manager;
        Type windowBase;
        MethodInfo open, close;
        int pid, width, height, limit;
        readonly object logGate = new object();
        readonly List<string> errors = new List<string>(), missing = new List<string>(), cleanup = new List<string>();
        readonly HashSet<string> baselineErrors = new HashSet<string>(StringComparer.Ordinal);
        bool recording, cleaning;

        // Call on the Unity thread from the project UI lifecycle. These are inert outside an active attempt.
        public static void NotifyCreating(object window, GameObject root)
        {
            var a = active?.attempt;
            if (a == null || window == null || a.baseline.Contains(window)) return;
            a.owned[window] = root;
            if (window.GetType() != a.type) return;
            a.target = window;
            a.phase = "creating";
        }

        public static void NotifyCreated(object window)
        {
            var a = active?.attempt;
            if (a == null || !ReferenceEquals(a.target, window)) return;
            a.creationFinished = true;
            a.row.created = string.IsNullOrEmpty(a.row.closePhase);
            a.phase = "after_create";
        }

        public static void NotifyClosing(object window)
        {
            var a = active?.attempt;
            if (a == null || a.retired || window == null || window.GetType() != a.type || a.baseline.Contains(window)) return;
            a.target = window;
            a.row.closePhase ??= a.phase;
        }

#if UNITY_STANDALONE_OSX && !UNITY_EDITOR
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Boot()
        {
            var directory = Environment.GetEnvironmentVariable("GREA_UI_SMOKE_DIR");
            if (string.IsNullOrEmpty(directory)) return;
            Application.runInBackground = true;
            var host = new GameObject("GreaUiSmoke") { hideFlags = HideFlags.HideAndDontSave };
            DontDestroyOnLoad(host);
            active = host.AddComponent<GreaUiSmoke>();
            active.output = directory;
        }
#endif

        IEnumerator Start()
        {
            processDirectory = Environment.GetEnvironmentVariable("GREA_UI_SMOKE_ATTEMPT");
            if (string.IsNullOrEmpty(processDirectory))
                throw new InvalidOperationException("Set GREA_UI_SMOKE_ATTEMPT to a fresh process evidence directory");
            Directory.CreateDirectory(processDirectory);
            Application.logMessageReceivedThreaded += OnLog;
            var routine = RunGuarded();
            try { while (routine.MoveNext()) yield return routine.Current; }
            finally { (routine as IDisposable)?.Dispose(); }
        }

        IEnumerator RunGuarded()
        {
            var work = Run();
            try
            {
                while (true)
                {
                    bool next;
                    try { next = work.MoveNext(); }
                    catch (Exception error) { Finish("failed", Describe(error)); yield break; }
                    if (!next) break;
                    yield return work.Current;
                }
            }
            finally { (work as IDisposable)?.Dispose(); }
        }

        IEnumerator Run()
        {
            var path = Environment.GetEnvironmentVariable("GREA_UI_SMOKE_CONFIG");
            var json = string.IsNullOrEmpty(path) ? Resources.Load<TextAsset>("GreaUiSmokeConfig")?.text : File.ReadAllText(path);
            config = JsonUtility.FromJson<Config>(json ?? "");
            if (config == null || config.contract != Contract) throw new InvalidOperationException("Expected " + Contract);
            if (!Application.isBatchMode || SystemInfo.graphicsDeviceType != GraphicsDeviceType.Metal)
                throw new InvalidOperationException("Expected a batch Metal Player");
            using (var process = System.Diagnostics.Process.GetCurrentProcess()) pid = process.Id;
            width = EnvironmentInt("GREA_UI_SMOKE_WIDTH", 750);
            height = EnvironmentInt("GREA_UI_SMOKE_HEIGHT", 1334);
            limit = EnvironmentInt("GREA_UI_SMOKE_CASE_LIMIT", 0);
            var front = Foreground();
            if (config.startDelay > 0) yield return new WaitForSecondsRealtime(config.startDelay);
            var deadline = Now + config.readySeconds;
            while (manager == null)
            {
                manager = ResolveBinding(config.manager);
                if (manager != null && config.ready != null && !Equals(ResolveBinding(config.ready), true)) manager = null;
                if (manager != null) break;
                if (Now >= deadline) throw new TimeoutException("UI manager or project readiness deadline elapsed");
                yield return null;
            }

            windowBase = ResolveType(config.windowBase);
            close = Method(manager.GetType(), config.close, Instance, new[] { windowBase });
            var openArgs = config.openArgs ?? Array.Empty<bool>();
            open = manager.GetType().GetMethods(Instance).Single(method =>
            {
                if (method.Name != config.open || !method.IsGenericMethodDefinition || method.GetGenericArguments().Length != 1)
                    return false;
                var types = method.GetParameters().Select(p => p.ParameterType).ToArray();
                return types.Length == openArgs.Length + 1
                    && types[0] == typeof(Action<>).MakeGenericType(method.GetGenericArguments()[0])
                    && types.Skip(1).All(t => t == typeof(bool));
            });
            var candidates = Types(windowBase.Assembly)
                .Where(t => t.IsClass && windowBase.IsAssignableFrom(t) && !t.IsAbstract
                            && !t.ContainsGenericParameters && t.GetConstructor(Type.EmptyTypes) != null)
                .OrderBy(t => t.Name, StringComparer.Ordinal).ToArray();
            if (candidates.GroupBy(t => t.Name, StringComparer.Ordinal).Any(group => group.Count() > 1))
                throw new InvalidOperationException("Window names must be unique within the window assembly");
            var contexts = new Dictionary<Type, Context>();
            foreach (var context in config.contexts ?? Array.Empty<Context>())
            {
                var type = candidates.SingleOrDefault(t => Matches(t, context.window));
                if (type == null || IsExcluded(type))
                    throw new InvalidOperationException("Unknown or excluded context " + context.window);
                contexts.Add(type, context);
            }
            foreach (var name in (config.exclude ?? Array.Empty<string>()).Concat(config.only ?? Array.Empty<string>()))
                if (!candidates.Any(t => Matches(t, name))) throw new InvalidOperationException("Unknown window " + name);
            var windows = candidates.Where(t => !IsExcluded(t) &&
                (config.only == null || config.only.Length == 0 || config.only.Any(name => Matches(t, name)))).ToArray();
            if (windows.Length == 0) throw new InvalidOperationException("Window selection is empty");

            Directory.CreateDirectory(Path.Combine(output, "cases"));
            var ids = windows.Select(t => t.Name).ToArray();
            var planPath = Path.Combine(output, "plan.json");
            if (File.Exists(planPath))
            {
                var old = JsonUtility.FromJson<Plan>(File.ReadAllText(planPath));
                if (old.buildGuid != Application.buildGUID || !ids.SequenceEqual(old.windows, StringComparer.Ordinal))
                    throw new InvalidOperationException("Window plan changed since the prior process");
            }
            else Write(planPath, new Plan { windows = ids, buildGuid = Application.buildGUID });

            WindowList();  // Verify enumeration before any trial.
            BeginLog();
            yield return new WaitForSecondsRealtime(config.cleanupSeconds);
            lock (logGate)
            {
                recording = false;
                baselineErrors.UnionWith(errors);
            }
            var size = GreaPlayDriver.ViewSize();
            Write(Path.Combine(processDirectory, "runtime.json"), new RuntimeInfo {
                pid = pid, frontmostPid = front, width = size.x, height = size.y,
                screenWidth = Screen.width, screenHeight = Screen.height, dpi = Screen.dpi,
                batchMode = Application.isBatchMode, unityFocused = Application.isFocused,
                graphics = SystemInfo.graphicsDeviceType.ToString(), buildGuid = Application.buildGUID,
                persistentDataPath = Application.persistentDataPath, baselineErrors = baselineErrors.ToArray()
            });

            int completed = 0;
            for (int index = 0; index < windows.Length; index++)
            {
                var type = windows[index];
                var file = index.ToString("D5", CultureInfo.InvariantCulture);
                var resultPath = Path.Combine(output, "cases", file + ".json");
                if (File.Exists(resultPath)) continue;
                if (limit > 0 && completed >= limit) { Finish("restart", "Case limit reached"); yield break; }

                var before = WindowList();
                var roots = before.Select(Root).ToArray();
                var scene = new SceneObjects(roots);
                var stacks = StackSnapshot();
                var positions = RootPositions(roots);
                var row = new Row { window = type.Name, startUtc = Utc(), frontmostPid = Foreground() };
                if (before.Any(item => item.GetType() == type))
                {
                    row.status = "baseline_window";
                    row.endUtc = Utc();
                    row.baselineRestored = true;
                    row.frontmostPidAfter = row.frontmostPid;
                    Write(resultPath, row);
                    continue;
                }
                attempt = new Attempt(type, row, before);
                contexts.TryGetValue(type, out attempt.context);
                var pending = Path.Combine(processDirectory, "pending.json");
                Write(pending, new Pending { window = type.Name, index = index, startUtc = row.startUtc });
                BeginLog();
                var trial = Observe(attempt, openArgs, file);
                var failure = Guard(trial);
                while (failure.MoveNext()) yield return failure.Current;

                attempt.retired = true;
                lock (logGate) cleaning = true;
                var restore = Guard(Restore(attempt, before, roots, scene, stacks, positions));
                while (restore.MoveNext()) yield return restore.Current;
                if (row.status == null) row.status = row.closePhase == null ? "invoke_error" : "self_closed";
                lock (logGate)
                {
                    row.errors = errors.ToArray();
                    row.missing = missing.ToArray();
                    row.cleanupErrors = cleanup.ToArray();
                    recording = false;
                }
                attempt = null;
                row.endUtc = Utc();
                row.frontmostPidAfter = Foreground();
                Write(resultPath, row);
                File.Delete(pending);
                completed++;

                // Outstanding work, failed teardown or unexpected baseline changes require a fresh process.
                if (!row.baselineRestored || row.cleanupErrors.Length > 0 || row.diagnostic != null ||
                    row.status == "timeout" || row.status == "callback_missing" ||
                    row.status == "callback_failed" || row.status == "invoke_error")
                {
                    Finish("restart", row.window + ": " + row.status + ", restored=" + row.baselineRestored);
                    yield break;
                }
            }
            Finish("completed", null);
        }

        IEnumerator Guard(IEnumerator work)
        {
            try
            {
                while (true)
                {
                    bool next;
                    try { next = work.MoveNext(); }
                    catch (Exception error)
                    {
                        if (cleaning) lock (logGate) Add(cleanup, Describe(error));
                        else attempt.row.diagnostic = Describe(error);
                        yield break;
                    }
                    if (!next) break;
                    yield return work.Current;
                }
            }
            finally { (work as IDisposable)?.Dispose(); }
        }

        IEnumerator Observe(Attempt a, bool[] openArgs, string file)
        {
            var row = a.row;
            var context = a.context;
            foreach (var call in context?.before ?? Array.Empty<Call>()) Invoke(call, manager);
            a.phase = "opening";
            if (HasEntry(context))
            {
                if (Equals(Invoke(context.entry, manager), false) && a.target == null)
                {
                    row.status = "context_unavailable";
                    yield break;
                }
            }
            else
            {
                var callback = typeof(Attempt).GetMethod(nameof(Attempt.Callback)).MakeGenericMethod(a.type)
                    .CreateDelegate(typeof(Action<>).MakeGenericType(a.type), a);
                open.MakeGenericMethod(a.type).Invoke(manager, new object[] { callback }.Concat(openArgs.Cast<object>()).ToArray());
            }
            if (a.phase == "opening") a.phase = "awaiting_callback";
            var deadline = Now + config.openSeconds;
            while (true)
            {
                Poll(a);
                if (!string.IsNullOrEmpty(row.closePhase) || row.diagnostic != null || row.callbackReceived ||
                    (HasEntry(context) && (a.creationFinished || row.created)) || Now >= deadline) break;
                yield return null;
            }

            if (row.closePhase != null) row.status = "self_closed";
            else if (row.diagnostic != null) row.status = "invoke_error";
            else if (row.callbackReceived && !row.created) row.status = "callback_failed";
            else if (row.created && (row.callbackReceived || HasEntry(context))) row.status = "created";
            else if (a.creationFinished || row.created || (a.registered && a.target != null && config.loading != null
                     && Equals(Member(a.target.GetType(), a.target, config.loading), false)))
                row.status = "callback_missing";
            else row.status = "timeout";

            a.phase = "settling";
            deadline = Now + config.settleSeconds;
            while (row.status == "created" && Now < deadline)
            {
                yield return null;
                Poll(a);
                if (row.closePhase != null) row.status = "self_closed";
                else if (row.diagnostic != null) row.status = "invoke_error";
            }

            var root = Root(a.target);
            row.hasRoot = root != null;
            if (root == null || row.status == "self_closed") yield break;
            var empty = new List<string>();
            var magnified = new List<string>();
            foreach (var img in root.GetComponentsInChildren<UnityEngine.UI.Image>(false))
            {
                if (!img.enabled || img.color.a < 0.01f) continue;
                row.images++;
                var sprite = img.overrideSprite;
                if (IsWhiteBlock(img, sprite != null ? sprite.texture : null, sprite != null))
                    empty.Add(NodePath(img.transform, root.transform));
                var ratio = Magnification(img, sprite, out var screen);
                if (ratio >= MagnifiedRatio && magnified.Count < 64)
                    magnified.Add(NodePath(img.transform, root.transform) + "|" + sprite.name + "|" + sprite.texture.name + "|" +
                        ratio.ToString("0.00", System.Globalization.CultureInfo.InvariantCulture) + "|" +
                        Mathf.RoundToInt(screen.x) + "x" + Mathf.RoundToInt(screen.y) + "|" +
                        Mathf.RoundToInt(sprite.rect.width) + "x" + Mathf.RoundToInt(sprite.rect.height));
            }
            row.magnifiedImages = magnified.ToArray();
            foreach (var raw in root.GetComponentsInChildren<UnityEngine.UI.RawImage>(false))
            {
                if (!raw.enabled || raw.color.a < 0.01f) continue;
                row.images++;
                if (IsWhiteBlock(raw, raw.texture, false)) empty.Add(NodePath(raw.transform, root.transform));
            }
            row.emptyImagePaths = empty.ToArray();
            row.texts = Texts(root).Take(400).ToArray();
            // Read the emulated viewport once the frame is complete; mid-frame its contents are not guaranteed
            // (Metal returned black captures from the coroutine body).
            yield return new WaitForEndOfFrame();
            try
            {
                Foreground();
                var frame = GreaPlayDriver.Render(width, height);
                if (frame == null) throw new InvalidOperationException("Offscreen capture returned no frame");
                try
                {
                    var screenshot = "cases/" + file + ".png";
                    File.WriteAllBytes(Path.Combine(output, screenshot), frame.EncodeToPNG());
                    row.screenshot = screenshot;
                    row.captureWidth = frame.width;
                    row.captureHeight = frame.height;
                }
                finally { Destroy(frame); }
            }
            catch (Exception error) { lock (logGate) Add(errors, "capture: " + Describe(error)); }
        }

        static IEnumerable<string> Texts(GameObject root)
        {
            // TextMeshPro is optional in a project, so it is bound by name.
            var tmp = Type.GetType("TMPro.TMP_Text, Unity.TextMeshPro");
            foreach (var item in root.GetComponentsInChildren<Behaviour>(false))
            {
                if (item == null || !item.isActiveAndEnabled) continue;
                var value = item is UnityEngine.UI.Text text ? text.text :
                    tmp != null && tmp.IsInstanceOfType(item) ? tmp.GetProperty("text")?.GetValue(item) as string : null;
                if (string.IsNullOrWhiteSpace(value)) continue;
                value = value.Replace('\r', ' ').Replace('\n', ' ');
                yield return NodePath(item.transform, root.transform) + "|" + (value.Length > 200 ? value.Substring(0, 200) : value);
            }
        }

        void Poll(Attempt a)
        {
            var windows = WindowList();
            foreach (var window in windows.Where(item => !a.baseline.Contains(item)))
            {
                var root = Root(window);
                if (root != null || !a.owned.ContainsKey(window)) a.owned[window] = root;
                if (a.retired || window.GetType() != a.type) continue;
                a.registered = true;
                a.target = window;
            }
            if (a.retired || a.row.closePhase != null || a.target == null) return;
            var alive = Root(a.target) != null;
            if (alive && (a.row.callbackReceived || (!a.creationFinished && a.phase != "creating" &&
                          (config.loading == null || Equals(Member(a.type, a.target, config.loading), false)))))
                a.row.created = true;
            if (a.row.created && (!alive || (a.registered && !windows.Any(item => ReferenceEquals(item, a.target)))))
                a.row.closePhase = a.phase;
        }

        IEnumerator Restore(Attempt a, object[] before, GameObject[] roots, SceneObjects scene, object[][] stacks,
                            (Transform parent, int sibling, bool active)[] positions)
        {
            var touched = new HashSet<object>(ReferenceComparer.Instance);
            var deadline = Now + config.cleanupSeconds;
            do
            {
                Poll(a);
                foreach (var window in WindowList().Reverse().Where(item => !a.baseline.Contains(item)))
                {
                    if (!touched.Add(window)) continue;
                    try { close.Invoke(manager, new[] { window }); }
                    catch (Exception error) { lock (logGate) Add(cleanup, "close: " + Describe(error)); }
                }
                var current = new SceneObjects(roots);
                foreach (var root in a.owned.Values.Concat(current.objects).Where(item => item != null).Distinct())
                {
                    if (scene.objects.Contains(root)) continue;
                    root.SetActive(false);
                    Destroy(root);
                }
                foreach (var component in current.components)
                    if (component != null && scene.objects.Contains(component.gameObject) && !scene.components.Contains(component))
                        Destroy(component);

                yield return null;
            } while (Now < deadline);

            var after = WindowList();
            var currentScene = new SceneObjects(roots);
            a.row.baselineRestored = before.SequenceEqual(after, ReferenceComparer.Instance)
                && before.Select(Root).SequenceEqual(roots)
                && RootPositions(roots).SequenceEqual(positions)
                && currentScene.objects.SetEquals(scene.objects) && currentScene.components.SetEquals(scene.components)
                && SameStacks(stacks, StackSnapshot())
                && a.owned.Values.All(root => root == null || scene.objects.Contains(root));
        }

        bool IsExcluded(Type type) => (config.exclude ?? Array.Empty<string>()).Any(name => Matches(type, name)) ||
            (config.excludeNameContains ?? Array.Empty<string>()).Any(part => type.Name.IndexOf(part, StringComparison.Ordinal) >= 0);

        static bool Matches(Type type, string name) => type.Name == name || type.FullName == name;

        object[] WindowList()
        {
            var registry = Follow(manager.GetType(), manager, config.windows);
            if (registry is IDictionary dictionary) registry = dictionary.Values;
            if (!(registry is IEnumerable values)) throw new InvalidOperationException("Window registry must be enumerable");
            var windows = values.Cast<object>().ToArray();
            if (windows.Any(window => !windowBase.IsInstanceOfType(window)))
                throw new InvalidOperationException("Window registry contains a value outside the window base");
            return windows;
        }

        static (Transform parent, int sibling, bool active)[] RootPositions(IEnumerable<GameObject> roots) =>
            roots.Select(root => root == null ? (null, -1, false) :
                (root.transform.parent, root.transform.GetSiblingIndex(), root.activeSelf)).ToArray();

        object[][] StackSnapshot()
        {
            if (config.stacks == null) return Array.Empty<object[]>();
            var stacks = (IEnumerable)Follow(manager.GetType(), manager, config.stacks.path);
            return stacks.Cast<object>().Select(stack =>
                ((IEnumerable)Follow(stack.GetType(), stack, config.stacks.items)).Cast<object>().ToArray()).ToArray();
        }

        static bool SameStacks(object[][] before, object[][] after) => before.Length == after.Length &&
            before.Select((stack, index) => stack.SequenceEqual(after[index])).All(equal => equal);

        GameObject Root(object window) => window == null ? null : Member(window.GetType(), window, config.root) as GameObject;

        static IEnumerable<Type> Types(Assembly assembly)
        {
            try { return assembly.GetTypes(); }
            catch (ReflectionTypeLoadException error)
            {
                throw new InvalidOperationException("Incomplete reflection in " + assembly.GetName().Name, error);
            }
        }

        static Type ResolveType(string name)
        {
            return Type.GetType(name) ?? AppDomain.CurrentDomain.GetAssemblies()
                .Select(assembly => assembly.GetType(name, false))
                .Where(type => type != null).Distinct().SingleOrDefault()
                ?? throw new InvalidOperationException("Unknown type " + name);
        }

        static object ResolveBinding(Binding binding) => Follow(ResolveType(binding.type), null, binding.path);

        static object Follow(Type type, object target, string[] path)
        {
            foreach (var member in path ?? Array.Empty<string>())
            {
                if (type == null) return null;
                target = Member(type, target, member);
                type = target?.GetType();
            }
            return target;
        }

        static object Member(Type type, object target, string name)
        {
            var flags = (target == null ? Static : Instance) | BindingFlags.DeclaredOnly;
            for (var current = type; current != null; current = current.BaseType)
            {
                var property = current.GetProperty(name, flags);
                if (property != null) return property.GetValue(target);
                var field = current.GetField(name, flags);
                if (field != null) return field.GetValue(target);
                var method = current.GetMethod(name, flags, null, Type.EmptyTypes, null);
                if (method != null && !method.IsGenericMethod) return method.Invoke(target, null);
            }
            throw new MissingMemberException(type.FullName, name);
        }

        static MethodInfo Method(Type type, string name, BindingFlags flags, Type[] parameters)
        {
            var method = type.GetMethod(name, flags, null, parameters, null);
            if (method == null || method.IsGenericMethod || !method.GetParameters().Select(p => p.ParameterType).SequenceEqual(parameters))
                throw new MissingMethodException(type.FullName, name);
            return method;
        }

        // JsonUtility materializes an absent serializable field as an empty object, so presence is the method name.
        static bool HasEntry(Context context) => !string.IsNullOrEmpty(context?.entry?.method);

        static object Invoke(Call call, object fallback)
        {
            bool isStatic = !string.IsNullOrEmpty(call.type);
            var type = isStatic ? ResolveType(call.type) : fallback.GetType();
            var target = isStatic ? null : fallback;
            if (call.target != null && call.target.Length > 0)
            {
                target = Follow(type, target, call.target);
                if (target == null) throw new InvalidOperationException("Context target unavailable: " + string.Join(".", call.target));
                type = target.GetType();
            }
            var args = call.args ?? Array.Empty<Argument>();
            var parameters = args.Select(arg => ResolveType(arg.type)).ToArray();
            var values = args.Select((arg, i) => ConvertArgument(arg, parameters[i])).ToArray();
            return Method(type, call.method, target == null ? Static : Instance, parameters).Invoke(target, values);
        }

        static object ConvertArgument(Argument arg, Type type)
        {
            if (arg.isNull)
            {
                if (type.IsValueType) throw new InvalidOperationException("Null context argument for " + type);
                return null;
            }
            if (type.IsEnum)
            {
                var value = Enum.Parse(type, arg.value, false);
                if (!Enum.IsDefined(type, value)) throw new InvalidOperationException("Unknown enum member " + arg.value);
                return value;
            }
            if (type == typeof(string) || type.IsPrimitive || type == typeof(decimal))
                return Convert.ChangeType(arg.value, type, CultureInfo.InvariantCulture);
            throw new InvalidOperationException("A context argument must be a scalar, enum or null");
        }

        void BeginLog()
        {
            lock (logGate)
            {
                errors.Clear();
                missing.Clear();
                cleanup.Clear();
                cleaning = false;
                recording = true;
            }
        }

        void OnLog(string message, string stack, LogType kind)
        {
            lock (logGate)
            {
                if (!recording) return;
                var prefix = (config.missingPrefixes ?? Array.Empty<string>()).FirstOrDefault(value => message.StartsWith(value, StringComparison.Ordinal));
                if (prefix != null) Add(missing, message.Substring(prefix.Length));
                if (kind != LogType.Error && kind != LogType.Exception && kind != LogType.Assert &&
                    !(config.errorPrefixes ?? Array.Empty<string>()).Any(value => message.StartsWith(value, StringComparison.Ordinal))) return;
                var first = (stack ?? "").Split('\n').Select(line => line.Trim()).FirstOrDefault(line =>
                    line.Length > 0 && !line.StartsWith("UnityEngine.Debug", StringComparison.Ordinal));
                var diagnostic = Shorten(string.IsNullOrEmpty(first) ? message : message + " @ " + first);
                if (!baselineErrors.Contains(diagnostic)) Add(cleaning ? cleanup : errors, diagnostic);
            }
        }

        static string Shorten(string value) => value.Substring(0, Math.Min(value.Length, 1024));

        static void Add(List<string> values, string value)
        {
            if (values.Count >= 128 || string.IsNullOrEmpty(value)) return;
            value = Shorten(value);
            if (!values.Contains(value)) values.Add(value);
        }

        static bool IsWhiteBlock(UnityEngine.UI.MaskableGraphic graphic, Texture texture, bool hasSprite)
        {
            if (texture != null) return false;
            var renderer = graphic.canvasRenderer;
            var rect = graphic.rectTransform.rect;
            var canvas = graphic.canvas;
            if (canvas == null || !canvas.isActiveAndEnabled || renderer.cull || rect.width <= 0f || rect.height <= 0f ||
                graphic.color.a * renderer.GetInheritedAlpha() < 0.01f) return false;
            var mask = graphic.GetComponent<UnityEngine.UI.Mask>();
            if (mask != null && mask.isActiveAndEnabled && !mask.showMaskGraphic) return false;
            var material = graphic.material;
            var materialTexture = material != null && material != graphic.defaultMaterial ? material.mainTexture : null;
            if (materialTexture != null && materialTexture != Texture2D.whiteTexture) return false;
            var color = graphic.color * renderer.GetColor();
            return hasSprite || (color.r >= 0.98f && color.g >= 0.98f && color.b >= 0.98f);
        }

        const float MagnifiedRatio = 1.5f;

        /// <summary>Screen pixels per sprite texel for an Image drawn in one piece (Simple or Filled), measured in the
        /// capture's pixels; 0 when it cannot be measured or is smaller than 16 px. Sliced and Tiled images stretch or
        /// repeat by design and are left out.</summary>
        static float Magnification(UnityEngine.UI.Image img, Sprite sprite, out Vector2 screen)
        {
            screen = default;
            if (sprite == null || sprite.texture == null || img.type == UnityEngine.UI.Image.Type.Sliced ||
                img.type == UnityEngine.UI.Image.Type.Tiled) return 0f;
            var canvas = img.canvas;
            if (canvas == null || !canvas.isActiveAndEnabled || img.canvasRenderer.cull) return 0f;
            var camera = canvas.renderMode == RenderMode.ScreenSpaceOverlay ? null : canvas.worldCamera;
            var corners = new Vector3[4];
            img.rectTransform.GetWorldCorners(corners);
            var a = RectTransformUtility.WorldToScreenPoint(camera, corners[0]);
            var b = RectTransformUtility.WorldToScreenPoint(camera, corners[2]);
            screen = new Vector2(Mathf.Abs(b.x - a.x), Mathf.Abs(b.y - a.y));
            var texels = sprite.rect.size;
            if (screen.x < 16f || screen.y < 16f || texels.x < 1f || texels.y < 1f) return 0f;
            var x = screen.x / texels.x;
            var y = screen.y / texels.y;
            // A preserved aspect fits the sprite inside the rect, so the smaller scale is the drawn one.
            return img.preserveAspect ? Mathf.Min(x, y) : Mathf.Max(x, y);
        }

        static string NodePath(Transform node, Transform root)
        {
            var path = node.name;
            while (node != root && node.parent != null) { node = node.parent; path = node.name + "/" + path; }
            return path;
        }

        static double Now => Time.realtimeSinceStartupAsDouble;
        static string Utc() => DateTime.UtcNow.ToString("O");
        static int EnvironmentInt(string key, int fallback) =>
            int.TryParse(Environment.GetEnvironmentVariable(key), out var result) ? result : fallback;
        static string Describe(Exception error)
        {
            while (error is TargetInvocationException && error.InnerException != null) error = error.InnerException;
            return Shorten(error.GetType().Name + ": " + error.Message + " @ " + error.StackTrace?.Split('\n').FirstOrDefault());
        }

        static void Write(string path, object value)
        {
            var temporary = path + ".tmp";
            File.WriteAllText(temporary, JsonUtility.ToJson(value));
            File.Move(temporary, path);
        }

        void Finish(string status, string reason)
        {
            Write(Path.Combine(processDirectory, "completion.json"), new Completion { status = status, reason = reason });
            Application.Quit(status == "failed" ? 2 : 0);
        }

        void OnDestroy()
        {
            Application.logMessageReceivedThreaded -= OnLog;
            if (ReferenceEquals(active, this)) active = null;
        }

        const string ObjC = "/usr/lib/libobjc.A.dylib";
        [DllImport(ObjC, EntryPoint = "objc_getClass")] static extern IntPtr GetClass(string name);
        [DllImport(ObjC, EntryPoint = "sel_registerName")] static extern IntPtr Selector(string name);
        [DllImport(ObjC, EntryPoint = "objc_msgSend")] static extern IntPtr SendId(IntPtr receiver, IntPtr selector);
        [DllImport(ObjC, EntryPoint = "objc_msgSend")] static extern int SendInt(IntPtr receiver, IntPtr selector);

        int Foreground()
        {
            var workspace = SendId(GetClass("NSWorkspace"), Selector("sharedWorkspace"));
            var app = SendId(workspace, Selector("frontmostApplication"));
            var front = SendInt(app, Selector("processIdentifier"));
            if (front <= 0 || front == pid) throw new InvalidOperationException("Background Player check failed");
            return front;
        }
    }
}
