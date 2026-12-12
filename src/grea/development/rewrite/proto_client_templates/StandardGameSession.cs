using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using Google.Protobuf.WellKnownTypes;
using Grea.Client.V1;
using Server = Grea.Server.V1;
using Packet = Grea.LegacyPacketContract;
using NetworkPort = Grea.NetworkPortContract;

namespace Grea.GeneratedProtocolRuntime
{
    /// <summary>Standard session for the game's central send and dispatch entry point.</summary>
    public sealed class StandardGameSession : IDisposable
    {
        public const string ConnectPath = "/grea.client.v1.Client/Connect";
        readonly GreaClient http;
        readonly Uri endpoint;
        readonly string playerId;
        readonly string[] topics;
        readonly Func<NetworkPort> networkFactory;
        readonly Func<CancellationToken, Task<string>> accessToken;
        readonly SemaphoreSlim connect = new SemaphoreSlim(1, 1);
        readonly CancellationTokenSource stop = new CancellationTokenSource();
        readonly HashSet<string> recovery = new HashSet<string>(StringComparer.Ordinal);
        readonly SynchronizationContext callbackContext;
        readonly TimeSpan timeout;
        GreaSocket socket;
        bool accountOnly, hasPlayerSocket;
        int disposed;

        // This is the same callback input as the legacy packet receiver.
        public event Action<Packet> OnPacket;
        public event Action<Push> OnPush;
        public event Action<string, Server.ReadReply> OnRead;
        public event Action<Exception> OnTransportFailure;

        public StandardGameSession(Uri gateway, GreaClient http, string playerId, IEnumerable<string> topics = null,
            Func<CancellationToken, Task<string>> accessToken = null, Func<NetworkPort> networkFactory = null,
            SynchronizationContext callbackContext = null, TimeSpan? requestTimeout = null, bool playerNeedsBinding = false)
        {
            if (gateway == null || !gateway.IsAbsoluteUri ||
                (gateway.Scheme != "http" && gateway.Scheme != "https" &&
                 gateway.Scheme != "ws" && gateway.Scheme != "wss") ||
                gateway.UserInfo.Length != 0 || gateway.Query.Length != 0 || gateway.Fragment.Length != 0)
                throw new ArgumentException("A gateway URI without credentials, query or fragment is required.", nameof(gateway));
            var path = gateway.AbsolutePath.TrimEnd('/');
            endpoint = new UriBuilder(gateway)
            {
                Scheme = gateway.Scheme == "https" || gateway.Scheme == "wss" ? "wss" : "ws",
                Path = path.EndsWith(ConnectPath, StringComparison.Ordinal) ? path : path + ConnectPath
            }.Uri;
            this.http = http ?? throw new ArgumentNullException(nameof(http));
            this.playerId = playerId ?? throw new ArgumentNullException(nameof(playerId));
            this.topics = topics == null ? Array.Empty<string>() : new List<string>(topics).ToArray();
            this.accessToken = accessToken ?? (_ => Task.FromResult(http.AccessToken));
            this.networkFactory = networkFactory ?? (() => new StandardGameNetwork());
            this.callbackContext = callbackContext ?? SynchronizationContext.Current;
            recovery.UnionWith(LegacyProtocol.ReconnectReads);
            accountOnly = playerNeedsBinding || http.PlayerId == "";
            timeout = requestTimeout ?? TimeSpan.FromSeconds(20);
            if (timeout <= TimeSpan.Zero) throw new ArgumentOutOfRangeException(nameof(requestTimeout));
        }

        public async Task ConnectAsync(CancellationToken cancellationToken = default)
        {
            await Ready(cancellationToken).ConfigureAwait(false);
        }

        public LegacyProtocol.RequestContext Prepare(Packet packet, string operationId = null) =>
            LegacyProtocol.Prepare(packet, operationId ?? GreaClient.NewId(), http.ConfigVersion);

        public Task<LegacyProtocol.Result> SendAsync(Packet packet, CancellationToken cancellationToken = default) =>
            SendAsync(Prepare(packet), cancellationToken);

