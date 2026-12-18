using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Grea.Foundation.Contracts;
using Grea.Game.Contracts;
using Grea.Game.Platform;
using NUnit.Framework;

namespace Grea.Game.Tests
{
    // Platform adapter: interface, simulated channel and purchase flow. Delays complete at once, so scripted time
    // limits and retries run without waiting.
    public sealed class PlatformAdapterTests
    {
        static readonly PlatformCalls Instant = new PlatformCalls((time, cancel) => Task.CompletedTask);

        static (SimulatedPlatform, SimulatedOrderBackend, MemoryPendingOrderStore, PurchaseFlow) Shop()
        {
            var platform = new SimulatedPlatform(Instant);
            var orders = new SimulatedOrderBackend(platform);
            var pending = new MemoryPendingOrderStore();
            int intent = 0;
            var flow = new PurchaseFlow(platform, orders, pending, Instant, new PurchaseFlowOptions { QueryAttempts = 3 },
                                        () => "intent" + (++intent));
            return (platform, orders, pending, flow);
        }

        static string[] Operations(SimulatedPlatform platform) => platform.Calls.Select(c => c.ToString()).ToArray();

        [Test]
        public async Task Without_a_script_nothing_is_granted()
        {
            var platform = new SimulatedPlatform(Instant);
            var paid = await platform.Payment.PayAsync(new PaymentRequest("o1", "gem_60", 600, "XTS"));
            Assert.AreEqual(PlatformStatus.Unavailable, paid.Status);
            Assert.AreEqual(PlatformError.NotSupported, paid.Error);
            Assert.AreEqual(PlatformStatus.Unavailable, (await platform.Ads.ShowAsync(new AdRequest(AdFormat.Rewarded, "energy"))).Status);
            Assert.AreEqual(PlatformStatus.Unavailable, (await platform.Subscriptions.RequestAsync(new[] { "daily" })).Status);
            var login = await platform.Login.LoginAsync();
            Assert.IsTrue(login.IsOk);
            Assert.AreEqual("devtoken", login.Value.Provider);
            var share = await platform.Share.ShareAsync(new ShareContent("come"));
            Assert.IsTrue(share.IsOk);
            Assert.IsFalse(share.Value.Confirmed, "a share is never confirmed, so it never earns a reward");
            CollectionAssert.AreEqual(new[] { "payment.pay Unavailable/NotSupported", "ads.show Unavailable/NotSupported",
                                              "subscriptions.request Unavailable/NotSupported", "login.login Ok", "share.share Ok" },
                                      Operations(platform));
        }

        [Test]
        public async Task Scripted_outcomes_come_in_order_then_the_default_returns()
        {
            var platform = new SimulatedPlatform(Instant);
            platform.Script("ads.show", SimulatedOutcome.Canceled(), SimulatedOutcome.Ok());
            var ad = new AdRequest(AdFormat.Rewarded, "energy");
            var closed = await platform.Ads.ShowAsync(ad);
            Assert.AreEqual(PlatformStatus.Canceled, closed.Status);
            Assert.AreEqual(PlatformError.UserCanceled, closed.Error);
            var watched = await platform.Ads.ShowAsync(ad);
            Assert.IsTrue(watched.IsOk && watched.Value.Completed);
            Assert.AreEqual(PlatformStatus.Unavailable, (await platform.Ads.ShowAsync(ad)).Status);
            Assert.AreEqual("energy", platform.Calls[0].Subject);
        }

        [Test]
        public async Task Offline_operations_fail_with_network_and_keep_their_script()
        {
            var platform = new SimulatedPlatform(Instant) { Online = false };
            platform.Script("ads.show", SimulatedOutcome.Ok());
            var ad = new AdRequest(AdFormat.Interstitial, "level_end");
            Assert.AreEqual(PlatformError.Network, (await platform.Ads.ShowAsync(ad)).Error);
            Assert.AreEqual(PlatformError.Network, (await platform.Login.LoginAsync()).Error);
            // Share and privacy do not need the network.
            Assert.IsTrue((await platform.Share.ShareAsync(new ShareContent("x"))).IsOk);
            Assert.AreEqual(1, platform.Remaining("ads.show"));
            platform.Online = true;
            Assert.IsTrue((await platform.Ads.ShowAsync(ad)).IsOk);
        }

