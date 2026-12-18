using System;
using System.Threading.Tasks;
using Grea.Game.Contracts;

namespace Grea.Game.Platform
{
    // The old ports (IAccount, IPayment, IAds, IShare, INotifications) over IPlatform, for code that still calls them.
    // It only translates; what the new interface does not have (logout, binding, a user centre, native ads, local
    // notifications) is Unavailable. A payment goes through the PurchaseFlow, so it counts only once the server granted
    // it: a purchase still waiting for the server is a failure with the error "pending", and Supplement asks again.
    [Obsolete("For code still on the old platform ports; call Grea.Game.Platform.IPlatform and PurchaseFlow.")]
    public sealed class PlatformPortAdapter : IAccount, IPayment, IAds, IShare, INotifications
    {
        readonly IPlatform platform;
        readonly PurchaseFlow purchases;

        public PlatformPortAdapter(IPlatform platform, PurchaseFlow purchases = null)
        {
            this.platform = platform ?? throw new ArgumentNullException(nameof(platform));
            this.purchases = purchases;
        }

        // Data: the LoginCredential for the server.
        public async Task<PlatformResult> Login(object options) => Result(await platform.Login.LoginAsync());
        public Task<PlatformResult> Logout() => Missing();
        public Task<PlatformResult> Bind(string platform) => Missing();
        public Task<PlatformResult> OpenUserCenter() => Missing();

        // Data: the PurchaseOutcome.
        public async Task<PlatformResult> Pay(string product, object options)
        {
            if (purchases == null) return PlatformResult.Unavailable("no PurchaseFlow");
            var outcome = await purchases.BuyAsync(product);
            switch (outcome.State)
            {
                case PurchaseState.Granted: return PlatformResult.Success(outcome);
                case PurchaseState.Canceled: return PlatformResult.Canceled();
                case PurchaseState.Pending: return PlatformResult.Failure("pending");
                default:
                    return outcome.Error == PlatformError.NotSupported ? PlatformResult.Unavailable(outcome.Error.ToString())
                        : PlatformResult.Failure(outcome.Error.ToString());
            }
        }

        // Data: the list of PurchaseOutcome.
        public async Task<PlatformResult> Supplement() =>
            purchases == null ? PlatformResult.Unavailable("no PurchaseFlow") : PlatformResult.Success(await purchases.ResumeAsync());

        public async Task<PlatformResult> Show(AdKind kind, string placement)
        {
            if (kind == AdKind.Native) return await Missing();
            var format = kind == AdKind.RewardedVideo ? AdFormat.Rewarded : AdFormat.Interstitial;
            return Result(await platform.Ads.ShowAsync(new AdRequest(format, placement)));
        }

        // Content: a ShareContent, or the title as a string.
        public async Task<PlatformResult> Share(object content)
        {
            var converted = Content(content);
            return converted == null ? PlatformResult.Failure("Share a ShareContent or a title") : Result(await platform.Share.ShareAsync(converted));
        }

        public void OnShareRequested(Func<object> content) =>
            platform.Share.SetMenuShare(content == null ? (Func<ShareContent>)null : () => Content(content()));

        static ShareContent Content(object value) => value as ShareContent ?? (value is string title ? new ShareContent(title) : null);

        public Task<PlatformResult> Schedule(string id, object content, TimeSpan delay) => Missing();
        public Task<PlatformResult> Cancel(string id) => Missing();

        public async Task<PlatformResult> RequestSubscription(string topic)
        {
            var reply = await platform.Subscriptions.RequestAsync(new[] { topic });
            if (!reply.IsOk) return Result(reply);
            var decision = reply.Value.TryGetValue(topic, out var found) ? found : SubscriptionDecision.Filtered;
            return decision == SubscriptionDecision.Accepted ? PlatformResult.Success(decision)
                : decision == SubscriptionDecision.Rejected ? PlatformResult.Canceled() : PlatformResult.Failure(decision.ToString());
        }

        public Task<bool> HasPermission() => Task.FromResult(false);

        static Task<PlatformResult> Missing() => Task.FromResult(PlatformResult.Unavailable("not in IPlatform"));

        static PlatformResult Result<T>(PlatformReply<T> reply)
        {
            switch (reply.Status)
            {
                case PlatformStatus.Ok: return PlatformResult.Success(reply.Value);
                case PlatformStatus.Canceled: return PlatformResult.Canceled();
                case PlatformStatus.Unavailable: return PlatformResult.Unavailable(reply.Error.ToString());
                default: return PlatformResult.Failure(reply.Error.ToString());
            }
        }
    }
}
