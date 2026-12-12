using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using NetworkPort = Grea.NetworkPortContract;

namespace Grea.GeneratedProtocolRuntime
{
    /// <summary>Binary WebSocket implementation of the game's network port.</summary>
    public sealed class StandardGameNetwork : NetworkPort, IDisposable
    {
        IFrameConnection connection;

        public async Task ConnectAsync(Uri endpoint, CancellationToken cancellationToken)
        {
            var opened = await WebSocketFrames.ConnectAsync(endpoint, cancellationToken).ConfigureAwait(false);
            if (Interlocked.CompareExchange(ref connection, opened, null) != null)
            {
                opened.Dispose();
                throw new InvalidOperationException("The game network is already connected.");
            }
        }

        IFrameConnection Connection => Volatile.Read(ref connection) ?? throw new IOException("The game network is closed.");

        public Task SendAsync(ReadOnlyMemory<byte> message, CancellationToken cancellationToken) =>
            Connection.WriteAsync(message.ToArray(), cancellationToken);

        public async Task<ReadOnlyMemory<byte>?> ReceiveAsync(CancellationToken cancellationToken)
        {
            var raw = await Connection.ReadAsync(cancellationToken).ConfigureAwait(false);
            return raw == null ? (ReadOnlyMemory<byte>?)null : new ReadOnlyMemory<byte>(raw);
        }

        public Task DisconnectAsync(CancellationToken cancellationToken)
        {
            Dispose();
            return Task.CompletedTask;
        }

        public void Dispose() => Interlocked.Exchange(ref connection, null)?.Dispose();
    }

}