        [Test]
        public async Task Time_limits_and_caller_cancellation_end_the_wait_and_an_abandoned_payment_is_unknown()
        {
            var platform = new SimulatedPlatform(Instant);
            platform.Script("login.login", SimulatedOutcome.Hanging());
            var login = await platform.Login.LoginAsync(new PlatformCallOptions(TimeSpan.FromSeconds(1)));
            Assert.AreEqual(PlatformStatus.Failed, login.Status);
            Assert.AreEqual(PlatformError.TimedOut, login.Error);

            platform.Script("payment.pay", SimulatedOutcome.Hanging());
            var request = new PaymentRequest("o1", "gem_60", 600, "XTS");
            var paid = await platform.Payment.PayAsync(request, new PlatformCallOptions(TimeSpan.FromSeconds(1)));
            Assert.AreEqual(PlatformStatus.Unknown, paid.Status, "the player may have paid; only the server can tell");
            Assert.AreEqual(PlatformError.TimedOut, paid.Error);

            platform.Script("payment.pay", SimulatedOutcome.Hanging());
            using (var cancel = new CancellationTokenSource())
            {
                var waiting = platform.Payment.PayAsync(request, null, cancel.Token);
                Assert.IsFalse(waiting.IsCompleted);
                // A second payment while one runs is refused, not queued.
                Assert.AreEqual(PlatformError.Busy, (await platform.Payment.PayAsync(request)).Error);
                cancel.Cancel();
                var abandoned = await waiting;
                Assert.AreEqual(PlatformStatus.Unknown, abandoned.Status);
                Assert.AreEqual(PlatformError.CallerCanceled, abandoned.Error);
            }
            // The abandoned payment no longer holds the port.
            platform.Script("payment.pay", SimulatedOutcome.Canceled());
            Assert.AreEqual(PlatformStatus.Canceled, (await platform.Payment.PayAsync(request)).Status);

            platform.Script("ads.show", SimulatedOutcome.Hanging());
            using (var cancel = new CancellationTokenSource())
            {
                var waiting = platform.Ads.ShowAsync(new AdRequest(AdFormat.Rewarded, "energy"), new PlatformCallOptions(TimeSpan.Zero), cancel.Token);
                cancel.Cancel();
                var ad = await waiting;
                Assert.AreEqual(PlatformStatus.Canceled, ad.Status);
                Assert.AreEqual(PlatformError.CallerCanceled, ad.Error);
            }
        }

        [Test]
        public async Task The_privacy_gate_asks_once_and_never_calls_the_channel_unauthorized()
        {
            var platform = new SimulatedPlatform(Instant) { PrivacyState = PrivacyState.NotAuthorized };
            var gate = new PrivacyGate(platform);
            var refused = await gate.Login.LoginAsync();
            Assert.AreEqual(PlatformError.PrivacyNotAuthorized, refused.Error);
            // Refused once: the gate does not ask again by itself.
            Assert.AreEqual(PlatformError.PrivacyNotAuthorized, (await gate.Share.ShareAsync(new ShareContent("x"))).Error);
            Assert.IsFalse(platform.Calls.Any(c => c.Operation == "login.login" || c.Operation == "share.share"));
            Assert.AreEqual(1, platform.Calls.Count(c => c.Operation == "privacy.request"));
            // Ads are not gated on this channel.
            platform.Script("ads.show", SimulatedOutcome.Ok());
            Assert.IsTrue((await gate.Ads.ShowAsync(new AdRequest(AdFormat.Rewarded, "energy"))).IsOk);

            // The game offers the authorization again and the player agrees.
            platform.Script("privacy.request", SimulatedOutcome.Ok());
            Assert.AreEqual(PrivacyState.Authorized, (await gate.Privacy.RequestAsync()).Value);
            Assert.IsTrue((await gate.Login.LoginAsync()).IsOk);

            var strict = new SimulatedPlatform(Instant) { PrivacyState = PrivacyState.NotAuthorized };
            Assert.AreEqual(PlatformError.PrivacyNotAuthorized, (await new PrivacyGate(strict, PrivacyPolicy.Fail).Login.LoginAsync()).Error);
            Assert.IsFalse(strict.Calls.Any(c => c.Operation == "privacy.request"));

            var prompt = new SimulatedPlatform(Instant) { PrivacyState = PrivacyState.NotAuthorized };
            prompt.Script("privacy.request", SimulatedOutcome.Ok());
            Assert.IsTrue((await new PrivacyGate(prompt).Login.LoginAsync()).IsOk);
        }

