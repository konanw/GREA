// GREA autoplay: the step runner's long-running mode. A scenario with an "autoplay" object instead of steps plays
// the game by rules until its flows finish, instead of following a fixed script. Each tick the runner
//   1. fires the first rule whose "when" holds and whose "do" step can be applied (popups, settlements, choices);
//   2. otherwise advances the current flow: built-in "until" (wait for a condition) or a project flow kind that a
//      GreaStepExtension runs through AdvanceFlow (for example "start the next unlocked level");
//   3. otherwise, when the project lists its open windows, closes one no rule covers with the generic close buttons;
//   4. ends with exit 3 when nothing changed for stallSeconds (startupStallSeconds while the project reports startup).
// Exit codes: 0 every flow done, 2 invalid policy, 3 stalled, 4 a flow is stuck or failed, 5 timeoutSeconds elapsed
// or a flow reported its own time limit (for example one battle running too long).
// Lines start with "GREA-STEPS <utc> <id> <phase> autoplay"; GREA_STEPS_RESULT receives grea-autoplay-result/1.
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEngine;

namespace GreaDevelopment.Steps
{
    public sealed class GreaAutoplayPolicy
    {
        public float TickSeconds = 0.35f, StallSeconds = 30f, StartupStallSeconds = 180f, TimeoutSeconds = 3600f;
        public GreaAutoplayRule[] Rules = Array.Empty<GreaAutoplayRule>();
        public GreaFlow[] Flows = Array.Empty<GreaFlow>();
        public string[] CloseUnknown = Array.Empty<string>();
        public IDictionary<string, object> Raw;
    }

    /// <summary>A visibility condition: every root visible, every notRoot absent, the assertions on the first root hold,
    /// and a named project check (if any) agrees.</summary>
    public sealed class GreaAutoplayCondition
    {
        public string[] Roots = Array.Empty<string>(), NotRoots = Array.Empty<string>();
        public GreaStep Assertions;
        public string Check;
        public GreaPlayerWait WaitPlayer;
        public IDictionary<string, object> Raw;
    }

    public sealed class GreaAutoplayRule
    {
        public string Id;
        public GreaAutoplayCondition When;
        /// <summary>The step to apply; null holds (the rule waits while its condition holds, for example a cutscene).</summary>
        public GreaStep Do;
        public string Capture;
        /// <summary>Seconds after the rule fires at which to capture again (for example a battle effect that appears later).</summary>
        public float[] CaptureAfter = Array.Empty<float>();
        /// <summary>Capture before every firing (numbered), not only the first.</summary>
        public bool CaptureEach;
        public bool Once, Progress = true;
        /// <summary>Seconds the condition must hold without a break before the rule fires (a window settling).</summary>
        public float HoldFor;
        public float Cooldown, WaitAfter = 0.6f;
        public int Max;
        public IDictionary<string, object> Raw;
    }

    public sealed class GreaFlow
    {
        public string Id, Kind;
        public GreaAutoplayCondition Until;
        public float MaxSeconds;
        public IDictionary<string, object> Raw;
    }

    public enum GreaFlowStatus { Running, Done, Stuck, Timeout }

    /// <summary>What a flow wants this tick: keep running (optionally applying a step), finish, or stop as stuck.</summary>
    public sealed class GreaFlowResult
    {
        public GreaFlowStatus Status;
        public string Detail;
        public GreaStep Action;
        public bool Progressed;

        public static GreaFlowResult Running(bool progressed = false) => new GreaFlowResult { Progressed = progressed };
        public static GreaFlowResult Apply(GreaStep action) => new GreaFlowResult { Action = action };
        public static GreaFlowResult Done(string detail = null) => new GreaFlowResult { Status = GreaFlowStatus.Done, Detail = detail };
        public static GreaFlowResult Stuck(string detail) => new GreaFlowResult { Status = GreaFlowStatus.Stuck, Detail = detail };
        /// <summary>The flow's own time limit ran out (exit 5), as opposed to being unable to advance (Stuck, exit 4).</summary>
        public static GreaFlowResult Timeout(string detail) => new GreaFlowResult { Status = GreaFlowStatus.Timeout, Detail = detail };
    }

    /// <summary>Per-flow state the runner keeps for project flows.</summary>
    public sealed class GreaFlowState
    {
        public GreaFlow Flow;
        public float StartedAt;
        public int Ticks;
        public readonly Dictionary<string, object> Values = new Dictionary<string, object>();
        /// <summary>Outcome lines the flow wants in the result file (for example one per finished level).</summary>
        public readonly List<string> Records = new List<string>();
    }

