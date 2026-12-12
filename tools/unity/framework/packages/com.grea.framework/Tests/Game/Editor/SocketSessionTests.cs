using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Grea.Game.Contracts;
using NUnit.Framework;

namespace Grea.Game.Tests
{
    public sealed class SocketSessionTests
    {
        sealed class Channel : ISocketChannel
        {
            public int ReadyState { get; set; }
            public readonly List<string> Sent = new List<string>();
            public bool ClosedByClient;
            public Action OnOpened, OnFailed;
            public Action<byte[]> OnReceived;
            public void Send(byte[] data) => Sent.Add(Encoding.UTF8.GetString(data));
            public void Close() => ClosedByClient = true;
            public Action Opened { set => OnOpened = value; }
            public Action Failed { set => OnFailed = value; }
            public Action<byte[]> Received { set => OnReceived = value; }
            public void Open() { ReadyState = 1; OnOpened?.Invoke(); }
        }

        sealed class Message : ISocketMessage
        {
            public object Source { get; set; }
            public double Ack { get; set; }
            public double Seq { get; set; }
            public object SeqValue => Seq;
            public double Resp { get; set; }
            public SocketMessageKind Kind { get; set; }
            public double Code { get; set; }
            public object AnsweredRequest;
            public void Answers(object request, double roundTripMs) => AnsweredRequest = request;
        }

        sealed class Host : ISocketHost
        {
            public long Clock = 1000;
            public int Network = 1;
            public readonly List<Channel> Channels = new List<Channel>();
            public readonly List<string> Events = new List<string>();
            public readonly Dictionary<string, Message> Messages = new Dictionary<string, Message>();
            public readonly List<bool> Restores = new List<bool>();
            public readonly List<int> Attempts = new List<int>();
            public long Now => Clock;
            public int NetworkState() => Network;
            public ISocketChannel Open(int attempt, bool restore, double receivedSeq)
            {
                Restores.Add(restore);
                Attempts.Add(attempt);
                var channel = new Channel();
                Channels.Add(channel);
                return channel;
            }
            public void SessionReset() { }
            public byte[] EncodeRequest(object request, object ack, int seq, double time) => Encoding.UTF8.GetBytes(request + ":" + seq + ":" + ack);
            public byte[] EncodeHeartbeat(object ack) => Encoding.UTF8.GetBytes("hb:" + ack);
            public ISocketMessage Decode(byte[] data) => Messages[Encoding.UTF8.GetString(data)];
            public object Result(SocketResult result, string message) => result.ToString();
            public void Connected() => Events.Add("connected");
            public Action<string> OnDelivered;
            public void Delivered(ISocketMessage message) { Events.Add("got " + message.Source); OnDelivered?.Invoke((string)message.Source); }
            public void Closed(object reason) => Events.Add("closed " + (reason ?? "null"));
            public void Log(string level, string message) { }
            // A message the server sends, as bytes the channel receives.
            public byte[] Server(string name, double seq, double resp = 0, double ack = 0, SocketMessageKind kind = SocketMessageKind.Normal, double code = 0)
            {
                Messages[name] = new Message { Source = name, Seq = seq, Resp = resp, Ack = ack, Kind = kind, Code = code };
                return Encoding.UTF8.GetBytes(name);
            }
            public void Pass(SocketSession session, int frames, long step = 100)
            {
                for (int i = 0; i < frames; i++) { Clock += step; session.Update(); }
            }
        }

        static SocketSettings Quick() => new SocketSettings
        {
            ConnectTimeoutTotal = 100000, ConnectTimeoutOnce = 100000, ConnectRetryMinInterval = 0,
            HeartbeatInterval = 100000, HeartbeatTimeout = 100000,
        };

        static (Host, SocketSession, Channel) Running(SocketSettings settings = null, bool direct = false)
        {
            var host = new Host();
            var session = new SocketSession(host, settings ?? Quick());
            var connected = session.Connect(direct);
            host.Pass(session, 1);
            var channel = host.Channels.Single();
            channel.Open();
            Assert.IsTrue(connected.IsCompleted && connected.Result, "connected once the channel opens");
            Assert.IsTrue(session.Connected);
            return (host, session, channel);
        }

