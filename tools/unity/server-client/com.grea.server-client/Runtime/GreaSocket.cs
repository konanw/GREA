using System;
using System.Collections.Concurrent;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using Google.Protobuf;
using Grea.Client.V1;
using S = Grea.Server.V1;

namespace Grea.ServerClient
{
    /// <summary>One gateway long connection. Replies match requests by sequence number; pushes raise OnPush.</summary>
    public sealed class GreaSocket : IDisposable
    {
        readonly IFrameConnection connection;
        int disposed;
        readonly ConcurrentDictionary<ulong, TaskCompletionSource<ServerFrame>> pending = new ConcurrentDictionary<ulong, TaskCompletionSource<ServerFrame>>();
        readonly SemaphoreSlim sendLock = new SemaphoreSlim(1, 1);
        readonly CancellationTokenSource stop = new CancellationTokenSource();
        long seq;

        /// <summary>Raised on the receive thread for every server push.</summary>
        public event Action<Push> OnPush;
        /// <summary>Raised once when the socket closes (reconnect and resynchronize).</summary>
        public event Action<Exception> Closed;
        public bool IsClosed => Volatile.Read(ref disposed) != 0;

        internal GreaSocket(IFrameConnection connection)
        {
            this.connection = connection;
            _ = Task.Run(ReceiveLoop);
        }

        public async Task<ServerFrame> SendAsync(ClientFrame frame, CancellationToken cancel = default)
        {
            using (var send = CancellationTokenSource.CreateLinkedTokenSource(cancel, stop.Token))
            {
                send.Token.ThrowIfCancellationRequested();
                var id = (ulong)Interlocked.Increment(ref seq);
                frame.Seq = id;
                var done = new TaskCompletionSource<ServerFrame>(TaskCreationOptions.RunContinuationsAsynchronously);
                pending[id] = done;
                try
                {
                    await sendLock.WaitAsync(send.Token).ConfigureAwait(false);
                    try
                    {
                        send.Token.ThrowIfCancellationRequested();
                        await connection.WriteAsync(frame.ToByteArray(), send.Token).ConfigureAwait(false);
                    }
                    catch
                    {
                        // An interrupted send can leave a partial frame on the stream.
                        Dispose();
                        throw;
                    }
                    finally { sendLock.Release(); }
                    using (cancel.Register(() => done.TrySetCanceled()))
                        return await done.Task.ConfigureAwait(false);
                }
                finally { pending.TryRemove(id, out _); }
            }
        }

        internal void StartHeartbeat() => _ = Task.Run(async () =>
        {
            try
            {
                while (true)
                {
                    await Task.Delay(TimeSpan.FromSeconds(30), stop.Token).ConfigureAwait(false);
                    using (var deadline = CancellationTokenSource.CreateLinkedTokenSource(stop.Token))
                    {
                        deadline.CancelAfter(TimeSpan.FromSeconds(10));
                        await SendAsync(new ClientFrame { Ping = new Ping() }, deadline.Token).ConfigureAwait(false);
                    }
                }
            }
            catch (Exception) { Dispose(); }
        });

        public async Task<S.CommandResult> ExecuteAsync(string playerId, S.Command command, CancellationToken cancel = default)
        {
            var reply = await SendAsync(new ClientFrame { Execute = new ExecuteRequest { PlayerId = playerId, Command = command } }, cancel).ConfigureAwait(false);
            if (reply.BodyCase == ServerFrame.BodyOneofCase.Error) throw new GreaCallException(reply.Error, 0);
            return reply.Result;
        }

        async Task ReceiveLoop()
        {
            Exception failure = null;
            try
            {
                while (!stop.IsCancellationRequested)
                {
                    var raw = await connection.ReadAsync(stop.Token).ConfigureAwait(false);
                    if (raw == null) return;
                    var frame = ServerFrame.Parser.ParseFrom(raw);
                    if (frame.Seq == 0 && frame.BodyCase == ServerFrame.BodyOneofCase.Push)
                        OnPush?.Invoke(frame.Push);
                    else if (pending.TryRemove(frame.Seq, out var waiter))
                        waiter.TrySetResult(frame);
                }
            }
            catch (Exception e) { if (!stop.IsCancellationRequested) failure = e; }
            finally
            {
                Dispose();
                foreach (var waiter in pending.Values) waiter.TrySetException(failure ?? new IOException("gateway connection closed"));
                pending.Clear();
                Closed?.Invoke(failure);
            }
        }

        public void Dispose()
        {
            if (Interlocked.Exchange(ref disposed, 1) != 0) return;
            stop.Cancel();
            connection.Dispose();
        }
    }
}
