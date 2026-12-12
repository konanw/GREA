using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Channels;
using System.Threading.Tasks;
using Demo.Network;
using Google.Protobuf;
using Google.Protobuf.WellKnownTypes;
using Grea.Client.V1;
using Server = Grea.Server.V1;
using Std = Demo.V1;
using Old = Demo.Legacy;

namespace Demo.Legacy
{
    public sealed class Head { public ushort Cmd; public uint Echo, SvrTime; }
    public sealed class Body { public Request Request; public Reply Reply; }
    public sealed class Packet { public Head Head = new Head(); public Body Body = new Body(); }
    public sealed class Request { public ulong ItemID; public byte Which; public Selection Selection; }
    public sealed class Selection { public Child Child; }
    public sealed class Child { public long Amount; }
    public sealed class Reply { public byte Count; public byte[] Quantities = new byte[4]; }
}

namespace Demo.Gameplay
{
    public interface IGameNetwork
    {
        Task ConnectAsync(Uri uri, CancellationToken ct);
        Task SendAsync(ReadOnlyMemory<byte> bytes, CancellationToken ct);
        Task<ReadOnlyMemory<byte>?> ReceiveAsync(CancellationToken ct);
        Task DisconnectAsync(CancellationToken ct);
    }
}

static class Program
{
    static void Assert(bool condition)
    {
        if (!condition) throw new Exception("Protocol contract assertion failed.");
    }

    static Old.Packet Request(ulong id, uint echo) => new Old.Packet
    {
        Head = new Old.Head { Cmd = 10, Echo = echo },
        Body = new Old.Body { Request = new Old.Request
        { ItemID = id, Which = 7, Selection = new Old.Selection { Child = new Old.Child { Amount = long.MinValue } } } }
    };

    static ServerFrame Result(ClientFrame frame)
    {
        var bundle = new Std.Bundle();
        var response = new Std.Reply { Count = 2 };
        response.Quantities.Add(new uint[] { 7, 255 });
        bundle.Replies.Add(new Std.Entry { Payload = Any.Pack(response), Notification = true });
        bundle.Replies.Add(new Std.Entry { Payload = Any.Pack(response) });
        return new ServerFrame { Seq = frame.Seq, Result = new Server.CommandResult
        {
            OperationId = frame.Execute.Command.OperationId, Code = "REJECTED",
            Result = Any.Pack(new Std.Outcome { Ret = 4 }), View = Any.Pack(bundle)
        } };
    }

