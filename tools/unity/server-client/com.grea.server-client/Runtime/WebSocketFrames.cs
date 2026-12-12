using System;
using System.IO;
using System.Net.WebSockets;
using System.Threading;
using System.Threading.Tasks;

namespace Grea.ServerClient
{
    internal interface IFrameConnection : IDisposable
    {
        Task WriteAsync(byte[] payload, CancellationToken cancel);
        Task<byte[]> ReadAsync(CancellationToken cancel);
    }

    internal sealed class WebSocketFrames : IFrameConnection
    {
        readonly ClientWebSocket socket;
        readonly byte[] buffer = new byte[64 * 1024];

        WebSocketFrames(ClientWebSocket socket) { this.socket = socket; }

        internal static async Task<IFrameConnection> ConnectAsync(Uri uri, CancellationToken cancel)
        {
            var socket = new ClientWebSocket();
            try
            {
                await socket.ConnectAsync(uri, cancel).ConfigureAwait(false);
                return new WebSocketFrames(socket);
            }
            catch
            {
                socket.Dispose();
                throw;
            }
        }

        public Task WriteAsync(byte[] payload, CancellationToken cancel) =>
            socket.SendAsync(new ArraySegment<byte>(payload), WebSocketMessageType.Binary, true, cancel);

        public async Task<byte[]> ReadAsync(CancellationToken cancel)
        {
            if (socket.State != WebSocketState.Open) return null;
            using (var message = new MemoryStream())
            {
                WebSocketReceiveResult frame;
                do
                {
                    frame = await socket.ReceiveAsync(new ArraySegment<byte>(buffer), cancel).ConfigureAwait(false);
                    if (frame.MessageType == WebSocketMessageType.Close) return null;
                    if (frame.MessageType != WebSocketMessageType.Binary) throw new InvalidDataException("expected a binary WebSocket message");
                    message.Write(buffer, 0, frame.Count);
                } while (!frame.EndOfMessage);
                return message.ToArray();
            }
        }

        public void Dispose()
        {
            try { socket.Abort(); }
            finally { socket.Dispose(); }
        }
    }

}
