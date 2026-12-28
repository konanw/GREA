// GREA step runner: executes a declarative UI step scenario inside a uGUI Player and exits with a fixed code.
// Opt-in: inert unless GREA_STEPS_SCENARIO names a scenario file. Input goes through a virtual BaseInput override on
// the active BaseInputModule (StandaloneInputModule and other legacy-input modules); the OS cursor, keyboard and
// window focus are never used. Modules that ignore BaseInputModule.inputOverride (InputSystemUIInputModule) block
// with an explicit reason.
//
// A scenario holds steps or cases, an "autoplay" policy (GreaStepAutoplay.cs) or a "walk" (GreaStepWalk.cs).
// GreaStepScreens.cs shows a photographed page on several screens, GreaStepPlayers.cs meets other players,
// GreaSceneMeter.cs measures what a 3D scene costs.
//
// Exit codes: 0 all steps passed, 2 invalid scenario or setup, 3 a step could not be applied before its timeout,
// 4 an assertion failed. Every line starts with "GREA-STEPS <utc> <id> <phase>".
//
// Project specifics stay in the project: subclass GreaStepExtension and call GreaStepRunner.Register from a
// [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)] method. Scenario and step keys that
// neither the runner nor a registered extension declares are rejected.
//
// A "platform" section (scenario, case or step) scripts the simulated platform SDK of com.grea.framework: payments,
// ads, login and the network answer what the scenario says. The runner finds PlatformSimulation by name, so projects
// without the package still compile.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace GreaDevelopment.Steps
{
    /// <summary>Project hooks. Every member has a neutral default; override only what the project needs.</summary>
    public abstract class GreaStepExtension
    {
        /// <summary>Additional top-level scenario keys this extension reads (from <see cref="GreaStepScenario.Raw"/>).</summary>
        public virtual IEnumerable<string> ScenarioKeys => Array.Empty<string>();

        /// <summary>Additional step keys this extension reads (from <see cref="GreaStep.Raw"/>).</summary>
        public virtual IEnumerable<string> StepKeys => Array.Empty<string>();

        /// <summary>Claim a scenario phase and run it entirely in project code (the runner then does nothing).</summary>
        public virtual bool RunPhase(GreaStepScenario scenario) => false;

        /// <summary>Resolve a root name the default lookup (GameObject.Find name, then name + "(Clone)") misses.</summary>
        public virtual GameObject ResolveRoot(string name) => null;

        /// <summary>Translate an expected text such as "text:123". Return null to keep the text.</summary>
        public virtual string Localize(string text) => null;

        /// <summary>Normalize displayed text before comparison. Return null to keep the text.</summary>
        public virtual string NormalizeText(string text, GreaStep step) => null;

        /// <summary>Decide a selector match the default rules cannot express. Return null to use the defaults.</summary>
        public virtual bool? Matches(Transform target, Transform root, string selector) => null;

        /// <summary>Rewrite a click selector (for example a label taken from game data). Return null to keep it.</summary>
        public virtual string ResolveClick(GreaStep step, string selector) => null;

        /// <summary>Treat a step as a click although it has no "click" key (for example a target named by a game id).</summary>
        public virtual bool IsClick(GreaStep step) => false;

        /// <summary>Click candidates for a selector. Return null to use the default selector lookup.</summary>
        public virtual IEnumerable<RectTransform> ClickCandidates(GreaStep step, GameObject root, string selector) => null;

        /// <summary>Narrow the object a click searches in (for example one tile of a list). Return null to keep root.</summary>
        public virtual GameObject ClickRoot(GreaStep step, GameObject root) => null;

        /// <summary>Runs before each action attempt while a step waits. Return null when ready, otherwise why not yet
        /// (for example while scrolling a recycled list with <see cref="GreaStepRunner.DragScroll"/>).</summary>
        public virtual string Prepare(GreaStepRunner runner, GreaStep step, GameObject root) => null;

        /// <summary>Adjust how long a step may wait for its root and action.</summary>
        public virtual float StepTimeout(GreaStepScenario scenario, GreaStep step, float proposed) => proposed;

        /// <summary>Adjust how long a step's assertions are polled.</summary>
        public virtual float AssertSeconds(GreaStepScenario scenario, GreaStep step, float proposed) => proposed;

        /// <summary>Runs before each case of a multi-case scenario.</summary>
        public virtual IEnumerator BeforeCase(GreaStepScenario next, Action<bool> done)
        {
            done(true);
            yield break;
        }

        /// <summary>Project assertion for this step after the core assertions, polled with them. observed is null when the
        /// observation root is absent. Return a failure detail or null.</summary>
        public virtual string CheckStep(GreaStep step, GameObject observed) => null;

        /// <summary>Project assertion after the last step. Return a failure detail or null.</summary>
        public virtual string CheckScenario(GreaStepScenario scenario) => null;

        /// <summary>Run between cases of a multi-case scenario, for example to close windows the case opened.</summary>
        public virtual IEnumerator AfterCase(GreaStepScenario finished, Action<bool> done)
        {
            done(true);
            yield break;
        }

        /// <summary>Capture the current frame. Return null for the default end-of-frame screen capture.</summary>
        public virtual Texture2D Capture() => null;

        // ---------- autoplay (GreaStepAutoplay.cs) ----------

        /// <summary>Answer a named autoplay condition ("check" with its "args"). Return null when the name is not this extension's.</summary>
        public virtual bool? AutoplayCheck(string name, IDictionary<string, object> args) => null;

        /// <summary>Advance a project flow kind by one tick: return Running (optionally with a step to apply), Done or
        /// Stuck. Return null when the kind is not this extension's.</summary>
        public virtual GreaFlowResult AdvanceFlow(GreaStepRunner runner, GreaFlowState state) => null;

        /// <summary>The project's open windows (for unknown-window closing and stall detection). Return null when unknown.</summary>
        public virtual IEnumerable<GameObject> OpenWindows() => null;

        /// <summary>True while the game is still starting (loading, login); autoplay then uses startupStallSeconds.</summary>
        public virtual bool StartupPending() => false;

        /// <summary>A value that changes whenever the game makes progress (level, currency, story step). Null when none.</summary>
        public virtual string ProgressToken() => null;

        /// <summary>A short state line for autoplay logs and results, for example "level=3 gold=120".</summary>
        public virtual string StateSummary() => null;

        // ---------- walk (GreaStepWalk.cs) ----------

        /// <summary>What the game's guide points at now; target is null while it points at nothing. Return false when this
        /// project part has no guide.</summary>
        public virtual bool GuideTarget(out GameObject target)
        {
            target = null;
            return false;
        }

        /// <summary>The buttons that show a lit red dot now. Return null when this project part has no dots.</summary>
        public virtual IEnumerable<GameObject> Dots() => null;

        /// <summary>What the time line of a walk names, for example place, level or story step. Values that change by
        /// themselves all the time, such as kills, belong in <see cref="ProgressToken"/>. "place" is where the player is.</summary>
        public virtual IEnumerable<KeyValuePair<string, string>> WalkFacts() => null;

        /// <summary>How many of an item the player has. Return null when the item is not this extension's.</summary>
        public virtual long? Owned(string item) => null;

        /// <summary>Every place the game's own tables say an item comes from, with the buttons that lead there.</summary>
        public virtual IEnumerable<GreaWalkSource> WalkSources() => null;

        // ---------- several players (GreaStepPlayers.cs) ----------

        /// <summary>The name under which the other players see this one. Return null until this player is in the game.</summary>
        public virtual string PlayerName() => null;

        /// <summary>The names of the other players the game shows here now. Return null when this project part does not know;
        /// an empty list means that nobody is in sight.</summary>
        public virtual IEnumerable<string> SeenPlayers() => null;

        /// <summary>What has to be as it was when this player comes back after losing its connection, as the game shows it now:
        /// for example x, y and health. Return null when this project part does not know.</summary>
        public virtual IEnumerable<KeyValuePair<string, double>> PlayerState() => null;
    }

    public sealed class GreaStepScenario
    {
        public string Id;
        public string Phase;
        public float StartupWait;
        public float AssertSeconds = -1f;
        public bool StripRichText;
        public GreaStep[] Steps = Array.Empty<GreaStep>();
        public GreaStepScenario[] Cases = Array.Empty<GreaStepScenario>();
        /// <summary>Rule-driven play instead of fixed steps (see GreaStepAutoplay.cs).</summary>
        public GreaAutoplayPolicy Autoplay;
        /// <summary>Play like a person instead of fixed steps (see GreaStepWalk.cs).</summary>
        public GreaWalkPlan Walk;
        /// <summary>The "platform" section as JSON, or null.</summary>
        public string Platform;
        public IDictionary<string, object> Raw;
        public string Path;
    }

    public sealed class GreaStep
    {
        public int Index;
        public string Root, Label, Observe;
        public string Click, ClickText, ClickHidden, ClickGraphic, ClickSprite, Within, ItemText;
        public Vector2 ClickOffset;
        public bool SampleClickArea, Scroll, WaitClosed, CaptureViewport, WaitForText, StripRichText;
        public int HoldFrames, Occurrence;
        public string ScrollTarget;
        public float Wheel;
        public string Input, InputTarget, InputText;
        public string WaitClickRoot, WaitClick;
        public float WaitClickDelay;
        public string[] WaitClickPriority;
        public bool DismissWaitClickRoot;
        public float Wait = -1f, Timeout = -1f, AssertSeconds = -1f;
        public string[] Text, AbsentText, Visible, Hidden, Active;
        public string TextPath, TextTarget, Subtree;
        public string Toggle;
        public bool ToggleOn;
        public string Slider;
        public float SliderValue;
        public bool HasSlider;
        /// <summary>First word of the note: how the progression suite planned this step's picture, or null.</summary>
        public string Planned;
        /// <summary>What the simulated platform answers from this step on, as JSON, or null.</summary>
        public string Platform;
        /// <summary>What another player must have done before this step, or null.</summary>
        public GreaPlayerWait WaitPlayer;
        /// <summary>What the other players are told when this step has passed, or null.</summary>
        public string Tell;
        public IDictionary<string, object> Raw;

        public bool IsClick => !string.IsNullOrEmpty(Click);
        public bool HasAssertions =>
            Text?.Length > 0 || AbsentText?.Length > 0 || Visible?.Length > 0 || Hidden?.Length > 0 ||
            Active?.Length > 0 || !string.IsNullOrEmpty(Subtree) || !string.IsNullOrEmpty(Toggle) || HasSlider;
    }

    [DefaultExecutionOrder(-32000)]
    public sealed partial class GreaStepRunner : MonoBehaviour
    {
        public const string ScenarioEnv = "GREA_STEPS_SCENARIO";
        public const string CaptureEnv = "GREA_STEPS_CAPTURE_DIR";
        /// <summary>Set to 1 to log the text of every open canvas after each step, for the text audit of the suite.</summary>
        public const string ScreenTextEnv = "GREA_STEPS_SCREEN_TEXT";
        /// <summary>Set to 1 to log which pictures each window shows, for the art inventory of the project.</summary>
        public const string PicturesEnv = "GREA_STEPS_PICTURES";
        public const string ResultEnv = "GREA_STEPS_RESULT";
        /// <summary>Marks the suite writes in a step's note. A marked picture that cannot be taken is logged as
        /// "capture skipped" and changes neither the result nor the time of the project's steps.</summary>
        public const string PlannedCapture = "grea:capture";
        /// <summary>The whole step is a picture the suite put in front of the next step.</summary>
        public const string PlannedCaptureBefore = "grea:capture-before";
        const float CaptureSeconds = 5f;
        const float DefaultStepTimeout = 12f;
        const float DefaultFirstTimeout = 80f;
        const float DefaultWait = 0.6f;
        const float DefaultAssertSeconds = 5f;

        static readonly string[] CoreScenarioKeys =
            { "id", "phase", "steps", "cases", "startupWait", "assertSeconds", "stripRichText", "note", "autoplay", "platform",
              "walk" };
        static readonly string[] CoreStepKeys =
        {
            "root", "label", "note", "observe", "click", "clickText", "clickHidden", "clickGraphic", "clickSprite",
            "clickOffset", "within", "itemText", "sampleClickArea", "scroll", "holdFrames", "occurrence",
            "clickOccurrence", "matchIndex", "waitClosed", "scrollTarget", "wheel", "input", "inputTarget",
            "inputText", "waitClickRoot", "waitClick", "waitClickDelay", "waitClickPriority", "dismissWaitClickRoot",
            "wait", "timeout", "assertSeconds", "waitForText", "captureViewport", "stripRichText", "text",
            "absentText", "textPath", "textTarget", "visible", "hidden", "active", "subtree", "toggle", "toggleOn",
            "slider", "sliderValue", "platform", "waitPlayer", "tell",
        };

        static readonly List<GreaStepExtension> extensions = new List<GreaStepExtension>();
        static GreaStepRunner instance;

        readonly List<RaycastResult> hits = new List<RaycastResult>();
        GreaStepPointer pointer;
        BaseInputModule module;
        BaseInput previous;
        GreaStepScenario scenario;
        string scope = "";
        string blocked;
        Vector2? revealHint;
        int exitCode = -1;

        /// <summary>Register project hooks. Call before the first scene loads.</summary>
        public static void Register(GreaStepExtension extension)
        {
            if (extension != null && !extensions.Contains(extension))
                extensions.Add(extension);
        }

        /// <summary>True while a scenario run owns the virtual pointer.</summary>
        public static bool IsActive => instance != null;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Boot()
        {
            var path = Environment.GetEnvironmentVariable(ScenarioEnv);
            if (string.IsNullOrEmpty(path))
                return;
            GreaStepScenario plan;
            try
            {
                plan = Load(path);
            }
            catch (Exception error)
            {
                Debug.LogError($"GREA-STEPS {DateTime.UtcNow:O} setup invalid scenario {path}: {error.Message}");
                WriteResult(2, "setup", -1, error.Message);
                Application.Quit(2);
                return;
            }
            foreach (var extension in extensions)
            {
                if (extension.RunPhase(plan))
                {
                    Debug.Log($"GREA-STEPS {DateTime.UtcNow:O} {plan.Id} {plan.Phase} phase owned by {extension.GetType().FullName}");
                    return;
                }
            }
            if (plan.Cases.Length == 0 && plan.Steps.Length == 0 && plan.Autoplay == null && plan.Walk == null)
            {
                var detail = $"scenario {plan.Id} has no steps or cases and no extension runs phase '{plan.Phase}'";
                Debug.LogError($"GREA-STEPS {DateTime.UtcNow:O} setup {detail}");
                WriteResult(2, plan.Id, -1, detail);
                Application.Quit(2);
                return;
            }
            var host = new GameObject(nameof(GreaStepRunner)) { hideFlags = HideFlags.HideAndDontSave };
            DontDestroyOnLoad(host);
            instance = host.AddComponent<GreaStepRunner>();
            instance.pointer = host.AddComponent<GreaStepPointer>();
            instance.scenario = plan;
            Application.quitting += () => WriteOwn("left");
        }

        // ---------- simulated platform ----------

        const string PlatformType = "Grea.Game.Platform.PlatformSimulation, Grea.Game.Contracts";
        static bool platformUsed;

        // An extension that declares the key reads the section itself.
        static bool PlatformOwned =>
            extensions.Any(extension => extension.ScenarioKeys.Contains("platform") || extension.StepKeys.Contains("platform"));

        static object Platform(string method, params object[] arguments)
        {
            var type = Type.GetType(PlatformType) ??
                throw new InvalidDataException("a platform section needs PlatformSimulation of com.grea.framework in the Player");
            try
            {
                return type.GetMethod(method).Invoke(null, arguments);
            }
            catch (TargetInvocationException error)
            {
                throw new InvalidDataException("platform: " + error.InnerException?.Message);
            }
        }

        static string PlatformSection(IDictionary<string, object> raw, string where)
        {
            if (!raw.TryGetValue("platform", out var value) || PlatformOwned)
                return null;
            try
            {
                var json = GreaStepJson.Write(value);
                Platform("Check", json);
                platformUsed = true;
                return json;
            }
            catch (InvalidDataException error)
            {
                throw new InvalidDataException(where + error.Message);
            }
        }

        // Before the first scene, so that a login the game starts in Awake already meets the scenario. Whatever is wrong
        // with the file is reported by Boot, which reads it again.
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void BeginPlatform()
        {
            var path = Environment.GetEnvironmentVariable(ScenarioEnv);
            if (string.IsNullOrEmpty(path))
                return;
            try
            {
                if (GreaStepJson.Parse(File.ReadAllText(path, Encoding.UTF8)) is IDictionary<string, object> raw &&
                    raw.TryGetValue("platform", out var section) && !PlatformOwned)
                    Platform("Begin", GreaStepJson.Write(section));
            }
            catch (Exception)
            {
            }
        }

        // A case starts from the scenario's own section, then adds its own. The first one finds the former applied.
        void BeginCase(GreaStepScenario item, bool first)
        {
            if (!platformUsed)
                return;
            if (!first)
                Platform("Begin", scenario.Platform);
            if (item.Platform != null)
                Platform("Apply", item.Platform);
        }

        void LogPlatform()
        {
            if (!platformUsed)
                return;
            foreach (var call in (string[])Platform("TakeCalls"))
                Log("platform call " + call);
        }

        // Why a platform section had no effect, or null.
        static string PlatformUnreached() =>
            platformUsed && Type.GetType(PlatformType).GetProperty("Current").GetValue(null) == null
                ? "the platform section reached no game: call PlatformSimulation.Use where the game makes its SimulatedPlatform"
                : null;

        // The same at the end of a scenario, where it also names the outcomes nothing asked for.
        string PlatformProblem()
        {
            if (!platformUsed)
                return null;
            LogPlatform();
            var unreached = PlatformUnreached();
            if (unreached != null)
                return unreached;
            foreach (var left in (string[])Platform("Unused"))
                Log("platform unused " + left);
            return null;
        }

        // ---------- scenario model ----------

        /// <summary>Parse and validate a scenario file with the registered extensions' keys (no steps needed for a phase an extension runs).</summary>
        public static GreaStepScenario Load(string path)
        {
            var raw = GreaStepJson.Parse(File.ReadAllText(path, Encoding.UTF8)) as IDictionary<string, object>;
            if (raw == null)
                throw new InvalidDataException("the scenario must be a JSON object");
            var plan = ParseScenario(raw, "");
            plan.Path = path;
            return plan;
        }

        static GreaStepScenario ParseScenario(IDictionary<string, object> raw, string where)
        {
            var known = new HashSet<string>(CoreScenarioKeys.Concat(extensions.SelectMany(e => e.ScenarioKeys)));
            var unknown = raw.Keys.Where(key => !known.Contains(key)).ToArray();
            if (unknown.Length > 0)
                throw new InvalidDataException($"{where}unknown scenario keys {string.Join(",", unknown)}");
            var plan = new GreaStepScenario
            {
                Raw = raw,
                Id = Str(raw, "id"),
                Phase = Str(raw, "phase") ?? "",
                StartupWait = Num(raw, "startupWait", 0f),
                AssertSeconds = Num(raw, "assertSeconds", -1f),
                StripRichText = Bool(raw, "stripRichText"),
                Platform = PlatformSection(raw, where),
            };
            if (string.IsNullOrEmpty(plan.Id))
                throw new InvalidDataException(where + "id is required");
            if (raw.TryGetValue("steps", out var steps))
                plan.Steps = ((steps as IList<object>) ?? throw new InvalidDataException(where + "steps must be an array"))
                    .Select((step, index) => ParseStep(step as IDictionary<string, object>, index, $"{where}steps[{index}] "))
                    .ToArray();
            if (raw.TryGetValue("cases", out var cases))
            {
                if (where.Length > 0)
                    throw new InvalidDataException(where + "cases cannot nest");
                plan.Cases = ((cases as IList<object>) ?? throw new InvalidDataException(where + "cases must be an array"))
                    .Select((item, index) => ParseScenario(item as IDictionary<string, object> ??
                        throw new InvalidDataException($"{where}cases[{index}] must be an object"), $"{where}cases[{index}] "))
                    .ToArray();
                if (plan.Cases.Any(item => item.Steps.Length == 0))
                    throw new InvalidDataException(where + "every case needs steps");
            }
            if (raw.TryGetValue("autoplay", out var autoplay))
            {
                if (where.Length > 0 || plan.Steps.Length > 0 || plan.Cases.Length > 0)
                    throw new InvalidDataException(where + "autoplay replaces steps and cases");
                plan.Autoplay = ParseAutoplay(autoplay, where);
            }
            if (raw.TryGetValue("walk", out var way))
            {
                if (where.Length > 0 || plan.Steps.Length > 0 || plan.Cases.Length > 0 || plan.Autoplay != null)
                    throw new InvalidDataException(where + "walk replaces steps, cases and autoplay");
                plan.Walk = ParseWalk(way, where);
            }
            return plan;
        }

        static GreaStep ParseStep(IDictionary<string, object> raw, int index, string where)
        {
            if (raw == null)
                throw new InvalidDataException(where + "must be an object");
            var known = new HashSet<string>(CoreStepKeys.Concat(extensions.SelectMany(e => e.StepKeys)));
            var unknown = raw.Keys.Where(key => !known.Contains(key)).ToArray();
            if (unknown.Length > 0)
                throw new InvalidDataException($"{where}unknown keys {string.Join(",", unknown)}");
            var step = new GreaStep
            {
                Raw = raw, Index = index,
                Root = Str(raw, "root"), Label = Str(raw, "label") ?? "", Observe = Str(raw, "observe"),
                Click = Str(raw, "click"), ClickText = Str(raw, "clickText"), ClickHidden = Str(raw, "clickHidden"),
                ClickGraphic = Str(raw, "clickGraphic"), ClickSprite = Str(raw, "clickSprite"),
                Within = Str(raw, "within"), ItemText = Str(raw, "itemText"),
                SampleClickArea = Bool(raw, "sampleClickArea"), Scroll = Bool(raw, "scroll"),
                HoldFrames = (int)Num(raw, "holdFrames", 0f),
                Occurrence = (int)Num(raw, "matchIndex", Num(raw, "clickOccurrence", Num(raw, "occurrence", 0f))),
                WaitClosed = Bool(raw, "waitClosed"),
                ScrollTarget = Str(raw, "scrollTarget"), Wheel = Num(raw, "wheel", 0f),
                Input = Str(raw, "input"), InputTarget = Str(raw, "inputTarget"), InputText = Str(raw, "inputText"),
                WaitClickRoot = Str(raw, "waitClickRoot"), WaitClick = Str(raw, "waitClick"),
                WaitClickDelay = Num(raw, "waitClickDelay", 0f), WaitClickPriority = Strings(raw, "waitClickPriority"),
                DismissWaitClickRoot = Bool(raw, "dismissWaitClickRoot"),
                Wait = Num(raw, "wait", -1f), Timeout = Num(raw, "timeout", -1f),
                AssertSeconds = Num(raw, "assertSeconds", -1f),
                WaitForText = Bool(raw, "waitForText"), CaptureViewport = Bool(raw, "captureViewport"),
                StripRichText = Bool(raw, "stripRichText"),
                Text = Strings(raw, "text"), AbsentText = Strings(raw, "absentText"),
                TextPath = Str(raw, "textPath"), TextTarget = Str(raw, "textTarget"),
                Visible = Strings(raw, "visible"), Hidden = Strings(raw, "hidden"), Active = Strings(raw, "active"),
                Subtree = Str(raw, "subtree"),
                Toggle = Str(raw, "toggle"), ToggleOn = Bool(raw, "toggleOn"),
                Planned = Plan(raw), Platform = PlatformSection(raw, where),
                WaitPlayer = ParsePlayerWait(raw, where), Tell = Str(raw, "tell"),
                Slider = Str(raw, "slider"), SliderValue = Num(raw, "sliderValue", 0f), HasSlider = raw.ContainsKey("slider"),
            };
            if (raw.TryGetValue("clickOffset", out var offset))
            {
                var map = offset as IDictionary<string, object> ?? throw new InvalidDataException(where + "clickOffset must be {x,y}");
                step.ClickOffset = new Vector2(Num(map, "x", 0f), Num(map, "y", 0f));
            }
            var problem = Validate(step);
            if (problem != null)
                throw new InvalidDataException(where + problem);
            return step;
        }

        static string Plan(IDictionary<string, object> raw) =>
            raw.TryGetValue("note", out var note) && note is string text &&
            text.StartsWith(PlannedCapture, StringComparison.Ordinal) ? text.Split(' ')[0] : null;

        static string Validate(GreaStep step)
        {
            if (string.IsNullOrEmpty(step.Root))
                return "root is required";
            if (step.Occurrence < 0 || step.HoldFrames < 0)
                return "occurrence and holdFrames must not be negative";
            if (string.IsNullOrEmpty(step.WaitClickRoot) != string.IsNullOrEmpty(step.WaitClick))
                return "waitClickRoot and waitClick go together";
            if (!string.IsNullOrEmpty(step.WaitClick) && (step.WaitClickRoot == step.Root ||
                !string.IsNullOrEmpty(step.Input) || !string.IsNullOrEmpty(step.InputTarget) ||
                !string.IsNullOrEmpty(step.ScrollTarget)))
                return "waitClick needs another root and no input or scrollTarget";
            if (!string.IsNullOrEmpty(step.Input) && (step.InputText == null || step.IsClick || !string.IsNullOrEmpty(step.ScrollTarget)))
                return "input needs inputText and no click or scrollTarget";
            if (!string.IsNullOrEmpty(step.ScrollTarget) && (step.IsClick || step.Wheel == 0 ||
                float.IsNaN(step.Wheel) || float.IsInfinity(step.Wheel)))
                return "scrollTarget needs a finite non-zero wheel and no click";
            if (step.WaitClosed && !IsClick(step))
                return "waitClosed needs click";
            return null;
        }

        static string Str(IDictionary<string, object> raw, string key) =>
            raw.TryGetValue(key, out var value) ? value as string ?? (value == null ? null :
                throw new InvalidDataException(key + " must be a string")) : null;

        static bool Bool(IDictionary<string, object> raw, string key) =>
            raw.TryGetValue(key, out var value) && (value is bool flag ? flag :
                throw new InvalidDataException(key + " must be a boolean"));

        static float Num(IDictionary<string, object> raw, string key, float fallback) =>
            raw.TryGetValue(key, out var value) ? (value is double number ? (float)number :
                throw new InvalidDataException(key + " must be a number")) : fallback;

        static string[] Strings(IDictionary<string, object> raw, string key)
        {
            if (!raw.TryGetValue(key, out var value))
                return null;
            var list = value as IList<object> ?? throw new InvalidDataException(key + " must be an array of strings");
            return list.Select(item => item as string ?? throw new InvalidDataException(key + " must be an array of strings")).ToArray();
        }

        // ---------- input ownership ----------

        void Update()
        {
            pointer.BeginFrame();
            Meet();
            var system = EventSystem.current;
            var current = system == null ? null : system.currentInputModule != null ? system.currentInputModule :
                system.GetComponent<BaseInputModule>();
            if (current != module)
            {
                RestoreInput();
                module = current;
                if (module != null)
                {
                    previous = module.inputOverride;
                    module.inputOverride = pointer;
                }
            }
            if (module != null && system != null && !system.isFocused)
                system.SendMessage("OnApplicationFocus", true, SendMessageOptions.DontRequireReceiver);
        }

        void OnDestroy()
        {
            RestoreInput();
            if (instance == this)
                instance = null;
        }

        void RestoreInput()
        {
            if (module != null && module.inputOverride == pointer)
                module.inputOverride = previous;
            previous = null;
        }

        bool CanPoint
        {
            get
            {
                var system = EventSystem.current;
                if (module != null && module.inputOverride != pointer)
                    blocked = $"input module {module.GetType().Name} ignores the virtual pointer";
                return pointer.Idle && module != null && module.isActiveAndEnabled && module.inputOverride == pointer &&
                    system != null && system.currentInputModule == module;
            }
        }

        // ---------- run ----------

        IEnumerator Start()
        {
            if (scenario.Autoplay != null)
            {
                yield return RunAutoplay(scenario.Autoplay);
                yield break;
            }
            if (scenario.Walk != null)
            {
                yield return RunWalk(scenario.Walk);
                yield break;
            }
            if (scenario.Cases.Length == 0)
            {
                yield return RunCase(scenario, code => exitCode = code);
                Finish(exitCode);
                yield break;
            }
            int first = 0;
            bool opening = true;
            foreach (var item in scenario.Cases)
            {
                BeginCase(item, opening);
                opening = false;
                foreach (var extension in extensions)
                {
                    bool ready = true;
                    yield return extension.BeforeCase(item, ok => ready = ok);
                    if (!ready)
                    {
                        Log($"blocked case={item.Id} detail=case setup failed");
                        Finish(3);
                        yield break;
                    }
                }
                int code = 0;
                yield return RunCase(item, status => code = status);
                Log($"case {item.Id} status={code}");
                if (first == 0)
                    first = code;
                foreach (var extension in extensions)
                {
                    bool cleaned = true;
                    yield return extension.AfterCase(item, success => cleaned = success);
                    if (!cleaned)
                    {
                        Log($"blocked case={item.Id} detail=cleanup failed");
                        Finish(3);
                        yield break;
                    }
                }
            }
            scope = $"{scenario.Id} {scenario.Phase}";
            Finish(first);
        }

        void Finish(int code)
        {
            Log(code == 0 ? "scenario steps completed" : $"scenario finished status={code}");
            WriteResult(code, scenario.Id, failedStep, failureDetail);
            Application.Quit(code);
        }

        int failedStep = -1;
        string failureDetail;

        static void WriteResult(int code, string id, int step, string detail)
        {
            var path = Environment.GetEnvironmentVariable(ResultEnv);
            if (string.IsNullOrEmpty(path))
                return;
            var status = code == 0 ? "passed" : code == 3 ? "blocked" : code == 4 ? "failed" : code == 5 ? "timeout" : "error";
            File.WriteAllText(path, "{\"contract\":\"grea-steps-result/1\",\"scenario\":" + GreaStepJson.Quote(id) +
                ",\"status\":\"" + status + "\",\"exitCode\":" + code + ",\"failedStep\":" + step +
                ",\"detail\":" + GreaStepJson.Quote(detail) + "}\n", new UTF8Encoding(false));
        }

        IEnumerator RunCase(GreaStepScenario plan, Action<int> done)
        {
            scope = $"{plan.Id} {plan.Phase}";
            Log($"start view={Screen.width}x{Screen.height} steps={plan.Steps.Length}");
            float inherited = -1f;
            for (int i = 0; i < plan.Steps.Length; i++)
            {
                var step = plan.Steps[i];
                if (step.Planned == PlannedCaptureBefore && i + 1 < plan.Steps.Length)
                {
                    yield return CaptureBefore(plan, i, limit => inherited = limit);
                    continue;
                }
                var deadline = inherited >= 0 ? inherited : Time.realtimeSinceStartup + TimeoutOf(plan, i);
                inherited = -1f;
                bool applied = false;
                yield return Apply(step, deadline, ok => applied = ok, extended => deadline = extended);
                if (!applied)
                {
                    Fail(i, $"blocked step={i} root={step.Root} click={step.Click} detail={blocked}");
                    if (blocked == "root absent")
                        Log("on screen: " + OnScreen());
                    Describe(Root(step.Root));
                    done(3);
                    yield break;
                }

                if (step.WaitClosed)
                {
                    bool closed = false;
                    yield return WaitClosed(step, deadline, ok => closed = ok);
                    if (!closed)
                    {
                        Fail(i, $"blocked step={i} root={step.Root} click={step.Click} detail=window did not close");
                        done(3);
                        yield break;
                    }
                }

                if (!string.IsNullOrEmpty(step.ScrollTarget))
                    while (!pointer.Idle)
                        yield return null;
                yield return new WaitForSecondsRealtime(step.Wait >= 0 ? step.Wait : DefaultWait);

                string failure = null;
                float assertSeconds = step.AssertSeconds >= 0 ? step.AssertSeconds :
                    plan.AssertSeconds >= 0 ? plan.AssertSeconds : DefaultAssertSeconds;
                foreach (var extension in extensions)
                    assertSeconds = extension.AssertSeconds(plan, step, assertSeconds);
                var assertDeadline = Time.realtimeSinceStartup + assertSeconds;
                while ((failure = Assertions(step, plan)) != null && Time.realtimeSinceStartup < assertDeadline)
                    yield return new WaitForSecondsRealtime(0.1f);
                Describe(ObservationRoot(step));
                DescribeScreen();
                // Extra information only: whatever goes wrong here must not decide the step.
                try { DescribePictures(ObservationRoot(step)); }
                catch (Exception error) { Log($"pictures skipped detail={error.GetType().Name}: {error.Message}"); }
                if (failure != null)
                {
                    Fail(i, $"assertion step={i} label={step.Label} {failure}");
                    done(4);
                    yield break;
                }
                if (step.CaptureViewport && step.Planned != null)
                    yield return CapturePlanned(i, string.IsNullOrEmpty(step.Observe) ? step.Root : step.Observe);
                else if (step.CaptureViewport)
                {
                    bool captured = false;
                    yield return CaptureStep(i, ok => captured = ok);
                    if (!captured)
                    {
                        done(4);
                        yield break;
                    }
                }
                if (step.CaptureViewport)
                {
                    yield return MeasureScene(i, step);
                    yield return CaptureScreens(i, step);
                }
                if (step.Tell != null)
                    Tell(step.Tell);
                Log($"step={i} root={step.Root} label={step.Label}");
                LogPlatform();
            }
            var unreached = PlatformProblem();
            if (unreached != null)
            {
                Fail(plan.Steps.Length, "blocked detail=" + unreached);
                done(3);
                yield break;
            }
            foreach (var extension in extensions)
            {
                var failure = extension.CheckScenario(plan);
                if (failure != null)
                {
                    Fail(plan.Steps.Length, $"assertion scenario {failure}");
                    done(4);
                    yield break;
                }
            }
            done(0);
        }

        static float TimeoutOf(GreaStepScenario plan, int index)
        {
            var step = plan.Steps[index];
            float timeout = step.Timeout > 0 ? step.Timeout : DefaultStepTimeout;
            if (step.Timeout <= 0 && index == 0)
                timeout = plan.StartupWait > 0 ? plan.StartupWait : DefaultFirstTimeout;
            foreach (var extension in extensions)
                timeout = extension.StepTimeout(plan, step, timeout);
            return timeout;
        }

        void Fail(int step, string message)
        {
            LogPlatform();
            // What the game then did without the scripted platform is a consequence, so name the cause with it.
            var unreached = PlatformUnreached();
            if (unreached != null && !message.Contains(unreached))
                message += "; " + unreached;
            failedStep = step;
            failureDetail = message;
            Log(message);
        }

        const int LostClickRetries = 2;
        GreaClickReceipt.State receipt;

        IEnumerator Apply(GreaStep step, float deadline, Action<bool> done, Action<float> extend)
        {
            blocked = "root absent";
            revealHint = null;
            if (step.Platform != null)
                Platform("Apply", step.Platform);
            int drags = 0, lost = 0;
            bool applied = false;
            GameObject lastChoiceRoot = null, pendingChoiceRoot = null;
            Button lastChoiceButton = null;
            float choiceReadyAt = 0f;
            var choiceStep = string.IsNullOrEmpty(step.WaitClick) ? null :
                new GreaStep { Label = "waiting for " + step.Root, SampleClickArea = true, Root = step.WaitClickRoot };
            while (!applied && Time.realtimeSinceStartup < deadline)
            {
                var awaited = Awaited(step.WaitPlayer, out var isLost);
                if (awaited != null)
                {
                    blocked = awaited;
                    if (isLost)
                        break;
                    yield return new WaitForSecondsRealtime(0.1f);
                    continue;
                }
                var root = Root(step.Root);
                var choiceRoot = choiceStep != null && (root == null || IsClick(step)) ? Root(step.WaitClickRoot) : null;
                if (step.DismissWaitClickRoot && choiceRoot != null)
                    blocked = "waiting for modal to close: " + step.WaitClickRoot;
                else if (root != null)
                {
                    var pending = Prepared(step, root);
                    if (pending != null)
                        blocked = pending;
                    else if (!string.IsNullOrEmpty(step.ScrollTarget))
                        applied = TryScroll(root, step);
                    else if (!string.IsNullOrEmpty(step.Input))
                        applied = TryEnterText(root, step);
                    else if (IsClick(step))
                    {
                        var selector = ResolveClick(step);
                        applied = TryClick(root, step, selector, null, out _);
                        if (applied && receipt != null)
                        {
                            // A page that slides or rebuilds between press and release swallows the click; a player taps again.
                            var sent = receipt;
                            while (!pointer.Idle)
                                yield return null;
                            yield return null;
                            if (sent.Lost && lost < LostClickRetries)
                            {
                                lost++;
                                applied = false;
                                blocked = "click was not delivered";
                                Log($"click lost label={step.Label} attempt={lost}: the target changed between press and release, clicking again");
                                deadline = Mathf.Max(deadline, Time.realtimeSinceStartup + 4f);
                                extend(deadline);
                                yield return new WaitForSecondsRealtime(0.5f);
                                continue;
                            }
                        }
                        if (!applied && step.Scroll && drags < 8 && pointer.Idle &&
                            (blocked.StartsWith("front=", StringComparison.Ordinal) || blocked == "target outside viewport") &&
                            Reveal(root, step, selector))
                        {
                            drags++;
                            deadline = Mathf.Max(deadline, Time.realtimeSinceStartup + 4f);
                            extend(deadline);
                            yield return new WaitForSecondsRealtime(1.2f);
                            continue;
                        }
                    }
                    else if (!string.IsNullOrEmpty(step.InputTarget) || step.InputText != null)
                        applied = TryEnterText(root, step);
                    else if (step.WaitForText && step.Text?.Length > 0 &&
                             MissingText(VisibleText(root, null, step), step.Text).Length != 0)
                        blocked = "expected text absent";
                    else
                        applied = true;
                }
                // A click can wait behind a modal that the scenario dismisses with a named choice.
                if (!applied && choiceStep != null && (root == null || IsClick(step)))
                {
                    if (pendingChoiceRoot != choiceRoot)
                    {
                        pendingChoiceRoot = choiceRoot;
                        choiceReadyAt = Time.realtimeSinceStartup + step.WaitClickDelay;
                    }
                    if (choiceRoot == null)
                        lastChoiceRoot = null;
                    else if (Time.realtimeSinceStartup >= choiceReadyAt)
                    {
                        bool retry = step.WaitClickDelay > 0 && lastChoiceButton != null &&
                            lastChoiceButton.isActiveAndEnabled && lastChoiceButton.IsInteractable();
                        if (lastChoiceRoot != choiceRoot || retry)
                        {
                            var original = blocked;
                            if (TryClick(choiceRoot, choiceStep, step.WaitClick, step.WaitClickPriority, out var button))
                            {
                                lastChoiceRoot = choiceRoot;
                                lastChoiceButton = button;
                                // A consumed choice disables its button before the close animation.
                                choiceReadyAt = Time.realtimeSinceStartup + 1.25f;
                            }
                            if (root != null || step.WaitClickDelay > 0 || step.WaitClickPriority?.Length > 0)
                                blocked = original;
                        }
                    }
                }
                if (!applied)
                    yield return new WaitForSecondsRealtime(0.2f);
            }
            done(applied);
        }

        string Prepared(GreaStep step, GameObject root)
        {
            foreach (var extension in extensions)
            {
                var pending = extension.Prepare(this, step, root);
                if (pending != null)
                    return pending;
            }
            return null;
        }

        IEnumerator WaitClosed(GreaStep step, float deadline, Action<bool> done)
        {
            var closing = Root(step.Root);
            while (closing != null && closing.activeInHierarchy && Time.realtimeSinceStartup < deadline)
            {
                // Let the dispatched press and release finish before checking or clicking again.
                yield return new WaitForSecondsRealtime(0.25f);
                if (closing != null && closing.activeInHierarchy && CanPoint && Time.realtimeSinceStartup < deadline)
                    TryClick(closing, step, ResolveClick(step), null, out _);
            }
            done(closing == null || !closing.activeInHierarchy);
        }

        // ---------- roots, selectors and text ----------

        static GameObject FindActive(string name)
        {
            var found = GameObject.Find(name) ?? GameObject.Find(name + "(Clone)");
            return found != null && found.activeInHierarchy ? found : null;
        }

        public static GameObject Root(string name)
        {
            if (string.IsNullOrEmpty(name))
                return null;
            var root = FindActive(name);
            if (root != null)
                return root;
            foreach (var extension in extensions)
            {
                root = extension.ResolveRoot(name);
                if (root != null && root.activeInHierarchy)
                    return root;
            }
            return null;
        }

        static GameObject ObservationRoot(GreaStep step) => Root(string.IsNullOrEmpty(step.Observe) ? step.Root : step.Observe);

        public static string PathOf(Transform node, Transform stop)
        {
            var names = new Stack<string>();
            for (; node != null && node != stop; node = node.parent)
                names.Push(node.name);
            return "/" + string.Join("/", names);
        }

        /// <summary>Default selector rules: exact name, a path suffix, or a path whose intermediate segments may carry "(Clone)".</summary>
        public static bool Matches(Transform target, Transform root, string selector)
        {
            foreach (var extension in extensions)
            {
                var decided = extension.Matches(target, root, selector);
                if (decided.HasValue)
                    return decided.Value;
            }
            return DefaultMatches(target, root, selector);
        }

        /// <summary>The default selector rules alone, for extensions that rewrite a selector and then match it.</summary>
        public static bool DefaultMatches(Transform target, Transform root, string selector)
        {
            if (target.name == selector || PathOf(target, root).EndsWith("/" + selector, StringComparison.Ordinal))
                return true;
            if (selector.IndexOf('/') < 0)
                return false;
            var parts = selector.Split('/');
            var node = target;
            for (int index = parts.Length - 1; index >= 0; index--, node = node.parent)
            {
                if (node == null || node == root)
                    return false;
                var expected = parts[index];
                if (node.name != expected && (index == parts.Length - 1 || node.name != expected + "(Clone)"))
                    return false;
            }
            return true;
        }

        static bool IsClick(GreaStep step) => step.IsClick || extensions.Any(extension => extension.IsClick(step));

        static IEnumerable<RectTransform> Targets(GameObject root, string selector) =>
            root.GetComponentsInChildren<RectTransform>(false).Where(t => selector.StartsWith("@", StringComparison.Ordinal)
                ? HasLabel(t, selector.Substring(1)) : Matches(t, root.transform, selector));

        static bool HasLabel(RectTransform target, string label)
        {
            var text = DisplayedText(target);
            return text != null && text.Trim() == label;
        }

        static Type tmpText;
        static PropertyInfo tmpTextProperty;

        // uGUI Text, or TextMeshPro's TMP_Text when the project has it (bound by name, no compile-time dependency).
        static string DisplayedText(Component node)
        {
            var text = node.GetComponent<Text>();
            if (text != null)
                return text.isActiveAndEnabled ? text.text : null;
            if (tmpText == null)
            {
                tmpText = Type.GetType("TMPro.TMP_Text, Unity.TextMeshPro") ?? typeof(void);
                tmpTextProperty = tmpText == typeof(void) ? null : tmpText.GetProperty("text");
            }
            if (tmpTextProperty == null)
                return null;
            var tmp = node.GetComponent(tmpText) as Behaviour;
            return tmp != null && tmp.isActiveAndEnabled ? tmpTextProperty.GetValue(tmp) as string : null;
        }

        /// <summary>Displayed text under root (uGUI Text and TextMeshPro), normalized for the step.</summary>
        public static string[] VisibleText(GameObject root, string target, GreaStep step)
        {
            var words = new List<string>();
            foreach (var node in root.GetComponentsInChildren<RectTransform>(false))
            {
                var value = DisplayedText(node);
                if (string.IsNullOrWhiteSpace(value))
                    continue;
                if (!string.IsNullOrEmpty(target) && !Matches(node, root.transform, target))
                    continue;
                words.Add(Normalize(value.Replace('\r', ' ').Replace('\n', ' '), step));
            }
            return words.ToArray();
        }

        static string Normalize(string text, GreaStep step)
        {
            if (step != null && (step.StripRichText || instance?.scenario?.StripRichText == true))
                text = Regex.Replace(text, "</?[a-zA-Z]+(?:=[^>]*)?>", string.Empty);
            foreach (var extension in extensions)
                text = extension.NormalizeText(text, step) ?? text;
            return text;
        }

        static string Localize(string text)
        {
            foreach (var extension in extensions)
            {
                var localized = extension.Localize(text);
                if (localized != null)
                    return localized;
            }
            return text;
        }

        static string[] MissingText(string[] words, string[] expected) =>
            expected.Where(word => { var wanted = Localize(word); return !words.Any(actual => actual.Contains(wanted)); }).ToArray();

        static string ResolveClick(GreaStep step)
        {
            var selector = step.Click ?? string.Empty;
            if (selector.StartsWith("@text:", StringComparison.Ordinal))
                selector = "@" + Localize(selector.Substring(1));
            foreach (var extension in extensions)
                selector = extension.ResolveClick(step, selector) ?? selector;
            return selector;
        }

        // ---------- assertions ----------

        string Assertions(GreaStep step, GreaStepScenario plan)
        {
            var observed = ObservationRoot(step);
            var failure = observed == null
                ? step.HasAssertions ? "observation root absent: " + (string.IsNullOrEmpty(step.Observe) ? step.Root : step.Observe) : null
                : CoreAssertions(step, observed);
            if (failure != null)
                return failure;
            // Project reads may not need a window, so they run even when the observation root is absent.
            foreach (var extension in extensions)
                if ((failure = extension.CheckStep(step, observed)) != null)
                    return failure;
            return null;
        }

        string CoreAssertions(GreaStep step, GameObject observed)
        {

            var area = observed;
            if (!string.IsNullOrEmpty(step.Subtree))
            {
                var node = observed.GetComponentsInChildren<Transform>(false).FirstOrDefault(t => Matches(t, observed.transform, step.Subtree));
                if (node == null)
                    return "subtree absent: " + step.Subtree;
                area = node.gameObject;
            }
            if (!string.IsNullOrEmpty(step.TextPath))
            {
                var node = area.transform.Find(step.TextPath);
                if (node == null || !node.gameObject.activeInHierarchy)
                    return "missing observation=true textPath=" + step.TextPath;
                area = node.gameObject;
            }
            if (step.Text?.Length > 0 || step.AbsentText?.Length > 0)
            {
                var actual = VisibleText(area, step.TextTarget, step);
                var unexpected = (step.AbsentText ?? Array.Empty<string>())
                    .Where(word => actual.Any(value => value.Trim() == Localize(word))).ToArray();
                if (unexpected.Length > 0)
                    return "unexpected=" + string.Join("|", unexpected);
                var missing = MissingText(actual, step.Text ?? Array.Empty<string>());
                if (missing.Length > 0)
                    return $"missing={string.Join("|", missing)} actual={string.Join("|", actual.Distinct().Take(40))}";
            }
            if (step.Visible?.Length > 0 || step.Hidden?.Length > 0)
            {
                var missing = (step.Visible ?? Array.Empty<string>()).Where(path => !Targets(observed, path).Any()).ToArray();
                var unexpected = (step.Hidden ?? Array.Empty<string>()).Where(path => Targets(observed, path).Any()).ToArray();
                if (missing.Length > 0 || unexpected.Length > 0)
                    return $"missing={string.Join("|", missing)} unexpected={string.Join("|", unexpected)}";
            }
            if (step.Active?.Length > 0)
            {
                var visible = observed.GetComponentsInChildren<Transform>(false);
                var inactive = step.Active.Where(path => !visible.Any(node => Matches(node, observed.transform, path))).ToArray();
                if (inactive.Length > 0)
                    return "inactive=" + string.Join("|", inactive);
            }
            if (!string.IsNullOrEmpty(step.Toggle))
            {
                var toggle = Targets(observed, step.Toggle).Select(t => t.GetComponent<Toggle>())
                    .FirstOrDefault(value => value != null && value.isActiveAndEnabled);
                if (toggle == null || toggle.isOn != step.ToggleOn)
                    return $"toggle={step.Toggle} isOn={toggle?.isOn} expected={step.ToggleOn}";
            }
            if (step.HasSlider)
            {
                var slider = Targets(observed, step.Slider).Select(t => t.GetComponent<Slider>())
                    .FirstOrDefault(value => value != null && value.isActiveAndEnabled);
                if (slider == null || Mathf.Abs(slider.normalizedValue - step.SliderValue) > 0.05f)
                    return $"slider={step.Slider} value={slider?.normalizedValue} expected={step.SliderValue}";
            }
            return null;
        }

        // ---------- click ----------

        static readonly Vector2[] CenterOnly = { Vector2.zero };
        static readonly Vector2[] GraphicSamples =
            { Vector2.zero, new Vector2(0, 0.35f), new Vector2(0, -0.35f), new Vector2(0.35f, 0), new Vector2(-0.35f, 0) };
        static readonly Vector2[] RaycastSamples =
        {
            new Vector2(-0.46f, 0.46f), new Vector2(0.46f, 0.46f), new Vector2(-0.46f, -0.46f), new Vector2(0.46f, -0.46f),
            new Vector2(0, 0.46f), new Vector2(0, -0.46f), new Vector2(-0.46f, 0), new Vector2(0.46f, 0), Vector2.zero,
        };
        static readonly Vector2[] AreaSamples =
            new[] { Vector2.zero }.Concat(RaycastSamples.Where(offset => offset != Vector2.zero)).ToArray();

        static GameObject ClickRootOf(GreaStep step, GameObject root)
        {
            foreach (var extension in extensions)
            {
                var narrowed = extension.ClickRoot(step, root);
                if (narrowed != null)
                    return narrowed;
            }
            return root;
        }

        IEnumerable<RectTransform> ClickCandidates(GameObject root, GreaStep step, string selector)
        {
            foreach (var extension in extensions)
            {
                var custom = extension.ClickCandidates(step, root, selector);
                if (custom != null)
                    return custom;
            }
            var matches = Targets(root, selector);
            if (!string.IsNullOrEmpty(step.ClickText))
                matches = matches.Where(t => VisibleText(t.gameObject, null, step).Any(word => word.Trim() == step.ClickText));
            if (!string.IsNullOrEmpty(step.ClickHidden))
                matches = matches.Where(t => t.Find(step.ClickHidden) is Transform child && !child.gameObject.activeInHierarchy);
            if (!string.IsNullOrEmpty(step.ClickSprite))
                matches = matches.Where(t => t.GetComponentsInChildren<Image>(false)
                    .Any(image => image.sprite != null && image.sprite.name == step.ClickSprite));
            if (!string.IsNullOrEmpty(step.Within))
                matches = matches.Where(t => InContainer(t, root.transform, step));
            return matches;
        }

        static bool InContainer(Transform target, Transform root, GreaStep step)
        {
            for (var node = target; node != null && node != root; node = node.parent)
                if (node.name == step.Within || node.name == step.Within + "(Clone)")
                    return string.IsNullOrEmpty(step.ItemText) ||
                        VisibleText(node.gameObject, null, step).Any(value => value.Trim() == step.ItemText);
            return false;
        }

        RectTransform[] Pick(RectTransform[] matches, int index)
        {
            // Recycled list items: after a drag the dragged entry is the match nearest to where it should be.
            if (revealHint is Vector2 hint && matches.Length > 0)
                return new[] { matches.OrderBy(t => (ScreenPoint(t, t.rect.center) - hint).sqrMagnitude).First() };
            return matches.Skip(index - 1).Take(1).ToArray();
        }

        static int ChoiceRank(RectTransform target, string[] priority, GreaStep step)
        {
            var title = string.Join(" ", VisibleText(target.gameObject, null, step));
            int rank = Array.FindIndex(priority, text => !string.IsNullOrEmpty(text) && title.IndexOf(text, StringComparison.Ordinal) >= 0);
            return rank < 0 ? priority.Length : rank;
        }

        bool TryClick(GameObject root, GreaStep step, string selector, string[] priority, out Button clicked)
        {
            clicked = null;
            if (!CanPoint)
                return false;
            root = ClickRootOf(step, root);
            var matches = ClickCandidates(root, step, selector).ToArray();
            var targets = step.Occurrence > 0 ? Pick(matches, step.Occurrence) : matches;
            if (step.Occurrence > matches.Length && revealHint == null)
            {
                blocked = $"selector occurrence {step.Occurrence} unavailable ({matches.Length} matches)";
                return false;
            }
            blocked = targets.Length == 0 ? "selector absent" : "no eligible raycast";
            IEnumerable<RectTransform> ordered = priority?.Length > 0
                ? targets.OrderBy(target => ChoiceRank(target, priority, step)) : targets;
            foreach (var target in ordered)
            {
                var button = target.GetComponent<Button>();
                if (button != null && (!button.isActiveAndEnabled || !button.IsInteractable()))
                {
                    blocked = "button disabled";
                    continue;
                }
                var slider = target.GetComponent<Slider>();
                if (slider != null && (!slider.isActiveAndEnabled || !slider.IsInteractable()))
                {
                    blocked = "slider disabled";
                    continue;
                }
                var hitRect = target;
                if (!string.IsNullOrEmpty(step.ClickGraphic))
                {
                    hitRect = target.Find(step.ClickGraphic) as RectTransform;
                    var graphic = hitRect == null ? null : hitRect.GetComponent<Graphic>();
                    if (graphic == null || !graphic.isActiveAndEnabled || !graphic.raycastTarget)
                    {
                        blocked = "missing active graphic " + step.ClickGraphic;
                        continue;
                    }
                }
                var samples = step.ClickOffset != Vector2.zero ? new[] { step.ClickOffset } :
                    step.SampleClickArea ? AreaSamples : hitRect == target ? CenterOnly : GraphicSamples;
                var points = samples.Select(offset => ScreenPoint(hitRect, hitRect.rect.center + Vector2.Scale(offset, hitRect.rect.size)));
                if (step.SampleClickArea && step.ClickOffset == Vector2.zero)
                {
                    // A modal can be larger than the viewport: also sample its visible part.
                    var bounds = ScreenBounds(hitRect);
                    var visible = VisibleBounds(bounds);
                    if (visible != bounds && visible.width > 0 && visible.height > 0)
                        points = points.Concat(AreaSamples.Select(offset => visible.center + Vector2.Scale(offset, visible.size)));
                }
                foreach (var point in points)
                {
                    if (!InScreen(point))
                    {
                        blocked = "target outside viewport";
                        continue;
                    }
                    var front = FrontObject(point);
                    if (front == null)
                    {
                        var scroll = step.Scroll ? hitRect.GetComponentInParent<ScrollRect>() : null;
                        if (scroll != null && !VisibleBounds(ScreenBounds(ViewportOf(scroll))).Contains(point))
                            blocked = "target outside viewport";
                        continue;
                    }
                    var handler = slider == null ? ClickHandler(front) : ExecuteEvents.GetEventHandler<IPointerDownHandler>(front);
                    if (handler == null || !(handler.transform == target || handler.transform.IsChildOf(target) ||
                        (selector.StartsWith("@", StringComparison.Ordinal) && target.IsChildOf(handler.transform) &&
                         handler.transform.IsChildOf(root.transform))))
                    {
                        blocked = $"front={PathOf(front.transform, null)} point={point}";
                        continue;
                    }
                    var handlerButton = handler.GetComponent<Button>();
                    if (handlerButton != null && (!handlerButton.isActiveAndEnabled || !handlerButton.IsInteractable()))
                    {
                        blocked = "button disabled";
                        continue;
                    }
                    receipt = slider == null && handler.GetComponent<IPointerClickHandler>() != null ? GreaClickReceipt.On(handler) : null;
                    pointer.Click(point, step.HoldFrames);
                    clicked = handlerButton;
                    var choice = priority?.Length > 0 ? $" choice={string.Join(" ", VisibleText(target.gameObject, null, step).Take(2))}" : "";
                    Log($"click label={step.Label} target={PathOf(handler.transform, root.transform)} point={point} view={Screen.width}x{Screen.height}{choice}");
                    return true;
                }
            }
            return false;
        }

        GameObject FrontObject(Vector2 point)
        {
            hits.Clear();
            var system = EventSystem.current;
            system.RaycastAll(new PointerEventData(system) { position = point }, hits);
            foreach (var hit in hits)
                if (!PassesTouch(hit.gameObject))
                    return hit.gameObject;
            return null;
        }

        // A node of a converted Cocos game takes the press and the release instead of a click (Grea.CreatorNodePointer),
        // and may let the touch through to what lies behind it. The type is looked up by name: most projects have none.
        static GameObject ClickHandler(GameObject front) =>
            ExecuteEvents.GetEventHandler<IPointerClickHandler>(front) ?? SourcePointer(front)?.gameObject;

        static MonoBehaviour SourcePointer(GameObject front)
        {
            foreach (var item in front.GetComponentsInParent<MonoBehaviour>())
                if (item != null && item.isActiveAndEnabled && item.GetType().FullName == "Grea.CreatorNodePointer")
                    return item;
            return null;
        }

        // The touch nodes of a converted Cocos game hand a drag on to the scroll view around them.
        static GameObject DragTarget(GameObject front)
        {
            var handler = front == null ? null : ExecuteEvents.GetEventHandler<IDragHandler>(front);
            while (handler != null && handler.GetComponent<ScrollRect>() == null && SourcePointer(handler)?.gameObject == handler)
                handler = handler.transform.parent == null ? null : ExecuteEvents.GetEventHandler<IDragHandler>(handler.transform.parent.gameObject);
            return handler;
        }

        static bool PassesTouch(GameObject front)
        {
            var pointer = SourcePointer(front);
            return pointer != null && ExecuteEvents.GetEventHandler<IPointerClickHandler>(front) == null &&
                pointer.GetType().GetProperty("PassesTouch")?.GetValue(pointer) is true;
        }

        static bool InScreen(Vector2 point) => point.x >= 0 && point.x < Screen.width && point.y >= 0 && point.y < Screen.height;

        static Vector2 ScreenPoint(RectTransform rect, Vector2 local) =>
            RectTransformUtility.WorldToScreenPoint(rect.GetComponentInParent<GraphicRaycaster>()?.eventCamera, rect.TransformPoint(local));

        static RectTransform ViewportOf(ScrollRect scroll) => scroll.viewport != null ? scroll.viewport : (RectTransform)scroll.transform;

        static Rect ScreenBounds(RectTransform rect)
        {
            var min = ScreenPoint(rect, rect.rect.min);
            var max = ScreenPoint(rect, rect.rect.max);
            return Rect.MinMaxRect(Mathf.Min(min.x, max.x), Mathf.Min(min.y, max.y), Mathf.Max(min.x, max.x), Mathf.Max(min.y, max.y));
        }

        static Rect VisibleBounds(Rect bounds) =>
            Rect.MinMaxRect(Mathf.Max(0, bounds.xMin), Mathf.Max(0, bounds.yMin),
                Mathf.Min(Screen.width - 1, bounds.xMax), Mathf.Min(Screen.height - 1, bounds.yMax));

        // ---------- scroll ----------

        /// <summary>For extensions: drag a ScrollRect by a screen delta with the virtual pointer.</summary>
        public bool DragScroll(ScrollRect scroll, Vector2 delta) => TryDragScroll(scroll, delta, out _, out _);

        /// <summary>For extensions: click a screen point when the front click handler there is the expected object.</summary>
        public bool ClickPoint(Vector2 point, GameObject handler)
        {
            if (!CanPoint || !InScreen(point) || (FrontObject(point) is var front && (front == null || ClickHandler(front) != handler)))
                return false;
            pointer.Click(point);
            return true;
        }

        /// <summary>For extensions: true when the virtual pointer can take a new gesture.</summary>
        public bool PointerReady => CanPoint;

        public static Vector2 ScreenPointOf(RectTransform rect, Vector2 local) => ScreenPoint(rect, local);

        /// <summary>The on-screen part of a rect's screen bounds.</summary>
        public static Rect VisibleScreenBounds(RectTransform rect) => VisibleBounds(ScreenBounds(rect));

        public static IReadOnlyList<Vector2> AreaSampleOffsets => AreaSamples;

        // A real raycast hit starts the press; the drag stays inside the Player.
        bool TryDragScroll(ScrollRect scroll, Vector2 delta, out Vector2 from, out Vector2 to)
        {
            from = to = Vector2.zero;
            if (!CanPoint || !scroll.isActiveAndEnabled || delta.sqrMagnitude == 0)
                return false;
            var visible = VisibleBounds(ScreenBounds(ViewportOf(scroll)));
            if (visible.width <= 0 || visible.height <= 0)
                return false;
            float leadIn = EventSystem.current.pixelDragThreshold + 1f;
            var direction = delta.normalized;
            float requested = delta.magnitude + leadIn, best = 0f;
            foreach (var offset in RaycastSamples)
            {
                var point = visible.center + Vector2.Scale(offset, visible.size);
                if (DragTarget(FrontObject(point)) != scroll.gameObject)
                    continue;
                float distance = requested;
                if (direction.x > 0) distance = Mathf.Min(distance, (Screen.width - 1 - point.x) / direction.x);
                if (direction.x < 0) distance = Mathf.Min(distance, -point.x / direction.x);
                if (direction.y > 0) distance = Mathf.Min(distance, (Screen.height - 1 - point.y) / direction.y);
                if (direction.y < 0) distance = Mathf.Min(distance, -point.y / direction.y);
                if (distance <= leadIn || distance <= best)
                    continue;
                from = point;
                best = distance;
                if (distance >= requested)
                    break;
            }
            if (best <= leadIn)
                return false;
            to = from + direction * best;
            // Consume the drag threshold, then hold still so ScrollRect inertia decays before release.
            pointer.Drag(from, to, 12, leadIn, 0.45f);
            return true;
        }

        bool TryScroll(GameObject root, GreaStep step)
        {
            if (!CanPoint)
                return false;
            var scroll = root.GetComponentsInChildren<ScrollRect>(false)
                .FirstOrDefault(item => item.isActiveAndEnabled && Matches(item.transform, root.transform, step.ScrollTarget));
            if (scroll == null)
            {
                blocked = "scroll rect absent";
                return false;
            }
            var viewport = ViewportOf(scroll);
            var units = -step.Wheel * scroll.scrollSensitivity;
            // A vertical wheel delta maps to the horizontal axis on a horizontal-only ScrollRect.
            var delta = scroll.vertical ? new Vector2(0, units) : new Vector2(units, 0);
            var screenDelta = ScreenPoint(viewport, viewport.rect.center + delta) - ScreenPoint(viewport, viewport.rect.center);
            blocked = "scroll rect is obscured or outside viewport";
            if ((!scroll.vertical && !scroll.horizontal) || !TryDragScroll(scroll, screenDelta, out var point, out _))
                return false;
            Log($"scroll label={step.Label} target={PathOf(scroll.transform, root.transform)} delta={step.Wheel} point={point}");
            return true;
        }

        bool Reveal(GameObject root, GreaStep step, string selector)
        {
            root = ClickRootOf(step, root);
            var candidates = ClickCandidates(root, step, selector).ToArray();
            var target = step.Occurrence > 0 ? Pick(candidates, step.Occurrence).FirstOrDefault() : candidates.FirstOrDefault();
            var hitRect = string.IsNullOrEmpty(step.ClickGraphic) ? target : target?.Find(step.ClickGraphic) as RectTransform;
            return hitRect != null && RevealRect(hitRect, root.transform);
        }

        bool RevealRect(RectTransform hitRect, Transform root)
        {
            var scroll = hitRect.GetComponentInParent<ScrollRect>();
            if (scroll == null)
                return false;
            var viewport = ScreenBounds(ViewportOf(scroll));
            var point = ScreenPoint(hitRect, hitRect.rect.center);
            var delta = VisibleBounds(viewport).center - point;
            if (!scroll.horizontal) delta.x = 0f;
            if (!scroll.vertical) delta.y = 0f;
            var limit = viewport.size * 0.6f;
            delta = new Vector2(Mathf.Clamp(delta.x, -limit.x, limit.x), Mathf.Clamp(delta.y, -limit.y, limit.y));
            if (delta.magnitude < 12f || !TryDragScroll(scroll, delta, out var from, out var to))
                return false;
            revealHint = point + delta;
            Log($"drag scroll={PathOf(scroll.transform, root)} from={from} to={to} target={point}");
            return true;
        }

        // ---------- text input ----------

        bool TryEnterText(GameObject root, GreaStep step)
        {
            if (!CanPoint)
            {
                blocked = "pointer or EventSystem unavailable";
                return false;
            }
            var value = step.InputText ?? string.Empty;
            InputField input;
            if (!string.IsNullOrEmpty(step.Input))
            {
                input = Targets(root, step.Input).Select(t => t.GetComponent<InputField>())
                    .FirstOrDefault(field => field != null && field.isFocused);
                if (input == null || !input.IsInteractable() || input.readOnly)
                {
                    blocked = "writable input field not focused";
                    return false;
                }
            }
            else if (!string.IsNullOrEmpty(step.InputTarget))
            {
                var inputs = ClickCandidates(root, step, step.InputTarget).Select(t => t.GetComponent<InputField>())
                    .Where(field => field != null && field.isActiveAndEnabled && field.IsInteractable()).ToArray();
                if (inputs.Length != 1)
                {
                    blocked = $"input selector {step.InputTarget} matched {inputs.Length}";
                    return false;
                }
                input = inputs[0];
            }
            else
            {
                var selected = EventSystem.current.currentSelectedGameObject;
                input = selected == null ? null : selected.GetComponent<InputField>();
                if (input == null || !input.transform.IsChildOf(root.transform) || !input.IsInteractable() || input.readOnly)
                {
                    blocked = "no focused input field in the expected window";
                    return false;
                }
            }
            // The text goes through uGUI's own setter; the next pointer press handles deselection.
            input.text = value;
            if (string.IsNullOrEmpty(step.InputTarget) && input.text != value)
            {
                blocked = "input field changed the requested value";
                return false;
            }
            Log($"input label={step.Label} field={PathOf(input.transform, root.transform)} length={input.text.Length}");
            return true;
        }

        // ---------- capture and logging ----------

        /// <summary>Photograph a window in front of the step that acts on it. Waiting for the window is that step's own
        /// wait, so only the time spent on the picture is added to its deadline.</summary>
        IEnumerator CaptureBefore(GreaStepScenario plan, int index, Action<float> next)
        {
            var step = plan.Steps[index];
            var deadline = Time.realtimeSinceStartup + TimeoutOf(plan, index + 1);
            while (Root(step.Root) == null && Time.realtimeSinceStartup < deadline)
                yield return new WaitForSecondsRealtime(0.2f);
            var seen = Time.realtimeSinceStartup;
            if (Root(step.Root) != null)
            {
                var settled = seen + (step.Wait >= 0 ? step.Wait : DefaultWait);
                while (Root(step.Root) != null && Time.realtimeSinceStartup < settled)
                    yield return new WaitForSecondsRealtime(0.1f);
            }
            yield return CapturePlanned(index, step.Root);
            if (Root(step.Root) != null)
                yield return CaptureScreens(index, step);
            Log($"step={index} root={step.Root} label={step.Label}");
            // The next step looks at least once, so it reports its own reason when the window never came.
            next(Mathf.Max(deadline + Time.realtimeSinceStartup - seen, Time.realtimeSinceStartup + 0.1f));
        }

        bool captureStalled;
        string lastCapture;

        // A picture planned by the suite is worth having, never worth a result: every problem only becomes a log line.
        IEnumerator CapturePlanned(int index, string window)
        {
            var problem = Root(window) == null ? "root absent: " + window :
                captureStalled ? "an earlier picture did not finish" : null;
            if (problem == null)
            {
                bool finished = false;
                var work = StartCoroutine(CaptureStep(index, ok => finished = true, null, text => problem = text));
                var limit = Time.realtimeSinceStartup + CaptureSeconds;
                while (!finished && Time.realtimeSinceStartup < limit)
                    yield return null;
                if (!finished)
                {
                    StopCoroutine(work);
                    captureStalled = true;
                    problem = $"no end of frame within {CaptureSeconds} s";
                }
            }
            if (problem != null)
                Log($"capture skipped step={index} detail={problem}");
        }

        /// <summary>Photograph the current frame; a problem fails the step unless skipped receives it.</summary>
        IEnumerator CaptureStep(int index, Action<bool> done, string name = null, Action<string> skipped = null)
        {
            skipped = skipped ?? (text => Fail(index, $"assertion step={index} {text}"));
            var directory = Environment.GetEnvironmentVariable(CaptureEnv);
            if (string.IsNullOrEmpty(directory))
                directory = Environment.GetEnvironmentVariable("GREA_PROGRESSION_CAPTURE_DIR");
            var run = Environment.GetEnvironmentVariable("GREA_PROGRESSION_RUN");
            if (string.IsNullOrEmpty(directory) && scenario.Walk != null && !string.IsNullOrEmpty(run))
                directory = System.IO.Path.Combine(run, "captures");
            if (string.IsNullOrEmpty(directory))
            {
                skipped($"capture directory is missing ({CaptureEnv})");
                done(false);
                yield break;
            }
            yield return new WaitForEndOfFrame();
            Texture2D frame = null;
            try
            {
                foreach (var extension in extensions)
                    if ((frame = extension.Capture()) != null)
                        break;
                if (frame == null)
                    frame = ViewportCapture();
                if (frame == null)
                    frame = Optional("UnityEngine.ScreenCapture, UnityEngine.ScreenCaptureModule",
                        "CaptureScreenshotAsTexture", Type.EmptyTypes)?.Invoke(null, null) as Texture2D;
                var png = frame == null ? null : Optional("UnityEngine.ImageConversion, UnityEngine.ImageConversionModule",
                    "EncodeToPNG", new[] { typeof(Texture2D) })?.Invoke(null, new object[] { frame }) as byte[];
                if (png == null)
                {
                    skipped($"capture unavailable (frame={(frame != null)}; a batch-mode Player needs the " +
                        "GREA viewport runtime with GREA_VIEWPORT, otherwise the Screen Capture module; encoding needs Image Conversion)");
                    done(false);
                    yield break;
                }
                Directory.CreateDirectory(directory);
                var prefix = name ?? $"step-{index:D2}";
                var path = System.IO.Path.Combine(directory, $"{prefix}-{DateTime.UtcNow:yyyyMMddTHHmmssfffffffZ}.png");
                File.WriteAllBytes(path, png);
                lastCapture = path;
                Log($"capture {(name ?? $"step={index}")} size={frame.width}x{frame.height} path={path}");
                done(true);
            }
            catch (Exception error)
            {
                skipped($"capture failed: {error.Message}");
                done(false);
            }
            finally
            {
                if (frame != null)
                    Destroy(frame);
            }
        }

        // A batch-mode Player never reaches end of frame, so ScreenCapture has no frame. When the GREA viewport runtime
        // (qa viewport-stage) is active, render its cameras into the emulated viewport and read that texture instead.
        internal static Texture2D ViewportCapture()
        {
            var screen = FindType("GreaDevelopment.Tools.GreaViewportScreen");
            var viewport = FindType("GreaDevelopment.Tools.GreaDevelopmentViewport");
            var target = screen?.GetProperty("Target", BindingFlags.Public | BindingFlags.Static)?.GetValue(null) as RenderTexture;
            if (target == null || viewport == null)
                return null;
            Canvas.ForceUpdateCanvases();
            foreach (var camera in Camera.allCameras.Where(camera => camera.targetTexture == target).OrderBy(camera => camera.depth))
                camera.Render();
            return viewport.GetMethod("Capture", BindingFlags.Public | BindingFlags.Static, null, Type.EmptyTypes, null)
                ?.Invoke(null, null) as Texture2D;
        }

        static Type FindType(string name) =>
            AppDomain.CurrentDomain.GetAssemblies().Select(assembly => assembly.GetType(name, false)).FirstOrDefault(type => type != null);

        // Built-in modules a project may disable are bound by name, so the runtime compiles without them.
        internal static MethodInfo Optional(string type, string method, Type[] parameters) =>
            Type.GetType(type)?.GetMethod(method, BindingFlags.Public | BindingFlags.Static, null, parameters, null);

        void Describe(GameObject root)
        {
            if (root == null)
            {
                Log("observe root absent");
                return;
            }
            Log($"observe root={PathOf(root.transform, null)} text={string.Join("|", VisibleText(root, null, null).Distinct().Take(150))}");
            foreach (var button in root.GetComponentsInChildren<Button>(false).Take(160))
                Log($"control {PathOf(button.transform, root.transform)} enabled={button.IsInteractable()} text={string.Join("|", VisibleText(button.gameObject, null, null).Take(6))}");
        }

        // Titles, toasts and neighbouring windows are outside the observed root, and only this line shows them.
        void DescribeScreen()
        {
            if (Environment.GetEnvironmentVariable(ScreenTextEnv) != "1")
                return;
            var words = Resources.FindObjectsOfTypeAll<Canvas>()
                .Where(canvas => canvas.gameObject.scene.IsValid() && canvas.isActiveAndEnabled && canvas.isRootCanvas)
                .SelectMany(canvas => VisibleText(canvas.gameObject, null, null)).Distinct().Take(400);
            Log($"screen text={string.Join("|", words)}");
        }

        readonly Dictionary<string, string> picturesLogged = new Dictionary<string, string>();

        // Pictures loaded by name have no reference in the project; this is the only place that shows who uses them.
        void DescribePictures(GameObject root)
        {
            if (Environment.GetEnvironmentVariable(PicturesEnv) != "1")
                return;
            var windows = new SortedDictionary<string, SortedSet<string>>(StringComparer.Ordinal);
            void Add(Component owner, string name, float width, float height)
            {
                if (string.IsNullOrEmpty(name))
                    return;
                var window = WindowOf(owner.transform, root);
                if (!windows.TryGetValue(window, out var names))
                    windows[window] = names = new SortedSet<string>(StringComparer.Ordinal);
                names.Add($"{name.Replace('|', '_').Replace('\r', ' ').Replace('\n', ' ')}@{Mathf.RoundToInt(width)}x{Mathf.RoundToInt(height)}");
            }
            void AddSprite(Component owner, Sprite sprite)
            {
                // A sprite the game cut from a loaded picture may have no name of its own.
                if (sprite != null)
                    Add(owner, string.IsNullOrEmpty(sprite.name) && sprite.texture != null ? sprite.texture.name : sprite.name, sprite.rect.width, sprite.rect.height);
            }
            foreach (var canvas in Resources.FindObjectsOfTypeAll<Canvas>()
                         .Where(canvas => canvas.gameObject.scene.IsValid() && canvas.isActiveAndEnabled && canvas.isRootCanvas))
                foreach (var graphic in canvas.GetComponentsInChildren<Graphic>(false))
                {
                    if (!graphic.isActiveAndEnabled || graphic.canvasRenderer.cull || graphic.color.a * graphic.canvasRenderer.GetInheritedAlpha() < 0.01f)
                        continue;
                    if (graphic is Image image)
                        AddSprite(image, image.overrideSprite);
                    else if (!graphic.GetType().Name.Contains("Text") && graphic.mainTexture is Texture texture && texture != Texture2D.whiteTexture)
                        Add(graphic, texture.name, texture.width, texture.height);
                }
            foreach (var renderer in Resources.FindObjectsOfTypeAll<SpriteRenderer>()
                         .Where(renderer => renderer.gameObject.scene.IsValid() && renderer.isVisible && renderer.enabled && renderer.color.a >= 0.01f))
                AddSprite(renderer, renderer.sprite);
            foreach (var row in windows)
            {
                var list = string.Join("|", row.Value.Take(600));
                if (picturesLogged.TryGetValue(row.Key, out var last) && last == list)
                    continue;
                picturesLogged[row.Key] = list;
                Log($"pictures window={row.Key} list={list}");
            }
        }

        // The window under test, else the path of the parents: the inventory finds the Prefab among their names.
        static string WindowOf(Transform node, GameObject root)
        {
            if (root != null && node.IsChildOf(root.transform))
                return Plain(root.name);
            var names = new Stack<string>();
            for (var at = node.parent != null ? node.parent : node; at != null; at = at.parent)
                names.Push(Plain(at.name).Replace('/', '_'));
            return "/" + string.Join("/", names);
        }

        static string Plain(string name) =>
            (name.EndsWith("(Clone)", StringComparison.Ordinal) ? name.Substring(0, name.Length - 7) : name).Trim().Replace(' ', '_');

        public void Log(string message) => Debug.Log($"GREA-STEPS {DateTime.UtcNow:O} {scope} {message}");

        /// <summary>Record a message of the game while a scenario runs, to compare it with the original client
        /// (grea code port-read-player). Give the decoded body as JSON; without a running scenario nothing happens.</summary>
        public static void RecordMessage(bool sent, string id, string json) =>
            instance?.Log($"message {(sent ? "send" : "receive")} {id} {Line(json)}");

        /// <summary>Record the save or server state as JSON; the last one before the end of the scenario counts.</summary>
        public static void RecordState(string json) => instance?.Log("state " + Line(json));

        static string Line(string json) =>
            string.IsNullOrEmpty(json) ? "null" : json.Replace('\r', ' ').Replace('\n', ' ');
    }

    /// <summary>Virtual mouse for BaseInputModule.inputOverride: clicks with an optional hold and frame-stepped drags.</summary>
    /// <summary>Tells whether one virtual click reached its target. uGUI drops a click when press and release land on
    /// different objects, for example while a page is still sliding.</summary>
    sealed class GreaClickReceipt : MonoBehaviour, IPointerClickHandler
    {
        public sealed class State
        {
            public bool Received;
            public GameObject Target;
            /// <summary>Only a target still on screen can have missed the click; one that closed has reacted to it.</summary>
            public bool Lost => !Received && Target != null && Target.activeInHierarchy;
        }

        State state;

        public static State On(GameObject target)
        {
            foreach (var old in target.GetComponents<GreaClickReceipt>())
                Destroy(old);
            var receipt = target.AddComponent<GreaClickReceipt>();
            receipt.state = new State { Target = target };
            Destroy(receipt, 3f);
            return receipt.state;
        }

        public void OnPointerClick(PointerEventData eventData)
        {
            if (state == null)
                return;
            state.Received = true;
            Destroy(this);
        }
    }

    public sealed class GreaStepPointer : BaseInput
    {
        Vector2 position;
        int remaining;
        bool moveBeforePress, pressed, wasPressed;
        Vector2[] path;
        int step;
        float settle, releaseAt;

        public bool Idle => remaining == 0 && path == null && !pressed && !wasPressed;

        public void Click(Vector2 point, int holdFrames = 0)
        {
            position = point;
            // Let uGUI process pointer entry before starting the pressed lifecycle.
            moveBeforePress = true;
            remaining = 2 + Mathf.Max(0, holdFrames);
        }

        public void Drag(Vector2 from, Vector2 to, int frames, float leadIn, float settleTime)
        {
            frames = Mathf.Max(frames, 2);
            var start = leadIn > 0f ? from + (to - from).normalized * leadIn : from;
            int firstMove = leadIn > 0f ? 1 : 0;
            path = new Vector2[frames + 2 + firstMove];
            path[0] = from;
            for (int i = 0; i <= frames; i++)
                path[i + firstMove] = Vector2.Lerp(start, to, i / (float)frames);
            path[path.Length - 1] = to;
            step = 0;
            settle = settleTime;
            releaseAt = -1f;
        }

        public void BeginFrame()
        {
            wasPressed = pressed;
            if (path != null)
            {
                position = path[step];
                pressed = step < path.Length - 1;
                if (settle > 0 && step == path.Length - 2)
                {
                    if (releaseAt < 0)
                        releaseAt = Time.unscaledTime + settle;
                    if (Time.unscaledTime < releaseAt)
                        return;
                }
                if (++step >= path.Length)
                    path = null;
                return;
            }
            if (moveBeforePress)
            {
                moveBeforePress = false;
                return;
            }
            pressed = remaining > 1;
            if (remaining > 0)
                remaining--;
        }

        public override bool mousePresent => true;
        public override Vector2 mousePosition => position;
        public override Vector2 mouseScrollDelta => Vector2.zero;
        public override bool touchSupported => false;
        public override int touchCount => 0;
        public override bool GetMouseButton(int button) => button == 0 && pressed;
        public override bool GetMouseButtonDown(int button) => button == 0 && pressed && !wasPressed;
        public override bool GetMouseButtonUp(int button) => button == 0 && !pressed && wasPressed;
        public override float GetAxisRaw(string axisName) => 0;
        public override bool GetButtonDown(string buttonName) => false;
    }

    /// <summary>Strict, dependency-free JSON reader: objects, arrays, strings, numbers (double), booleans and null.</summary>
    public static class GreaStepJson
    {
        public static object Parse(string text)
        {
            int index = 0;
            var value = Value(text, ref index);
            Skip(text, ref index);
            if (index != text.Length)
                throw new InvalidDataException($"unexpected character at {index}");
            return value;
        }

        public static string Quote(string value)
        {
            if (value == null)
                return "null";
            var builder = new StringBuilder("\"");
            foreach (var c in value)
            {
                switch (c)
                {
                    case '"': builder.Append("\\\""); break;
                    case '\\': builder.Append("\\\\"); break;
                    case '\n': builder.Append("\\n"); break;
                    case '\r': builder.Append("\\r"); break;
                    case '\t': builder.Append("\\t"); break;
                    default:
                        if (c < 0x20) builder.Append("\\u").Append(((int)c).ToString("x4"));
                        else builder.Append(c);
                        break;
                }
            }
            return builder.Append('"').ToString();
        }

        /// <summary>The JSON text of a value <see cref="Parse"/> returned.</summary>
        public static string Write(object value)
        {
            switch (value)
            {
                case null: return "null";
                case string text: return Quote(text);
                case bool flag: return flag ? "true" : "false";
                case double number: return number.ToString("R", CultureInfo.InvariantCulture);
                case IDictionary<string, object> map:
                    return "{" + string.Join(",", map.Select(pair => Quote(pair.Key) + ":" + Write(pair.Value))) + "}";
                case IList<object> list: return "[" + string.Join(",", list.Select(Write)) + "]";
                default: throw new InvalidDataException("cannot write " + value.GetType().Name);
            }
        }

        static void Skip(string s, ref int i)
        {
            while (i < s.Length && (s[i] == ' ' || s[i] == '\t' || s[i] == '\n' || s[i] == '\r'))
                i++;
        }

        static object Value(string s, ref int i)
        {
            Skip(s, ref i);
            if (i >= s.Length)
                throw new InvalidDataException("unexpected end of JSON");
            switch (s[i])
            {
                case '{':
                {
                    var map = new Dictionary<string, object>(StringComparer.Ordinal);
                    i++;
                    Skip(s, ref i);
                    if (i < s.Length && s[i] == '}') { i++; return map; }
                    while (true)
                    {
                        Skip(s, ref i);
                        if (i >= s.Length || s[i] != '"')
                            throw new InvalidDataException($"expected a key at {i}");
                        var key = String(s, ref i);
                        Skip(s, ref i);
                        if (i >= s.Length || s[i++] != ':')
                            throw new InvalidDataException($"expected ':' at {i}");
                        if (map.ContainsKey(key))
                            throw new InvalidDataException("duplicate key " + key);
                        map[key] = Value(s, ref i);
                        Skip(s, ref i);
                        if (i < s.Length && s[i] == ',') { i++; continue; }
                        if (i < s.Length && s[i] == '}') { i++; return map; }
                        throw new InvalidDataException($"expected ',' or '}}' at {i}");
                    }
                }
                case '[':
                {
                    var list = new List<object>();
                    i++;
                    Skip(s, ref i);
                    if (i < s.Length && s[i] == ']') { i++; return list; }
                    while (true)
                    {
                        list.Add(Value(s, ref i));
                        Skip(s, ref i);
                        if (i < s.Length && s[i] == ',') { i++; continue; }
                        if (i < s.Length && s[i] == ']') { i++; return list; }
                        throw new InvalidDataException($"expected ',' or ']' at {i}");
                    }
                }
                case '"':
                    return String(s, ref i);
                case 't': return Literal(s, ref i, "true", true);
                case 'f': return Literal(s, ref i, "false", false);
                case 'n': return Literal(s, ref i, "null", null);
                default:
                {
                    int start = i;
                    while (i < s.Length && "+-0123456789.eE".IndexOf(s[i]) >= 0)
                        i++;
                    if (start == i || !double.TryParse(s.Substring(start, i - start), NumberStyles.Float,
                        CultureInfo.InvariantCulture, out var number) || double.IsInfinity(number))
                        throw new InvalidDataException($"invalid value at {start}");
                    return number;
                }
            }
        }

        static object Literal(string s, ref int i, string word, object value)
        {
            if (string.CompareOrdinal(s, i, word, 0, word.Length) != 0)
                throw new InvalidDataException($"invalid literal at {i}");
            i += word.Length;
            return value;
        }

        static string String(string s, ref int i)
        {
            var builder = new StringBuilder();
            i++;
            while (i < s.Length)
            {
                var c = s[i++];
                if (c == '"')
                    return builder.ToString();
                if (c != '\\')
                {
                    builder.Append(c);
                    continue;
                }
                if (i >= s.Length)
                    break;
                var e = s[i++];
                switch (e)
                {
                    case '"': builder.Append('"'); break;
                    case '\\': builder.Append('\\'); break;
                    case '/': builder.Append('/'); break;
                    case 'b': builder.Append('\b'); break;
                    case 'f': builder.Append('\f'); break;
                    case 'n': builder.Append('\n'); break;
                    case 'r': builder.Append('\r'); break;
                    case 't': builder.Append('\t'); break;
                    case 'u':
                        if (i + 4 > s.Length)
                            throw new InvalidDataException("truncated \\u escape");
                        builder.Append((char)int.Parse(s.Substring(i, 4), NumberStyles.HexNumber, CultureInfo.InvariantCulture));
                        i += 4;
                        break;
                    default:
                        throw new InvalidDataException($"invalid escape at {i}");
                }
            }
            throw new InvalidDataException("unterminated string");
        }
    }
}
