using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Grea.Game.Contracts;

namespace Grea.Game.Platform
{
    // What one simulated call answers. Hang never answers (for time limits and cancellation); LostReply is for the
    // order backend: the server did the work and the reply was lost; OrderStatus moves the order before answering.
    public sealed class SimulatedOutcome
    {
        SimulatedOutcome(PlatformStatus status, PlatformError error, string channelCode = null, string message = null,
                         bool hang = false, bool lostReply = false, bool timedOut = false, string orderStatus = null)
        {
            Status = status;
            Error = error;
            ChannelCode = channelCode;
            Message = message;
            Hang = hang;
            LostReply = lostReply;
            TimedOut = timedOut;
            OrderStatus = orderStatus;
        }

        public PlatformStatus Status { get; }
        public PlatformError Error { get; }
        public string ChannelCode { get; }
        public string Message { get; }
        public bool Hang { get; }
        public bool LostReply { get; }
        public bool TimedOut { get; }
        public string OrderStatus { get; }

        public static SimulatedOutcome Ok() => new SimulatedOutcome(PlatformStatus.Ok, PlatformError.None);
        public static SimulatedOutcome Canceled() => new SimulatedOutcome(PlatformStatus.Canceled, PlatformError.UserCanceled);
        public static SimulatedOutcome Failed(PlatformError error = PlatformError.ChannelError, string channelCode = null) =>
            new SimulatedOutcome(PlatformStatus.Failed, error == PlatformError.None ? PlatformError.ChannelError : error, channelCode);
        public static SimulatedOutcome Offline() => Failed(PlatformError.Network);
        public static SimulatedOutcome Unavailable() => new SimulatedOutcome(PlatformStatus.Unavailable, PlatformError.NotSupported);
        public static SimulatedOutcome Unknown() => new SimulatedOutcome(PlatformStatus.Unknown, PlatformError.ResultUnknown);
        // The channel itself gave up waiting: Unknown for a payment, Failed otherwise.
        public static SimulatedOutcome TimeOut() => new SimulatedOutcome(PlatformStatus.Failed, PlatformError.TimedOut, timedOut: true);
        public static SimulatedOutcome Hanging() => new SimulatedOutcome(PlatformStatus.Unknown, PlatformError.ResultUnknown, hang: true);
        public static SimulatedOutcome ReplyLost() => new SimulatedOutcome(PlatformStatus.Failed, PlatformError.Network, lostReply: true);
        public static SimulatedOutcome Order(string status)
        {
            if (!OrderStates.Contains(status)) throw new ArgumentException("Unknown order status " + status, nameof(status));
            return new SimulatedOutcome(PlatformStatus.Ok, PlatformError.None, orderStatus: status);
        }

        static readonly string[] OrderStates =
        {
            Platform.OrderStatus.Pending, Platform.OrderStatus.Paid, Platform.OrderStatus.Granted, Platform.OrderStatus.Rejected,
            Platform.OrderStatus.Cancelled, Platform.OrderStatus.Expired,
        };

        public static SimulatedOutcome Of(PlatformStatus status, PlatformError error, string channelCode = null, string message = null)
        {
            if (status == PlatformStatus.Ok) return Ok();
            if (error == PlatformError.None) error = DefaultError(status);
            return new SimulatedOutcome(status, error, channelCode, message, timedOut: error == PlatformError.TimedOut);
        }

        static PlatformError DefaultError(PlatformStatus status)
        {
            switch (status)
            {
                case PlatformStatus.Canceled: return PlatformError.UserCanceled;
                case PlatformStatus.Unavailable: return PlatformError.NotSupported;
                case PlatformStatus.Unknown: return PlatformError.ResultUnknown;
                default: return PlatformError.ChannelError;
            }
        }

