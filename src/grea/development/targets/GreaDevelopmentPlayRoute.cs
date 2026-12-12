// GREA development play probe: optional network route. When GREA_DEVELOPMENT_PLAY_ROUTE names a route file, the
// recovered client's XMLHttpRequest and WebSocket hosts (CreatorHttpRequests / CreatorWebSockets, bound through their
// SetApplicationTransport) are sent to one local loopback server instead of their original origins. Paths outside the
// route stay unconnected. Compiled only inside the Unity Editor.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Net.WebSockets;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

namespace GreaDevelopment.PlayProbe
{
    public static class GreaPlayRoute
    {
        [Serializable]
        class Route
        {
            public string baseUrl, header, credentialFile, contentType;
            public string[] httpPaths = new string[0], socketPaths = new string[0], forwardHeaders = new string[0];
        }

        public static string Status { get; private set; } = "off";
        public static int Requests, Sockets, Refused;

        static Route route;
        static Uri origin;
        static string credential;
        static HttpClient client;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        static void Install()
        {
            Requests = Sockets = Refused = 0;
            var file = Environment.GetEnvironmentVariable("GREA_DEVELOPMENT_PLAY_ROUTE");
            if (string.IsNullOrEmpty(file)) { Status = "off"; return; }
            try
            {
                route = JsonUtility.FromJson<Route>(File.ReadAllText(file));
                origin = new Uri(route.baseUrl);
                if (origin.Scheme != "http" || !IPAddress.TryParse(origin.Host, out var address) || !IPAddress.IsLoopback(address))
                    throw new InvalidDataException("Route base must be a loopback http URL");
                credential = string.IsNullOrEmpty(route.credentialFile) ? null : File.ReadAllText(route.credentialFile).Trim();
                client = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false, UseCookies = false });
                var http = Bind("CreatorHttpRequests", typeof(Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>>),
                    (Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>>)Send);
                var socket = Bind("CreatorWebSockets", typeof(Func<Uri, IReadOnlyList<string>, CancellationToken, Task<WebSocket>>),
                    (Func<Uri, IReadOnlyList<string>, CancellationToken, Task<WebSocket>>)Connect);
                Status = "http=" + http + " socket=" + socket;
            }
            catch (Exception error) { Status = "failed: " + error.Message; }
            Debug.Log("[GREA play probe] route " + Status);
        }

        static int Bind(string typeName, Type parameter, Delegate handler)
        {
            int bound = 0;
            foreach (var assembly in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] types;
                try { types = assembly.GetTypes(); } catch (ReflectionTypeLoadException error) { types = error.Types.Where(t => t != null).ToArray(); }
                foreach (var type in types.Where(t => t.Name == typeName))
                {
                    var method = type.GetMethod("SetApplicationTransport", BindingFlags.Public | BindingFlags.Static, null, new[] { parameter }, null);
                    if (method == null) continue;
                    method.Invoke(null, new object[] { handler });
                    bound++;
                }
            }
            return bound;
        }

        static bool Allowed(string[] paths, string path) => paths == null || paths.Length == 0 || paths.Contains(path);

        static async Task<HttpResponseMessage> Send(HttpRequestMessage source, CancellationToken cancellation)
        {
            if (!Allowed(route.httpPaths, source.RequestUri.AbsolutePath))
            {
                Interlocked.Increment(ref Refused);
                throw new HttpRequestException("Route not connected by the GREA play probe: " + source.RequestUri.AbsolutePath);
            }
            var raw = source.Content == null ? Array.Empty<byte>() : await source.Content.ReadAsByteArrayAsync().ConfigureAwait(false);
            var request = new HttpRequestMessage(source.Method, new Uri(origin, source.RequestUri.PathAndQuery));
            if (source.Content != null || raw.Length > 0)
            {
                request.Content = new ByteArrayContent(raw);
                var type = string.IsNullOrEmpty(route.contentType) ? source.Content?.Headers.ContentType?.ToString() : route.contentType;
                if (!string.IsNullOrEmpty(type)) request.Content.Headers.TryAddWithoutValidation("Content-Type", type);
            }
            foreach (var name in route.forwardHeaders ?? new string[0])
                if (source.Headers.TryGetValues(name, out var values)) request.Headers.TryAddWithoutValidation(name, values);
            if (credential != null) request.Headers.TryAddWithoutValidation(route.header, credential);
            Interlocked.Increment(ref Requests);
            return await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation).ConfigureAwait(false);
        }

        static async Task<WebSocket> Connect(Uri source, IReadOnlyList<string> protocols, CancellationToken cancellation)
        {
            if (!Allowed(route.socketPaths, source.AbsolutePath))
            {
                Interlocked.Increment(ref Refused);
                throw new InvalidOperationException("Socket route not connected by the GREA play probe: " + source.AbsolutePath);
            }
            var target = new UriBuilder(origin) { Scheme = "ws", Path = source.AbsolutePath, Query = source.Query.TrimStart('?') }.Uri;
            var socket = new ClientWebSocket();
            try
            {
                socket.Options.Proxy = null;
                if (credential != null) socket.Options.SetRequestHeader(route.header, credential);
                foreach (var protocol in protocols ?? new string[0]) socket.Options.AddSubProtocol(protocol);
                await socket.ConnectAsync(target, cancellation).ConfigureAwait(false);
                Interlocked.Increment(ref Sockets);
                return socket;
            }
            catch { socket.Dispose(); throw; }
        }
    }
}
