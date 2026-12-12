using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.WebSockets;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using SocketFunction = @@NAMESPACE@@.@@ADAPTER@@Function;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using static Grea.CreatorNetworkEvents;

namespace Grea
{
    public static class CreatorWebSockets
    {
        const int Connecting = 0, Opened = 1, Closing = 2, Closed = 3;
        static readonly string[] StateNames = { "CONNECTING", "OPEN", "CLOSING", "CLOSED" };
        static readonly Regex ProtocolToken = new Regex(@"\A[!#$%&'*+.^_`|~0-9a-zA-Z-]+\z");
        static readonly HashSet<Connection> Active = new HashSet<Connection>();
        static Uri approvedOrigin, documentUrl;
        static Func<Uri,IReadOnlyList<string>,CancellationToken,Task<WebSocket>> applicationTransport;

        public static void SetApplicationTransport(Func<Uri,IReadOnlyList<string>,CancellationToken,Task<WebSocket>> connect)
        {
            applicationTransport = connect;
        }

        public static void Open(string launchUrl)
        {
            Close();
            approvedOrigin = AbsoluteSocketUri(Environment.GetEnvironmentVariable("GREA_RECOVERY_WEBSOCKET_ORIGIN"));
            documentUrl = AbsoluteSocketUri(launchUrl) ?? approvedOrigin;
            var ctor = new SocketFunction(1, (receiver, args, function) => {
                var target = receiver as Record;
                if (target == null || !V.InstanceOf(target, function))
                    throw V.ThrowError("TypeError", "WebSocket requires new");
                if (args.Length == 0) throw V.ThrowError("TypeError", "WebSocket requires a URL");
                var uri = Resolve(V.ToStringValue(args[0]));
                var protocols = ReadProtocols(Arg(args, 1));
                target.Slot = new Connection(target, uri, protocols);
                target.DefineData("binaryType", "arraybuffer", true, true, true);
                return V.Undefined;
            });
            ctor.Properties.DefineData("name", "WebSocket", false, false, true);
            var prototype = (Record)ctor.ReadProperty("prototype");
            for (int index = 0; index < StateNames.Length; index++)
            {
                prototype.DefineData(StateNames[index], index, false, true, false);
                ctor.Properties.DefineData(StateNames[index], index, false, true, false);
            }
            prototype.DefineHidden("send", Method(1, (socket, args) => socket.Send(args)));
            prototype.DefineHidden("close", Method(0, (socket, args) => socket.RequestClose(args)));
            prototype.DefineHidden("addEventListener", Method(2, (socket, args) => socket.Events.Add(args)));
            prototype.DefineHidden("removeEventListener", Method(2, (socket, args) => socket.Events.Remove(args)));
            Property(prototype, "url", socket => socket.Url.AbsoluteUri);
            Property(prototype, "readyState", socket => socket.State);
            Property(prototype, "bufferedAmount", socket => (double)socket.Buffered);
            Property(prototype, "protocol", socket => socket.Protocol);
            Property(prototype, "extensions", socket => "");
            foreach (var name in new [] { "open", "message", "error", "close" })
                Property(prototype, "on" + name, x => x.Events.Handler(name), (x, value) => x.Events.SetHandler(name, value));
            V.BindHostPath("WebSocket", ctor);
            V.BindHostPath("window.WebSocket", ctor);
            V.BindHostPath("GameGlobal.WebSocket", ctor);
        }

        public static void Advance()
        {
            foreach (var socket in Active.ToArray()) socket.Poll();
        }

        public static void Close()
        {
            foreach (var socket in Active.ToArray()) socket.Stop();
        }

        static Connection Of(object receiver) => (receiver as Record)?.Slot as Connection
            ?? throw V.ThrowError("TypeError", "Invalid WebSocket receiver");
        static SocketFunction Method(int arity, Action<Connection,object[]> call) =>
            V.HostFunction(arity, (receiver, args) => { call(Of(receiver), args); return V.Undefined; });
        static void Property(Record prototype, string name, Func<Connection,object> read, Action<Connection,object> write = null)
        {
            prototype.DefineAccessor(name, V.HostFunction(0, (receiver, args) => read(Of(receiver))));
            if (write != null) prototype.Own(name).Setter = Method(1, (receiver, args) => write(receiver, Arg(args, 0)));
        }

        static Uri ToSocketUri(Uri uri)
        {
            if (uri == null || uri.UserInfo.Length != 0) return null;
            switch (uri.Scheme)
            {
                case "ws": case "wss": return uri;
                case "http": return new UriBuilder(uri) { Scheme = "ws" }.Uri;
                case "https": return new UriBuilder(uri) { Scheme = "wss" }.Uri;
                default: return null;
            }
        }

