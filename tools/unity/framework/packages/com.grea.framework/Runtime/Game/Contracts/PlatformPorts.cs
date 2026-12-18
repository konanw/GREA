using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using Grea.Foundation.Contracts;
using Grea.Game.Platform;

namespace Grea.Game.Contracts
{
    public enum PlatformOutcome
    {
        Succeeded,
        // The player stopped it: closed the login, the payment or the ad before it finished.
        Canceled,
        // No platform answers this operation here (no SDK, not supported on this platform).
        Unavailable,
        Failed,
    }

    // What a platform operation came to. Data is the platform's own value (a user, an order, a reward), which the
    // framework does not read; Error says why an operation failed or is unavailable.
    public sealed class PlatformResult
    {
        PlatformResult(PlatformOutcome outcome, object data, string error)
        {
            Outcome = outcome;
            Data = data;
            Error = error;
        }

        public PlatformOutcome Outcome { get; }
        public object Data { get; }
        public string Error { get; }
        public bool Succeeded => Outcome == PlatformOutcome.Succeeded;

        public static PlatformResult Success(object data = null) => new PlatformResult(PlatformOutcome.Succeeded, data, null);
        public static PlatformResult Canceled() => new PlatformResult(PlatformOutcome.Canceled, null, null);
        public static PlatformResult Unavailable(string why = null) => new PlatformResult(PlatformOutcome.Unavailable, null, why);
        public static PlatformResult Failure(string error) => new PlatformResult(PlatformOutcome.Failed, null, error ?? "failed");
    }

    public enum AdKind { RewardedVideo, Interstitial, Native }

    // Events and player properties for the project's analytics. Sending is the implementation's concern: a failure
    // never reaches the caller.
    public interface IAnalytics
    {
        void Track(string name, IReadOnlyDictionary<string, object> data);
        void SetUser(IReadOnlyDictionary<string, object> fields);
        void SetUserOnce(IReadOnlyDictionary<string, object> fields);
    }

    [Obsolete("Use IPlatformLogin in Grea.Game.Platform. This port stays for code already written for it, over IPlatform through PlatformPortAdapter, and will be removed.")]
    public interface IAccount
    {
        Task<PlatformResult> Login(object options);
        Task<PlatformResult> Logout();
        Task<PlatformResult> Bind(string platform);
        Task<PlatformResult> OpenUserCenter();
    }

    [Obsolete("Use PurchaseFlow in Grea.Game.Platform. This port stays for code already written for it, over IPlatform through PlatformPortAdapter, and will be removed.")]
    public interface IPayment
    {
        Task<PlatformResult> Pay(string product, object options);
        // Orders paid but not yet delivered, as platforms that redeliver them report.
        Task<PlatformResult> Supplement();
    }

    // Succeeded: watched to the end (a rewarded video earns its reward); Canceled: closed early.
    [Obsolete("Use IPlatformAds in Grea.Game.Platform. This port stays for code already written for it, over IPlatform through PlatformPortAdapter, and will be removed.")]
    public interface IAds
    {
        Task<PlatformResult> Show(AdKind kind, string placement);
    }

    [Obsolete("Use IPlatformShare in Grea.Game.Platform. This port stays for code already written for it, over IPlatform through PlatformPortAdapter, and will be removed.")]
    public interface IShare
    {
        Task<PlatformResult> Share(object content);
        // What to share when the player shares from the platform's own menu.
        void OnShareRequested(Func<object> content);
    }

    [Obsolete("Use IPlatformSubscriptions in Grea.Game.Platform. This port stays for code already written for it, over IPlatform through PlatformPortAdapter, and will be removed.")]
    public interface INotifications
    {
        Task<PlatformResult> Schedule(string id, object content, TimeSpan delay);
        Task<PlatformResult> Cancel(string id);
        Task<PlatformResult> RequestSubscription(string topic);
        Task<bool> HasPermission();
    }

    public interface IDevice
    {
        Task<PlatformResult> SetClipboard(string text);
        void KeepScreenOn(bool on);
        void Vibrate(int milliseconds);
        void Exit();
        event Action BackPressed;
    }

