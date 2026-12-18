using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;

namespace Grea.Game.Platform
{
    public enum PrivacyPolicy
    {
        // Ask for authorization first; go on once the player agrees.
        Prompt,
        // Answer PrivacyNotAuthorized without calling the channel.
        Fail,
    }

    // Wraps a platform so that the ports it declares in PrivacyRequired check privacy authorization before calling the
    // channel. A player who refuses is not asked again by the gate until the game asks through Privacy.RequestAsync.
    // A channel without privacy support (Unavailable) is not gated.
    public sealed class PrivacyGate : IPlatform
    {
        readonly IPlatform inner;
        readonly PrivacyPolicy policy;
        bool declined;

        public PrivacyGate(IPlatform inner, PrivacyPolicy policy = PrivacyPolicy.Prompt)
        {
            this.inner = inner ?? throw new ArgumentNullException(nameof(inner));
            this.policy = policy;
            Privacy = new GatePrivacy(this);
            Login = Gated(PlatformCapabilities.Login) ? new GateLogin(this) : inner.Login;
            Share = Gated(PlatformCapabilities.Share) ? new GateShare(this) : inner.Share;
            Subscriptions = Gated(PlatformCapabilities.Subscriptions) ? new GateSubscriptions(this) : inner.Subscriptions;
            Payment = Gated(PlatformCapabilities.Payment) ? new GatePayment(this) : inner.Payment;
            Ads = Gated(PlatformCapabilities.RewardedAd | PlatformCapabilities.InterstitialAd) ? new GateAds(this) : inner.Ads;
        }

        bool Gated(PlatformCapabilities port) => (inner.PrivacyRequired & port) != 0;

        public string Channel => inner.Channel;
        public PlatformCapabilities Capabilities => inner.Capabilities;
        public PlatformCapabilities PrivacyRequired => inner.PrivacyRequired;
        public IPlatformPrivacy Privacy { get; }
        public IPlatformLogin Login { get; }
        public IPlatformPayment Payment { get; }
        public IPlatformAds Ads { get; }
        public IPlatformShare Share { get; }
        public IPlatformSubscriptions Subscriptions { get; }

        // Null when the call may go on, otherwise the reply to give instead.
        async Task<PlatformReply<T>> Check<T>(CancellationToken cancel)
        {
            var state = await inner.Privacy.GetStateAsync(cancel);
            if (state.Status == PlatformStatus.Unavailable) return null;
            if (!state.IsOk) return state.As<T>();
            if (state.Value != PrivacyState.NotAuthorized) return null;
            if (policy == PrivacyPolicy.Fail || declined) return PlatformReply<T>.Failed(PlatformError.PrivacyNotAuthorized);
            var asked = await inner.Privacy.RequestAsync(cancel);
            if (asked.IsOk && asked.Value != PrivacyState.NotAuthorized) return null;
            if (asked.IsOk || asked.Error == PlatformError.UserCanceled)
            {
                declined = true;
                return PlatformReply<T>.Failed(PlatformError.PrivacyNotAuthorized);
            }
            return asked.As<T>();
        }

        sealed class GatePrivacy : IPlatformPrivacy
        {
            readonly PrivacyGate gate;
            public GatePrivacy(PrivacyGate gate) { this.gate = gate; }
            public Task<PlatformReply<PrivacyState>> GetStateAsync(CancellationToken cancel = default) => gate.inner.Privacy.GetStateAsync(cancel);
            public async Task<PlatformReply<PrivacyState>> RequestAsync(CancellationToken cancel = default)
            {
                var reply = await gate.inner.Privacy.RequestAsync(cancel);
                if (reply.IsOk && reply.Value != PrivacyState.NotAuthorized) gate.declined = false;
                return reply;
            }
        }

        sealed class GateLogin : IPlatformLogin
        {
            readonly PrivacyGate gate;
            public GateLogin(PrivacyGate gate) { this.gate = gate; }
            public async Task<PlatformReply<LoginCredential>> LoginAsync(PlatformCallOptions options = null, CancellationToken cancel = default) =>
                await gate.Check<LoginCredential>(cancel) ?? await gate.inner.Login.LoginAsync(options, cancel);
        }

        sealed class GatePayment : IPlatformPayment
        {
            readonly PrivacyGate gate;
            public GatePayment(PrivacyGate gate) { this.gate = gate; }
            public async Task<PlatformReply<PaymentReceipt>> PayAsync(PaymentRequest request, PlatformCallOptions options = null, CancellationToken cancel = default) =>
                await gate.Check<PaymentReceipt>(cancel) ?? await gate.inner.Payment.PayAsync(request, options, cancel);
        }

        sealed class GateAds : IPlatformAds
        {
            readonly PrivacyGate gate;
            public GateAds(PrivacyGate gate) { this.gate = gate; }
            public async Task<PlatformReply<bool>> PreloadAsync(AdRequest request, CancellationToken cancel = default) =>
                await gate.Check<bool>(cancel) ?? await gate.inner.Ads.PreloadAsync(request, cancel);
            public async Task<PlatformReply<AdResult>> ShowAsync(AdRequest request, PlatformCallOptions options = null, CancellationToken cancel = default) =>
                await gate.Check<AdResult>(cancel) ?? await gate.inner.Ads.ShowAsync(request, options, cancel);
        }

        sealed class GateShare : IPlatformShare
        {
            readonly PrivacyGate gate;
            public GateShare(PrivacyGate gate) { this.gate = gate; }
            public async Task<PlatformReply<ShareResult>> ShareAsync(ShareContent content, CancellationToken cancel = default) =>
                await gate.Check<ShareResult>(cancel) ?? await gate.inner.Share.ShareAsync(content, cancel);
            public void SetMenuShare(Func<ShareContent> content) => gate.inner.Share.SetMenuShare(content);
            public IReadOnlyDictionary<string, string> LaunchQuery => gate.inner.Share.LaunchQuery;
        }

        sealed class GateSubscriptions : IPlatformSubscriptions
        {
            readonly PrivacyGate gate;
            public GateSubscriptions(PrivacyGate gate) { this.gate = gate; }
            public async Task<PlatformReply<IReadOnlyDictionary<string, SubscriptionDecision>>> RequestAsync(IReadOnlyList<string> topics, CancellationToken cancel = default) =>
                await gate.Check<IReadOnlyDictionary<string, SubscriptionDecision>>(cancel) ?? await gate.inner.Subscriptions.RequestAsync(topics, cancel);
        }
    }
}