        static Uri AbsoluteSocketUri(string text) => Uri.TryCreate(text, UriKind.Absolute, out var uri) ? ToSocketUri(uri) : null;
        static Uri Resolve(string raw)
        {
            var url = AbsoluteSocketUri(raw);
            if (url == null && documentUrl != null && Uri.TryCreate(documentUrl, raw, out var relative))
                url = ToSocketUri(relative);
            if (url == null || raw.IndexOf('#') >= 0 || url.Fragment.Length != 0)
                throw V.ThrowError("SyntaxError", "Invalid WebSocket URL");
            return url;
        }

        static string[] ReadProtocols(object value)
        {
            if (V.IsUndefined(value)) return Array.Empty<string>();
            var values = new List<string>();
            if (V.Truth((object)V.InvokeMember((object)V.GlobalValue("Array"), "isArray", new [] { value })))
            {
                int length = (int)V.ToInteger((object)V.Index(value, "length"));
                for (int index = 0; index < length; index++)
                    values.Add(V.ToStringValue((object)V.Index(value, index)));
            }
            else values.Add(V.ToStringValue(value));
            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (var protocol in values)
                if (!ProtocolToken.IsMatch(protocol) || !seen.Add(protocol))
                    throw V.ThrowError("SyntaxError", "Invalid or repeated WebSocket protocol");
            return values.ToArray();
        }

        static async Task<WebSocket> Connect(Uri uri, string[] protocols, CancellationToken token)
        {
            var transport = applicationTransport;
            if (transport != null) return await transport(uri, protocols, token).ConfigureAwait(false);
            if (approvedOrigin == null ||
                Uri.Compare(uri, approvedOrigin, UriComponents.SchemeAndServer, UriFormat.SafeUnescaped,
                    StringComparison.OrdinalIgnoreCase) != 0)
                throw new InvalidOperationException("No WebSocket transport for this source origin");
            var socket = new ClientWebSocket();
            try
            {
                socket.Options.Proxy = new WebProxy();
                foreach (var protocol in protocols) socket.Options.AddSubProtocol(protocol);
                await socket.ConnectAsync(uri, token).ConfigureAwait(false);
                return socket;
            }
            catch { socket.Dispose(); throw; }
        }

        sealed class Message
        {
            internal WebSocketMessageType Type;
            internal byte[] Bytes;
            internal WebSocketCloseStatus? Code;
            internal string Reason;
        }

        static async Task<Message> Receive(WebSocket socket, CancellationToken token)
        {
            var buffer = new ArraySegment<byte>(new byte[8192]);
            using (var body = new MemoryStream())
            {
                while (true)
                {
                    var frame = await socket.ReceiveAsync(buffer, token).ConfigureAwait(false);
                    if (frame.MessageType == WebSocketMessageType.Close)
                        return new Message { Type = frame.MessageType, Code = frame.CloseStatus, Reason = frame.CloseStatusDescription ?? "" };
                    if (body.Length + frame.Count > 64 * 1024 * 1024)
                        throw new InvalidDataException("WebSocket message exceeds the source host limit");
                    body.Write(buffer.Array, 0, frame.Count);
                    if (frame.EndOfMessage)
                        return new Message { Type = frame.MessageType, Bytes = body.ToArray() };
                }
            }
        }

        sealed class Connection
        {
            internal readonly CreatorNetworkEvents Events;
            internal readonly Uri Url;
            internal int State { get; private set; }
            internal long Buffered { get; private set; }
            internal string Protocol { get; private set; } = "";
            readonly CancellationTokenSource stop = new CancellationTokenSource();
            readonly Stopwatch phase = Stopwatch.StartNew();
            readonly Task<WebSocket> connection;
            readonly Queue<Message> outbound = new Queue<Message>();
            WebSocket socket;
            Task<Message> receive;
            Task send, closeOutput;
            int sendingBytes;
            Message peerClose;
            bool closeBeforeOpen;
            WebSocketCloseStatus closeCode = WebSocketCloseStatus.Empty;
            string closeReason = "";

            internal Connection(Record target, Uri uri, string[] protocols)
            {
                Events = new CreatorNetworkEvents(target);
                Url = uri;
                connection = Connect(uri, protocols, stop.Token);
                Active.Add(this);
            }

            internal void Send(object[] args)
            {
                if (args.Length == 0) throw V.ThrowError("TypeError", "send requires data");
                if (State == Connecting) throw V.ThrowError("InvalidStateError", "WebSocket is connecting");
                var bytes = CopyBufferSource(args[0]);
                var type = bytes == null ? WebSocketMessageType.Text : WebSocketMessageType.Binary;
                bytes ??= Encoding.UTF8.GetBytes(V.ToStringValue(args[0]));
                Buffered += bytes.Length;
                if (State == Opened) outbound.Enqueue(new Message { Type = type, Bytes = bytes });
            }

