using System;
using System.Collections.Generic;
using System.Threading.Tasks;

namespace Grea.Game.Contracts
{
    // What the gateway needs from the game: the socket and HTTP transports, the online check, a timer, and the
    // value a failed request answers with.
    public interface INetworkGatewayHost
    {
        // Runs an action after the current synchronous work (a promise reaction when bridging a source runtime).
        void Enqueue(Action job);
        bool Online();
        double Now { get; }
        IDisposable Every(double milliseconds, Action tick);
        void NetworkChanged(bool online, bool previous, double timestamp);

        bool SocketConnected { get; }
        bool SocketHasConnection { get; }
        // The socket's connection is idle or failed.
        bool SocketIdleOrError { get; }
        // Whether there is a socket to send on (a missing one is reported, then the request fails softly).
        bool HasSocket { get; }
        bool HasHttp { get; }
        void ReportMissingSocket();
        // Completes when the socket next reports itself connected.
        Task WaitConnectedSignal();

        Task<object> SocketRequest(object request);
        Task<object> HttpRequest(object request);
        // What a request that failed or could not be sent answers with.
        object NetError();
    }

    // A game's network manager rules: commands registered as single run once at a time and every caller shares the
    // reply in flight; failed or impossible requests answer the host's NetError instead of failing; waiting for the
    // connection repeats until the socket is connected; the online state is polled every second and changes are
    // announced. Requests and replies are the project's values; the gateway does not read them.
    public sealed class NetworkGateway
    {
        readonly INetworkGatewayHost host;
        readonly HashSet<string> singleCommands = new HashSet<string>(StringComparer.Ordinal);
        readonly Dictionary<string, Task<object>> inFlight = new Dictionary<string, Task<object>>(StringComparer.Ordinal);
        bool? lastOnline;
        IDisposable watcher;

        public NetworkGateway(INetworkGatewayHost host) { this.host = host ?? throw new ArgumentNullException(nameof(host)); }

        JobAwaitable Wait(Task task) => new JobAwaitable(host.Enqueue, task);
        JobAwaitable<T> Wait<T>(Task<T> task) => new JobAwaitable<T>(host.Enqueue, task);

        public bool? LastOnline => lastOnline;
        public bool IsSingle(string command) => command != null && singleCommands.Contains(command);
        public void RegisterSingle(string command)
        {
            if (!string.IsNullOrEmpty(command)) singleCommands.Add(command);
        }

        // Lost: no connection, or the connection is idle or failed.
        public bool IsLost => !host.SocketHasConnection || host.SocketIdleOrError;
        public bool NeedWaitConnected => !host.SocketConnected;

        // Starts polling the online state once; each change is announced with the state before it.
        public void WatchOnline()
        {
            if (lastOnline.HasValue) return;
            lastOnline = host.Online();
            watcher = host.Every(1000, () =>
            {
                bool online = host.Online();
                if (online == lastOnline) return;
                bool previous = lastOnline ?? online;
                lastOnline = online;
                host.NetworkChanged(online, previous, host.Now);
            });
        }

        public void StopWatching()
        {
            watcher?.Dispose();
            watcher = null;
            lastOnline = null;
        }

        public async Task WaitConnected()
        {
            while (NeedWaitConnected) await Wait(host.WaitConnectedSignal());
        }

        public Task<object> SendSocket(object request, string command)
        {
            if (!host.HasSocket) host.ReportMissingSocket();
            return Shared(command, () => Answer(host.SocketRequest(request)));
        }

        public Task<object> SendHttp(object request, string command) =>
            Shared(command, () => host.HasHttp ? Answer(host.HttpRequest(request)) : Task.FromResult(host.NetError()));

        // Requests that are never shared.
        public Task<object> WaitSocket(object request) => Answer(host.SocketRequest(request));
        public Task<object> WaitHttp(object request) => host.HasHttp ? Answer(host.HttpRequest(request)) : Task.FromResult(host.NetError());

        // A request that fails answers NetError. The request is sent before this waits, as the source sends it: a
        // transport that throws while sending throws to the caller.
        async Task<object> Answer(Task<object> request)
        {
            try { return await Wait(request); }
            catch (Exception) { return host.NetError(); }
        }

        // A single command already in flight hands back the same reply.
        Task<object> Shared(string command, Func<Task<object>> send)
        {
            if (!IsSingle(command)) return send();
            if (inFlight.TryGetValue(command, out var running)) return running;
            var reply = Finish(command, send());
            if (!reply.IsCompleted) inFlight[command] = reply;
            return reply;
        }

        async Task<object> Finish(string command, Task<object> reply)
        {
            try { return await Wait(reply); }
            finally { inFlight.Remove(command); }
        }
    }
}