        // A script entry: a word (ok, canceled, failed, offline, unavailable, unknown, timeout, hang, lostReply, or an
        // order status) or an object with status, error, channelCode, message, orderStatus.
        public static SimulatedOutcome Parse(object value)
        {
            if (value is string word)
            {
                switch (word)
                {
                    case "ok": return Ok();
                    case "canceled": return Canceled();
                    case "failed": return Failed();
                    case "offline": return Offline();
                    case "unavailable": return Unavailable();
                    case "unknown": return Unknown();
                    case "timeout": return TimeOut();
                    case "hang": return Hanging();
                    case "lostReply": return ReplyLost();
                }
                if (OrderStates.Contains(word)) return Order(word);
                throw new FormatException("Unknown platform outcome \"" + word + "\"");
            }
            if (value is JsonObject entry)
            {
                foreach (var key in entry.Keys)
                    if (key != "status" && key != "error" && key != "channelCode" && key != "message" && key != "orderStatus")
                        throw new FormatException("Unknown field \"" + key + "\" in a platform outcome");
                if (entry["orderStatus"] is string order)
                {
                    if (entry.Has("status") || entry.Has("error")) throw new FormatException("An order status outcome has no status or error");
                    return Order(order);
                }
                var status = Enum<PlatformStatus>(entry["status"] as string ?? throw new FormatException("A platform outcome needs a status"));
                var error = entry.Has("error") ? Enum<PlatformError>(entry["error"] as string ?? throw new FormatException("error is a name")) : PlatformError.None;
                return Of(status, error, entry["channelCode"] as string, entry["message"] as string);
            }
            throw new FormatException("A platform outcome is a word or an object");
        }

        static T Enum<T>(string name) where T : struct
        {
            if (!System.Enum.TryParse<T>(name, true, out var value) || !System.Enum.IsDefined(typeof(T), value) || int.TryParse(name, out _))
                throw new FormatException("Unknown " + typeof(T).Name + " \"" + name + "\"");
            return value;
        }

        internal Task<PlatformReply<T>> Produce<T>(Func<PlatformReply<T>> ok, bool resultMatters, CancellationToken cancel)
        {
            if (Hang)
            {
                var never = new TaskCompletionSource<PlatformReply<T>>();
                cancel.Register(() => never.TrySetCanceled());
                return never.Task;
            }
            if (Status == PlatformStatus.Ok) return Task.FromResult(ok());
            if (TimedOut) return Task.FromResult(resultMatters ? PlatformReply<T>.Unknown(PlatformError.TimedOut) : PlatformReply<T>.Failed(PlatformError.TimedOut));
            return Task.FromResult(PlatformReply<T>.Of(Status, Error, ChannelCode, Message));
        }

        public override string ToString() => OrderStatus ?? (Hang ? "hang" : LostReply ? "lostReply" : Status + "/" + Error);
    }

    // Settings and scripted outcomes for a SimulatedPlatform, as code builds them or as a QA scenario carries them:
    // {"privacy": "notAuthorized", "network": "offline", "results": {"payment.pay": ["canceled", "ok"]}}.
    public sealed class PlatformScript
    {
        readonly List<KeyValuePair<string, SimulatedOutcome>> results = new List<KeyValuePair<string, SimulatedOutcome>>();

        public PrivacyState? Privacy { get; set; }
        public bool? Online { get; set; }
        public IReadOnlyList<KeyValuePair<string, SimulatedOutcome>> Results => results;

        public PlatformScript Add(string operation, params SimulatedOutcome[] outcomes)
        {
            SimulatedPlatform.CheckOperation(operation);
            if (outcomes == null) throw new ArgumentNullException(nameof(outcomes));
            foreach (var outcome in outcomes) results.Add(new KeyValuePair<string, SimulatedOutcome>(operation, outcome ?? throw new ArgumentNullException(nameof(outcomes))));
            return this;
        }

        public static PlatformScript FromJson(string json) => FromValue(Json.Parse(json));