            internal void RequestClose(object[] args)
            {
                object rawCode = Arg(args, 0), rawReason = Arg(args, 1);
                double code = V.IsUndefined(rawCode) ? 0 : V.ToInteger(rawCode);
                bool hasCode = !V.IsUndefined(rawCode);
                if (hasCode && code != 1000 && !(code >= 3000 && code <= 4999))
                    throw V.ThrowError("InvalidAccessError", "Invalid WebSocket close code");
                string reason = V.IsUndefined(rawReason) ? "" : V.ToStringValue(rawReason);
                if (Encoding.UTF8.GetByteCount(reason) > 123)
                    throw V.ThrowError("SyntaxError", "WebSocket close reason exceeds 123 bytes");
                if (State >= Closing) return;
                closeBeforeOpen = State == Connecting;
                closeCode = hasCode ? (WebSocketCloseStatus)(int)code :
                    reason.Length != 0 ? WebSocketCloseStatus.NormalClosure : WebSocketCloseStatus.Empty;
                closeReason = reason;
                BeginClosing();
            }

            void BeginClosing()
            {
                if (State == Closing) return;
                State = Closing;
                phase.Restart();
            }

            internal void Poll()
            {
                if (State == Closed) return;
                try { PollWire(); }
                catch (Exception) { Finish(false); }
            }

            void PollWire()
            {
                if (socket == null)
                {
                    if (closeBeforeOpen || phase.Elapsed.TotalSeconds >= 30) { Finish(false); return; }
                    if (!connection.IsCompleted) return;
                    socket = connection.GetAwaiter().GetResult();
                    if (socket?.State != WebSocketState.Open) { Finish(false); return; }
                    Protocol = socket.SubProtocol ?? "";
                    State = Opened;
                    Events.Fire("open");
                    return;
                }

                if (send?.IsCompleted == true)
                {
                    send.GetAwaiter().GetResult();
                    Buffered -= sendingBytes;
                    send = null;
                }
                if (receive?.IsCompleted == true)
                {
                    var incoming = receive.GetAwaiter().GetResult();
                    receive = null;
                    if (incoming.Type == WebSocketMessageType.Close)
                    {
                        peerClose = incoming;
                        BeginClosing();
                        outbound.Clear();
                    }
                    else if (State == Opened)
                    {
                        object data = incoming.Type == WebSocketMessageType.Text
                            ? (object)Encoding.UTF8.GetString(incoming.Bytes) : V.NewArrayBuffer(incoming.Bytes);
                        Events.Fire("message", new Record { {"data", data}, {"origin", Url.GetLeftPart(UriPartial.Authority)} });
                    }
                }
                if (State == Closed) return;
                if (peerClose == null && receive == null) receive = Receive(socket, stop.Token);
                if (send == null && outbound.Count != 0)
                {
                    var message = outbound.Dequeue();
                    sendingBytes = message.Bytes.Length;
                    send = socket.SendAsync(new ArraySegment<byte>(message.Bytes), message.Type, true, stop.Token);
                }
                if (State != Closing) return;
                if (phase.Elapsed.TotalSeconds >= 5) { Finish(false); return; }
                if (send != null) return;
                closeOutput ??= socket.CloseOutputAsync(peerClose == null ? closeCode : peerClose.Code ?? WebSocketCloseStatus.Empty,
                    peerClose == null ? closeReason : peerClose.Reason, stop.Token);
                if (peerClose == null || !closeOutput.IsCompleted) return;
                closeOutput.GetAwaiter().GetResult();
                Finish(true);
            }

            void Finish(bool clean)
            {
                Stop();
                if (!clean) Events.Fire("error");
                Events.Fire("close", new Record {
                    {"code", clean ? (int)(peerClose.Code ?? WebSocketCloseStatus.Empty) : 1006},
                    {"reason", clean ? peerClose.Reason : ""}, {"wasClean", clean}
                });
            }

            internal void Stop()
            {
                State = Closed;
                Active.Remove(this);
                stop.Cancel();
                if (socket != null) socket.Dispose();
                else connection.ContinueWith(completed => {
                    if (completed.Status == TaskStatus.RanToCompletion) completed.Result?.Dispose();
                    else _ = completed.Exception;
                }, TaskScheduler.Default);
                Observe(receive);
                Observe(send);
                Observe(closeOutput);
                outbound.Clear();
                stop.Dispose();
            }

            static void Observe(Task task)
            {
                task?.ContinueWith(completed => { _ = completed.Exception; }, TaskScheduler.Default);
            }
        }
    }
}
