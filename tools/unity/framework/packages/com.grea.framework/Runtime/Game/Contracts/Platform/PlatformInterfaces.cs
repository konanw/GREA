using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;

namespace Grea.Game.Platform
{
    [Flags]
    public enum PlatformCapabilities
    {
        None = 0,
        Privacy = 1,
        Login = 2,
        Payment = 4,
        RewardedAd = 8,
        InterstitialAd = 16,
        Share = 32,
        Subscriptions = 64,
    }

    public enum PrivacyState { NotRequired, Authorized, NotAuthorized }

    // A one-time credential for the server's SignIn: the provider type the server registered and an opaque value
    // (a login code). The client never reads it.
    public sealed class LoginCredential
    {
        public LoginCredential(string provider, string credential, string account = null)
        {
            if (string.IsNullOrEmpty(provider)) throw new ArgumentException("Name the server's identity provider", nameof(provider));
            if (string.IsNullOrEmpty(credential)) throw new ArgumentException("A credential is required", nameof(credential));
            Provider = provider;
            Credential = credential;
            Account = account;
        }

        public string Provider { get; }
        public string Credential { get; }
        public string Account { get; }
    }

    // What to pay, taken from the server's order; ClientPayload is the order's provider payload as the server gave it.
    public sealed class PaymentRequest
    {
        public PaymentRequest(string orderId, string sku, long amountMinor, string currency, string clientPayload = null)
        {
            if (string.IsNullOrEmpty(orderId)) throw new ArgumentException("A payment belongs to a server order", nameof(orderId));
            if (string.IsNullOrEmpty(sku)) throw new ArgumentException("Name the product", nameof(sku));
            OrderId = orderId;
            Sku = sku;
            AmountMinor = amountMinor;
            Currency = currency;
            ClientPayload = clientPayload;
        }

        public string OrderId { get; }
        public string Sku { get; }
        public long AmountMinor { get; }
        public string Currency { get; }
        public string ClientPayload { get; }
    }

    // The channel says it took the payment. That is not a grant: only the server's order decides.
    public sealed class PaymentReceipt
    {
        public PaymentReceipt(string orderId, string channelTransactionId)
        {
            OrderId = orderId;
            ChannelTransactionId = channelTransactionId;
        }

        public string OrderId { get; }
        public string ChannelTransactionId { get; }
    }

    public enum AdFormat { Rewarded, Interstitial }

    // Placement is the project's own name for where the ad shows; the channel implementation maps it to its unit id.
    public sealed class AdRequest
    {
        public AdRequest(AdFormat format, string placement)
        {
            if (string.IsNullOrEmpty(placement)) throw new ArgumentException("Name the placement", nameof(placement));
            Format = format;
            Placement = placement;
        }

        public AdFormat Format { get; }
        public string Placement { get; }
    }

    // Completed: watched to the end (a rewarded ad earns its reward). An ad closed early is Canceled/UserCanceled.
    public sealed class AdResult
    {
        public AdResult(bool completed) { Completed = completed; }
        public bool Completed { get; }
    }

    public sealed class ShareContent
    {
        public ShareContent(string title, string imageUrl = null, string query = null)
        {
            Title = title;
            ImageUrl = imageUrl;
            Query = query;
        }

        public string Title { get; }
        public string ImageUrl { get; }
        // Carried to the player who opens the share, as the launch query.
        public string Query { get; }
    }

    // Confirmed: the channel reported that the share went out. Channels that never report it answer Ok with
    // Confirmed false, so a share is never grounds for a reward.
    public sealed class ShareResult
    {
        public ShareResult(bool confirmed) { Confirmed = confirmed; }
        public bool Confirmed { get; }
    }

    public enum SubscriptionDecision { Accepted, Rejected, Banned, Filtered }

    public interface IPlatformPrivacy
    {
        Task<PlatformReply<PrivacyState>> GetStateAsync(CancellationToken cancel = default);
        // Shows the channel's privacy authorization. Refused: Canceled/UserCanceled.
        Task<PlatformReply<PrivacyState>> RequestAsync(CancellationToken cancel = default);
    }

    public interface IPlatformLogin
    {
        Task<PlatformReply<LoginCredential>> LoginAsync(PlatformCallOptions options = null, CancellationToken cancel = default);
    }

    public interface IPlatformPayment
    {
        // A wait that ends before the channel answers (time limit, cancellation) answers Unknown: ask the server.
        Task<PlatformReply<PaymentReceipt>> PayAsync(PaymentRequest request, PlatformCallOptions options = null, CancellationToken cancel = default);
    }

    public interface IPlatformAds
    {
        // Value: whether an ad is ready to show.
        Task<PlatformReply<bool>> PreloadAsync(AdRequest request, CancellationToken cancel = default);
        Task<PlatformReply<AdResult>> ShowAsync(AdRequest request, PlatformCallOptions options = null, CancellationToken cancel = default);
    }

    public interface IPlatformShare
    {
        Task<PlatformReply<ShareResult>> ShareAsync(ShareContent content, CancellationToken cancel = default);
        // What to share when the player shares from the channel's own menu; null stops offering it.
        void SetMenuShare(Func<ShareContent> content);
        // The query the game was opened with (an invitation), empty when none.
        IReadOnlyDictionary<string, string> LaunchQuery { get; }
    }

    public interface IPlatformSubscriptions
    {
        // Topics are the project's own names; the channel implementation maps them to its templates.
        Task<PlatformReply<IReadOnlyDictionary<string, SubscriptionDecision>>> RequestAsync(IReadOnlyList<string> topics, CancellationToken cancel = default);
    }

    // One channel's capabilities. Every port is present: a capability the channel lacks answers
    // Unavailable/NotSupported, so game code never checks for null. Game code depends on this interface only; the
    // composition root picks the implementation.
    public interface IPlatform
    {
        // "simulated", or the channel's name; for logs and to tell the server which provider to use.
        string Channel { get; }
        PlatformCapabilities Capabilities { get; }
        // Ports the channel requires privacy authorization for (PrivacyGate reads it).
        PlatformCapabilities PrivacyRequired { get; }
        IPlatformPrivacy Privacy { get; }
        IPlatformLogin Login { get; }
        IPlatformPayment Payment { get; }
        IPlatformAds Ads { get; }
        IPlatformShare Share { get; }
        IPlatformSubscriptions Subscriptions { get; }
    }

    // Default time limits of the ports. Payment, privacy and subscriptions wait as long as the player stays in the
    // channel's own screen.
    public static class PlatformTimeouts
    {
        public static readonly TimeSpan Login = TimeSpan.FromSeconds(15);
        public static readonly TimeSpan AdShow = TimeSpan.FromSeconds(30);
        public static readonly TimeSpan AdPreload = TimeSpan.FromSeconds(10);
        public static readonly TimeSpan Share = TimeSpan.FromSeconds(30);
    }
}