    public sealed partial class GreaStepRunner
    {
        static readonly string[] AutoplayKeys =
            { "tickSeconds", "stallSeconds", "startupStallSeconds", "timeoutSeconds", "rules", "flows", "closeUnknown", "note" };
        static readonly string[] RuleKeys =
            { "id", "when", "do", "capture", "captureAfter", "captureEach", "holdFor", "once", "progress", "cooldown", "waitAfter",
              "max", "note" };
        static readonly string[] FlowKeys = { "id", "kind", "until", "maxSeconds", "note" };
        static readonly string[] ConditionKeys =
            { "root", "notRoot", "check", "args", "waitPlayer", "text", "absentText", "visible", "hidden", "active", "subtree", "textPath", "textTarget" };

        const int RepeatLimit = 20;
        readonly List<string> autoplayEvents = new List<string>();
        readonly Queue<string> requestedCaptures = new Queue<string>();

        /// <summary>Ask for a named capture at the start of the next autoplay tick (for example from AdvanceFlow).</summary>
        public void RequestCapture(string name) => requestedCaptures.Enqueue(name);

        static GreaAutoplayPolicy ParseAutoplay(object value, string where)
        {
            var raw = value as IDictionary<string, object> ?? throw new InvalidDataException(where + "autoplay must be an object");
            Unknown(raw, AutoplayKeys, where + "autoplay ");
            var policy = new GreaAutoplayPolicy
            {
                Raw = raw,
                TickSeconds = Positive(raw, "tickSeconds", 0.35f, where),
                StallSeconds = Positive(raw, "stallSeconds", 30f, where),
                StartupStallSeconds = Positive(raw, "startupStallSeconds", 180f, where),
                TimeoutSeconds = Positive(raw, "timeoutSeconds", 3600f, where),
                CloseUnknown = Strings(raw, "closeUnknown") ?? Array.Empty<string>(),
            };
            var ids = new HashSet<string>();
            if (raw.TryGetValue("rules", out var rules))
                policy.Rules = ((rules as IList<object>) ?? throw new InvalidDataException(where + "autoplay rules must be an array"))
                    .Select((item, index) => ParseRule(item, $"{where}autoplay rules[{index}] ", ids)).ToArray();
            if (!raw.TryGetValue("flows", out var flows))
                throw new InvalidDataException(where + "autoplay needs flows");
            policy.Flows = ((flows as IList<object>) ?? throw new InvalidDataException(where + "autoplay flows must be an array"))
                .Select((item, index) => ParseFlow(item, $"{where}autoplay flows[{index}] ", ids)).ToArray();
            if (policy.Flows.Length == 0)
                throw new InvalidDataException(where + "autoplay needs at least one flow");
            return policy;
        }

        static GreaAutoplayRule ParseRule(object value, string where, HashSet<string> ids)
        {
            var raw = value as IDictionary<string, object> ?? throw new InvalidDataException(where + "must be an object");
            Unknown(raw, RuleKeys, where);
            var rule = new GreaAutoplayRule
            {
                Raw = raw, Id = Identity(raw, where, ids),
                When = ParseCondition(raw.TryGetValue("when", out var when) ? when : null, where + "when ", true),
                Capture = Str(raw, "capture"), CaptureEach = Bool(raw, "captureEach"), Once = Bool(raw, "once"),
                HoldFor = NonNegative(raw, "holdFor", 0f, where),
                Progress = !raw.ContainsKey("progress") || Bool(raw, "progress"),
                Cooldown = NonNegative(raw, "cooldown", 0f, where), WaitAfter = NonNegative(raw, "waitAfter", 0.6f, where),
                Max = (int)NonNegative(raw, "max", 0f, where),
            };
            if (raw.TryGetValue("captureAfter", out var delays))
            {
                rule.CaptureAfter = ((delays as IList<object>) ?? throw new InvalidDataException(where + "captureAfter must be an array of seconds"))
                    .Select(item => item is double number && number > 0 && number <= 3600 ? (float)number :
                        throw new InvalidDataException(where + "captureAfter must hold seconds in (0, 3600]")).ToArray();
                if (rule.Capture == null)
                    throw new InvalidDataException(where + "captureAfter needs capture");
            }
            if (rule.CaptureEach && rule.Capture == null)
                throw new InvalidDataException(where + "captureEach needs capture");
            if (raw.TryGetValue("do", out var step))
                rule.Do = ParseStep(step as IDictionary<string, object>, 0, where + "do ");
            return rule;
        }