        public async Task<LegacyProtocol.Result> SendAsync(LegacyProtocol.RequestContext request, CancellationToken cancellationToken = default)
        {
            if (request == null) throw new ArgumentNullException(nameof(request));
            var current = await Ready(cancellationToken).ConfigureAwait(false);
            lock (recovery) foreach (var kind in request.Route.Recovery) recovery.Add(kind);
            var result = await Execute(current, request, cancellationToken).ConfigureAwait(false);
            if (result.BodyCase != ServerFrame.BodyOneofCase.Result)
                throw new InvalidDataException("Execute did not return a result frame.");
            var decoded = LegacyProtocol.Decode(request, result.Result);
            if (request.Route.BindPlayer && decoded.Standard.Code == "APPLIED" && Volatile.Read(ref accountOnly))
                current = await BindPlayer(cancellationToken).ConfigureAwait(false);
            if (decoded.Standard.Replayed)
                foreach (var kind in request.Route.Recovery)
                    await Read(current, kind, null, cancellationToken, request.Route.View).ConfigureAwait(false);
            Deliver(decoded.Packets);
            if (request.Route.Followup == "SignOut" && decoded.Standard.Code == "APPLIED")
            {
                await http.CallAsync<SignOutReply>("SignOut", new SignOutRequest(), cancellationToken).ConfigureAwait(false);
                Dispose();
            }
            return decoded;
        }

        async Task<ServerFrame> Execute(GreaSocket current, LegacyProtocol.RequestContext request, CancellationToken cancellationToken)
        {
            using (var deadline = Deadline(cancellationToken))
            {
                // Retain the operation ID and the prepared payload when the gateway asks us to retry.
                var delay = TimeSpan.FromMilliseconds(150);
                for (var retries = 0; ; retries++)
                {
                    try { return await Exchange(current, request.Frame(playerId), deadline.Token).ConfigureAwait(false); }
                    catch (GreaCallException failure) when (failure.Retryable && retries < 3)
                    {
                        await Task.Delay(delay, deadline.Token).ConfigureAwait(false);
                        delay += delay;
                    }
                }
            }
        }

        public async Task<Server.ReadReply> ReadAsync(string kind, Any query = null, CancellationToken cancellationToken = default)
        {
            var current = await Ready(cancellationToken).ConfigureAwait(false);
            return await Read(current, kind, query, cancellationToken, LegacyProtocol.BundleType).ConfigureAwait(false);
        }

        async Task<GreaSocket> Ready(CancellationToken cancellationToken)
        {
            using (var deadline = Deadline(cancellationToken))
            {
                var ct = deadline.Token;
                await connect.WaitAsync(ct).ConfigureAwait(false);
                try
                {
                    if (socket != null && !socket.IsClosed) return socket;
                    var token = await accessToken(ct).ConfigureAwait(false);
                    if (string.IsNullOrEmpty(token)) throw new InvalidOperationException("SignIn or Register before connecting.");
                    http.AccessToken = token;
                    var transport = new PortFrames(networkFactory());
                    GreaSocket opened = null;
                    try
                    {
                        await transport.Port.ConnectAsync(endpoint, ct).ConfigureAwait(false);
                        opened = new GreaSocket(transport);
                        opened.OnPush += push =>
                        {
                            Notify(() => OnPush?.Invoke(push));
                            try { Deliver(LegacyProtocol.ProjectPush(push)); }
                            catch (Exception failure) when (failure is InvalidDataException || failure is NotSupportedException)
                            {
                                Notify(() => OnTransportFailure?.Invoke(failure));
                            }
                        };
                        var hello = new Hello { AccessToken = token, PlayerId = accountOnly ? "" : playerId };
                        if (!accountOnly) hello.Topics.AddRange(topics);
                        var welcome = await Exchange(opened, new ClientFrame { Hello = hello }, ct).ConfigureAwait(false);
                        if (welcome.BodyCase != ServerFrame.BodyOneofCase.Welcome || welcome.Welcome.PlayerId != hello.PlayerId)
                            throw new InvalidDataException("Expected Welcome for the requested player.");
                        if (hasPlayerSocket)
                        {
                            List<string> readKinds;
                            lock (recovery) readKinds = new List<string>(recovery);
                            readKinds.Sort(StringComparer.Ordinal);
                            foreach (var kind in readKinds)
                                await Read(opened, kind, null, ct, LegacyProtocol.BundleType).ConfigureAwait(false);
                        }
                        Volatile.Write(ref socket, opened);
                        ct.ThrowIfCancellationRequested();
                        hasPlayerSocket = !accountOnly;
                        opened.StartHeartbeat();
                        opened.Closed += failure => { if (!stop.IsCancellationRequested) _ = Restore(); };
                        if (opened.IsClosed) _ = Restore();
                        return opened;
                    }
                    catch
                    {
                        if (opened != null) opened.Dispose();
                        else transport.Dispose();
                        throw;
                    }
                }
                finally { connect.Release(); }
            }
        }