    public interface IAppLifecycle
    {
        event Action Shown, Hidden, MemoryWarning, AudioInterruptionBegan, AudioInterruptionEnded;
        event Action<int, int> Resized;
    }

    // Platform features outside the ports (a mini program jump, a club button, a questionnaire), by the name the
    // project's SDK facade uses, such as "miniProgram.navigateTo".
    public interface IPlatformExtension
    {
        Task<PlatformResult> Invoke(string name, object[] arguments);
    }

    // One call a stand-in received. Outcome is null for calls that return nothing.
    public sealed class PlatformCall
    {
        public PlatformCall(string operation, object[] arguments, PlatformOutcome? outcome)
        {
            Operation = operation;
            Arguments = arguments;
            Outcome = outcome;
        }

        // "port.Operation", such as "ads.Show".
        public string Operation { get; }
        public object[] Arguments { get; }
        public PlatformOutcome? Outcome { get; }
    }

    // Every port for a project without a platform SDK. Each call is kept in Calls (arguments included, in memory
    // only) and, when a DiagnosticBuffer is given, recorded there by operation and outcome alone. Operations that
    // could give the player something (login, payment, ads, share, notifications) go to the IPlatform behind Forward;
    // without one they are unavailable: a stand-in that succeeded would hand out rewards and orders with no platform
    // behind them. A test or a local run that needs other results scripts them per operation, ahead of both. Device
    // operations only record: a stand-in never touches the system clipboard, the screen or the process.
    [Obsolete("Use Grea.Game.Platform.SimulatedPlatform for login, payment, ads, share and subscriptions. These stand-ins stay for code already written for them and will be removed.")]
    public sealed class PlatformStandIns : IAnalytics, IAccount, IPayment, IAds, IShare, INotifications, IDevice, IAppLifecycle, IPlatformExtension
    {
        public const string Module = "platform";
        static readonly Regex Identifier = new Regex(@"\A[A-Za-z0-9_.:-]{1,80}\z");
        readonly List<PlatformCall> calls = new List<PlatformCall>();
        readonly Dictionary<string, Queue<PlatformResult>> scripts = new Dictionary<string, Queue<PlatformResult>>(StringComparer.Ordinal);
        readonly DiagnosticBuffer diagnostics;
        readonly int capacity;
        Func<object> shareContent;

        public PlatformStandIns(DiagnosticBuffer diagnostics = null, int capacity = 1024)
        {
            if (capacity < 1) throw new ArgumentOutOfRangeException(nameof(capacity));
            this.diagnostics = diagnostics;
            this.capacity = capacity;
        }

        // What answers the account, payment, ads, share and notification operations that have no script; null: unavailable.
        public PlatformPortAdapter Forward { get; set; }

        // The most recent calls, oldest first, at most the capacity.
        public IReadOnlyList<PlatformCall> Calls => calls;

        // Results to give, in order, for an operation ("ads.Show", "extension.miniProgram.navigateTo").
        public void Script(string operation, params PlatformResult[] results)
        {
            if (string.IsNullOrEmpty(operation)) throw new ArgumentException("Name the operation", nameof(operation));
            if (results == null) throw new ArgumentNullException(nameof(results));
            if (!scripts.TryGetValue(operation, out var queue)) scripts.Add(operation, queue = new Queue<PlatformResult>());
            foreach (var result in results) queue.Enqueue(result ?? throw new ArgumentNullException(nameof(results)));
        }

        async Task<PlatformResult> Answer(string operation, Func<PlatformPortAdapter, Task<PlatformResult>> forward, params object[] arguments)
        {
            var result = scripts.TryGetValue(operation, out var queue) && queue.Count > 0 ? queue.Dequeue()
                : Forward != null && forward != null ? await forward(Forward)
                : PlatformResult.Unavailable("no platform SDK");
            Record(operation, arguments, result.Outcome);
            return result;
        }

