using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Grea.Game.Contracts;

namespace Grea.Game.Platform
{
    // Order states as the server's billing role reports them.
    public static class OrderStatus
    {
        public const string Pending = "pending";
        public const string Paid = "paid";
        public const string Granted = "granted";
        public const string Rejected = "rejected";
        public const string Cancelled = "cancelled";
        public const string Expired = "expired";

        // No further change is expected. A late payment can still move rejected, cancelled or expired back to paid on
        // the server, which then grants it; the game learns that through its own state, not through this flow.
        public static bool IsFinal(string status) =>
            status == Granted || status == Rejected || status == Cancelled || status == Expired;
    }

    public sealed class OrderView
    {
        public OrderView(string orderId, string sku, string status, long amountMinor, string currency, string clientPayload = null)
        {
            if (string.IsNullOrEmpty(orderId)) throw new ArgumentException("An order needs its id", nameof(orderId));
            OrderId = orderId;
            Sku = sku;
            Status = status;
            AmountMinor = amountMinor;
            Currency = currency;
            ClientPayload = clientPayload;
        }

        public string OrderId { get; }
        public string Sku { get; }
        public string Status { get; }
        public long AmountMinor { get; }
        public string Currency { get; }
        public string ClientPayload { get; }
    }

    // The server's orders as the client reaches them. Network trouble is Failed/Network; the server's own refusals use
    // the other errors. CreateOrderAsync with an intent id the server has seen returns that same order.
    public interface IOrderBackend
    {
        Task<PlatformReply<OrderView>> CreateOrderAsync(string intentId, string sku, CancellationToken cancel = default);
        // The state the server has; for a pending order the server may ask the provider first. An order this player does
        // not have is Failed/InvalidArgument.
        Task<PlatformReply<OrderView>> QueryOrderAsync(string orderId, CancellationToken cancel = default);
        // The player's orders that are not settled yet (pending or paid), newest first. Unavailable: this server cannot
        // list them.
        Task<PlatformReply<IReadOnlyList<OrderView>>> ListOrdersAsync(CancellationToken cancel = default);
    }

    // A purchase the client has started and not seen settled. OrderId is null until the server's order is known.
    public sealed class PendingPurchase
    {
        public PendingPurchase(string intentId, string sku, string orderId = null)
        {
            if (!Valid(intentId)) throw new ArgumentException("An intent id is 1-64 characters of [A-Za-z0-9_.:-]", nameof(intentId));
            if (!Valid(sku, 160)) throw new ArgumentException("A SKU is 1-160 characters of [A-Za-z0-9_.:-]", nameof(sku));
            if (orderId != null && !Valid(orderId)) throw new ArgumentException("An order id is 1-64 characters of [A-Za-z0-9_.:-]", nameof(orderId));
            IntentId = intentId;
            Sku = sku;
            OrderId = orderId;
        }

        public string IntentId { get; }
        public string Sku { get; }
        public string OrderId { get; }

        internal static bool Valid(string value, int max = 64)
        {
            if (string.IsNullOrEmpty(value) || value.Length > max) return false;
            foreach (var c in value)
                if (!(c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || c == '_' || c == '.' || c == ':' || c == '-')) return false;
            return true;
        }
    }

    // This device's record of the purchases it started, so that ResumeAsync can say what became of them. It is a cache:
    // the server's list of unsettled orders counts, and a lost record loses the message, not the purchase.
    public interface IPendingOrderStore
    {
        IReadOnlyList<PendingPurchase> Load();
        // Adds the purchase or replaces the one with the same intent id.
        void Save(PendingPurchase purchase);
        void Remove(string intentId);
    }

    public sealed class MemoryPendingOrderStore : IPendingOrderStore
    {
        readonly List<PendingPurchase> purchases = new List<PendingPurchase>();

        public IReadOnlyList<PendingPurchase> Load() => purchases.ToArray();

        public void Save(PendingPurchase purchase)
        {
            if (purchase == null) throw new ArgumentNullException(nameof(purchase));
            int at = purchases.FindIndex(p => p.IntentId == purchase.IntentId);
            if (at >= 0) purchases[at] = purchase;
            else purchases.Add(purchase);
        }

        public void Remove(string intentId) => purchases.RemoveAll(p => p.IntentId == intentId);
    }

    // Pending purchases as one item of the game's key-value save, a line "intent<TAB>sku<TAB>order" each.
    public sealed class KeyValuePendingOrderStore : IPendingOrderStore
    {
        public const string DefaultKey = "grea.platform.pendingPurchases";
        readonly KeyValueStore store;
        readonly string key;

