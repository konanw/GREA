using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Grea.Game.Platform;

namespace Ferry.Services
{
    public enum TestAnswer { Pay, PayTwice, PayThenOffline, Cancel, Silence, Watch, CloseEarly, NoAd }

    // A channel for trying purchases and advertisements without one: it asks the person at the screen what should happen. Only the Editor and test builds have
    // it. An automatic test that scripts the simulated platform (the "platform" section of a scenario) is not asked.
    public sealed class TestChannel : IPlatform, IPlatformPayment, IPlatformAds
    {
        static readonly TimeSpan Silent = TimeSpan.FromSeconds(2), Offline = TimeSpan.FromSeconds(8);
        readonly SimulatedPlatform inner; readonly IPlatform gated;

        // what: "payment" or "ad"; about: the product or the place of the advertisement.
        public Func<string, string, IReadOnlyList<TestAnswer>, Task<TestAnswer>> Ask;

        public TestChannel(SimulatedPlatform inner, IPlatform gated) { this.inner = inner; this.gated = gated; }

        public string Channel => "test";
        public PlatformCapabilities Capabilities => gated.Capabilities;
        public PlatformCapabilities PrivacyRequired => gated.PrivacyRequired;
        public IPlatformPrivacy Privacy => gated.Privacy;
        public IPlatformLogin Login => gated.Login;
        public IPlatformPayment Payment => this;
        public IPlatformAds Ads => this;
        public IPlatformShare Share => gated.Share;
        public IPlatformSubscriptions Subscriptions => gated.Subscriptions;

        static readonly TestAnswer[] Payments = { TestAnswer.Pay, TestAnswer.PayTwice, TestAnswer.PayThenOffline, TestAnswer.Cancel, TestAnswer.Silence };
        static readonly TestAnswer[] Views = { TestAnswer.Watch, TestAnswer.CloseEarly, TestAnswer.NoAd, TestAnswer.Silence };

        async Task<TestAnswer?> Answer(string operation, string what, string about, TestAnswer[] answers)
        {
            if (Ask == null || !inner.Online || inner.Remaining(operation) > 0) return null;
            var answer = await Ask(what, about, answers);
            if (answer == TestAnswer.Silence) await Task.Delay(Silent);
            inner.Script(operation, answer switch
            {
                TestAnswer.Pay or TestAnswer.PayTwice or TestAnswer.Watch => SimulatedOutcome.Ok(),
                TestAnswer.PayThenOffline => SimulatedOutcome.Ok().ThenNetwork(false),
                TestAnswer.Cancel or TestAnswer.CloseEarly => SimulatedOutcome.Canceled(),
                TestAnswer.NoAd => SimulatedOutcome.Of(PlatformStatus.Unavailable, PlatformError.NoFill),
                _ => SimulatedOutcome.TimeOut(),
            });
            return answer;
        }

        public async Task<PlatformReply<PaymentReceipt>> PayAsync(PaymentRequest request, PlatformCallOptions options = null, CancellationToken cancel = default)
        {
            var answer = await Answer("payment.pay", "payment", request.Sku, Payments);
            var reply = await inner.PayAsync(request, options, cancel);
            if (answer == TestAnswer.PayTwice) { inner.Script("payment.pay", SimulatedOutcome.Ok()); await inner.PayAsync(request, options, cancel); }
            if (answer == TestAnswer.PayThenOffline) Reconnect();
            return reply;
        }

        async void Reconnect() { await Task.Delay(Offline); inner.Online = true; }

        public Task<PlatformReply<bool>> PreloadAsync(AdRequest request, CancellationToken cancel = default) => inner.PreloadAsync(request, cancel);

        public async Task<PlatformReply<AdResult>> ShowAsync(AdRequest request, PlatformCallOptions options = null, CancellationToken cancel = default)
        {
            await Answer("ads.show", "ad", request.Placement, Views);
            return await inner.ShowAsync(request, options, cancel);
        }
    }
}