        static GreaFlow ParseFlow(object value, string where, HashSet<string> ids)
        {
            var raw = value as IDictionary<string, object> ?? throw new InvalidDataException(where + "must be an object");
            var flow = new GreaFlow { Raw = raw, Id = Identity(raw, where, ids), Kind = Str(raw, "kind") ?? "until" };
            // Project flow kinds read their own parameters from Raw; only the built-in kind is closed.
            if (flow.Kind == "until")
            {
                Unknown(raw, FlowKeys, where);
                flow.Until = ParseCondition(raw.TryGetValue("until", out var until) ? until : null, where + "until ", true);
            }
            flow.MaxSeconds = NonNegative(raw, "maxSeconds", 0f, where);
            return flow;
        }

        static GreaAutoplayCondition ParseCondition(object value, string where, bool required)
        {
            if (value == null)
            {
                if (required)
                    throw new InvalidDataException(where + "is required");
                return null;
            }
            var raw = value as IDictionary<string, object> ?? throw new InvalidDataException(where + "must be an object");
            Unknown(raw, ConditionKeys, where);
            var condition = new GreaAutoplayCondition
            {
                Raw = raw, Roots = Names(raw, "root", where), NotRoots = Names(raw, "notRoot", where), Check = Str(raw, "check"),
                WaitPlayer = ParsePlayerWait(raw, where),
            };
            if (raw.ContainsKey("args") && !(raw["args"] is IDictionary<string, object>))
                throw new InvalidDataException(where + "args must be an object");
            if (raw.ContainsKey("args") && condition.Check == null)
                throw new InvalidDataException(where + "args needs check");
            var assertions = raw.Where(pair => pair.Key != "root" && pair.Key != "notRoot" && pair.Key != "check" && pair.Key != "args" && pair.Key != "waitPlayer")
                .ToDictionary(pair => pair.Key, pair => pair.Value);
            if (assertions.Count > 0)
            {
                if (condition.Roots.Length == 0)
                    throw new InvalidDataException(where + "text and visibility checks need a root");
                assertions["root"] = condition.Roots[0];
                condition.Assertions = ParseStep(assertions, 0, where);
            }
            if (condition.Roots.Length == 0 && condition.NotRoots.Length == 0 && condition.Check == null && condition.WaitPlayer == null)
                throw new InvalidDataException(where + "needs root, notRoot, check or waitPlayer");
            return condition;
        }

        static string[] Names(IDictionary<string, object> raw, string key, string where)
        {
            if (!raw.TryGetValue(key, out var value))
                return Array.Empty<string>();
            if (value is string single)
                return new[] { single };
            var names = Strings(raw, key);
            if (names.Length == 0)
                throw new InvalidDataException($"{where}{key} must not be empty");
            return names;
        }

        static void Unknown(IDictionary<string, object> raw, string[] keys, string where)
        {
            var unknown = raw.Keys.Where(key => !keys.Contains(key)).ToArray();
            if (unknown.Length > 0)
                throw new InvalidDataException($"{where}unknown keys {string.Join(",", unknown)}");
        }

        static string Identity(IDictionary<string, object> raw, string where, HashSet<string> ids)
        {
            var id = Str(raw, "id");
            if (string.IsNullOrEmpty(id))
                throw new InvalidDataException(where + "id is required");
            if (!ids.Add(id))
                throw new InvalidDataException($"{where}duplicate id {id}");
            return id;
        }

        static float Positive(IDictionary<string, object> raw, string key, float fallback, string where)
        {
            var value = Num(raw, key, fallback);
            if (!(value > 0) || float.IsInfinity(value))
                throw new InvalidDataException($"{where}autoplay {key} must be a positive number");
            return value;
        }

        static float NonNegative(IDictionary<string, object> raw, string key, float fallback, string where)
        {
            var value = Num(raw, key, fallback);
            if (value < 0 || float.IsNaN(value) || float.IsInfinity(value))
                throw new InvalidDataException($"{where}{key} must not be negative");
            return value;
        }

        // ---------- run ----------

