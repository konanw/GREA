using System;
using System.Buffers.Binary;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

namespace Grea.ServerClient
{
    internal static class TcpFrameCodec
    {
        internal static async Task<byte[]> ReadAsync(Stream stream, int maxFrameBytes, CancellationToken cancel)
        {
            var prefix = new byte[4];
            int first = await stream.ReadAsync(prefix, 0, prefix.Length, cancel).ConfigureAwait(false);
            if (first == 0) return null;
            await ReadRemainingAsync(stream, prefix, first, cancel).ConfigureAwait(false);
            uint length = BinaryPrimitives.ReadUInt32BigEndian(prefix);
            if (length == 0 || length > maxFrameBytes) throw new InvalidDataException("invalid TCP frame length");
            var payload = new byte[(int)length];
            await ReadRemainingAsync(stream, payload, 0, cancel).ConfigureAwait(false);
            return payload;
        }

        internal static async Task WriteAsync(Stream stream, byte[] payload, int maxFrameBytes, CancellationToken cancel)
        {
            if (payload.Length == 0 || payload.Length > maxFrameBytes) throw new InvalidDataException("invalid TCP frame length");
            var prefix = new byte[4];
            BinaryPrimitives.WriteUInt32BigEndian(prefix, (uint)payload.Length);
            await stream.WriteAsync(prefix, 0, prefix.Length, cancel).ConfigureAwait(false);
            await stream.WriteAsync(payload, 0, payload.Length, cancel).ConfigureAwait(false);
        }

        static async Task ReadRemainingAsync(Stream stream, byte[] target, int offset, CancellationToken cancel)
        {
            while (offset < target.Length)
            {
                int read = await stream.ReadAsync(target, offset, target.Length - offset, cancel).ConfigureAwait(false);
                if (read == 0) throw new EndOfStreamException("incomplete TCP frame");
                offset += read;
            }
        }
    }
}