        public static PlatformScript FromValue(object value)
        {
            if (!(value is JsonObject root)) throw new FormatException("A platform script is an object");
            var script = new PlatformScript();
            foreach (var key in root.Keys)
            {
                switch (key)
                {
                    case "privacy":
                        switch (root[key] as string)
                        {
                            case "notRequired": script.Privacy = PrivacyState.NotRequired; break;
                            case "authorized": script.Privacy = PrivacyState.Authorized; break;
                            case "notAuthorized": script.Privacy = PrivacyState.NotAuthorized; break;
                            default: throw new FormatException("privacy is notRequired, authorized or notAuthorized");
                        }
                        break;
                    case "network":
                        switch (root[key] as string)
                        {
                            case "online": script.Online = true; break;
                            case "offline": script.Online = false; break;
                            default: throw new FormatException("network is online or offline");
                        }
                        break;
                    case "results":
                        if (!(root[key] is JsonObject operations)) throw new FormatException("results maps operations to outcome lists");
                        foreach (var operation in operations.Keys)
                        {
                            if (!SimulatedPlatform.Operations.Contains(operation)) throw new FormatException("Unknown platform operation \"" + operation + "\"");
                            var list = operations[operation] as List<object> ?? new List<object> { operations[operation] };
                            foreach (var entry in list) script.Add(operation, SimulatedOutcome.Parse(entry));
                        }
                        break;
                    default:
                        throw new FormatException("Unknown field \"" + key + "\" in a platform script");
                }
            }
            return script;
        }
    }

    public sealed class SimulatedCall
    {
        public SimulatedCall(string operation, PlatformStatus status, PlatformError error, string subject)
        {
            Operation = operation;
            Status = status;
            Error = error;
            Subject = subject;
        }

        // "payment.pay", "orders.query" ...
        public string Operation { get; }
        public PlatformStatus Status { get; }
        public PlatformError Error { get; }
        // What the call was about (a SKU, an order id, a placement), never player data.
        public string Subject { get; }

        public override string ToString() => Operation + " " + Status + (Error == PlatformError.None ? "" : "/" + Error);
    }

    // Every port without a channel, for the Editor, development builds and automated tests. Like PlatformStandIns it
    // gives nothing a channel would have to grant: payments and ads are Unavailable until a script says otherwise.
    // Login answers a fixed development credential the server's devtoken provider can check; privacy is not required
    // unless set; a share goes out unconfirmed. Each operation takes its scripted outcomes in order, then returns to
    // the default. Offline, every operation that needs the network answers Failed/Network without using its script.
    public sealed class SimulatedPlatform : IPlatform, IPlatformPrivacy, IPlatformLogin, IPlatformPayment, IPlatformAds, IPlatformShare, IPlatformSubscriptions
    {
        public const string Name = "simulated";

        internal static readonly string[] Operations =
        {
            "privacy.state", "privacy.request", "login.login", "payment.pay", "ads.preload", "ads.show", "share.share",
            "subscriptions.request", "orders.create", "orders.query",
        };

        readonly PlatformCalls calls;
        readonly Dictionary<string, Queue<SimulatedOutcome>> scripts = new Dictionary<string, Queue<SimulatedOutcome>>(StringComparer.Ordinal);
        readonly List<SimulatedCall> record = new List<SimulatedCall>();
        readonly Dictionary<string, string> launchQuery = new Dictionary<string, string>(StringComparer.Ordinal);
        Func<ShareContent> menuShare;
        bool paying, showing;

        public SimulatedPlatform(PlatformCalls calls = null,
                                 PlatformCapabilities privacyRequired = PlatformCapabilities.Login | PlatformCapabilities.Share | PlatformCapabilities.Subscriptions)
        {
            this.calls = calls ?? new PlatformCalls();
            PrivacyRequired = privacyRequired;
        }

        public string Channel => Name;
        public PlatformCapabilities Capabilities => PlatformCapabilities.Privacy | PlatformCapabilities.Login | PlatformCapabilities.Payment |
                                                    PlatformCapabilities.RewardedAd | PlatformCapabilities.InterstitialAd | PlatformCapabilities.Share |
                                                    PlatformCapabilities.Subscriptions;
        public PlatformCapabilities PrivacyRequired { get; }
        public IPlatformPrivacy Privacy => this;
        public IPlatformLogin Login => this;
        public IPlatformPayment Payment => this;
        public IPlatformAds Ads => this;
        public IPlatformShare Share => this;
        public IPlatformSubscriptions Subscriptions => this;