        /// <summary>True when every root is visible, every notRoot absent, the assertions hold and the project check agrees.</summary>
        public bool Holds(GreaAutoplayCondition condition)
        {
            if (condition == null)
                return true;
            if (Awaited(condition.WaitPlayer, out _) != null)
                return false;
            foreach (var name in condition.Roots)
                if (!Visible(name))
                    return false;
            foreach (var name in condition.NotRoots)
                if (Visible(name))
                    return false;
            if (condition.Assertions != null && CoreAssertions(condition.Assertions, Root(condition.Roots[0])) != null)
                return false;
            if (condition.Check == null)
                return true;
            var args = condition.Raw.TryGetValue("args", out var value) ? (IDictionary<string, object>)value : new Dictionary<string, object>();
            foreach (var extension in extensions)
            {
                var answer = extension.AutoplayCheck(condition.Check, args);
                if (answer.HasValue)
                    return answer.Value;
            }
            throw new InvalidOperationException("no extension answers check " + condition.Check);
        }

        static bool Visible(string name)
        {
            var root = Root(name);
            return root != null && root.activeInHierarchy;
        }

        IEnumerator RunAutoplay(GreaAutoplayPolicy policy)
        {
            scope = $"{scenario.Id} {scenario.Phase} autoplay";
            var tick = new WaitForSecondsRealtime(policy.TickSeconds);
            float started = Time.realtimeSinceStartup, progressAt = started;
            var fired = new Dictionary<string, int>();
            var lastFired = new Dictionary<string, float>();
            var captured = new HashSet<string>();
            var closedUnknown = new HashSet<GameObject>();
            var later = new List<KeyValuePair<float, string>>();
            var heldSince = new Dictionary<string, float>();
            string signature = null, repeatedRule = null, repeatSignature = null;
            int flowIndex = 0, repeats = 0;
            var state = new GreaFlowState { Flow = policy.Flows[0], StartedAt = started };
            Log($"start view={Screen.width}x{Screen.height} rules={policy.Rules.Length} flows={string.Join(",", policy.Flows.Select(f => f.Id))} {Summary()}");
            Event($"flow-start {state.Flow.Id}");

            while (true)
            {
                yield return tick;
                float now = Time.realtimeSinceStartup;
                if (now - started > policy.TimeoutSeconds)
                {
                    yield return AutoplayCapture("timeout");
                    FinishAutoplay(5, state, $"timeout after {now - started:0}s in flow {state.Flow.Id}");
                    yield break;
                }

                // Delayed captures of rules that fired earlier.
                foreach (var due in later.Where(item => item.Key <= now).ToArray())
                {
                    later.Remove(due);
                    yield return AutoplayCapture(due.Value);
                }
                yield return TakeRequestedCaptures();

                // 1. rules. A rule without "do" holds: no actions this tick, but the flow still checks its limits.
                bool acted = false, holding = false;
                foreach (var rule in policy.Rules)
                {
                    fired.TryGetValue(rule.Id, out var count);
                    if ((rule.Once && count > 0) || (rule.Max > 0 && count >= rule.Max))
                        continue;
                    if (lastFired.TryGetValue(rule.Id, out var at) && now - at < rule.Cooldown)
                        continue;
                    bool holds;
                    try
                    {
                        holds = Holds(rule.When);
                    }
                    catch (Exception error)
                    {
                        FinishAutoplay(2, state, $"rule {rule.Id}: {error.Message}");
                        yield break;
                    }
                    if (!holds)
                    {
                        heldSince.Remove(rule.Id);
                        continue;
                    }
                    if (!heldSince.ContainsKey(rule.Id))
                        heldSince[rule.Id] = now;
                    if (now - heldSince[rule.Id] < rule.HoldFor)
                        continue;
                    if (rule.CaptureEach)
                        yield return AutoplayCapture($"{rule.Capture}-{count + 1}");
                    else if (rule.Capture != null && captured.Add(rule.Capture))
                        yield return AutoplayCapture(rule.Capture);
                    if (rule.Do == null)
                    {
                        holding = true;
                        if (rule.Progress)
                            progressAt = now;
                        break;
                    }
                    bool applied = false;
                    float deadline = Time.realtimeSinceStartup + (rule.Do.Timeout > 0 ? rule.Do.Timeout : 2f);
                    yield return Apply(rule.Do, deadline, ok => applied = ok, extended => deadline = extended);
                    if (!applied)
                        continue;
                    fired[rule.Id] = count + 1;
                    lastFired[rule.Id] = Time.realtimeSinceStartup;
                    heldSince.Remove(rule.Id);
                    if (rule.Capture != null)
                        foreach (var delay in rule.CaptureAfter)
                            later.Add(new KeyValuePair<float, string>(Time.realtimeSinceStartup + delay, $"{rule.Capture}-{count + 1}-{delay:0.#}s"));
                    Event($"rule {rule.Id} #{count + 1}");
                    if (rule.Progress)
                        progressAt = Time.realtimeSinceStartup;
                    acted = true;
                    yield return new WaitForSecondsRealtime(rule.WaitAfter);
                    // A rule that keeps firing while nothing else changes is a loop, not progress.
                    var after = Signature();
                    repeats = repeatedRule == rule.Id && repeatSignature == after ? repeats + 1 : 0;
                    repeatedRule = rule.Id;
                    repeatSignature = after;
                    if (repeats >= RepeatLimit)
                    {
                        yield return AutoplayCapture("repeat-" + rule.Id);
                        FinishAutoplay(3, state, $"rule {rule.Id} fired {RepeatLimit} more times without other change");
                        yield break;
                    }
                    break;
                }
                if (acted)
                    continue;

                // 2. the current flow
                GreaFlowResult result;
                try
                {
                    result = Advance(state, now);
                }
                catch (Exception error)
                {
                    FinishAutoplay(2, state, $"flow {state.Flow.Id}: {error.Message}");
                    yield break;
                }
                state.Ticks++;
                if (result.Status == GreaFlowStatus.Done)
                {
                    Event($"flow-done {state.Flow.Id} {result.Detail}".TrimEnd());
                    progressAt = Time.realtimeSinceStartup;
                    if (++flowIndex == policy.Flows.Length)
                    {
                        yield return TakeRequestedCaptures();
                        FinishAutoplay(0, state, null);
                        yield break;
                    }
                    var records = state.Records;
                    state = new GreaFlowState { Flow = policy.Flows[flowIndex], StartedAt = Time.realtimeSinceStartup };
                    state.Records.AddRange(records);
                    Event($"flow-start {state.Flow.Id}");
                    continue;
                }
                if (result.Status == GreaFlowStatus.Stuck || result.Status == GreaFlowStatus.Timeout)
                {
                    bool timeout = result.Status == GreaFlowStatus.Timeout;
                    yield return TakeRequestedCaptures();
                    yield return AutoplayCapture($"{(timeout ? "timeout" : "stuck")}-{state.Flow.Id}");
                    FinishAutoplay(timeout ? 5 : 4, state, $"flow {state.Flow.Id} {(timeout ? "timed out" : "stuck")}: {result.Detail}");
                    yield break;
                }
                if (result.Progressed)
                    progressAt = now;
                if (holding)
                    continue;
                if (result.Action != null)
                {
                    bool applied = false;
                    float deadline = Time.realtimeSinceStartup + (result.Action.Timeout > 0 ? result.Action.Timeout : 2f);
                    yield return Apply(result.Action, deadline, ok => applied = ok, extended => deadline = extended);
                    if (applied)
                    {
                        Event($"flow {state.Flow.Id} {result.Action.Label}".TrimEnd());
                        progressAt = Time.realtimeSinceStartup;
                        yield return new WaitForSecondsRealtime(result.Action.Wait >= 0 ? result.Action.Wait : DefaultWait);
                        continue;
                    }
                }

                // 3. windows no rule covers
                if (policy.CloseUnknown.Length > 0)
                {
                    // Try every uncovered window (decoration layers without a close button must not hide a popup) and
                    // every button name in order.
                    GameObject closed = null;
                    foreach (var window in UnknownWindows(policy))
                    {
                        var close = new GreaStep { Root = window.name, Label = "close unknown window", SampleClickArea = true };
                        if (policy.CloseUnknown.Any(name => TryClick(window, close, name, null, out _)))
                        {
                            closed = window;
                            break;
                        }
                    }
                    if (closed != null)
                    {
                        if (closedUnknown.Add(closed))
                            Event($"unknown-window {closed.name}");
                        progressAt = Time.realtimeSinceStartup;
                        yield return new WaitForSecondsRealtime(DefaultWait);
                        continue;
                    }
                }

                // 4. stall
                var current = Signature();
                if (current != signature)
                {
                    signature = current;
                    progressAt = now;
                }
                float limit = StartupPending() ? policy.StartupStallSeconds : policy.StallSeconds;
                if (now - progressAt > limit)
                {
                    yield return AutoplayCapture("stall");
                    FinishAutoplay(3, state, $"no progress for {limit:0}s in flow {state.Flow.Id} visible={current}");
                    yield break;
                }
            }
        }

