using System;
using System.Collections.Generic;
using System.Threading.Tasks;

namespace Grea.Game.Contracts
{
    public enum SocketState { Idle = 0, Connecting = 1, Running = 2, Reconnecting = 3, Error = 4 }

    // What a request or connection ended with, for the host to turn into the project's result value.
    public enum SocketResult { Timeout, Unknown, Canceled, Offline, Skip }

    // How a connection starts talking: not at all, by sending the handshake once running, or by exchanging it
    // before running (the server's reply must be accepted).
    public enum SocketHandshake { None, SendWhenRunning, ExchangeOnOpen }

    // A decoded message: Normal messages are delivered; Error asks for a reconnect; Fatal closes the session.
    public enum SocketMessageKind { Normal, Error, Fatal }

    // Timeouts (milliseconds) and limits.
    public sealed class SocketSettings
    {
        public double ConnectTimeoutTotal = 30000, ConnectTimeoutOnce = 10000, ConnectRetryMinInterval = 1000;
        public double HeartbeatInterval = 5000, HeartbeatTimeout = 15000;
        public int MaxSendOnce = 100, MaxReceiveOnce = 100;
        // Out-of-order messages wait this long for the gap to fill before the connection is dropped.
        public double ReorderTimeout = 10000;
        // A connection that failed to open this way is tried again after this.
        public double RetryAfterOpenTimeout = 100;
        // Undecodable messages in a row that close the session instead of reconnecting.
        public int MaxBadMessages = 3;
        // The session clock advances at most this much per Update, so a paused game does not time out.
        public double MaxClockStep = 100;
    }

    // A raw connection from the host. Failed covers both close and error.
    public interface ISocketChannel
    {
        // 1 while open, as WebSocket.readyState.
        int ReadyState { get; }
        void Send(byte[] data);
        void Close();
        Action Opened { set; }
        Action Failed { set; }
        // Null data for a non-binary message.
        Action<byte[]> Received { set; }
    }

    // A decoded message. Seq is the message's own number (0 for none), Ack the last request the server received,
    // Resp the request it answers (0 for none), SeqValue what is echoed back as the acknowledgement.
    public interface ISocketMessage
    {
        object Source { get; }
        double Ack { get; }
        double Seq { get; }
        object SeqValue { get; }
        double Resp { get; }
        SocketMessageKind Kind { get; }
        // A negative code closes the session after the message is delivered.
        double Code { get; }
        // The request this message answers and its round trip, when it answers one.
        void Answers(object request, double roundTripMs);
    }

    // The protocol and the transport: the host opens connections (the address carries its own parameters), encodes
    // and decodes messages, and turns results into the project's values.
    public interface ISocketHost
    {
        long Now { get; }
        // 0 when offline.
        int NetworkState();
        // A connection attempt; restore is true when reconnecting, receivedSeq the last message delivered.
        ISocketChannel Open(int attempt, bool restore, double receivedSeq);
        // A new session starts (after a reset or an error): the host forgets its session identity.
        void SessionReset();
        byte[] EncodeRequest(object request, object ack, int seq, double time);
        // The heartbeat, carrying the pending acknowledgement (0 when there is none).
        byte[] EncodeHeartbeat(object ack);
        ISocketMessage Decode(byte[] data);
        object Result(SocketResult result, string message);
        void Connected();
        void Delivered(ISocketMessage message);
        void Closed(object reason);
        void Log(string level, string message);
    }