        public PrivacyState PrivacyState { get; set; } = PrivacyState.NotRequired;
        public bool Online { get; set; } = true;
        public string LoginProvider { get; set; } = "devtoken";
        public string LoginCode { get; set; } = "simulated-login";
        public string LoginAccount { get; set; }
        public IDictionary<string, string> LaunchQueryValues => launchQuery;
        public IReadOnlyList<SimulatedCall> Calls => record;

        // The channel took a payment; a SimulatedOrderBackend settles its order from this, as a provider callback would.
        public event Action<PaymentRequest, PaymentReceipt> Paid;

        internal static void CheckOperation(string operation)
        {
            if (!Operations.Contains(operation)) throw new ArgumentException("Unknown platform operation " + operation, nameof(operation));
        }

        public void Script(string operation, params SimulatedOutcome[] outcomes) => Apply(new PlatformScript().Add(operation, outcomes));

        public void Apply(PlatformScript script)
        {
            if (script == null) throw new ArgumentNullException(nameof(script));
            if (script.Privacy.HasValue) PrivacyState = script.Privacy.Value;
            if (script.Online.HasValue) Online = script.Online.Value;
            foreach (var entry in script.Results)
            {
                if (!scripts.TryGetValue(entry.Key, out var queue)) scripts.Add(entry.Key, queue = new Queue<SimulatedOutcome>());
                queue.Enqueue(entry.Value);
            }
        }

        // Drops scripted outcomes not yet used (between QA cases).
        public void ClearScripts() => scripts.Clear();

        public int Remaining(string operation) => scripts.TryGetValue(operation, out var queue) ? queue.Count : 0;

        internal SimulatedOutcome Next(string operation) =>
            scripts.TryGetValue(operation, out var queue) && queue.Count > 0 ? queue.Dequeue() : null;

        internal PlatformReply<T> Record<T>(string operation, PlatformReply<T> reply, string subject)
        {
            record.Add(new SimulatedCall(operation, reply.Status, reply.Error, subject));
            return reply;
        }

        async Task<PlatformReply<T>> Answer<T>(string operation, string subject, SimulatedOutcome fallback, Func<PlatformReply<T>> ok,
                                               bool network, bool resultMatters, TimeSpan? timeout, CancellationToken cancel)
        {
            if (network && !Online) return Record(operation, PlatformReply<T>.Failed(PlatformError.Network), subject);
            var outcome = Next(operation) ?? fallback;
            var reply = await calls.Run(token => outcome.Produce(ok, resultMatters, token), timeout, cancel, resultMatters);
            return Record(operation, reply, subject);
        }

        public Task<PlatformReply<PrivacyState>> GetStateAsync(CancellationToken cancel = default) =>
            Answer("privacy.state", null, SimulatedOutcome.Ok(), () => PlatformReply<PrivacyState>.Ok(PrivacyState), false, false, null, cancel);

        public Task<PlatformReply<PrivacyState>> RequestAsync(CancellationToken cancel = default)
        {
            var fallback = PrivacyState == PrivacyState.NotAuthorized ? SimulatedOutcome.Canceled() : SimulatedOutcome.Ok();
            return Answer("privacy.request", null, fallback, () =>
            {
                if (PrivacyState == PrivacyState.NotAuthorized) PrivacyState = PrivacyState.Authorized;
                return PlatformReply<PrivacyState>.Ok(PrivacyState);
            }, false, false, null, cancel);
        }

        public Task<PlatformReply<LoginCredential>> LoginAsync(PlatformCallOptions options = null, CancellationToken cancel = default) =>
            Answer("login.login", null, SimulatedOutcome.Ok(),
                   () => PlatformReply<LoginCredential>.Ok(new LoginCredential(LoginProvider, LoginCode, LoginAccount)),
                   true, false, (options ?? PlatformCallOptions.Default).Resolve(PlatformTimeouts.Login), cancel);

