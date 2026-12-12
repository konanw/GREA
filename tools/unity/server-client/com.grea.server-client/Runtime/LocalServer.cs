using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using Google.Protobuf.WellKnownTypes;

namespace Grea.ServerClient
{
    /// <summary>
    /// Starts and stops the local-profile game server packaged with the client
    /// (<c>&lt;server&gt; companion -bundle &lt;dir&gt; -data &lt;dir&gt; -watch-stdin</c>).
    /// The server prints one line <c>GREA_SERVER_READY {json}</c> when it serves;
    /// closing its stdin stops it. One data directory serves one running server.
    /// </summary>
    public sealed class LocalServer : IDisposable
    {
        public const string ReadyPrefix = "GREA_SERVER_READY ";

        readonly Process process;
        int disposed;

        /// <summary>Client base URL, for example http://127.0.0.1:53111.</summary>
        public string Url { get; private set; }
        /// <summary>Bound host:port when the companion enables TCP.</summary>
        public string TcpAddress { get; private set; }
        /// <summary>Client config version the server runs with.</summary>
        public string ConfigVersion { get; private set; }
        public string Realm { get; private set; }
        /// <summary>The companion credential (sign in with provider "companion").</summary>
        public string Credential { get; private set; }
        /// <summary>Raised on the thread pool when the server process exits.</summary>
        public event Action<int> Exited;

        LocalServer(Process process) { this.process = process; }

        /// <summary>
        /// Launches the server and waits for its ready line. <paramref name="executable"/>,
        /// <paramref name="bundle"/> and <paramref name="data"/> must be absolute paths.
        /// </summary>
        public static async Task<LocalServer> StartAsync(string executable, string bundle, string data, TimeSpan timeout, CancellationToken cancel = default)
        {
            if (!Path.IsPathRooted(executable) || !Path.IsPathRooted(bundle) || !Path.IsPathRooted(data))
                throw new ArgumentException("executable, bundle and data must be absolute paths");
            Directory.CreateDirectory(data);
            var start = new ProcessStartInfo
            {
                FileName = executable,
                Arguments = $"companion -bundle {Quote(bundle)} -data {Quote(data)} -watch-stdin",
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                WorkingDirectory = data,
            };
            var process = new Process { StartInfo = start, EnableRaisingEvents = true };
            var server = new LocalServer(process);
            var ready = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
            var errors = new System.Text.StringBuilder();
            process.OutputDataReceived += (_, e) =>
            {
                if (e.Data != null && e.Data.StartsWith(ReadyPrefix, StringComparison.Ordinal))
                    ready.TrySetResult(e.Data.Substring(ReadyPrefix.Length));
            };
            process.ErrorDataReceived += (_, e) =>
            {
                if (e.Data != null && errors.Length < 8192) errors.AppendLine(e.Data);
            };
            process.Exited += (_, __) =>
            {
                ready.TrySetException(new InvalidOperationException("local server exited before it was ready: " + errors));
                server.Exited?.Invoke(SafeExitCode(process));
            };
            if (!process.Start()) throw new InvalidOperationException("local server did not start");
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            using (var limit = CancellationTokenSource.CreateLinkedTokenSource(cancel))
            {
                limit.CancelAfter(timeout);
                using (limit.Token.Register(() => ready.TrySetCanceled()))
                {
                    string line;
                    try { line = await ready.Task.ConfigureAwait(false); }
                    catch { server.Dispose(); throw; }
                    var facts = Struct.Parser.ParseJson(line);
                    server.Url = facts.Fields["url"].StringValue;
                    if (facts.Fields.TryGetValue("tcpAddress", out var tcpAddress)) server.TcpAddress = tcpAddress.StringValue;
                    server.ConfigVersion = facts.Fields["configVersion"].StringValue;
                    server.Realm = facts.Fields["realm"].StringValue;
                    server.Credential = File.ReadAllText(facts.Fields["credentialFile"].StringValue).Trim();
                }
            }
            return server;
        }

        static string Quote(string path) => "\"" + path.Replace("\"", "\\\"") + "\"";

        static int SafeExitCode(Process p)
        {
            try { return p.ExitCode; } catch { return -1; }
        }

        /// <summary>Stops the server: stdin closes, it shuts down in order; killed after 10 s.</summary>
        public void Dispose()
        {
            if (Interlocked.Exchange(ref disposed, 1) == 1) return;
            try
            {
                if (!process.HasExited)
                {
                    process.StandardInput.Close();
                    if (!process.WaitForExit(10000)) process.Kill();
                }
            }
            catch (InvalidOperationException) { }
            finally { process.Dispose(); }
        }
    }
}