    // A long connection with numbered requests: requests carry increasing seq numbers and are sent again after a
    // reconnect until the server acknowledges them; received messages are delivered in seq order, and out-of-order
    // ones wait for the gap to fill; a reply settles the request it answers, and requests before it that got no
    // reply settle as skipped; heartbeats carry the pending acknowledgement, and a connection that stays silent past
    // HeartbeatTimeout reconnects. A direct session closes instead of reconnecting. Taken from a Creator client's
    // socket, with its protocol (addresses, codecs, system commands, result codes) left to the host. The host calls
    // Update every frame; state changes requested during a frame apply on the next one.
    public sealed class SocketSession
    {
        readonly ISocketHost host;
        readonly SocketSettings settings;
        readonly Dictionary<double, ISocketMessage> pendingReceive = new Dictionary<double, ISocketMessage>();
        SocketState state = SocketState.Idle;
        SocketState? nextState;
        bool destroyed, sending, receiving, direct;
        int badMessages, attempts, lastNetworkState;
        double receiveGapSince, connectTimeoutTotal, connectTimeoutOnce, nextAttempt, nextAttemptMin, nextHeartbeat, silenceTimeout;
        double clockLast, clockNow;
        SocketHandshake handshakeMode;
        byte[] handshake;
        ISocketChannel socket;
        TaskCompletionSource<bool> connecting;
        SendQueue sendQueue;
        ReceiveQueue receiveQueue;
        List<Pending> waiting;
        object ack;

        sealed class Pending
        {
            internal object Request;
            internal int Seq;
            internal double Time;
            internal TaskCompletionSource<object> Reply;
        }

        public SocketSession(ISocketHost host, SocketSettings settings = null)
        {
            this.host = host ?? throw new ArgumentNullException(nameof(host));
            this.settings = settings ?? new SocketSettings();
            clockLast = clockNow = host.Now;
            CleanData();
        }

        public object CloseReason { get; private set; }
        public bool Connected => state == SocketState.Running;
        public SocketState State => state;
        public bool IsDirect => direct;
        bool RunningSettled => state == SocketState.Running && nextState == null;

        // Starts connecting on the next Update; completes true once running, false when the session closes first.
        public Task<bool> Connect(bool directSession = false, SocketHandshake mode = SocketHandshake.None, byte[] handshakeBytes = null)
        {
            if (state != SocketState.Idle) throw new InvalidOperationException("The session is not idle");
            if (mode != SocketHandshake.None && (handshakeBytes == null || handshakeBytes.Length == 0))
                throw new ArgumentException("A handshake needs its bytes", nameof(handshakeBytes));
            direct = directSession;
            handshakeMode = mode;
            handshake = handshakeBytes;
            connecting = new TaskCompletionSource<bool>();
            nextState = SocketState.Connecting;
            return connecting.Task;
        }

        public void Reset()
        {
            if (destroyed) return;
            CleanData();
            host.Closed(null);
            ChangeState(SocketState.Idle);
        }

        public void Destroy()
        {
            if (destroyed) return;
            destroyed = true;
            state = SocketState.Error;
            CleanData();
            host.Closed(null);
        }

        // Drops a running connection and reconnects at once.
        public void Interrupt()
        {
            if (state == SocketState.Running) ChangeState(SocketState.Reconnecting);
        }

        public void Update()
        {
            if (destroyed) return;
            try
            {
                double current = host.Now;
                clockNow += Math.Min(current - clockLast, settings.MaxClockStep);
                clockLast = current;
                if (nextState.HasValue)
                {
                    var next = nextState.Value;
                    nextState = null;
                    ChangeState(next);
                }
                switch (state)
                {
                    case SocketState.Running: RunningUpdate(); break;
                    case SocketState.Connecting:
                    case SocketState.Reconnecting: TryConnect(); break;
                }
            }
            catch (Exception error) { host.Log("error", error.Message); }
        }

        // ---- states

        void ChangeState(SocketState next)
        {
            if (state == SocketState.Running) { sending = true; receiving = true; }
            state = next;
            switch (next)
            {
                case SocketState.Running: RunningEnter(); break;
                case SocketState.Connecting: ConnectingEnter(false); break;
                case SocketState.Reconnecting: ConnectingEnter(true); break;
                case SocketState.Error: ErrorEnter(); break;
            }
        }

        bool restore;