        [Test]
        public void A_reply_settles_its_request_and_earlier_ones_without_a_reply_skip()
        {
            var (host, session, channel) = Running();
            var first = session.SendAsync("a");
            var second = session.SendAsync("b");
            CollectionAssert.AreEqual(new[] { "a:1:0", "b:2:0" }, channel.Sent);
            channel.OnReceived(host.Server("reply-b", seq: 1, resp: 2, ack: 2));
            Assert.AreEqual("Skip", first.Result, "a request before the answered one got no reply of its own");
            Assert.AreEqual("reply-b", second.Result);
            Assert.AreEqual("b", ((Message)host.Messages["reply-b"]).AnsweredRequest);
            session.Send("c");
            Assert.AreEqual("c:3:1", channel.Sent.Last(), "the next request carries the acknowledgement");
            CollectionAssert.Contains(host.Events, "got reply-b");
        }

        [Test]
        public void Messages_are_delivered_in_seq_order_and_a_gap_that_does_not_fill_reconnects()
        {
            var settings = Quick();
            settings.ReorderTimeout = 250;
            var (host, session, channel) = Running(settings);
            channel.OnReceived(host.Server("two", seq: 2));
            Assert.IsFalse(host.Events.Contains("got two"), "a message after a gap waits");
            channel.OnReceived(host.Server("one", seq: 1));
            CollectionAssert.AreEqual(new[] { "got one", "got two" }, host.Events.Where(e => e.StartsWith("got ")).ToArray());
            channel.OnReceived(host.Server("four", seq: 4));
            host.Pass(session, 4);
            Assert.AreEqual(2, host.Channels.Count, "the gap did not fill: the session reconnects");
            Assert.IsTrue(host.Restores[1]);
        }

        [Test]
        public void Silence_reconnects_and_unacknowledged_requests_are_sent_again()
        {
            var settings = Quick();
            settings.HeartbeatTimeout = 250;
            var (host, session, channel) = Running(settings);
            session.Send("x");
            session.Send("y");
            channel.OnReceived(host.Server("ok", seq: 1, ack: 1));
            host.Pass(session, 4);
            Assert.IsTrue(channel.ClosedByClient, "a silent connection is dropped");
            var again = host.Channels[1];
            again.Open();
            session.Update();
            CollectionAssert.AreEqual(new[] { "y:2:0" }, again.Sent, "what the server acknowledged is not sent again");
        }

        [Test]
        public void Heartbeats_carry_the_pending_acknowledgement()
        {
            var settings = Quick();
            settings.HeartbeatInterval = 150;
            var (host, session, channel) = Running(settings);
            channel.OnReceived(host.Server("push", seq: 1));
            host.Pass(session, 2);
            Assert.AreEqual("hb:1", channel.Sent.Last());
            host.Pass(session, 2);
            Assert.AreEqual("hb:0", channel.Sent.Last(), "an acknowledgement goes out once");
        }

        [Test]
        public void A_connection_that_never_opens_times_out_and_a_direct_session_closes_on_error()
        {
            var settings = Quick();
            settings.ConnectTimeoutTotal = 250;
            var host = new Host();
            var session = new SocketSession(host, settings);
            var connected = session.Connect();
            host.Pass(session, 5);
            Assert.IsTrue(connected.IsCompleted && !connected.Result);
            Assert.AreEqual(SocketState.Error, session.State);
            CollectionAssert.Contains(host.Events, "closed Timeout");

            var (direct, live, channel) = Running(direct: true);
            var pending = live.SendAsync("q");
            channel.OnFailed();
            live.Update();
            Assert.AreEqual(SocketState.Error, live.State, "a direct session does not reconnect");
            Assert.AreEqual("Canceled", pending.Result);
            Assert.AreEqual(1, direct.Channels.Count);
        }

        [Test]
        public void Framed_channels_split_large_messages_and_join_them_again()
        {
            var raw = new Channel { ReadyState = 1 };
            var framed = new FramedSocketChannel(raw, 4, 0x4d4d4d4d);
            framed.Send(Encoding.UTF8.GetBytes("abcdefghij"));
            Assert.AreEqual(4, raw.Sent.Count, "header, then chunks of four bytes");
            byte[] joined = null;
            int parts = 0;
            framed.Received = data => joined = data;
            framed.Frame = () => parts++;
            var header = new byte[8];
            BitConverter.GetBytes(0x4d4d4d4du).CopyTo(header, 0);
            BitConverter.GetBytes(10u).CopyTo(header, 4);
            raw.OnReceived(header);
            raw.OnReceived(Encoding.UTF8.GetBytes("abcd"));
            raw.OnReceived(Encoding.UTF8.GetBytes("efghij"));
            Assert.AreEqual("abcdefghij", Encoding.UTF8.GetString(joined));
            Assert.AreEqual(2, parts, "each partial chunk is a sign of life");
            raw.OnReceived(Encoding.UTF8.GetBytes("small"));
            Assert.AreEqual("small", Encoding.UTF8.GetString(joined));
        }