        public async Task<PlatformReply<PaymentReceipt>> PayAsync(PaymentRequest request, PlatformCallOptions options = null, CancellationToken cancel = default)
        {
            if (request == null) throw new ArgumentNullException(nameof(request));
            if (paying) return Record("payment.pay", PlatformReply<PaymentReceipt>.Failed(PlatformError.Busy), request.Sku);
            paying = true;
            try
            {
                var reply = await Answer("payment.pay", request.Sku, SimulatedOutcome.Unavailable(),
                                         () => PlatformReply<PaymentReceipt>.Ok(new PaymentReceipt(request.OrderId, "simulated-" + request.OrderId)),
                                         true, true, (options ?? PlatformCallOptions.Default).Resolve(null), cancel);
                if (reply.IsOk) Paid?.Invoke(request, reply.Value);
                return reply;
            }
            finally
            {
                paying = false;
            }
        }

        public Task<PlatformReply<bool>> PreloadAsync(AdRequest request, CancellationToken cancel = default)
        {
            if (request == null) throw new ArgumentNullException(nameof(request));
            return Answer("ads.preload", request.Placement, SimulatedOutcome.Unavailable(), () => PlatformReply<bool>.Ok(true),
                          true, false, PlatformTimeouts.AdPreload, cancel);
        }

        public async Task<PlatformReply<AdResult>> ShowAsync(AdRequest request, PlatformCallOptions options = null, CancellationToken cancel = default)
        {
            if (request == null) throw new ArgumentNullException(nameof(request));
            if (showing) return Record("ads.show", PlatformReply<AdResult>.Failed(PlatformError.Busy), request.Placement);
            showing = true;
            try
            {
                return await Answer("ads.show", request.Placement, SimulatedOutcome.Unavailable(), () => PlatformReply<AdResult>.Ok(new AdResult(true)),
                                    true, false, (options ?? PlatformCallOptions.Default).Resolve(PlatformTimeouts.AdShow), cancel);
            }
            finally
            {
                showing = false;
            }
        }

        public Task<PlatformReply<ShareResult>> ShareAsync(ShareContent content, CancellationToken cancel = default)
        {
            if (content == null) throw new ArgumentNullException(nameof(content));
            return Answer("share.share", null, SimulatedOutcome.Ok(), () => PlatformReply<ShareResult>.Ok(new ShareResult(false)),
                          false, false, PlatformTimeouts.Share, cancel);
        }

        public void SetMenuShare(Func<ShareContent> content) => menuShare = content;

        // The player shares from the channel menu: what the game offered, or null.
        public ShareContent RequestMenuShare() => menuShare?.Invoke();

        public IReadOnlyDictionary<string, string> LaunchQuery => launchQuery;

        public Task<PlatformReply<IReadOnlyDictionary<string, SubscriptionDecision>>> RequestAsync(IReadOnlyList<string> topics, CancellationToken cancel = default)
        {
            if (topics == null || topics.Count == 0) throw new ArgumentException("Name at least one topic", nameof(topics));
            return Answer("subscriptions.request", string.Join(",", topics), SimulatedOutcome.Unavailable(),
                          () => PlatformReply<IReadOnlyDictionary<string, SubscriptionDecision>>.Ok(topics.Distinct().ToDictionary(t => t, t => SubscriptionDecision.Accepted)),
                          true, false, null, cancel);
        }
    }

    // The server's orders in memory, for client tests without a server: the same intent id returns the same order,
    // a payment the channel took settles the order (as the provider callback would) and the grant follows. Scripts
    // for "orders.create" and "orders.query" go on the platform: lostReply creates the order and loses the reply,
    // an order status moves the order there before a query answers.
    public sealed class SimulatedOrderBackend : IOrderBackend
    {
        readonly SimulatedPlatform platform;
        readonly Dictionary<string, Entry> orders = new Dictionary<string, Entry>(StringComparer.Ordinal);
        readonly Dictionary<string, string> intents = new Dictionary<string, string>(StringComparer.Ordinal);
        readonly Dictionary<string, KeyValuePair<long, string>> prices = new Dictionary<string, KeyValuePair<long, string>>(StringComparer.Ordinal);
        int next;

        sealed class Entry
        {
            public string Id, Sku, Status, Currency;
            public long Amount;
            public OrderView View() => new OrderView(Id, Sku, Status, Amount, Currency, "{\"orderId\":\"" + Id + "\",\"simulated\":true}");
        }