    static async Task Main()
    {
        var request = Request(ulong.MaxValue, 42);
        var prepared = LegacyProtocol.Prepare(request, new string('a', 32), "v1");
        var frame = prepared.Frame("player");
        Assert(frame.BodyCase == ClientFrame.BodyOneofCase.Execute);
        Assert(!frame.Execute.Command.HasExpectedRevision);
        Assert(frame.Execute.Command.Payload.TypeUrl == "type.googleapis.com/demo.v1.Request");
        var typed = frame.Execute.Command.Payload.Unpack<Std.Request>();
        Assert(typed.ItemId == ulong.MaxValue && typed.Selection.ChoiceCase == Std.Selection.ChoiceOneofCase.Child);
        Assert(typed.Selection.Child.Amount == long.MinValue);
        var json = LegacyProtocol.ToProtoJson(frame);
        Assert(json.Contains("\"18446744073709551615\"") && json.Contains("\"-9223372036854775808\""));
        Assert(LegacyProtocol.FromProtoJson<ClientFrame>(json).Equals(frame));
        Assert(LegacyProtocol.Prepare(Request(7, 2), new string('f', 32), "v1").Branch == "by-id");

        var response = Result(frame);
        var decoded = LegacyProtocol.Decode(prepared, response.Result);
        Assert(decoded.Standard.Code == "REJECTED" && ((Std.Outcome)decoded.Outcome).Ret == 4);
        Assert(decoded.Packets.Select(p => p.Packet.Head.Echo).SequenceEqual(new uint[] { 0, 42 }));
        Assert(decoded.Packets.All(p => p.Branch == "quantity-bundle"));
        var batch = decoded.Packets[0].Packet.Body.Reply;
        Assert(batch.Count == 2 && batch.Quantities.SequenceEqual(new byte[] { 7, 255, 0, 0 }));
        var copy = new Old.Packet();
        var originalCopy = copy;
        ProtocolDataCopy.Copy(request, ref copy);
        Assert(ReferenceEquals(copy, originalCopy) && copy.Head.Echo == 42);
        copy.Body.Request.Selection.Child.Amount = 10;
        Assert(request.Body.Request.Selection.Child.Amount == long.MinValue);
        Old.Reply replyCopy = null;
        ProtocolDataCopy.Copy(batch, ref replyCopy);
        replyCopy.Quantities[0] = 1;
        Assert(replyCopy.Count == 2 && batch.Quantities[0] == 7);
        response.Result.Replayed = true;
        Assert(LegacyProtocol.Decode(prepared, response.Result).Packets.Count == 0);

        var bad = new Std.Reply { Count = 1 };
        bad.Quantities.Add(256);
        try { LegacyProtocol.DecodePush(new Push { Payload = Any.Pack(bad) }); throw new Exception("narrowing accepted"); }
        catch (OverflowException) { }
        var missing = Request(0, 0);
        missing.Head.Cmd = 12;
        try { LegacyProtocol.Prepare(missing, new string('a', 32), ""); throw new Exception("stub accepted"); }
        catch (NotSupportedException e) { Assert(e.Message.Contains("recovered_request_unserved")); }

        // Run the real session over the port boundary, with crossed replies and an interleaved push.
        var ports = new List<FakePort>();
        using var http = new GreaClient("http://localhost", LegacyProtocol.Schemas);
        using var session = new StandardGameSession(new Uri("http://localhost"), http, "player",
            accessToken: _ => Task.FromResult("synthetic"), networkFactory: () =>
            {
                var port = new FakePort();
                lock (ports) ports.Add(port);
                return port;
            });
        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(12));
        var ct = deadline.Token;
        var pushes = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        var read = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        session.OnPush += p => pushes.TrySetResult(p.Topic == "sample");
        session.OnRead += (kind, view) => read.TrySetResult(kind == "state" && view.Exists);
        await session.ConnectAsync(ct);
        var first = session.SendAsync(Request(7, 70), ct);
        var second = session.SendAsync(Request(8, 80), ct);
        var a = await ports[0].Requests.Reader.ReadAsync(ct);
        var b = await ports[0].Requests.Reader.ReadAsync(ct);
        Assert(a.Seq != 0 && b.Seq != 0 && a.Seq != b.Seq);
        ports[0].Write(new ServerFrame { Push = new Push { Topic = "sample", Payload = Any.Pack(new Std.Reply()) } });
        ports[0].Write(Result(b));
        ports[0].Write(Result(a));
        Assert((await first).Packets[1].Packet.Head.Echo == 70);
        Assert((await second).Packets[1].Packet.Head.Echo == 80);
        Assert(await pushes.Task.WaitAsync(ct));
        var throttled = session.SendAsync(Request(9, 90), ct);
        var original = await ports[0].Requests.Reader.ReadAsync(ct);
        ports[0].Write(new ServerFrame { Seq = original.Seq, Error = new Error { Code = "RESOURCE_EXHAUSTED" } });
        var retried = await ports[0].Requests.Reader.ReadAsync(ct);
        Assert(original.Seq != retried.Seq && original.Execute.Command.Equals(retried.Execute.Command));
        ports[0].Write(Result(retried));
        Assert((await throttled).Packets[1].Packet.Head.Echo == 90);
        ports[0].Close();
        Assert(await read.Task.WaitAsync(ct));
        Console.WriteLine("protocol contract passed");
    }

    sealed class FakePort : Demo.Gameplay.IGameNetwork
    {
        public readonly Channel<ClientFrame> Requests = Channel.CreateUnbounded<ClientFrame>();
        readonly Channel<byte[]> responses = Channel.CreateUnbounded<byte[]>();

        public Task ConnectAsync(Uri endpoint, CancellationToken ct)
        {
            Assert(endpoint.Scheme == "ws" && endpoint.AbsolutePath == StandardGameSession.ConnectPath);
            return Task.CompletedTask;
        }

        public Task SendAsync(ReadOnlyMemory<byte> data, CancellationToken ct)
        {
            var frame = ClientFrame.Parser.ParseFrom(data.ToArray());
            if (frame.Hello != null)
            {
                Assert(frame.Seq != 0 && frame.Hello.AccessToken == "synthetic");
                Write(new ServerFrame { Seq = frame.Seq, Welcome = new Welcome { PlayerId = "player" } });
            }
            else if (frame.Read != null)
                Write(new ServerFrame { Seq = frame.Seq, Read = new Server.ReadReply { Exists = true } });
            else
                Requests.Writer.TryWrite(frame);
            return Task.CompletedTask;
        }

        public async Task<ReadOnlyMemory<byte>?> ReceiveAsync(CancellationToken ct)
        {
            if (await responses.Reader.WaitToReadAsync(ct) && responses.Reader.TryRead(out var raw)) return raw;
            return null;
        }

        public void Write(ServerFrame frame) => responses.Writer.TryWrite(frame.ToByteArray());
        public void Close() => responses.Writer.TryComplete();
        public Task DisconnectAsync(CancellationToken ct) { Close(); return Task.CompletedTask; }
    }
}