        void Record(string operation, object[] arguments, PlatformOutcome? outcome)
        {
            if (calls.Count == capacity) calls.RemoveAt(0);
            calls.Add(new PlatformCall(operation, arguments, outcome));
            if (diagnostics == null) return;
            var id = Identifier.IsMatch(operation) ? operation : "extension.other";
            diagnostics.Record(new DiagnosticEvent(Module, id, outcome?.ToString().ToLowerInvariant() ?? "recorded"));
        }

        public void Track(string name, IReadOnlyDictionary<string, object> data) => Record("analytics.Track", new object[] { name, data }, null);
        public void SetUser(IReadOnlyDictionary<string, object> fields) => Record("analytics.SetUser", new object[] { fields }, null);
        public void SetUserOnce(IReadOnlyDictionary<string, object> fields) => Record("analytics.SetUserOnce", new object[] { fields }, null);

        public Task<PlatformResult> Login(object options) => Answer("account.Login", f => f.Login(options), options);
        public Task<PlatformResult> Logout() => Answer("account.Logout", f => f.Logout());
        public Task<PlatformResult> Bind(string platform) => Answer("account.Bind", f => f.Bind(platform), platform);
        public Task<PlatformResult> OpenUserCenter() => Answer("account.OpenUserCenter", f => f.OpenUserCenter());

        public Task<PlatformResult> Pay(string product, object options) => Answer("payment.Pay", f => f.Pay(product, options), product, options);
        public Task<PlatformResult> Supplement() => Answer("payment.Supplement", f => f.Supplement());

        public Task<PlatformResult> Show(AdKind kind, string placement) => Answer("ads.Show", f => f.Show(kind, placement), kind, placement);

        public Task<PlatformResult> Share(object content) => Answer("share.Share", f => f.Share(content), content);
        public void OnShareRequested(Func<object> content)
        {
            shareContent = content;
            Forward?.OnShareRequested(content);
            Record("share.OnShareRequested", new object[0], null);
        }
        // The player shares from the platform menu: what the project gave, or null.
        public object RequestShare() => shareContent?.Invoke();

        public Task<PlatformResult> Schedule(string id, object content, TimeSpan delay) => Answer("notifications.Schedule", f => f.Schedule(id, content, delay), id, content, delay);
        public Task<PlatformResult> Cancel(string id) => Answer("notifications.Cancel", f => f.Cancel(id), id);
        public Task<PlatformResult> RequestSubscription(string topic) => Answer("notifications.RequestSubscription", f => f.RequestSubscription(topic), topic);
        public async Task<bool> HasPermission() => (await Answer("notifications.HasPermission", null)).Succeeded;

        public Task<PlatformResult> SetClipboard(string text)
        {
            Record("device.SetClipboard", new object[] { text }, PlatformOutcome.Unavailable);
            return Task.FromResult(PlatformResult.Unavailable("stand-in"));
        }
        public void KeepScreenOn(bool on) => Record("device.KeepScreenOn", new object[] { on }, null);
        public void Vibrate(int milliseconds) => Record("device.Vibrate", new object[] { milliseconds }, null);
        public void Exit() => Record("device.Exit", new object[0], null);
        public event Action BackPressed;
        public void PressBack() => BackPressed?.Invoke();

        public event Action Shown, Hidden, MemoryWarning, AudioInterruptionBegan, AudioInterruptionEnded;
        public event Action<int, int> Resized;
        // The host or a test reports what the platform would.
        public void RaiseShown() => Shown?.Invoke();
        public void RaiseHidden() => Hidden?.Invoke();
        public void RaiseMemoryWarning() => MemoryWarning?.Invoke();
        public void RaiseAudioInterruption(bool began) { if (began) AudioInterruptionBegan?.Invoke(); else AudioInterruptionEnded?.Invoke(); }
        public void RaiseResized(int width, int height) => Resized?.Invoke(width, height);

        public Task<PlatformResult> Invoke(string name, object[] arguments) =>
            Answer("extension." + (name ?? throw new ArgumentNullException(nameof(name))), null, arguments ?? new object[0]);
    }
}