        public KeyValuePendingOrderStore(KeyValueStore store, string key = DefaultKey)
        {
            this.store = store ?? throw new ArgumentNullException(nameof(store));
            if (string.IsNullOrEmpty(key)) throw new ArgumentException("Name the save key", nameof(key));
            this.key = key;
        }

        public IReadOnlyList<PendingPurchase> Load()
        {
            var text = store.GetItem(key);
            var result = new List<PendingPurchase>();
            if (string.IsNullOrEmpty(text)) return result;
            foreach (var line in text.Split('\n'))
            {
                if (line.Length == 0) continue;
                var parts = line.Split('\t');
                // A line this version cannot read is dropped: the server still settles the order.
                if (parts.Length != 3 || !PendingPurchase.Valid(parts[0]) || !PendingPurchase.Valid(parts[1], 160) ||
                    parts[2].Length > 0 && !PendingPurchase.Valid(parts[2])) continue;
                result.Add(new PendingPurchase(parts[0], parts[1], parts[2].Length == 0 ? null : parts[2]));
            }
            return result;
        }

        public void Save(PendingPurchase purchase)
        {
            if (purchase == null) throw new ArgumentNullException(nameof(purchase));
            var all = Load().Where(p => p.IntentId != purchase.IntentId).ToList();
            all.Add(purchase);
            Write(all);
        }

        public void Remove(string intentId) => Write(Load().Where(p => p.IntentId != intentId).ToList());

        void Write(List<PendingPurchase> all)
        {
            if (all.Count == 0)
            {
                store.RemoveItem(key);
                return;
            }
            var text = new StringBuilder();
            foreach (var p in all) text.Append(p.IntentId).Append('\t').Append(p.Sku).Append('\t').Append(p.OrderId ?? "").Append('\n');
            store.SetItem(key, text.ToString());
        }
    }

    public enum PurchaseState
    {
        // The server granted the order.
        Granted,
        // The player canceled the payment.
        Canceled,
        // Nothing was or will be charged (refused, unavailable, rejected by the server).
        Failed,
        // Paid or unknown, and the server has not settled it yet. It stays in the pending store; ResumeAsync asks again.
        Pending,
    }

    public sealed class PurchaseOutcome
    {
        public PurchaseOutcome(PurchaseState state, string intentId, OrderView order, PlatformError error)
        {
            State = state;
            IntentId = intentId;
            Order = order;
            Error = error;
        }

        public PurchaseState State { get; }
        // The order id for an order ResumeAsync learned of from the server alone.
        public string IntentId { get; }
        // The last order the server reported, null when none was obtained.
        public OrderView Order { get; }
        public PlatformError Error { get; }

        public override string ToString() => State + (Error == PlatformError.None ? "" : "/" + Error);
    }

    public sealed class PurchaseFlowOptions
    {
        public int CreateAttempts { get; set; } = 3;
        public int QueryAttempts { get; set; } = 6;
        public TimeSpan FirstRetryDelay { get; set; } = TimeSpan.FromSeconds(1);
        public TimeSpan MaxRetryDelay { get; set; } = TimeSpan.FromSeconds(8);
        public PlatformCallOptions Payment { get; set; } = PlatformCallOptions.Default;
    }

    // The one way game code buys: record the intent, create the server order (retrying with the same intent id, so a
    // lost reply never makes a second order), pay through the channel, then wait for the server to settle. The
    // channel's answer is only a hint; Granted comes from the server's order alone. A purchase left Pending is asked
    // about again by ResumeAsync, which the game calls after login and when it returns to the foreground. The flow does
    // not change game state: the grant itself arrives through the server.
    public sealed class PurchaseFlow
    {
        readonly IPlatform platform;
        readonly IOrderBackend orders;
        readonly IPendingOrderStore pending;
        readonly PlatformCalls calls;
        readonly PurchaseFlowOptions options;
        readonly Func<string> newIntentId;
        // Orders made elsewhere or given up that one ResumeAsync asks about.
        const int StrangersAsked = 5;
        bool busy;
        // The purchase BuyAsync is working on; ResumeAsync leaves it alone.
        PendingPurchase active;

        public PurchaseFlow(IPlatform platform, IOrderBackend orders, IPendingOrderStore pending, PlatformCalls calls = null,
                            PurchaseFlowOptions options = null, Func<string> newIntentId = null)
        {
            this.platform = platform ?? throw new ArgumentNullException(nameof(platform));
            this.orders = orders ?? throw new ArgumentNullException(nameof(orders));
            this.pending = pending ?? throw new ArgumentNullException(nameof(pending));
            this.calls = calls ?? new PlatformCalls();
            this.options = options ?? new PurchaseFlowOptions();
            this.newIntentId = newIntentId ?? (() => Guid.NewGuid().ToString("N"));
        }