        async Task<GreaSocket> BindPlayer(CancellationToken cancellationToken)
        {
            using (var deadline = Deadline(cancellationToken))
            {
                await connect.WaitAsync(deadline.Token).ConfigureAwait(false);
                try
                {
                    if (accountOnly)
                    {
                        Volatile.Write(ref accountOnly, false);
                        socket?.Dispose();
                    }
                }
                finally { connect.Release(); }
            }
            return await Ready(cancellationToken).ConfigureAwait(false);
        }

        async Task Restore()
        {
            try { await Ready(stop.Token).ConfigureAwait(false); }
            catch (OperationCanceledException) when (stop.IsCancellationRequested) { }
            catch (Exception failure) { Notify(() => OnTransportFailure?.Invoke(failure)); }
        }

        async Task<Server.ReadReply> Read(GreaSocket current, string kind, Any query, CancellationToken ct, string bundleType)
        {
            var frame = await Exchange(current, new ClientFrame
            {
                Read = new ReadRequest { PlayerId = playerId, Kind = kind, Payload = query }
            }, ct).ConfigureAwait(false);
            if (frame.BodyCase != ServerFrame.BodyOneofCase.Read) throw new InvalidDataException("Expected Read reply.");
            Notify(() => OnRead?.Invoke(kind, frame.Read));
            if (bundleType != null) Deliver(LegacyProtocol.DecodeRead(frame.Read, bundleType));
            return frame.Read;
        }

        async Task<ServerFrame> Exchange(GreaSocket current, ClientFrame frame, CancellationToken ct)
        {
            using (var deadline = Deadline(ct))
            {
                var reply = await current.SendAsync(frame, deadline.Token).ConfigureAwait(false);
                if (reply.BodyCase == ServerFrame.BodyOneofCase.Error) throw new GreaCallException(reply.Error, 0);
                return reply;
            }
        }

        CancellationTokenSource Deadline(CancellationToken ct)
        {
            if (Volatile.Read(ref disposed) != 0) throw new ObjectDisposedException(nameof(StandardGameSession));
            var deadline = CancellationTokenSource.CreateLinkedTokenSource(ct, stop.Token);
            deadline.CancelAfter(timeout);
            return deadline;
        }

        void Deliver(IReadOnlyList<LegacyProtocol.Projection> packets)
        {
            if (packets.Count == 0) return;
            Notify(() =>
            {
                foreach (var projection in packets) OnPacket?.Invoke(projection.Packet);
            });
        }

        void Notify(Action callback)
        {
            if (callbackContext != null) callbackContext.Post(_ => callback(), null);
            else callback();
        }

        public void Dispose()
        {
            if (Interlocked.Exchange(ref disposed, 1) != 0) return;
            stop.Cancel();
            Volatile.Read(ref socket)?.Dispose();
        }

        sealed class PortFrames : IFrameConnection
        {
            public NetworkPort Port { get; }
            public PortFrames(NetworkPort port) { Port = port ?? throw new ArgumentNullException(nameof(port)); }
            public Task WriteAsync(byte[] message, CancellationToken ct) => Port.SendAsync(message, ct);
            public async Task<byte[]> ReadAsync(CancellationToken ct)
            {
                var raw = await Port.ReceiveAsync(ct).ConfigureAwait(false);
                return raw?.ToArray();
            }
            public void Dispose()
            {
                // The synchronous socket lifecycle needs an immediate close for the built-in provider.
                if (Port is IDisposable disposable) disposable.Dispose();
                else _ = Port.DisconnectAsync(CancellationToken.None);
            }
        }
    }
}
