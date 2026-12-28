// GREA walk: plays the way a person would and writes down what happened. A scenario with a "walk" object instead of
// steps goes one of four ways:
//   idle     nothing is touched at all;
//   guide    only what the game's own guide points at is pressed;
//   dots     whatever shows a red dot is pressed, and pages without one are left;
//   sources  for every place the game says an item comes from, the way there is walked and the item must arrive.
// Every press goes through the virtual pointer and only reaches what a person could reach: an active control with
// something visible on it, on the screen, with nothing in front. There are no coordinates and no direct calls here.
//
// The project tells the runner where the guide points, which dots are lit, what it sends and what the player owns
// (GreaStepExtension, "walk" section, and GreaStepRunner.Sent). The runner decides nothing about the game: it stops when
// the player cannot go on, and writes walk.jsonl, which `grea qa progression-suite` and `grea qa report` judge.
//
// Exit codes: 0 walked, 2 invalid setup, 3 the player got stuck, 4 a source gave nothing, 5 "until" was not reached.
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace GreaDevelopment.Steps
{
    /// <summary>One place the game says an item comes from, and what a player presses to get it there.</summary>
    public sealed class GreaWalkSource
    {
        public string Item, From;
        /// <summary>Selectors pressed in order from the main screen: an object name, a path suffix or "@text".</summary>
        public string[] Path = Array.Empty<string>();
    }

    public sealed class GreaWalkPlan
    {
        public string Way;
        public GreaAutoplayCondition Begin, Until;
        public float Seconds, StuckSeconds, TickSeconds, LookSeconds, PressSeconds, GuideGapSeconds;
        public string[] Leave = Array.Empty<string>(), Allowed = Array.Empty<string>();
        /// <summary>Null when the project lists them in the game (GreaStepExtension.WalkSources).</summary>
        public GreaWalkSource[] Sources;
        public int DotTries;
        public IDictionary<string, object> Raw;
    }

    public sealed partial class GreaStepRunner
    {
        /// <summary>Where the walk is written. Without it: walk.jsonl in the suite's run folder.</summary>
        public const string WalkEnv = "GREA_STEPS_WALK";
        const string WalkContract = "grea-walk/1";
        static readonly string[] WalkKeys =
            { "way", "begin", "until", "seconds", "stuckSeconds", "tickSeconds", "lookSeconds", "leave", "sources", "messages",
              "limits", "note" };
        static readonly string[] WalkWays = { "idle", "guide", "dots", "sources" };
        static readonly string[] WalkSourceKeys = { "item", "from", "path" };
        static readonly string[] WalkMessageKeys = { "allowed", "pressSeconds", "buttons" };
        static readonly string[] WalkLimitKeys = { "gapSeconds", "guideGapSeconds", "reopen", "bounce", "dotTries" };

        /// <summary>How long a page nobody explains stays open before the player looks for a way out of it.</summary>
        const float LeaveAfter = 3f;
        const float SettleSeconds = 0.4f;
        const float LeastAlpha = 0.05f;
        const int PicturesEach = 3, DefaultDotTries = 10, Drags = 8;

        // ---------- what the game sends ----------

        static readonly List<KeyValuePair<float, string>> sent = new List<KeyValuePair<float, string>>();
        static readonly System.Diagnostics.Stopwatch sentClock = System.Diagnostics.Stopwatch.StartNew();
        static readonly bool hearsMessages = !string.IsNullOrEmpty(Environment.GetEnvironmentVariable(ScenarioEnv));

        /// <summary>The project's test code calls this for everything the client sends, or does with the same meaning in a
        /// game without a server (buying, claiming, choosing). Any thread may call it.</summary>
        public static void Sent(string message)
        {
            if (!hearsMessages || string.IsNullOrEmpty(message))
                return;
            lock (sent)
                sent.Add(new KeyValuePair<float, string>((float)sentClock.Elapsed.TotalSeconds, message));
        }

        static float Now => (float)sentClock.Elapsed.TotalSeconds;

        // ---------- plan ----------

        static GreaWalkPlan ParseWalk(object value, string where)
        {
            where += "walk ";
            var raw = value as IDictionary<string, object> ?? throw new InvalidDataException(where + "must be an object");
            Unknown(raw, WalkKeys, where);
            var plan = new GreaWalkPlan
            {
                Raw = raw, Way = Str(raw, "way"),
                Begin = ParseCondition(raw.TryGetValue("begin", out var begin) ? begin : null, where + "begin ", false),
                Until = ParseCondition(raw.TryGetValue("until", out var until) ? until : null, where + "until ", false),
                Seconds = NonNegative(raw, "seconds", 0f, where), StuckSeconds = NonNegative(raw, "stuckSeconds", 0f, where),
                TickSeconds = Positive(raw, "tickSeconds", 0.2f, where), LookSeconds = NonNegative(raw, "lookSeconds", 1f, where),
                Leave = Strings(raw, "leave") ?? Array.Empty<string>(), PressSeconds = 2f, DotTries = DefaultDotTries,
            };
            if (!WalkWays.Contains(plan.Way))
                throw new InvalidDataException(where + "way must be one of " + string.Join(", ", WalkWays));
            if (plan.Seconds <= 0)
                throw new InvalidDataException(where + "seconds is required");
            if (plan.StuckSeconds <= 0 && plan.Way != "idle")
                throw new InvalidDataException(where + "stuckSeconds is required");
            if (raw.TryGetValue("messages", out var messages))
            {
                var map = messages as IDictionary<string, object> ?? throw new InvalidDataException(where + "messages must be an object");
                Unknown(map, WalkMessageKeys, where + "messages ");
                plan.Allowed = Strings(map, "allowed") ?? Array.Empty<string>();
                plan.PressSeconds = Positive(map, "pressSeconds", 2f, where);
            }
            if (raw.TryGetValue("limits", out var limits))
            {
                var map = limits as IDictionary<string, object> ?? throw new InvalidDataException(where + "limits must be an object");
                Unknown(map, WalkLimitKeys, where + "limits ");
                plan.GuideGapSeconds = NonNegative(map, "guideGapSeconds", 0f, where);
                plan.DotTries = (int)Positive(map, "dotTries", DefaultDotTries, where);
            }
            if (raw.TryGetValue("sources", out var sources))
            {
                if (plan.Way != "sources")
                    throw new InvalidDataException(where + "sources belongs to the way sources");
                plan.Sources = ((sources as IList<object>) ?? throw new InvalidDataException(where + "sources must be an array"))
                    .Select((item, index) => ParseSource(item, $"{where}sources[{index}] ")).ToArray();
            }
            return plan;
        }

        static GreaWalkSource ParseSource(object value, string where)
        {
            var raw = value as IDictionary<string, object> ?? throw new InvalidDataException(where + "must be an object");
            Unknown(raw, WalkSourceKeys, where);
            var source = new GreaWalkSource
                { Item = Str(raw, "item"), From = Str(raw, "from"), Path = Strings(raw, "path") ?? Array.Empty<string>() };
            if (string.IsNullOrEmpty(source.Item) || string.IsNullOrEmpty(source.From) || source.Path.Length == 0)
                throw new InvalidDataException(where + "needs item, from and path");
            return source;
        }

        // ---------- the record ----------

        StreamWriter walkFile;
        GreaWalkPlan walk;
        float walkStarted, changedAt, worldAt, progressNoted = float.NegativeInfinity, pressedAt = float.NegativeInfinity, nothingSince = -1f;
        int stops, pictures;
        bool hasStopped;
        string worldToken, dotsSeen;
        GameObject guided;
        readonly Dictionary<string, string> factsSeen = new Dictionary<string, string>();
        readonly Dictionary<string, int> picturesOf = new Dictionary<string, int>();
        readonly List<string> windowsSeen = new List<string>();
        readonly List<KeyValuePair<float, string>> picturesDue = new List<KeyValuePair<float, string>>();
        List<GameObject> dotsNow = new List<GameObject>();

        void Note(string kind, params object[] fields) => NoteAt(Now, kind, fields);

        void NoteAt(float at, string kind, params object[] fields)
        {
            var row = new Dictionary<string, object> { ["t"] = Math.Round(Math.Max(0f, at - walkStarted), 2), ["kind"] = kind };
            for (int i = 0; i < fields.Length; i += 2)
                row[(string)fields[i]] = fields[i + 1] is int number ? (double)number : fields[i + 1];
            var line = GreaStepJson.Write(row);
            walkFile?.WriteLine(line);
            if (kind != "progress")
                Log("walk " + line);
        }

        static string WalkPath()
        {
            var path = Environment.GetEnvironmentVariable(WalkEnv);
            if (!string.IsNullOrEmpty(path))
                return path;
            var run = Environment.GetEnvironmentVariable("GREA_PROGRESSION_RUN");
            return string.IsNullOrEmpty(run) ? null : System.IO.Path.Combine(run, "walk.jsonl");
        }

        /// <summary>A picture soon, when the page has finished opening. Each reason gets a few pictures, not hundreds.</summary>
        void PictureOf(string reason, float delay)
        {
            picturesOf.TryGetValue(reason, out var count);
            if (count >= PicturesEach)
                return;
            picturesOf[reason] = count + 1;
            picturesDue.Add(new KeyValuePair<float, string>(Now + delay, reason));
        }

        IEnumerator TakePicture(string reason)
        {
            string problem = null;
            lastCapture = null;
            yield return CaptureStep(-1, ok => { }, $"walk-{++pictures:000}", text => problem = text);
            if (lastCapture != null)
                Note("picture", "of", reason, "file", lastCapture);
            else
                Note("picture-missing", "of", reason, "detail", problem);
        }

        IEnumerator TakeDuePictures()
        {
            foreach (var due in picturesDue.Where(item => item.Key <= Now).ToArray())
            {
                picturesDue.Remove(due);
                yield return TakePicture(due.Value);
            }
        }

        /// <summary>Compare the game with the last look and write down what changed.</summary>
        void Look()
        {
            KeyValuePair<float, string>[] messages;
            lock (sent)
            {
                messages = sent.ToArray();
                sent.Clear();
            }
            foreach (var message in messages)
            {
                NoteAt(message.Key, "message", "name", message.Value);
                if (walk.Allowed.Any(name => Allows(name, message.Value)))
                    continue;
                changedAt = Now;
                if (walk.Raw.ContainsKey("messages") && (message.Key < pressedAt || message.Key > pressedAt + walk.PressSeconds))
                    PictureOf("message " + message.Value, 0f);
            }
            foreach (var fact in extensions.SelectMany(extension => extension.WalkFacts() ?? Array.Empty<KeyValuePair<string, string>>()))
            {
                if (factsSeen.TryGetValue(fact.Key, out var before) && before == fact.Value)
                    continue;
                factsSeen[fact.Key] = fact.Value;
                changedAt = Now;
                Note("fact", "name", fact.Key, "value", fact.Value);
            }
            var windows = OpenWindows().Where(item => item != null && item.activeInHierarchy).Select(item => Plain(item.name)).Distinct().ToList();
            foreach (var name in windowsSeen.Except(windows).ToArray())
            {
                windowsSeen.Remove(name);
                changedAt = Now;
                Note("close", "window", name);
            }
            foreach (var name in windows.Except(windowsSeen).ToArray())
            {
                windowsSeen.Add(name);
                changedAt = Now;
                Note("open", "window", name);
                PictureOf("window " + name, SettleSeconds);
            }
            LookAtSigns();
            var token = string.Join("|", extensions.Select(extension => extension.ProgressToken()).Where(text => text != null));
            if (token == worldToken)
                return;
            worldToken = token;
            worldAt = Now;
            if (Now - progressNoted < 1f)
                return;
            progressNoted = Now;
            Note("progress", "token", token);
        }

        /// <summary>Where the guide points and which dots are lit.</summary>
        void LookAtSigns()
        {
            GameObject target = null;
            if (extensions.Any(extension => extension.GuideTarget(out target)))
            {
                if (target != null && !target.activeInHierarchy)
                    target = null;
                if (target != guided || (target == null) != (guided == null))
                {
                    changedAt = Now;
                    if (target == null)
                        Note("guide", "at", null);
                    else
                        Note("guide", "at", NameOf(target), "window", PageOf(target.transform));
                }
                guided = target;
            }
            dotsNow = LitDots() ?? new List<GameObject>();
            var names = string.Join("|", dotsNow.Select(dot => PathOf(dot.transform, null)));
            if (names == dotsSeen)
                return;
            if (dotsSeen != null || names != "")
                Note("dots", "lit", dotsNow.Select(dot => (object)NameOf(dot)).ToList());
            dotsSeen = names;
            changedAt = Now;
        }

        static List<GameObject> LitDots()
        {
            var told = extensions.Select(extension => extension.Dots()).Where(list => list != null).ToArray();
            return told.Length == 0 ? null : told.SelectMany(list => list).Where(dot => dot != null && dot.activeInHierarchy).Distinct().ToList();
        }

        static bool Allows(string allowed, string message) => allowed.EndsWith("*", StringComparison.Ordinal)
            ? message.StartsWith(allowed.Substring(0, allowed.Length - 1), StringComparison.Ordinal) : allowed == message;

        /// <summary>What a person would call it: its words and its object name.</summary>
        static string NameOf(GameObject node)
        {
            var words = string.Join(" ", VisibleText(node, null, null).Distinct());
            return words == "" ? Plain(node.name) : $"{(words.Length > 40 ? words.Substring(0, 40) : words)} ({Plain(node.name)})";
        }

        string PageOf(Transform node)
        {
            var window = OpenWindows().FirstOrDefault(item => item != null && node.IsChildOf(item.transform));
            if (window != null)
                return Plain(window.name);
            while (node.parent != null && node.parent.GetComponent<Canvas>() == null)
                node = node.parent;
            return Plain(node.name);
        }

        // ---------- pressing like a person ----------

        static bool IsVisible(RectTransform target)
        {
            var area = VisibleBounds(ScreenBounds(target));
            return area.width > 1f && area.height > 1f && target.GetComponentsInChildren<Graphic>(false).Any(graphic =>
                graphic.isActiveAndEnabled && !graphic.canvasRenderer.cull &&
                graphic.color.a * graphic.canvasRenderer.GetInheritedAlpha() >= LeastAlpha);
        }

        /// <summary>Press a control a person can see and reach. Returns null when pressed, else why not.</summary>
        string PressLikeAPlayer(GameObject node, string why)
        {
            if (node == null || !node.activeInHierarchy || !(node.transform is RectTransform target))
                return "it is not on the screen";
            if (!CanPoint)
                return module != null && module.inputOverride != pointer ? blocked : "the pointer is busy";
            var area = ScreenBounds(target);
            var seen = VisibleBounds(area);
            if (seen.width <= 1f || seen.height <= 1f)
                return "it lies outside the screen";
            if (!IsVisible(target))
                return "nothing of it is visible";
            var reason = "nothing there takes a press";
            foreach (var offset in AreaSamples)
            {
                var point = seen.center + Vector2.Scale(offset, seen.size);
                var front = InScreen(point) ? FrontObject(point) : null;
                if (front == null)
                    continue;
                var handler = ClickHandler(front);
                // The guide may point at the words or the dot on a button; a page behind it is not that button.
                bool isIts = handler != null && (handler.transform.IsChildOf(target) ||
                    target.IsChildOf(handler.transform) && handler.GetComponent<Selectable>() != null);
                if (!isIts)
                {
                    if (!front.transform.IsChildOf(target))
                        reason = $"{PathOf(front.transform, null)} lies over it";
                    continue;
                }
                var control = handler.GetComponent<Selectable>();
                if (control != null && !control.IsInteractable())
                {
                    reason = "it is disabled";
                    continue;
                }
                receipt = handler.GetComponent<IPointerClickHandler>() != null ? GreaClickReceipt.On(handler) : null;
                pressedAt = Now;
                // Named by the button, also when the scenario or the guide meant the words on it.
                var button = target.IsChildOf(handler.transform) ? handler : node;
                Note("press", "button", Plain(button.name), "text", string.Join(" ", VisibleText(button, null, null).Distinct()), "window",
                    PageOf(button.transform), "why", why);
                pointer.Click(point);
                return null;
            }
            return reason;
        }

        /// <summary>Let the press finish. False when the control moved away under the finger; the next look tries again.</summary>
        IEnumerator FinishPress(Action<bool> done)
        {
            var given = receipt;
            while (!pointer.Idle)
                yield return null;
            yield return null;
            bool lost = given != null && given.Lost;
            if (lost)
                Note("press-lost");
            done(!lost);
        }

        /// <summary>Every control the selector names on any canvas, the nearest to the eye first.</summary>
        static IEnumerable<GameObject> Named(string selector) => Resources.FindObjectsOfTypeAll<Canvas>()
            .Where(canvas => canvas.gameObject.scene.IsValid() && canvas.isRootCanvas && canvas.isActiveAndEnabled).OrderByDescending(canvas => canvas.sortingOrder)
            .SelectMany(canvas => Targets(canvas.gameObject, selector).Reverse()).Select(item => item.gameObject);

        /// <summary>Press the way out of the page in front, by the button names the scenario gives.</summary>
        bool TryLeave()
        {
            if (walk.Leave.Length == 0)
                return false;
            var windows = OpenWindows().Where(item => item != null && item.activeInHierarchy).ToArray();
            foreach (var selector in walk.Leave)
                foreach (var node in windows.Length > 0 ? windows.SelectMany(item => Targets(item, selector).Select(target => target.gameObject)) : Named(selector))
                    if (PressLikeAPlayer(node, "leave") == null)
                        return true;
            return false;
        }

        int drags;

        /// <summary>A control outside its list's view is dragged into it, as a person would.</summary>
        bool TryBring(GameObject node) => node != null && node.activeInHierarchy && node.transform is RectTransform target &&
            drags < Drags && RevealRect(target, target.root) && drags++ < Drags;

        // ---------- the walk ----------

        IEnumerator RunWalk(GreaWalkPlan plan)
        {
            walk = plan;
            scope = $"{scenario.Id} {scenario.Phase}".TrimEnd();
            walkStarted = changedAt = worldAt = Now;
            var path = WalkPath();
            if (path != null)
                walkFile = new StreamWriter(path, false, new UTF8Encoding(false)) { AutoFlush = true };
            Note("start", "contract", WalkContract, "scenario", scenario.Id, "way", plan.Way, "walk", plan.Raw,
                "view", $"{Screen.width}x{Screen.height}");
            var missing = MissingHook();
            if (missing != null)
            {
                yield return FinishWalk(2, missing);
                yield break;
            }
            var tick = new WaitForSecondsRealtime(plan.TickSeconds);
            var limit = Now + (scenario.StartupWait > 0 ? scenario.StartupWait : DefaultFirstTimeout);
            while (true)
            {
                yield return tick;
                var problem = TryLook(plan.Begin, out var ready);
                if (problem != null)
                {
                    yield return FinishWalk(2, problem);
                    yield break;
                }
                if (ready && !StartupPending() && CanPoint)
                    break;
                if (Now < limit)
                    continue;
                yield return Stop("start", "the game never came to where the walk begins" + (blocked == null ? "" : ": " + blocked));
                yield return FinishWalk(3, null);
                yield break;
            }
            Note("begin");
            changedAt = worldAt = Now;
            if (plan.Way == "sources")
            {
                yield return WalkSources();
                yield break;
            }
            var began = Now;
            while (true)
            {
                yield return tick;
                var problem = TryLook(plan.Until, out var reached);
                if (problem != null)
                {
                    yield return FinishWalk(2, problem);
                    yield break;
                }
                yield return TakeDuePictures();
                if (plan.Until != null && reached)
                {
                    yield return FinishWalk(stops > 0 ? 3 : 0, null);
                    yield break;
                }
                if (Now - began > plan.Seconds)
                {
                    if (plan.Until == null)
                        yield return FinishWalk(stops > 0 ? 3 : 0, null);
                    else
                    {
                        yield return Stop("time", $"the goal was not reached in {plan.Seconds:0} s; {Whereabouts()}");
                        yield return FinishWalk(5, null);
                    }
                    yield break;
                }
                if (plan.Way == "idle")
                {
                    yield return WatchIdle();
                    continue;
                }
                bool isOver = false;
                yield return plan.Way == "guide" ? FollowGuide(over => isOver = over) : FollowDots(over => isOver = over);
                if (!isOver)
                    continue;
                yield return FinishWalk(stops > 0 ? 3 : 0, null);
                yield break;
            }
        }

        string MissingHook()
        {
            if (walk.Way == "guide" && !extensions.Any(extension => extension.GuideTarget(out _)))
                return "no extension tells where the guide points (GreaStepExtension.GuideTarget)";
            if (walk.Way == "dots" && LitDots() == null)
                return "no extension tells which dots are lit (GreaStepExtension.Dots)";
            return null;
        }

        /// <summary>Look, and answer the condition. Returns what went wrong in the project's hooks, or null.</summary>
        string TryLook(GreaAutoplayCondition condition, out bool holds)
        {
            holds = false;
            try
            {
                Look();
                holds = Holds(condition);
                return null;
            }
            catch (Exception error)
            {
                return $"{error.GetType().Name}: {error.Message}";
            }
        }

        bool IsStill => walk.StuckSeconds > 0 && Now - Mathf.Max(changedAt, worldAt) > walk.StuckSeconds;

        IEnumerator WatchIdle()
        {
            if (!IsStill)
            {
                if (hasStopped)
                    Note("resume");
                hasStopped = false;
                yield break;
            }
            if (hasStopped)
                yield break;
            hasStopped = true;
            yield return Stop("still", $"nothing has changed for {walk.StuckSeconds:0} s; {Whereabouts()}");
        }

        float goneSince = -1f, refusedSince = -1f, targetSince, firstPress = -1f;
        GameObject aimed;

        IEnumerator FollowGuide(Action<bool> over)
        {
            if (StartupPending())
            {
                goneSince = refusedSince = -1f;
                yield break;
            }
            if (guided == null)
            {
                aimed = null;
                refusedSince = -1f;
                if (goneSince < 0)
                    goneSince = Now;
                var gone = Now - goneSince;
                if (gone > LeaveAfter && Now - pressedAt > LeaveAfter && TryLeave())
                    yield return FinishPress(ok => { });
                else if (walk.GuideGapSeconds > 0 ? gone > walk.GuideGapSeconds : IsStill)
                {
                    yield return Stop("guide-lost", $"the guide has pointed at nothing for {gone:0} s; {Whereabouts()}");
                    over(true);
                }
                yield break;
            }
            goneSince = -1f;
            if (guided != aimed)
            {
                aimed = guided;
                targetSince = Now;
                refusedSince = firstPress = -1f;
                drags = 0;
            }
            if (Now - targetSince < walk.LookSeconds)
                yield break;
            var target = aimed;
            var name = NameOf(target);
            // Nothing the player did since the first press on this target made a difference.
            if (firstPress >= 0 && Now - Mathf.Max(firstPress, changedAt) > walk.StuckSeconds)
            {
                yield return Stop("no-effect", $"pressing {name} changes nothing and the guide still points at it; {Whereabouts()}");
                over(true);
                yield break;
            }
            var refusal = PressLikeAPlayer(target, "guide");
            if (refusal == null)
            {
                refusedSince = -1f;
                bool arrived = false;
                yield return FinishPress(ok => arrived = ok);
                if (arrived && firstPress < 0)
                    firstPress = Now;
                targetSince = Now;
                yield break;
            }
            if (TryBring(target))
            {
                yield return new WaitForSecondsRealtime(1.2f);
                yield break;
            }
            if (refusedSince < 0)
                refusedSince = Now;
            if (Now - refusedSince > LeaveAfter && Now - pressedAt > LeaveAfter && TryLeave())
                yield return FinishPress(ok => { });
            else if (Now - refusedSince > walk.StuckSeconds)
            {
                yield return Stop("blocked", $"the guide points at {name}, but {refusal}; {Whereabouts()}");
                over(true);
            }
        }

        readonly Dictionary<GameObject, int> dotPresses = new Dictionary<GameObject, int>();

        IEnumerator FollowDots(Action<bool> over)
        {
            foreach (var dark in dotPresses.Keys.Where(dot => !dotsNow.Contains(dot)).ToArray())
                dotPresses.Remove(dark);
            if (Now - pressedAt < walk.LookSeconds)
                yield break;
            var refusals = new List<string>();
            foreach (var dot in dotsNow.OrderBy(PressesOf).ToArray())
            {
                if (PressesOf(dot) >= walk.DotTries)
                    continue;
                var refusal = PressLikeAPlayer(dot, "dot");
                if (refusal != null)
                {
                    refusals.Add($"{NameOf(dot)}: {refusal}");
                    continue;
                }
                bool arrived = false;
                yield return FinishPress(ok => arrived = ok);
                nothingSince = -1f;
                drags = 0;
                if (arrived)
                    dotPresses[dot] = PressesOf(dot) + 1;
                if (dot != null && PressesOf(dot) == walk.DotTries)
                    Note("dot-stays", "dot", NameOf(dot), "times", walk.DotTries);
                yield break;
            }
            if (TryLeave())
            {
                nothingSince = -1f;
                yield return FinishPress(ok => { });
                yield break;
            }
            foreach (var dot in dotsNow.Where(dot => PressesOf(dot) < walk.DotTries))
                if (TryBring(dot))
                {
                    yield return new WaitForSecondsRealtime(1.2f);
                    yield break;
                }
            if (nothingSince < 0)
                nothingSince = Now;
            if (Now - nothingSince <= walk.StuckSeconds)
                yield break;
            if (refusals.Count > 0)
                yield return Stop("blocked", $"a dot is lit, but the player cannot get to it. {string.Join("; ", refusals.Take(4))}; {Whereabouts()}");
            else if (walk.Until == null)
                Note("no-dots");
            else if (IsStill)
                yield return Stop("still", $"no dot is left to press and the goal is not reached; {Whereabouts()}");
            else
                yield break;
            over(true);
        }

        int PressesOf(GameObject dot) => dotPresses.TryGetValue(dot, out var count) ? count : 0;

        // ---------- where items come from ----------

        long? OwnedOf(string item) => extensions.Select(extension => extension.Owned(item)).FirstOrDefault(count => count.HasValue);

        IEnumerator WalkSources()
        {
            var sources = walk.Sources ?? extensions.SelectMany(extension => extension.WalkSources() ?? Array.Empty<GreaWalkSource>()).ToArray();
            var unknown = sources.FirstOrDefault(source => !OwnedOf(source.Item).HasValue);
            if (sources.Length == 0 || unknown != null)
            {
                yield return FinishWalk(2, sources.Length == 0 ? "no sources: list them in the scenario or in GreaStepExtension.WalkSources"
                    : $"no extension counts {unknown.Item} (GreaStepExtension.Owned)");
                yield break;
            }
            var began = Now;
            int broken = 0, walked = 0;
            foreach (var source in sources)
            {
                if (Now - began > walk.Seconds)
                {
                    yield return Stop("time", $"{sources.Length - walked} of {sources.Length} sources were not tried in {walk.Seconds:0} s");
                    yield return FinishWalk(5, null);
                    yield break;
                }
                walked++;
                string problem = null;
                int at = 0;
                yield return GoHome(text => problem = text);
                var before = OwnedOf(source.Item) ?? 0;
                for (; problem == null && at < source.Path.Length; at++)
                {
                    yield return PressNamed(source.Path[at], text => problem = text);
                    if (problem != null)
                        break;
                }
                if (problem == null)
                {
                    var limit = Now + walk.StuckSeconds;
                    while ((OwnedOf(source.Item) ?? 0) <= before && Now < limit)
                        yield return LookOnce();
                    if ((OwnedOf(source.Item) ?? 0) <= before)
                        problem = $"the way was walked to its end, but no {source.Item} arrived";
                }
                yield return TakeDuePictures();
                if (problem != null)
                {
                    broken++;
                    yield return TakePicture($"source {source.Item} {source.From}");
                }
                var link = at < source.Path.Length ? source.Path[at] : null;
                Note("source", "item", source.Item, "from", source.From, "ok", problem == null, "link", at, "of", source.Path.Length, "button", link,
                    "detail", problem ?? $"+{OwnedOf(source.Item) - before}");
            }
            yield return FinishWalk(broken > 0 ? 4 : 0, broken > 0 ? $"{broken} of {sources.Length} sources gave nothing" : null);
        }

        IEnumerator LookOnce()
        {
            yield return new WaitForSecondsRealtime(walk.TickSeconds);
            var problem = TryLook(null, out _);
            if (problem != null)
                Log("walk look failed: " + problem);
        }

        /// <summary>Back to where the walk began, by the ways out a player has.</summary>
        IEnumerator GoHome(Action<string> failed)
        {
            var limit = Now + walk.StuckSeconds;
            while (true)
            {
                yield return LookOnce();
                if (Now - pressedAt < SettleSeconds)
                    continue;
                if (walk.Begin != null && Holds(walk.Begin))
                    yield break;
                if (TryLeave())
                {
                    yield return FinishPress(ok => { });
                    limit = Now + walk.StuckSeconds;
                }
                else if (walk.Begin == null)
                    yield break;
                else if (Now > limit)
                {
                    failed("the player cannot get back to the main screen; " + Whereabouts());
                    yield break;
                }
            }
        }

        IEnumerator PressNamed(string selector, Action<string> failed)
        {
            var limit = Now + walk.StuckSeconds;
            drags = 0;
            while (true)
            {
                yield return LookOnce();
                yield return TakeDuePictures();
                if (Now - pressedAt < walk.LookSeconds)
                    continue;
                string refusal = "it is not on the screen";
                bool isPressed = false;
                GameObject refused = null;
                foreach (var node in Named(selector).ToArray())
                {
                    var answer = PressLikeAPlayer(node, "source");
                    isPressed = answer == null;
                    if (isPressed)
                        break;
                    refused = node;
                    refusal = answer;
                }
                if (isPressed)
                {
                    bool arrived = false;
                    yield return FinishPress(ok => arrived = ok);
                    if (arrived)
                        yield break;
                }
                else if (TryBring(refused))
                    yield return new WaitForSecondsRealtime(1.2f);
                else if (Now > limit)
                {
                    failed($"{selector} cannot be pressed: {refusal}; {Whereabouts()}");
                    yield break;
                }
            }
        }

        // ---------- the end ----------

        string Whereabouts() => (windowsSeen.Count > 0 ? "open: " + string.Join(", ", windowsSeen) : "no window is open") +
            (Summary() is var state && state != "" ? "; " + state : "");

        IEnumerator Stop(string why, string detail)
        {
            stops++;
            Note("stop", "why", why, "detail", detail);
            failureDetail = failureDetail ?? detail;
            yield return TakePicture("stop " + why);
        }

        IEnumerator FinishWalk(int code, string detail)
        {
            try { Look(); }
            catch (Exception) { }
            if (code != 2)
                yield return TakePicture("end");
            var unreached = PlatformProblem();
            if (code == 0 && unreached != null)
                (code, detail) = (2, unreached);
            detail = detail ?? failureDetail;
            Note("end", "code", code, "detail", code == 0 ? null : detail);
            walkFile?.Dispose();
            walkFile = null;
            Log(code == 0 ? "walk completed" : $"walk finished status={code} {detail}");
            WriteResult(code, scenario.Id, -1, code == 0 ? null : detail);
            Application.Quit(code);
        }
    }
}