        [Test]
        public async Task A_paid_purchase_is_granted_by_the_server_and_leaves_nothing_pending()
        {
            var (platform, orders, pending, flow) = Shop();
            orders.SetPrice("gem_60", 600, "XTS");
            platform.Script("payment.pay", SimulatedOutcome.Ok());
            var bought = await flow.BuyAsync("gem_60");
            Assert.AreEqual(PurchaseState.Granted, bought.State);
            Assert.AreEqual(600, bought.Order.AmountMinor);
            Assert.AreEqual(0, pending.Load().Count);
            CollectionAssert.AreEqual(new[] { "orders.create Ok", "payment.pay Ok", "orders.query Ok" }, Operations(platform));
        }

        [Test]
        public async Task Canceling_the_payment_grants_nothing_and_forgets_the_purchase()
        {
            var (platform, orders, pending, flow) = Shop();
            platform.Script("payment.pay", SimulatedOutcome.Canceled());
            var canceled = await flow.BuyAsync("gem_60");
            Assert.AreEqual(PurchaseState.Canceled, canceled.State);
            Assert.AreEqual(PlatformError.UserCanceled, canceled.Error);
            Assert.AreEqual(OrderStatus.Pending, orders.StatusOf(canceled.Order.OrderId), "the server expires it; the client does not decide");
            Assert.AreEqual(0, pending.Load().Count);
            Assert.IsFalse(platform.Calls.Any(c => c.Operation == "orders.query"));

            // Buying again is a new intent and a new order.
            platform.Script("payment.pay", SimulatedOutcome.Ok());
            var again = await flow.BuyAsync("gem_60");
            Assert.AreEqual(PurchaseState.Granted, again.State);
            Assert.AreNotEqual(canceled.Order.OrderId, again.Order.OrderId);
        }

        [Test]
        public async Task A_lost_order_reply_is_retried_with_the_same_intent_and_makes_one_order()
        {
            var (platform, orders, pending, flow) = Shop();
            platform.Script("orders.create", SimulatedOutcome.ReplyLost(), SimulatedOutcome.Offline());
            platform.Script("payment.pay", SimulatedOutcome.Ok());
            var bought = await flow.BuyAsync("gem_60");
            Assert.AreEqual(PurchaseState.Granted, bought.State);
            Assert.AreEqual(1, orders.Orders.Count);
            CollectionAssert.AreEqual(new[] { "orders.create Failed/Network", "orders.create Failed/Network", "orders.create Ok", "payment.pay Ok", "orders.query Ok" },
                                      Operations(platform));
        }

        [Test]
        public async Task A_network_cut_after_paying_leaves_the_purchase_pending_until_resume_finds_it_granted()
        {
            var (platform, orders, pending, flow) = Shop();
            orders.GrantOnPayment = false;
            platform.Script("payment.pay", SimulatedOutcome.Ok());
            platform.Script("orders.query", SimulatedOutcome.Offline(), SimulatedOutcome.Offline(), SimulatedOutcome.Offline());
            var bought = await flow.BuyAsync("gem_60");
            Assert.AreEqual(PurchaseState.Pending, bought.State);
            Assert.AreEqual(PlatformError.Network, bought.Error);
            var waiting = pending.Load().Single();
            Assert.AreEqual(bought.Order.OrderId, waiting.OrderId);

            // Next start: still not settled, so it stays.
            var first = await flow.ResumeAsync();
            Assert.AreEqual(PurchaseState.Pending, first.Single().State);
            Assert.AreEqual(1, pending.Load().Count);

            // The server's reconciliation settles it; the following resume reports the grant and forgets it.
            orders.Settle(bought.Order.OrderId, OrderStatus.Granted);
            var second = await flow.ResumeAsync();
            Assert.AreEqual(PurchaseState.Granted, second.Single().State);
            Assert.AreEqual(0, pending.Load().Count);
        }