        void ConnectingEnter(bool reconnect)
        {
            CleanSocket();
            if (reconnect) ClearReceivePending();
            connectTimeoutTotal = clockNow + settings.ConnectTimeoutTotal;
            connectTimeoutOnce = -1;
            restore = reconnect;
            nextAttempt = 1;
            if (!reconnect) nextAttemptMin = 0;
            attempts = 0;
        }

        void TryConnect()
        {
            double now = clockNow;
            if (connectTimeoutTotal > 0 && now > connectTimeoutTotal)
            {
                connectTimeoutTotal = -1;
                CloseReason = host.Result(SocketResult.Timeout, "connect timeout");
                ChangeState(SocketState.Error);
                return;
            }
            if (host.NetworkState() == 0) return;
            if (connectTimeoutOnce > 0 && now > connectTimeoutOnce)
            {
                connectTimeoutOnce = -1;
                CleanSocket();
                nextAttempt = now + settings.RetryAfterOpenTimeout;
            }
            if (!(nextAttempt > 0 && now > nextAttempt && now > nextAttemptMin)) return;

            attempts++;
            nextAttempt = -1;
            nextAttemptMin = now + settings.ConnectRetryMinInterval;
            connectTimeoutOnce = now + settings.ConnectTimeoutOnce;
            CleanSocket();
            var channel = host.Open(attempts, restore, receiveQueue.Seq);
            if (channel == null) { nextAttempt = 1; return; }
            // A part of a framed message is a sign of life, as a whole one is.
            if (channel is FramedSocketChannel framed) framed.Frame = () => { if (socket == framed) silenceTimeout = clockNow + settings.HeartbeatTimeout; };
            socket = channel;
            channel.Opened = () =>
            {
                if (channel != socket || state != SocketState.Connecting && state != SocketState.Reconnecting) return;
                if (handshakeMode == SocketHandshake.ExchangeOnOpen) DoSend(handshake);
                else ChangeState(SocketState.Running);
            };
            channel.Failed = () => { if (channel == socket) nextAttempt = 1; };
            channel.Received = data =>
            {
                if (channel != socket) return;
                if (handshakeMode == SocketHandshake.ExchangeOnOpen)
                {
                    if (data != null && SameBytes(data, handshake)) ChangeState(SocketState.Running);
                    else
                    {
                        host.Log("error", "handshake error");
                        nextAttempt = 1;
                    }
                    return;
                }
                AddResponse(data);
            };
        }

        static bool SameBytes(byte[] a, byte[] b)
        {
            if (a.Length != b.Length) return false;
            for (int i = 0; i < a.Length; i++) if (a[i] != b[i]) return false;
            return true;
        }

        void RunningEnter()
        {
            if (handshakeMode == SocketHandshake.SendWhenRunning) DoSend(handshake);
            sendQueue.Restore();
            nextHeartbeat = host.Now + settings.HeartbeatInterval;
            silenceTimeout = clockNow + settings.HeartbeatTimeout;
            var current = socket;
            current.Received = data => { if (current == socket) AddResponse(data); };
            current.Failed = () => { if (current == socket) ChangeStateOnError(); };
            lastNetworkState = host.NetworkState();
            try { host.Connected(); }
            catch (Exception error) { host.Log("error", error.Message); }
            connecting?.TrySetResult(true);
            connecting = null;
            sending = false;
            receiving = false;
        }

        void RunningUpdate()
        {
            if (clockNow > silenceTimeout)
            {
                ChangeStateOnError();
                return;
            }
            int network = host.NetworkState();
            if (network != lastNetworkState)
            {
                lastNetworkState = network;
                if (network > 0)
                {
                    ChangeState(SocketState.Reconnecting);
                    return;
                }
            }
            if (network > 0)
            {
                if (host.Now > nextHeartbeat) SendHeartbeat();
                UpdateSend();
            }
            if (!ReorderTimedOut()) UpdateReceive();
        }

