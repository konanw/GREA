using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using Grea.Game.Contracts;
using NUnit.Framework;

namespace Grea.Game.Tests
{
    public sealed class NetworkGatewayTests
    {
        sealed class Host : INetworkGatewayHost
        {
            readonly Queue<Action> jobs = new Queue<Action>();
            public readonly List<TaskCompletionSource<object>> Sent = new List<TaskCompletionSource<object>>();
            public readonly List<string> Changes = new List<string>();
            public Action Tick;
            public bool IsOnline = true, Connected, Socket = true, Http = true;
            public int Missing;
            public TaskCompletionSource<bool> Signal = new TaskCompletionSource<bool>();
            public void Enqueue(Action job) => jobs.Enqueue(job);
            public void Pump() { while (jobs.Count > 0) jobs.Dequeue()(); }
            public bool Online() => IsOnline;
            public double Now => 5;
            public IDisposable Every(double milliseconds, Action tick) { Tick = tick; return null; }
            public void NetworkChanged(bool online, bool previous, double timestamp) => Changes.Add(online + "<-" + previous);
            public bool SocketConnected => Connected;
            public bool SocketHasConnection => Connected;
            public bool SocketIdleOrError => !Connected;
            public bool HasSocket => Socket;
            public bool HasHttp => Http;
            public void ReportMissingSocket() => Missing++;
            public Task WaitConnectedSignal() => Signal.Task;
            public Task<object> SocketRequest(object request)
            {
                var reply = new TaskCompletionSource<object>();
                Sent.Add(reply);
                return reply.Task;
            }
            public Task<object> HttpRequest(object request) => SocketRequest(request);
            public object NetError() => "net error";
        }

        [Test]
        public void A_single_command_shares_the_reply_in_flight_and_runs_again_after_it()
        {
            var host = new Host();
            var gateway = new NetworkGateway(host);
            gateway.RegisterSingle("login");
            var first = gateway.SendSocket("a", "login");
            var second = gateway.SendSocket("b", "login");
            Assert.AreEqual(1, host.Sent.Count, "one request in flight for both callers");
            var other = gateway.SendSocket("c", "move");
            var again = gateway.SendSocket("d", "move");
            Assert.AreEqual(3, host.Sent.Count, "commands not registered as single each send");
            host.Sent[0].SetResult("ok");
            host.Pump();
            Assert.AreEqual("ok", first.Result);
            Assert.AreEqual("ok", second.Result);
            gateway.SendSocket("e", "login");
            Assert.AreEqual(4, host.Sent.Count, "after the reply the command sends again");
            host.Sent[1].SetException(new InvalidOperationException("closed"));
            host.Pump();
            Assert.AreEqual("net error", other.Result, "a failed request answers the net error");
            host.Http = false;
            Assert.AreEqual("net error", gateway.SendHttp("f", "pay").Result, "no HTTP transport answers it at once");
            host.Socket = false;
            gateway.SendSocket("g", "move");
            Assert.AreEqual(1, host.Missing, "a missing socket is reported");
        }

        [Test]
        public void Online_changes_are_announced_once_and_waiting_lasts_until_connected()
        {
            var host = new Host();
            var gateway = new NetworkGateway(host);
            gateway.WatchOnline();
            host.Tick();
            host.IsOnline = false;
            host.Tick();
            host.Tick();
            host.IsOnline = true;
            host.Tick();
            CollectionAssert.AreEqual(new[] { "False<-True", "True<-False" }, host.Changes);
            Assert.IsTrue(gateway.IsLost);
            var waiting = gateway.WaitConnected();
            host.Signal.SetResult(true);
            host.Signal = new TaskCompletionSource<bool>();
            host.Pump();
            Assert.IsFalse(waiting.IsCompleted, "a signal while still not connected keeps waiting");
            host.Connected = true;
            host.Signal.SetResult(true);
            host.Pump();
            Assert.IsTrue(waiting.IsCompleted);
            Assert.IsFalse(gateway.IsLost);
        }
    }
}