        [Test]
        public async Task An_order_never_created_is_found_again_on_resume_without_paying_twice()
        {
            var (platform, orders, pending, flow) = Shop();
            platform.Script("orders.create", SimulatedOutcome.ReplyLost(), SimulatedOutcome.Offline(), SimulatedOutcome.Offline());
            var bought = await flow.BuyAsync("gem_60");
            Assert.AreEqual(PurchaseState.Pending, bought.State);
            Assert.IsNull(pending.Load().Single().OrderId);
            var resumed = await flow.ResumeAsync();
            Assert.AreEqual(PurchaseState.Pending, resumed.Single().State);
            Assert.AreEqual(1, orders.Orders.Count, "the same intent found the order the lost reply made");
            Assert.AreEqual(orders.Orders[0].OrderId, pending.Load().Single().OrderId);
            Assert.IsFalse(platform.Calls.Any(c => c.Operation == "payment.pay"));
            // Never paid: the server expires it and the next resume forgets it.
            orders.Settle(orders.Orders[0].OrderId, OrderStatus.Expired);
            Assert.AreEqual(PurchaseState.Failed, (await flow.ResumeAsync()).Single().State);
            Assert.AreEqual(0, pending.Load().Count);
        }

        [Test]
        public async Task An_unknown_payment_result_is_settled_by_the_server_alone()
        {
            var (platform, orders, pending, flow) = Shop();
            platform.Script("payment.pay", SimulatedOutcome.Unknown());
            platform.Script("orders.query", SimulatedOutcome.Order(OrderStatus.Pending), SimulatedOutcome.Order(OrderStatus.Granted));
            var bought = await flow.BuyAsync("gem_60");
            Assert.AreEqual(PurchaseState.Granted, bought.State);

            platform.Script("payment.pay", SimulatedOutcome.Unknown());
            platform.Script("orders.query", SimulatedOutcome.Order(OrderStatus.Rejected));
            Assert.AreEqual(PurchaseState.Failed, (await flow.BuyAsync("gem_60")).State);
            Assert.AreEqual(0, pending.Load().Count);
        }

        [Test]
        public async Task A_refused_order_or_payment_fails_without_waiting()
        {
            var (platform, orders, pending, flow) = Shop();
            platform.Script("orders.create", SimulatedOutcome.Failed(PlatformError.InvalidArgument));
            var refused = await flow.BuyAsync("gem_60");
            Assert.AreEqual(PurchaseState.Failed, refused.State);
            Assert.AreEqual(PlatformError.InvalidArgument, refused.Error);
            // No script: the channel cannot pay.
            var unavailable = await flow.BuyAsync("gem_60");
            Assert.AreEqual(PurchaseState.Failed, unavailable.State);
            Assert.AreEqual(PlatformError.NotSupported, unavailable.Error);
            Assert.AreEqual(0, pending.Load().Count);
        }

        [Test]
        public void Pending_purchases_survive_in_the_key_value_save()
        {
            var save = new MemorySave();
            var store = new KeyValuePendingOrderStore(new KeyValueStore(save));
            store.Save(new PendingPurchase("intent1", "gem_60"));
            store.Save(new PendingPurchase("intent2", "gem_300", "order2"));
            store.Save(new PendingPurchase("intent1", "gem_60", "order1"));
            var reopened = new KeyValuePendingOrderStore(new KeyValueStore(save)).Load();
            CollectionAssert.AreEqual(new[] { "intent2:order2", "intent1:order1" }, reopened.Select(p => p.IntentId + ":" + p.OrderId).ToArray());
            store.Remove("intent2");
            store.Remove("intent1");
            Assert.AreEqual(0, new KeyValuePendingOrderStore(new KeyValueStore(save)).Load().Count);
            Assert.Throws<ArgumentException>(() => new PendingPurchase("bad\tintent", "gem_60"));
        }

