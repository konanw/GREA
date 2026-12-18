using System;
using System.Collections.Generic;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Google.Protobuf;
using Google.Protobuf.Reflection;
using Grea.Client.V1;
using S = Grea.Server.V1;

namespace Grea.ServerClient
{
    /// <summary>A non-2xx reply or an error frame; Code is the client error code.</summary>
    public sealed class GreaCallException : Exception
    {
        public string Code { get; }
        public int HttpStatus { get; }
        public string RequestId { get; }
        public GreaCallException(Error error, int httpStatus)
            : base(error.Code + ": " + error.Message)
        {
            Code = error.Code; HttpStatus = httpStatus; RequestId = error.RequestId;
        }
        /// <summary>Not done; retry with the same ids.</summary>
        public bool Retryable => Code == "UNAVAILABLE" || Code == "RESOURCE_EXHAUSTED" || Code == "DEADLINE_EXCEEDED";
        /// <summary>The outcome is unknown; retry or query with the same ids, never with new ones.</summary>
        public bool OutcomeUnknown => Code == "UNKNOWN";
    }

    /// <summary>
    /// Client of the GREA gateway: ProtoJSON over HTTP, binary protobuf frames over WebSocket or TCP.
    /// Game messages travel in Any; pass the game's file descriptors so they resolve.
    /// Calls complete on the thread pool; marshal to the main thread in Unity.
    /// </summary>
    public sealed class GreaClient : IDisposable
    {
        readonly HttpClient http;
        readonly string baseUrl;
        readonly JsonFormatter formatter;
        readonly JsonParser parser;

        public string AccessToken { get; set; }
        public string RefreshToken { get; private set; }
        public string ConfigVersion { get; private set; }
        public string PlayerId { get; private set; }

        public GreaClient(string baseUrl, IEnumerable<FileDescriptor> gameFiles = null, HttpMessageHandler handler = null)
        {
            this.baseUrl = baseUrl.TrimEnd('/');
            var files = new List<FileDescriptor>
            {
                S.ServerReflection.Descriptor, ClientReflection.Descriptor,
                // Well-known types a game may put in Any (wrappers, struct, time, empty).
                Google.Protobuf.WellKnownTypes.WrappersReflection.Descriptor, Google.Protobuf.WellKnownTypes.StructReflection.Descriptor,
                Google.Protobuf.WellKnownTypes.TimestampReflection.Descriptor, Google.Protobuf.WellKnownTypes.DurationReflection.Descriptor,
                Google.Protobuf.WellKnownTypes.EmptyReflection.Descriptor,
            };
            if (gameFiles != null) files.AddRange(gameFiles);
            var registry = TypeRegistry.FromFiles(files.ToArray());
            formatter = new JsonFormatter(JsonFormatter.Settings.Default.WithTypeRegistry(registry));
            parser = new JsonParser(JsonParser.Settings.Default.WithTypeRegistry(registry));
            http = handler == null ? new HttpClient() : new HttpClient(handler);
            http.Timeout = TimeSpan.FromSeconds(20);
        }

        public async Task<T> CallAsync<T>(string method, IMessage request, CancellationToken cancel = default) where T : IMessage<T>, new()
        {
            using (var msg = new HttpRequestMessage(HttpMethod.Post, baseUrl + "/grea.client.v1.Client/" + method))
            {
                msg.Content = new StringContent(formatter.Format(request), Encoding.UTF8, "application/json");
                if (!string.IsNullOrEmpty(AccessToken))
                    msg.Headers.Authorization = new System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", AccessToken);
                using (var res = await http.SendAsync(msg, cancel).ConfigureAwait(false))
                {
                    var body = await res.Content.ReadAsStringAsync().ConfigureAwait(false);
                    if (!res.IsSuccessStatusCode)
                    {
                        Error error;
                        try { error = parser.Parse<Error>(body); }
                        catch (Exception) { error = new Error { Code = "INTERNAL", Message = body }; }
                        throw new GreaCallException(error, (int)res.StatusCode);
                    }
                    return parser.Parse<T>(body);
                }
            }
        }

        public async Task<SignInReply> SignInAsync(string provider, string credential, string account = "", CancellationToken cancel = default)
        {
            var reply = await CallAsync<SignInReply>("SignIn", new SignInRequest { Provider = provider, Credential = credential, Account = account ?? "" }, cancel).ConfigureAwait(false);
            AccessToken = reply.AccessToken; RefreshToken = reply.RefreshToken; ConfigVersion = reply.ConfigVersion; PlayerId = reply.PlayerId;
            return reply;
        }

