using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

#if (!UNITY_WEBGL || UNITY_EDITOR) && !UNITY_MINIGAME && !UNITY_MINI_GAME && !UNITY_WECHAT_MINIGAME && !WECHAT_MINIGAME
using System.Net.Security;
using System.Net.Sockets;
#endif

namespace Grea.ServerClient
{
    public enum GreaTransport { WebSocket, Tcp }

    public sealed class GreaConnectionOptions
    {
        public GreaTransport Transport { get; set; } = GreaTransport.WebSocket;
        /// <summary>tcp://host:port for plaintext or tls://host:port for TLS to the load balancer.</summary>
        public Uri TcpEndpoint { get; set; }
        public int TcpMaxFrameBytes { get; set; } = 4 * 1024 * 1024;
    }

    internal static class TcpFrames
    {
#if (!UNITY_WEBGL || UNITY_EDITOR) && !UNITY_MINIGAME && !UNITY_MINI_GAME && !UNITY_WECHAT_MINIGAME && !WECHAT_MINIGAME
        internal static async Task<IFrameConnection> ConnectAsync(Uri endpoint, int maxFrameBytes, CancellationToken cancel)
        {
            if (endpoint == null || !endpoint.IsAbsoluteUri || (endpoint.Scheme != "tcp" && endpoint.Scheme != "tls") ||
                string.IsNullOrEmpty(endpoint.Host) || endpoint.Port <= 0 || endpoint.UserInfo.Length != 0 ||
                endpoint.AbsolutePath != "/" || endpoint.Query.Length != 0 || endpoint.Fragment.Length != 0)
                throw new ArgumentException("TCP requires a tcp://host:port or tls://host:port endpoint.", nameof(endpoint));
            if (maxFrameBytes <= 0) throw new ArgumentOutOfRangeException(nameof(maxFrameBytes));

            var client = new TcpClient { NoDelay = true };
            Stream stream = null;
            try
            {
                using (cancel.Register(client.Close))
                {
                    cancel.ThrowIfCancellationRequested();
                    await client.ConnectAsync(endpoint.DnsSafeHost, endpoint.Port).ConfigureAwait(false);
                    stream = client.GetStream();
                    if (endpoint.Scheme == "tls")
                    {
                        var tls = new SslStream(stream, leaveInnerStreamOpen: false);
                        stream = tls;
                        await tls.AuthenticateAsClientAsync(endpoint.DnsSafeHost).ConfigureAwait(false);
                    }
                    cancel.ThrowIfCancellationRequested();
                }
                return new Connection(client, stream, maxFrameBytes);
            }
            catch
            {
                stream?.Dispose();
                client.Dispose();
                cancel.ThrowIfCancellationRequested();
                throw;
            }
        }

        sealed class Connection : IFrameConnection
        {
            readonly TcpClient client;
            readonly Stream stream;
            readonly int maxFrameBytes;

            internal Connection(TcpClient client, Stream stream, int maxFrameBytes)
            {
                this.client = client;
                this.stream = stream;
                this.maxFrameBytes = maxFrameBytes;
            }

            public Task WriteAsync(byte[] payload, CancellationToken cancel) => TcpFrameCodec.WriteAsync(stream, payload, maxFrameBytes, cancel);
            public Task<byte[]> ReadAsync(CancellationToken cancel) => TcpFrameCodec.ReadAsync(stream, maxFrameBytes, cancel);

            public void Dispose()
            {
                // Closing the socket first interrupts any pending read or write.
                client.Dispose();
                stream.Dispose();
            }
        }
#else
        internal static Task<IFrameConnection> ConnectAsync(Uri endpoint, int maxFrameBytes, CancellationToken cancel) =>
            throw new PlatformNotSupportedException("GREA TCP is unavailable on WebGL and mini-game platforms. Use WebSocket.");
#endif
    }
}