        // A flow may ask for a capture and finish in the same tick; take pending requests before the run ends.
        IEnumerator TakeRequestedCaptures()
        {
            while (requestedCaptures.Count > 0)
                yield return AutoplayCapture(requestedCaptures.Dequeue());
        }

        GreaFlowResult Advance(GreaFlowState state, float now)
        {
            var flow = state.Flow;
            if (flow.MaxSeconds > 0 && now - state.StartedAt > flow.MaxSeconds)
                return GreaFlowResult.Stuck($"exceeded {flow.MaxSeconds:0}s");
            if (flow.Kind == "until")
                return Holds(flow.Until) ? GreaFlowResult.Done() : GreaFlowResult.Running();
            foreach (var extension in extensions)
            {
                var result = extension.AdvanceFlow(this, state);
                if (result != null)
                    return result;
            }
            throw new InvalidOperationException("no extension runs flow kind " + flow.Kind);
        }

        // Open windows no rule names, topmost first as the project lists them.
        IEnumerable<GameObject> UnknownWindows(GreaAutoplayPolicy policy) =>
            OpenWindows().Where(item => item != null && item.activeInHierarchy &&
                !policy.Rules.Any(rule => rule.When.Roots.Any(name => Root(name) == item)));

        /// <summary>True while an open window no rule names has an interactable closeUnknown button, so a project flow can
        /// leave the screen to the unknown-window closer instead of acting underneath it.</summary>
        public bool ClosableWindowOpen()
        {
            var policy = scenario?.Autoplay;
            return policy != null && policy.CloseUnknown.Length > 0 && UnknownWindows(policy).Any(window =>
                window.GetComponentsInChildren<UnityEngine.UI.Button>(false)
                    .Any(button => button.IsInteractable() && policy.CloseUnknown.Contains(button.name)));
        }