        /// <summary>Creates an account with a provider that keeps its own accounts ("password") and signs it in.</summary>
        public async Task<SignInReply> RegisterAsync(string provider, string account, string credential, CancellationToken cancel = default)
        {
            var reply = await CallAsync<SignInReply>("Register", new RegisterRequest { Provider = provider, Account = account ?? "", Credential = credential }, cancel).ConfigureAwait(false);
            AccessToken = reply.AccessToken; RefreshToken = reply.RefreshToken; ConfigVersion = reply.ConfigVersion; PlayerId = reply.PlayerId;
            return reply;
        }

        public Task<S.CommandResult> ExecuteAsync(string playerId, S.Command command, CancellationToken cancel = default) =>
            CallAsync<S.CommandResult>("Execute", new ExecuteRequest { PlayerId = playerId, Command = command }, cancel);

        public Task<S.ReadReply> ReadAsync(string playerId, string kind = "", IMessage query = null, CancellationToken cancel = default) =>
            CallAsync<S.ReadReply>("Read", new ReadRequest { PlayerId = playerId, Kind = kind ?? "", Payload = query == null ? null : Google.Protobuf.WellKnownTypes.Any.Pack(query) }, cancel);

        public Task<S.Order> CreateOrderAsync(string playerId, string intentId, string sku, CancellationToken cancel = default) =>
            CallAsync<S.Order>("CreateOrder", new CreateOrderRequest { PlayerId = playerId, IntentId = intentId, Sku = sku }, cancel);

        public Task<S.Order> QueryOrderAsync(string playerId, string orderId, CancellationToken cancel = default) =>
            CallAsync<S.Order>("QueryOrder", new QueryOrderRequest { PlayerId = playerId, OrderId = orderId }, cancel);

        /// <summary>The player's orders not settled yet (pending or paid), newest first; limit 0 is the server's default.</summary>
        public Task<S.ListOrdersReply> ListOrdersAsync(string playerId, int limit = 0, CancellationToken cancel = default) =>
            CallAsync<S.ListOrdersReply>("ListOrders", new ListOrdersRequest { PlayerId = playerId, Limit = (uint)limit }, cancel);

        /// <summary>ProtoJSON of a message, with the game's types resolved inside Any.</summary>
        public string ToJson(IMessage message) => formatter.Format(message);

        /// <summary>New 32-hex operation / intent / player id.</summary>
        public static string NewId() => Guid.NewGuid().ToString("N");

        /// <summary>Opens the default WebSocket, sends Hello and waits for Welcome.</summary>
        public Task<GreaSocket> ConnectAsync(string playerId, IEnumerable<string> topics = null, CancellationToken cancel = default) =>
            ConnectWithOptionsAsync(new GreaConnectionOptions(), playerId, topics, cancel);

        /// <summary>Opens the selected transport and performs the shared Hello exchange.</summary>
        public async Task<GreaSocket> ConnectWithOptionsAsync(GreaConnectionOptions options, string playerId, IEnumerable<string> topics = null, CancellationToken cancel = default)
        {
            if (options == null) throw new ArgumentNullException(nameof(options));
            IFrameConnection connection;
            var transport = options.Transport;
            switch (transport)
            {
                case GreaTransport.WebSocket:
                    var uri = new Uri((baseUrl.StartsWith("https", StringComparison.Ordinal) ? "wss" : "ws") +
                        baseUrl.Substring(baseUrl.IndexOf(':')) + "/grea.client.v1.Client/Connect");
                    connection = await WebSocketFrames.ConnectAsync(uri, cancel).ConfigureAwait(false);
                    break;
                case GreaTransport.Tcp:
                    connection = await TcpFrames.ConnectAsync(options.TcpEndpoint, options.TcpMaxFrameBytes, cancel).ConfigureAwait(false);
                    break;
                default:
                    throw new ArgumentOutOfRangeException(nameof(options.Transport));
            }

            var socket = new GreaSocket(connection);
            try
            {
                var hello = new Hello { AccessToken = AccessToken ?? "", PlayerId = playerId ?? "" };
                if (topics != null) hello.Topics.AddRange(topics);
                var welcome = await socket.SendAsync(new ClientFrame { Hello = hello }, cancel).ConfigureAwait(false);
                if (welcome.BodyCase != ServerFrame.BodyOneofCase.Welcome)
                    throw new GreaCallException(welcome.Error ?? new Error { Code = "INTERNAL", Message = "no welcome" }, 0);
                if (transport == GreaTransport.Tcp) socket.StartHeartbeat();
                return socket;
            }
            catch
            {
                socket.Dispose();
                throw;
            }
        }

        public void Dispose() => http.Dispose();
    }

}