        void ChangeStateOnError() => nextState = direct ? SocketState.Error : SocketState.Reconnecting;

        void ErrorEnter()
        {
            CleanData();
            host.Closed(CloseReason);
            CloseReason = null;
        }

        // ---- sending

        object TakeAck()
        {
            var value = ack;
            ack = 0;
            return value;
        }

        bool Queue(object request, out int seq, out double time)
        {
            seq = 0;
            time = 0;
            if (destroyed || state == SocketState.Error) return false;
            seq = ++sendQueue.Seq;
            time = host.Now;
            sendQueue.Enqueue(host.EncodeRequest(request, TakeAck(), seq, time));
            return true;
        }

        // A request whose reply nobody waits for.
        public void Send(object request)
        {
            if (Queue(request, out _, out _) && RunningSettled) UpdateSend();
        }

        // A request whose reply settles the task; an offline session answers at once.
        public Task<object> SendAsync(object request)
        {
            if (!Queue(request, out int seq, out double time))
                return Task.FromResult(host.Result(SocketResult.Offline, "offline"));
            var reply = new TaskCompletionSource<object>();
            waiting.Add(new Pending { Request = request, Seq = seq, Time = time, Reply = reply });
            if (RunningSettled) UpdateSend();
            return reply.Task;
        }

        void UpdateSend()
        {
            if (sending) return;
            sending = true;
            try
            {
                int budget = settings.MaxSendOnce > 0 ? settings.MaxSendOnce : 100;
                while (sendQueue.Length > 0 && RunningSettled && budget-- > 0) DoSend(sendQueue.Dequeue());
            }
            finally { sending = false; }
        }

        void SendHeartbeat()
        {
            nextHeartbeat = host.Now + settings.HeartbeatInterval;
            DoSend(host.EncodeHeartbeat(TakeAck()));
        }

        void DoSend(byte[] data)
        {
            if (socket == null || socket.ReadyState != 1)
            {
                ChangeStateOnError();
                return;
            }
            try { socket.Send(data); }
            catch (Exception error)
            {
                ChangeStateOnError();
                host.Log("error", error.Message);
            }
        }

        // ---- receiving

        void AddResponse(byte[] data)
        {
            silenceTimeout = clockNow + settings.HeartbeatTimeout;
            try
            {
                if (data == null || data.Length <= 1) return;
                var message = Reorder(host.Decode(data));
                if (message == null) return;
                badMessages = 0;
                do
                {
                    int acknowledged = ToInt32(message.Ack);
                    if (acknowledged > 0) sendQueue.Confirm(acknowledged);
                    if (ToInt32(message.Seq) > receiveQueue.Seq) ack = message.SeqValue;
                    switch (message.Kind)
                    {
                        case SocketMessageKind.Error:
                            ChangeStateOnError();
                            return;
                        case SocketMessageKind.Fatal:
                            CloseReason = message.Source;
                            ChangeState(SocketState.Error);
                            return;
                        default:
                            receiveQueue.Enqueue(message);
                            if (RunningSettled) UpdateReceive();
                            break;
                    }
                } while ((message = DrainReorder()) != null);
            }
            catch (Exception error)
            {
                host.Log("error", error.Message);
                badMessages++;
                if (badMessages >= settings.MaxBadMessages)
                {
                    CloseReason = host.Result(SocketResult.Unknown, error.Message);
                    nextState = SocketState.Error;
                }
                else ChangeStateOnError();
            }
        }

        static int ToInt32(double value)
        {
            if (double.IsNaN(value) || double.IsInfinity(value)) return 0;
            double wrapped = Math.Truncate(value) % 4294967296.0;
            if (wrapped < 0) wrapped += 4294967296.0;
            return unchecked((int)(uint)wrapped);
        }