        IEnumerable<GameObject> OpenWindows()
        {
            foreach (var extension in extensions)
            {
                var windows = extension.OpenWindows();
                if (windows != null)
                    return windows;
            }
            return Array.Empty<GameObject>();
        }

        bool StartupPending() => extensions.Any(extension => extension.StartupPending());

        string Summary() => string.Join(" ", extensions.Select(extension => extension.StateSummary()).Where(text => !string.IsNullOrEmpty(text)));

        string Signature()
        {
            var tokens = extensions.Select(extension => extension.ProgressToken()).Where(token => token != null);
            var windows = OpenWindows().Where(item => item != null && item.activeInHierarchy).Select(item => item.name);
            return string.Join("|", tokens.Concat(windows));
        }

        /// <summary>Record a timestamped autoplay event (also written to the result file).</summary>
        public void Event(string text)
        {
            autoplayEvents.Add($"{DateTime.UtcNow:O} {text}");
            Log(text);
        }

        IEnumerator AutoplayCapture(string name)
        {
            bool ok = false;
            yield return CaptureStep(-1, value => ok = value, name);
            if (!ok)
                Log($"capture {name} unavailable: {failureDetail}");
        }

        void FinishAutoplay(int code, GreaFlowState state, string detail)
        {
            var unreached = PlatformProblem();
            if (code == 0 && unreached != null)
            {
                code = 2;
                detail = unreached;
            }
            failureDetail = detail;
            Log(code == 0 ? $"autoplay completed {Summary()}" : $"autoplay finished status={code} {detail} {Summary()}");
            var path = Environment.GetEnvironmentVariable(ResultEnv);
            if (!string.IsNullOrEmpty(path))
            {
                var status = code == 0 ? "passed" : code == 3 ? "stalled" : code == 4 ? "stuck" : code == 5 ? "timeout" : "error";
                var text = new StringBuilder("{\"contract\":\"grea-autoplay-result/1\",\"scenario\":")
                    .Append(GreaStepJson.Quote(scenario.Id)).Append(",\"status\":\"").Append(status).Append("\",\"exitCode\":").Append(code)
                    .Append(",\"flow\":").Append(GreaStepJson.Quote(state.Flow.Id)).Append(",\"detail\":").Append(GreaStepJson.Quote(detail))
                    .Append(",\"state\":").Append(GreaStepJson.Quote(Summary()))
                    .Append(",\"records\":[").Append(string.Join(",", state.Records.Select(GreaStepJson.Quote))).Append(']')
                    .Append(",\"events\":[").Append(string.Join(",", autoplayEvents.Select(GreaStepJson.Quote))).Append("]}\n");
                File.WriteAllText(path, text.ToString(), new UTF8Encoding(false));
            }
            Application.Quit(code);
        }
    }
}