        public SimulatedOrderBackend(SimulatedPlatform platform)
        {
            this.platform = platform ?? throw new ArgumentNullException(nameof(platform));
            platform.Paid += (request, receipt) =>
            {
                if (orders.TryGetValue(request.OrderId, out var order) && order.Status != OrderStatus.Granted)
                    order.Status = GrantOnPayment ? OrderStatus.Granted : OrderStatus.Paid;
            };
        }

        // The callback arrives and the game grants at once; false leaves paid orders waiting for Settle.
        public bool GrantOnPayment { get; set; } = true;

        // Prices default to 100 minor units of XTS (the ISO code reserved for testing).
        public void SetPrice(string sku, long amountMinor, string currency) => prices[sku] = new KeyValuePair<long, string>(amountMinor, currency);

        public IReadOnlyList<OrderView> Orders => orders.Values.Select(o => o.View()).ToArray();

        public string StatusOf(string orderId) => orders.TryGetValue(orderId, out var order) ? order.Status : null;

        // What the server would do by itself (a late callback, its reconciliation).
        public void Settle(string orderId, string status)
        {
            if (!orders.TryGetValue(orderId, out var order)) throw new ArgumentException("Unknown order " + orderId, nameof(orderId));
            SimulatedOutcome.Order(status);
            order.Status = status;
        }

        public Task<PlatformReply<OrderView>> CreateOrderAsync(string intentId, string sku, CancellationToken cancel = default)
        {
            const string operation = "orders.create";
            if (cancel.IsCancellationRequested) return Task.FromResult(platform.Record(operation, PlatformReply<OrderView>.Canceled(PlatformError.CallerCanceled), sku));
            if (!platform.Online) return Task.FromResult(platform.Record(operation, PlatformReply<OrderView>.Failed(PlatformError.Network), sku));
            var outcome = platform.Next(operation) ?? SimulatedOutcome.Ok();
            if (outcome.Status != PlatformStatus.Ok && !outcome.LostReply)
                return Task.FromResult(platform.Record(operation, PlatformReply<OrderView>.Of(outcome.Status, outcome.Error, outcome.ChannelCode, outcome.Message), sku));
            if (!intents.TryGetValue(intentId, out var id))
            {
                id = (++next).ToString("x32");
                var price = prices.TryGetValue(sku, out var p) ? p : new KeyValuePair<long, string>(100, "XTS");
                orders.Add(id, new Entry { Id = id, Sku = sku, Status = OrderStatus.Pending, Amount = price.Key, Currency = price.Value });
                intents.Add(intentId, id);
            }
            if (outcome.LostReply) return Task.FromResult(platform.Record(operation, PlatformReply<OrderView>.Failed(PlatformError.Network), sku));
            return Task.FromResult(platform.Record(operation, PlatformReply<OrderView>.Ok(orders[id].View()), sku));
        }

        public Task<PlatformReply<OrderView>> QueryOrderAsync(string orderId, CancellationToken cancel = default)
        {
            const string operation = "orders.query";
            if (cancel.IsCancellationRequested) return Task.FromResult(platform.Record(operation, PlatformReply<OrderView>.Canceled(PlatformError.CallerCanceled), orderId));
            if (!platform.Online) return Task.FromResult(platform.Record(operation, PlatformReply<OrderView>.Failed(PlatformError.Network), orderId));
            if (orderId == null || !orders.TryGetValue(orderId, out var order))
                return Task.FromResult(platform.Record(operation, PlatformReply<OrderView>.Failed(PlatformError.InvalidArgument, null, "unknown order"), orderId));
            var outcome = platform.Next(operation) ?? SimulatedOutcome.Ok();
            if (outcome.OrderStatus != null) order.Status = outcome.OrderStatus;
            else if (outcome.Status != PlatformStatus.Ok)
                return Task.FromResult(platform.Record(operation, PlatformReply<OrderView>.Of(outcome.Status, outcome.Error, outcome.ChannelCode, outcome.Message), orderId));
            return Task.FromResult(platform.Record(operation, PlatformReply<OrderView>.Ok(order.View()), orderId));
        }
    }
}