        public async Task<PurchaseOutcome> BuyAsync(string sku, CancellationToken cancel = default)
        {
            if (!PendingPurchase.Valid(sku, 160)) throw new ArgumentException("A SKU is 1-160 characters of [A-Za-z0-9_.:-]", nameof(sku));
            if (busy) return new PurchaseOutcome(PurchaseState.Failed, null, null, PlatformError.Busy);
            busy = true;
            try
            {
                var intent = newIntentId();
                var purchase = active = new PendingPurchase(intent, sku);
                if (!Store(() => pending.Save(purchase))) return new PurchaseOutcome(PurchaseState.Failed, intent, null, PlatformError.Storage);
                var created = await Create(purchase, options.CreateAttempts, cancel);
                if (!created.IsOk)
                {
                    if (Passing(created.Error) || created.Error == PlatformError.CallerCanceled)
                        return new PurchaseOutcome(PurchaseState.Pending, intent, null, created.Error);
                    Store(() => pending.Remove(intent));
                    return new PurchaseOutcome(PurchaseState.Failed, intent, null, created.Error);
                }
                var order = created.Value;
                active = new PendingPurchase(intent, sku, order.OrderId);
                // A record without an order id means nothing was paid, so a payment needs the id recorded first.
                if (!Store(() => pending.Save(active))) return new PurchaseOutcome(PurchaseState.Failed, intent, order, PlatformError.Storage);
                if (order.Status != OrderStatus.Pending) return await Settle(intent, order, cancel);

                var paid = await platform.Payment.PayAsync(new PaymentRequest(order.OrderId, order.Sku ?? sku, order.AmountMinor, order.Currency, order.ClientPayload),
                                                           options.Payment, cancel);
                switch (paid.Status)
                {
                    case PlatformStatus.Ok:
                    case PlatformStatus.Unknown:
                        return await Settle(intent, order, cancel);
                    case PlatformStatus.Canceled:
                        // The server's order stays pending; its reconciliation expires it, and a payment that still
                        // arrives is granted by the server all the same.
                        Store(() => pending.Remove(intent));
                        return new PurchaseOutcome(PurchaseState.Canceled, intent, order, paid.Error);
                    default:
                        Store(() => pending.Remove(intent));
                        return new PurchaseOutcome(PurchaseState.Failed, intent, order, paid.Error);
                }
            }
            finally
            {
                busy = false;
                active = null;
            }
        }

        // Asks the server once what became of the purchases not seen settled: those this device recorded, and the orders
        // the server lists that it did not (the record was lost, or they were made on another device). Of the latter only
        // paid ones are reported; an unpaid one may be a purchase the player canceled. Without the server everything
        // stays Pending.
        public async Task<IReadOnlyList<PurchaseOutcome>> ResumeAsync(CancellationToken cancel = default)
        {
            var result = new List<PurchaseOutcome>();
            IReadOnlyList<PendingPurchase> waiting;
            try
            {
                waiting = pending.Load();
            }
            catch (Exception)
            {
                waiting = new PendingPurchase[0];
            }
            waiting = waiting.Where(p => p.IntentId != active?.IntentId).ToArray();
            var listed = await orders.ListOrdersAsync(cancel);
            if (!listed.IsOk && listed.Status != PlatformStatus.Unavailable)
                return waiting.Select(p => new PurchaseOutcome(PurchaseState.Pending, p.IntentId, null, listed.Error)).ToArray();
            var open = listed.IsOk ? listed.Value : new OrderView[0];

            foreach (var purchase in waiting)
            {
                if (cancel.IsCancellationRequested) return result;
                if (purchase.OrderId == null)
                {
                    // The server's order never became known here, so it was never paid.
                    Store(() => pending.Remove(purchase.IntentId));
                    result.Add(new PurchaseOutcome(PurchaseState.Failed, purchase.IntentId, null, PlatformError.Network));
                    continue;
                }
                var order = open.FirstOrDefault(o => o.OrderId == purchase.OrderId);
                var reply = order?.Status == OrderStatus.Paid ? PlatformReply<OrderView>.Ok(order) : await orders.QueryOrderAsync(purchase.OrderId, cancel);
                if (reply.Error == PlatformError.InvalidArgument)
                {
                    // Not this player's order (another account on this device); its own list will show it.
                    Store(() => pending.Remove(purchase.IntentId));
                    continue;
                }
                result.Add(Conclude(purchase.IntentId, reply, keepOpen: true));
            }

            int asked = 0;
            foreach (var order in open)
            {
                if (cancel.IsCancellationRequested) return result;
                if (order.OrderId == active?.OrderId || waiting.Any(p => p.OrderId == order.OrderId)) continue;
                var view = order;
                if (order.Status != OrderStatus.Paid)
                {
                    if (asked++ >= StrangersAsked) continue;
                    var reply = await orders.QueryOrderAsync(order.OrderId, cancel);
                    if (!reply.IsOk || reply.Value.Status != OrderStatus.Paid && reply.Value.Status != OrderStatus.Granted) continue;
                    view = reply.Value;
                }
                // Recorded from now on, so that the next call can report the grant.
                result.Add(Conclude(order.OrderId, PlatformReply<OrderView>.Ok(view), keepOpen: true));
            }
            return result;
        }

