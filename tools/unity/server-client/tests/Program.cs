using System;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Grea.ServerClient;

static class Program
{
    static async Task Main()
    {
        await RoundTripWithFragmentedReads();
        await RejectInvalidLengths();
        await RejectTruncatedFrames();
        if (new GreaConnectionOptions().Transport != GreaTransport.WebSocket)
            throw new Exception("Expected WebSocket by default");
#if UNITY_WEBGL || UNITY_MINIGAME || UNITY_MINI_GAME || UNITY_WECHAT_MINIGAME || WECHAT_MINIGAME
        await Throws<PlatformNotSupportedException>(() => TcpFrames.ConnectAsync(null, 4096, default));
        Console.WriteLine("TCP selection rejected on this platform.");
#endif
        Console.WriteLine("TCP frame codec and transport selection passed.");
    }

    static async Task RoundTripWithFragmentedReads()
    {
        var first = new byte[] { 0x08, 0x01, 0x12 };
        var second = Enumerable.Repeat((byte)0xa5, 258).ToArray();
        using var encoded = new MemoryStream();
        await TcpFrameCodec.WriteAsync(encoded, first, 258, default);
        await TcpFrameCodec.WriteAsync(encoded, second, 258, default);

        var bytes = encoded.ToArray();
        Equal(bytes.Take(7), new byte[] { 0, 0, 0, 3, 0x08, 0x01, 0x12 });
        Equal(bytes.Skip(7).Take(4), new byte[] { 0, 0, 1, 2 });
        using var fragmented = new FragmentedStream(bytes);
        Equal(await TcpFrameCodec.ReadAsync(fragmented, 258, default), first);
        Equal(await TcpFrameCodec.ReadAsync(fragmented, 258, default), second);
        if (await TcpFrameCodec.ReadAsync(fragmented, 258, default) != null)
            throw new Exception("Expected clean EOF at a frame boundary");
    }

    static async Task RejectInvalidLengths()
    {
        foreach (var header in new[] { new byte[4], new byte[] { 0xff, 0xff, 0xff, 0xff }, new byte[] { 0, 0, 0, 5 } })
        {
            using var stream = new MemoryStream(header);
            await Throws<InvalidDataException>(() => TcpFrameCodec.ReadAsync(stream, 4, default));
        }
        using var output = new MemoryStream();
        await Throws<InvalidDataException>(() => TcpFrameCodec.WriteAsync(output, Array.Empty<byte>(), 4, default));
        await Throws<InvalidDataException>(() => TcpFrameCodec.WriteAsync(output, new byte[5], 4, default));
        if (output.Length != 0) throw new Exception("Invalid frame was written");
    }

    static async Task RejectTruncatedFrames()
    {
        foreach (var input in new[] { new byte[] { 0, 0 }, new byte[] { 0, 0, 0, 2, 1 } })
        {
            using var stream = new FragmentedStream(input);
            await Throws<EndOfStreamException>(() => TcpFrameCodec.ReadAsync(stream, 4, default));
        }
    }

    static async Task Throws<T>(Func<Task> action) where T : Exception
    {
        try { await action(); }
        catch (T) { return; }
        throw new Exception("Expected " + typeof(T).Name);
    }

    static void Equal(System.Collections.Generic.IEnumerable<byte> actual, byte[] expected)
    {
        if (!actual.SequenceEqual(expected)) throw new Exception("Unexpected bytes");
    }

    sealed class FragmentedStream : MemoryStream
    {
        public FragmentedStream(byte[] bytes) : base(bytes) { }

        public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancel) =>
            base.ReadAsync(buffer, offset, Math.Min(1, count), cancel);
    }
}