        ISocketMessage Reorder(ISocketMessage message)
        {
            int seq = ToInt32(message.Seq);
            if (seq > 0)
            {
                if (seq <= receiveQueue.Seq) return null;
                if (seq > receiveQueue.Seq + 1)
                {
                    if (!pendingReceive.ContainsKey(seq))
                    {
                        pendingReceive[seq] = message;
                        if (receiveGapSince == 0) receiveGapSince = host.Now;
                    }
                    return null;
                }
            }
            return message;
        }

        ISocketMessage DrainReorder()
        {
            if (pendingReceive.Count == 0) return null;
            double next = receiveQueue.Seq + 1;
            if (!pendingReceive.TryGetValue(next, out var message)) return null;
            pendingReceive.Remove(next);
            if (pendingReceive.Count == 0) receiveGapSince = 0;
            return message;
        }

        bool ReorderTimedOut()
        {
            if (!(receiveGapSince > 0 && pendingReceive.Count > 0 && host.Now - receiveGapSince > settings.ReorderTimeout)) return false;
            host.Log("warn", "receive reorder timeout, expected " + (receiveQueue.Seq + 1));
            ChangeStateOnError();
            return true;
        }

        void ClearReceivePending()
        {
            pendingReceive.Clear();
            receiveGapSince = 0;
        }

        void UpdateReceive()
        {
            if (receiving) return;
            receiving = true;
            try
            {
                int budget = settings.MaxReceiveOnce > 0 ? settings.MaxReceiveOnce : 100;
                while (receiveQueue.Length > 0 && RunningSettled && budget-- > 0) Deliver(receiveQueue.Dequeue());
            }
            finally { receiving = false; }
        }

        void Deliver(ISocketMessage message)
        {
            double now = host.Now;
            try
            {
                int matched = -1;
                if (ToInt32(message.Resp) > 0)
                {
                    for (int i = 0; i < waiting.Count; i++)
                    {
                        var pending = waiting[i];
                        if (message.Resp == pending.Seq)
                        {
                            message.Answers(pending.Request, now - pending.Time);
                            matched = i;
                            break;
                        }
                        if (message.Resp < pending.Seq) break;
                    }
                }
                try { host.Delivered(message); }
                catch (Exception error) { host.Log("error", error.Message); }
                if (matched >= 0)
                {
                    // Requests sent before the one answered got no reply of their own.
                    for (int i = 0; i < matched; i++) waiting[i].Reply.TrySetResult(host.Result(SocketResult.Skip, "skip"));
                    waiting[matched].Reply.TrySetResult(message.Source);
                    waiting.RemoveRange(0, matched + 1);
                }
                if (message.Code < 0)
                {
                    CloseReason = message.Source;
                    nextState = SocketState.Error;
                }
            }
            catch (Exception error)
            {
                host.Log("error", error.Message);
                CloseReason = host.Result(SocketResult.Unknown, error.Message);
                nextState = SocketState.Error;
            }
        }

        // ---- cleanup

        void CleanSocket()
        {
            if (socket == null) return;
            socket.Opened = null;
            socket.Failed = null;
            socket.Received = null;
            if (socket is FramedSocketChannel framed) framed.Frame = null;
            socket.Close();
            socket = null;
        }

        void CleanData()
        {
            CleanSocket();
            connecting?.TrySetResult(false);
            connecting = null;
            sendQueue = new SendQueue();
            if (waiting != null)
                foreach (var pending in waiting) pending.Reply.TrySetResult(host.Result(SocketResult.Canceled, "canceled"));
            waiting = new List<Pending>();
            receiveQueue = new ReceiveQueue();
            ClearReceivePending();
            restore = false;
            ack = 0;
            host.SessionReset();
        }

        // Sent packets stay until acknowledged; after a reconnect sending restarts from the oldest.
        sealed class SendQueue
        {
            readonly List<byte[]> items = new List<byte[]>();
            int index;
            internal int Seq;
            internal int Length => items.Count - index;
            internal void Enqueue(byte[] packet) => items.Add(packet);
            internal byte[] Dequeue() => index < items.Count ? items[index++] : null;
            internal void Restore() => index = 0;