        [Test]
        public void An_attempt_that_does_not_open_in_time_is_retried_and_retries_keep_their_minimum_interval()
        {
            var settings = Quick();
            settings.ConnectTimeoutOnce = 300;
            settings.RetryAfterOpenTimeout = 200;
            var host = new Host();
            var session = new SocketSession(host, settings);
            var connected = session.Connect(false);
            host.Pass(session, 1);
            Assert.AreEqual(1, host.Channels.Count);
            host.Pass(session, 3);
            Assert.AreEqual(1, host.Channels.Count, "still within the attempt's timeout");
            host.Pass(session, 1);
            Assert.IsTrue(host.Channels[0].ClosedByClient, "an attempt that did not open in time is dropped");
            Assert.AreEqual(1, host.Channels.Count, "and tried again only after RetryAfterOpenTimeout");
            host.Pass(session, 3);
            Assert.AreEqual(2, host.Channels.Count);
            CollectionAssert.AreEqual(new[] { 1, 2 }, host.Attempts, "the host is told which attempt this is");
            host.Channels[1].Open();
            Assert.IsTrue(connected.Result);

            // A failed attempt is retried at once, but never sooner than ConnectRetryMinInterval after the last one.
            settings = Quick();
            settings.ConnectRetryMinInterval = 1000;
            host = new Host();
            session = new SocketSession(host, settings);
            session.Connect(false);
            host.Pass(session, 1);
            host.Channels[0].OnFailed();
            host.Pass(session, 8);
            Assert.AreEqual(1, host.Channels.Count, "within the minimum interval");
            host.Pass(session, 3);
            Assert.AreEqual(2, host.Channels.Count);
        }

        [Test]
        public void Sending_and_delivering_stop_at_the_per_update_limits_and_continue_on_the_next_update()
        {
            var settings = Quick();
            settings.MaxSendOnce = 2;
            settings.MaxReceiveOnce = 2;
            var host = new Host();
            var session = new SocketSession(host, settings);
            session.Connect(false);
            host.Pass(session, 1);
            var channel = host.Channels.Single();
            // Requests made before the connection opens wait in the queue.
            for (int i = 1; i <= 5; i++) session.Send("r" + i);
            channel.Open();
            var sent = new List<int>();
            for (int i = 0; i < 4; i++) { int before = channel.Sent.Count; host.Pass(session, 1); sent.Add(channel.Sent.Count - before); }
            CollectionAssert.AreEqual(new[] { "r1", "r2", "r3", "r4", "r5" }, channel.Sent.Select(x => x.Split(':')[0]).ToArray(), "all of them, in order");

            CollectionAssert.AreEqual(new[] { 2, 2, 1, 0 }, sent, "at most MaxSendOnce per update: two, two, then the last");

            // While running, a message is delivered as it arrives. Messages that arrive during a delivery (a handler
            // that makes the server answer at once) wait, and are delivered at most MaxReceiveOnce per update.
            host = new Host();
            session = new SocketSession(host, settings);
            session.Connect(false);
            host.Pass(session, 1);
            channel = host.Channels.Single();
            channel.Open();
            var live = channel;
            host.OnDelivered = name => { if (name == "m1") for (int seq = 2; seq <= 6; seq++) live.OnReceived(host.Server("m" + seq, seq: seq)); };
            int Got() => host.Events.Count(e => e.StartsWith("got "));
            channel.OnReceived(host.Server("m1", seq: 1));
            var counts = new List<int> { Got() };
            for (int i = 0; i < 3; i++) { int before = Got(); host.Pass(session, 1); counts.Add(Got() - before); }
            CollectionAssert.AreEqual(new[] { 2, 2, 2, 0 }, counts, "m1 and one more at once, then two per update");
            CollectionAssert.AreEqual(new[] { "got m1", "got m2", "got m3", "got m4", "got m5", "got m6" }, host.Events.Where(e => e.StartsWith("got ")).ToArray());
        }
    }
}