        sealed class MemorySave : ISaveStore
        {
            string value;
            public string Read() => value;
            public void Write(string text) => value = text;
        }

        [Test]
        public async Task A_qa_scenario_script_drives_the_simulation()
        {
            const string json = @"{""privacy"": ""notAuthorized"", ""network"": ""online"", ""results"": {
                ""privacy.request"": ""ok"",
                ""payment.pay"": [""canceled"", {""status"": ""ok""}],
                ""ads.show"": [{""status"": ""failed"", ""error"": ""noFill"", ""channelCode"": ""1004""}],
                ""orders.create"": [""lostReply""],
                ""orders.query"": [""granted""]}}";
            var (platform, orders, pending, flow) = Shop();
            platform.Apply(PlatformScript.FromJson(json));
            Assert.AreEqual(PrivacyState.NotAuthorized, platform.PrivacyState);
            var noFill = await platform.Ads.ShowAsync(new AdRequest(AdFormat.Rewarded, "energy"));
            Assert.AreEqual(PlatformError.NoFill, noFill.Error);
            Assert.AreEqual("1004", noFill.ChannelCode);
            Assert.AreEqual(PurchaseState.Canceled, (await flow.BuyAsync("gem_60")).State);
            Assert.AreEqual(PurchaseState.Granted, (await flow.BuyAsync("gem_60")).State);
            Assert.IsTrue((await new PrivacyGate(platform).Login.LoginAsync()).IsOk);

            Assert.Throws<FormatException>(() => PlatformScript.FromJson(@"{""results"": {""payment.refund"": [""ok""]}}"));
            Assert.Throws<FormatException>(() => PlatformScript.FromJson(@"{""results"": {""payment.pay"": [""maybe""]}}"));
            Assert.Throws<FormatException>(() => PlatformScript.FromJson(@"{""network"": ""flaky""}"));
            Assert.Throws<FormatException>(() => PlatformScript.FromJson(@"{""results"": {""ads.show"": [{""status"": ""ok"", ""reward"": 1}]}}"));
            Assert.Throws<FormatException>(() => PlatformScript.FromJson(@"{""results"": {""ads.show"": [{""status"": ""failed"", ""error"": ""7""}]}}"));
        }

        [Test]
        public async Task A_second_purchase_while_one_runs_is_busy()
        {
            var (platform, orders, pending, flow) = Shop();
            platform.Script("payment.pay", SimulatedOutcome.Hanging());
            using (var cancel = new CancellationTokenSource())
            {
                var first = flow.BuyAsync("gem_60", cancel.Token);
                var second = await flow.BuyAsync("gem_60");
                Assert.AreEqual(PlatformError.Busy, second.Error);
                cancel.Cancel();
                var abandoned = await first;
                Assert.AreEqual(PurchaseState.Pending, abandoned.State, "an abandoned payment may still be paid");
                Assert.AreEqual(1, pending.Load().Count);
            }
        }

        [Test]
        public void Replies_keep_their_rules()
        {
            Assert.Throws<ArgumentException>(() => PlatformReply<int>.Of(PlatformStatus.Ok, PlatformError.None));
            Assert.Throws<ArgumentException>(() => PlatformReply<int>.Of(PlatformStatus.Failed, PlatformError.None));
            Assert.Throws<InvalidOperationException>(() => PlatformReply<int>.Ok(1).As<string>());
            var failed = PlatformReply<int>.Failed(PlatformError.ChannelError, "-2").As<string>();
            Assert.AreEqual(PlatformStatus.Failed, failed.Status);
            Assert.AreEqual("-2", failed.ChannelCode);
            Assert.Throws<ArgumentException>(() => new SimulatedPlatform().Script("payment.refund", SimulatedOutcome.Ok()));
        }
    }
}
