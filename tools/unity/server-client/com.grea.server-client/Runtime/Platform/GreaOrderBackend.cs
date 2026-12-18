using System;
using System.Collections.Generic;
using System.Linq;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using Google.Protobuf.WellKnownTypes;
using Grea.Game.Platform;
using S = Grea.Server.V1;

namespace Grea.ServerClient
{
    /// <summary>
    /// The server's orders for PurchaseFlow (com.grea.framework), over a signed-in GreaClient.
    /// Trouble on the way, and replies the server marks as "not done" or "outcome unknown", are Failed/Network: the
    /// same call with the same ids may be made again. The server's refusals carry its code in ChannelCode.
    /// </summary>
    public sealed class GreaOrderBackend : IOrderBackend
    {
        readonly GreaClient client;
        readonly Func<string> player;

        /// <param name="player">The player id; by default the one the client signed in with.</param>
        public GreaOrderBackend(GreaClient client, Func<string> player = null)
        {
            this.client = client ?? throw new ArgumentNullException(nameof(client));
            this.player = player ?? (() => client.PlayerId);
        }

        public Task<PlatformReply<OrderView>> CreateOrderAsync(string intentId, string sku, CancellationToken cancel = default) =>
            Call(async id => View(await client.CreateOrderAsync(id, intentId, sku, cancel).ConfigureAwait(false)), cancel);

        public Task<PlatformReply<OrderView>> QueryOrderAsync(string orderId, CancellationToken cancel = default) =>
            Call(async id => View(await client.QueryOrderAsync(id, orderId, cancel).ConfigureAwait(false)), cancel);

        public async Task<PlatformReply<IReadOnlyList<OrderView>>> ListOrdersAsync(CancellationToken cancel = default)
        {
            var reply = await Call<IReadOnlyList<OrderView>>(async id =>
                (await client.ListOrdersAsync(id, 0, cancel).ConfigureAwait(false)).Orders.Select(View).ToArray(), cancel).ConfigureAwait(false);
            // A server older than this call does not know the method.
            return reply.ChannelCode == "NOT_FOUND" ? PlatformReply<IReadOnlyList<OrderView>>.Unavailable("the server cannot list orders") : reply;
        }

        async Task<PlatformReply<T>> Call<T>(Func<string, Task<T>> call, CancellationToken cancel)
        {
            var id = player();
            if (string.IsNullOrEmpty(id) || string.IsNullOrEmpty(client.AccessToken)) return PlatformReply<T>.Failed(PlatformError.NotLoggedIn);
            try
            {
                return PlatformReply<T>.Ok(await call(id).ConfigureAwait(false));
            }
            catch (GreaCallException e)
            {
                return PlatformReply<T>.Failed(ErrorOf(e), e.Code, e.Message);
            }
            catch (OperationCanceledException)
            {
                // HttpClient reports its own time limit as a cancellation too.
                return cancel.IsCancellationRequested ? PlatformReply<T>.Canceled(PlatformError.CallerCanceled) : PlatformReply<T>.Failed(PlatformError.Network);
            }
            catch (HttpRequestException e)
            {
                return PlatformReply<T>.Failed(PlatformError.Network, null, e.GetType().Name);
            }
            catch (System.IO.IOException e)
            {
                return PlatformReply<T>.Failed(PlatformError.Network, null, e.GetType().Name);
            }
        }

        static PlatformError ErrorOf(GreaCallException e)
        {
            // A proxy in between answers these without the server's error body.
            if (e.OutcomeUnknown || e.HttpStatus == 502 || e.HttpStatus == 503 || e.HttpStatus == 504) return PlatformError.Network;
            switch (e.Code)
            {
                case "UNAVAILABLE":
                case "DEADLINE_EXCEEDED": return PlatformError.Network;
                case "RESOURCE_EXHAUSTED": return PlatformError.RateLimited;
                case "UNAUTHENTICATED": return PlatformError.NotLoggedIn;
                case "INVALID_ARGUMENT":
                case "NOT_FOUND": return PlatformError.InvalidArgument;
                default: return PlatformError.ChannelError;
            }
        }

        OrderView View(S.Order order) =>
            new OrderView(order.OrderId, order.Sku, order.Status, order.AmountMinor, order.Currency, Payload(order.ClientPayload));

        // A Struct is handed on as its plain JSON object, any other message as ProtoJSON with its "@type".
        string Payload(Any payload) =>
            payload == null ? null : client.ToJson(payload.Is(Struct.Descriptor) ? payload.Unpack<Struct>() : (Google.Protobuf.IMessage)payload);
    }
}