        async Task<PlatformReply<OrderView>> Create(PendingPurchase purchase, int attempts, CancellationToken cancel)
        {
            var wait = options.FirstRetryDelay;
            PlatformReply<OrderView> reply = null;
            for (int attempt = 0; attempt < Math.Max(1, attempts); attempt++)
            {
                if (attempt > 0 && !await Pause(wait, cancel)) return PlatformReply<OrderView>.Canceled(PlatformError.CallerCanceled);
                if (attempt > 0) wait = Next(wait);
                reply = await orders.CreateOrderAsync(purchase.IntentId, purchase.Sku, cancel);
                if (reply.IsOk || !Passing(reply.Error)) return reply;
            }
            return reply;
        }

        // Trouble that passes by itself: the same call with the same ids may be made again.
        static bool Passing(PlatformError error) =>
            error == PlatformError.Network || error == PlatformError.RateLimited || error == PlatformError.TimedOut;

        async Task<PurchaseOutcome> Settle(string intent, OrderView order, CancellationToken cancel)
        {
            if (OrderStatus.IsFinal(order.Status)) return Conclude(intent, PlatformReply<OrderView>.Ok(order), keepOpen: false);
            var wait = options.FirstRetryDelay;
            var last = order;
            var error = PlatformError.None;
            for (int attempt = 0; attempt < options.QueryAttempts; attempt++)
            {
                if (!await Pause(wait, cancel)) return new PurchaseOutcome(PurchaseState.Pending, intent, last, PlatformError.CallerCanceled);
                wait = Next(wait);
                var reply = await orders.QueryOrderAsync(order.OrderId, cancel);
                if (!reply.IsOk)
                {
                    error = reply.Error;
                    if (Passing(reply.Error)) continue;
                    return new PurchaseOutcome(PurchaseState.Pending, intent, last, reply.Error);
                }
                last = reply.Value;
                error = PlatformError.None;
                if (OrderStatus.IsFinal(last.Status)) return Conclude(intent, reply, keepOpen: false);
            }
            return new PurchaseOutcome(PurchaseState.Pending, intent, last, error);
        }

        PurchaseOutcome Conclude(string intent, PlatformReply<OrderView> reply, bool keepOpen)
        {
            if (!reply.IsOk) return new PurchaseOutcome(PurchaseState.Pending, intent, null, reply.Error);
            var order = reply.Value;
            if (!OrderStatus.IsFinal(order.Status))
            {
                if (keepOpen) Store(() => pending.Save(new PendingPurchase(intent, order.Sku ?? Lookup(intent), order.OrderId)));
                return new PurchaseOutcome(PurchaseState.Pending, intent, order, PlatformError.None);
            }
            Store(() => pending.Remove(intent));
            switch (order.Status)
            {
                case OrderStatus.Granted: return new PurchaseOutcome(PurchaseState.Granted, intent, order, PlatformError.None);
                case OrderStatus.Cancelled: return new PurchaseOutcome(PurchaseState.Canceled, intent, order, PlatformError.UserCanceled);
                case OrderStatus.Expired: return new PurchaseOutcome(PurchaseState.Failed, intent, order, PlatformError.TimedOut);
                default: return new PurchaseOutcome(PurchaseState.Failed, intent, order, PlatformError.ChannelError);
            }
        }

        string Lookup(string intent)
        {
            foreach (var p in pending.Load()) if (p.IntentId == intent) return p.Sku;
            return "unknown";
        }

        TimeSpan Next(TimeSpan wait)
        {
            var doubled = TimeSpan.FromTicks(Math.Min(wait.Ticks * 2, options.MaxRetryDelay.Ticks));
            return doubled < wait ? wait : doubled;
        }

        async Task<bool> Pause(TimeSpan wait, CancellationToken cancel)
        {
            if (cancel.IsCancellationRequested) return false;
            try
            {
                await calls.Delay(wait, cancel);
            }
            catch (OperationCanceledException)
            {
                return false;
            }
            return !cancel.IsCancellationRequested;
        }

        static bool Store(Action change)
        {
            try
            {
                change();
                return true;
            }
            catch (Exception)
            {
                return false;
            }
        }
    }
}