            internal void Confirm(int acknowledged)
            {
                if (items.Count == 0) return;
                int first = Seq - items.Count + 1;
                int count = Math.Min(acknowledged - first + 1, index);
                if (count <= 0) return;
                items.RemoveRange(0, count);
                index -= count;
            }
        }

        sealed class ReceiveQueue
        {
            readonly Queue<ISocketMessage> items = new Queue<ISocketMessage>();
            internal double Seq;
            internal int Length => items.Count;

            internal void Enqueue(ISocketMessage message)
            {
                if (ToInt32(message.Seq) > 0)
                {
                    if (message.Seq <= Seq) return;
                    if (message.Seq > Seq + 1) throw new InvalidOperationException("over seq: " + message.Seq + " > " + (Seq + 1));
                    Seq = message.Seq;
                }
                items.Enqueue(message);
            }

            internal ISocketMessage Dequeue() => items.Count > 0 ? items.Dequeue() : null;
        }
    }

    // A channel that sends large messages as an 8-byte header (magic, total length, little-endian) followed by chunks
    // of frameSize bytes, and joins such messages on receipt. Frame runs for each partial chunk (a sign of life).
    public sealed class FramedSocketChannel : ISocketChannel
    {
        readonly ISocketChannel raw;
        readonly int frameSize;
        readonly uint magic;
        readonly byte[] header = new byte[8];
        byte[] buffer;
        int offset = -1;
        Action<byte[]> received;
        public Action Frame;

        public FramedSocketChannel(ISocketChannel raw, int frameSize, uint magic)
        {
            this.raw = raw ?? throw new ArgumentNullException(nameof(raw));
            this.frameSize = frameSize;
            this.magic = magic;
            WriteU32(header, 0, magic);
            raw.Received = OnMessage;
        }

        public int ReadyState => raw.ReadyState;
        public void Close() => raw.Close();
        public Action Opened { set => raw.Opened = value; }
        public Action Failed { set => raw.Failed = value; }
        public Action<byte[]> Received { set => received = value; }

        static uint ReadU32(byte[] data, int at) => (uint)(data[at] | data[at + 1] << 8 | data[at + 2] << 16 | data[at + 3] << 24);

        static void WriteU32(byte[] data, int at, uint value)
        {
            data[at] = (byte)value;
            data[at + 1] = (byte)(value >> 8);
            data[at + 2] = (byte)(value >> 16);
            data[at + 3] = (byte)(value >> 24);
        }

        void OnMessage(byte[] data)
        {
            var chunk = data ?? Array.Empty<byte>();
            int start = 0;
            if (offset < 0 && chunk.Length >= 8 && ReadU32(chunk, 0) == magic)
            {
                buffer = new byte[ReadU32(chunk, 4)];
                start = 8;
                offset = 0;
            }
            if (offset < 0)
            {
                received?.Invoke(data);
                return;
            }
            int length = chunk.Length - start;
            if (offset + length > buffer.Length) throw new ArgumentOutOfRangeException(nameof(data), "offset is out of bounds");
            Buffer.BlockCopy(chunk, start, buffer, offset, length);
            offset += length;
            if (offset < buffer.Length)
            {
                Frame?.Invoke();
                return;
            }
            var whole = buffer;
            buffer = null;
            offset = -1;
            received?.Invoke(whole);
        }

        public void Send(byte[] data)
        {
            if (frameSize <= 0 || data.Length <= frameSize)
            {
                raw.Send(data);
                return;
            }
            WriteU32(header, 4, (uint)data.Length);
            raw.Send(header);
            for (int i = 0; i < data.Length;)
            {
                int end = Math.Min(data.Length, i + frameSize);
                var part = new byte[end - i];
                Buffer.BlockCopy(data, i, part, 0, part.Length);
                raw.Send(part);
                i = end;
            }
        }
    }
}
