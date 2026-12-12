using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using RequestFunction = @@NAMESPACE@@.@@ADAPTER@@Function;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using static Grea.CreatorNetworkEvents;

namespace Grea
{
    public static class CreatorHttpRequests
    {
        const int Unsent = 0, Opened = 1, HeadersReceived = 2, Loading = 3, Done = 4;
        static readonly string[] StateNames = { "UNSENT", "OPENED", "HEADERS_RECEIVED", "LOADING", "DONE" };
        static readonly HashSet<Request> Active = new HashSet<Request>();
        static readonly Regex Token = new Regex(@"\A[!#$%&'*+.^_`|~0-9a-zA-Z-]+\z");
        static readonly Regex Forbidden = new Regex(@"\A(?:connection|content-length|cookie2?|expect|host|keep-alive|origin|referer|te|trailer|transfer-encoding|upgrade|via|access-control-request-.*|proxy-.*|sec-.*)\z",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
        static HttpClient direct, credentialed;
        static Uri approvedOrigin, documentUrl;
        static Func<HttpRequestMessage,CancellationToken,Task<HttpResponseMessage>> applicationTransport;

        // An application can bind its own authority contract before the first source scene.
        public static void SetApplicationTransport(Func<HttpRequestMessage,CancellationToken,Task<HttpResponseMessage>> send)
        {
            applicationTransport = send;
        }

        public static void Open(string launchUrl)
        {
            Close();
            approvedOrigin = HttpUri(Environment.GetEnvironmentVariable("GREA_RECOVERY_HTTP_ORIGIN"));
            documentUrl = HttpUri(launchUrl) ?? approvedOrigin;
            var ctor = new RequestFunction(0, (receiver, args, function) => {
                var instance = receiver as Record;
                if (instance == null || !V.InstanceOf(instance, function))
                    throw V.ThrowError("TypeError", "XMLHttpRequest requires new");
                instance.Slot = new Request(instance);
                return V.Undefined;
            });
            ctor.Properties.DefineData("name", "XMLHttpRequest", false, false, true);
            var prototype = (Record)ctor.ReadProperty("prototype");
            for (int index = 0; index < StateNames.Length; index++)
            {
                prototype.DefineData(StateNames[index], index, false, true, false);
                ctor.Properties.DefineData(StateNames[index], index, false, true, false);
            }
            prototype.DefineHidden("open", Method(2, (x, a) => x.Open(a)));
            prototype.DefineHidden("send", Method(0, (x, a) => x.Send(Arg(a, 0))));
            prototype.DefineHidden("abort", Method(0, (x, a) => x.Abort()));
            prototype.DefineHidden("setRequestHeader", Method(2, (x, a) => x.SetHeader(V.ToStringValue(Arg(a, 0)), V.ToStringValue(Arg(a, 1)))));
            prototype.DefineHidden("getResponseHeader", V.HostFunction(1, (r, a) => Of(r).Headers.TryGetValue(V.ToStringValue(Arg(a, 0)), out var value) ? value : null));
            prototype.DefineHidden("getAllResponseHeaders", V.HostFunction(0, (r, a) => string.Concat(Of(r).Headers.OrderBy(p => p.Key, StringComparer.Ordinal).Select(p => p.Key + ": " + p.Value + "\r\n"))));
            prototype.DefineHidden("overrideMimeType", Method(1, (x, a) => {
                if (x.State >= Loading) throw StateError();
                x.Mime = V.ToStringValue(Arg(a, 0));
            }));
            prototype.DefineHidden("addEventListener", Method(2, (x, a) => x.Add(a)));
            prototype.DefineHidden("removeEventListener", Method(2, (x, a) => x.Remove(a)));
            Property(prototype, "readyState", x => x.State);
            Property(prototype, "status", x => x.Status);
            Property(prototype, "statusText", x => x.StatusText);
            Property(prototype, "responseURL", x => x.ResponseUrl);
            Property(prototype, "responseType", x => x.ResponseType, (x, value) => x.SetResponseType(V.ToStringValue(value)));
            Property(prototype, "timeout", x => x.Timeout, (x, value) => {
                double n = V.ToInteger(value);
                x.Timeout = double.IsInfinity(n) ? 0 : (n % 4294967296d + 4294967296d) % 4294967296d;
            });
            Property(prototype, "withCredentials", x => x.WithCredentials, (x, value) => {
                if (x.State > Opened || x.Current != null) throw StateError();
                x.WithCredentials = V.Truth(value);
            });
            Property(prototype, "responseText", x => x.ReadText());
            Property(prototype, "response", x => x.Response());
            Property(prototype, "responseXML", x => null);
            foreach (var name in new [] { "readystatechange", "loadstart", "progress", "load", "error", "timeout", "abort", "loadend" })
                Property(prototype, "on" + name, x => x.Handler(name), (x, value) => x.SetHandler(name, value));
            V.BindHostPath("XMLHttpRequest", ctor);
            V.BindHostPath("window.XMLHttpRequest", ctor);
            V.BindHostPath("GameGlobal.XMLHttpRequest", ctor);
        }

        public static void Advance()
        {
            foreach (var request in Active.ToArray()) request.Poll();
        }

        public static void Close()
        {
            foreach (var request in Active.ToArray()) request.Detach(true);
            direct?.Dispose(); direct = null;
            credentialed?.Dispose(); credentialed = null;
        }

        static Exception StateError() => V.ThrowError("InvalidStateError", "XMLHttpRequest is in the wrong state");
        static Request Of(object receiver) => (receiver as Record)?.Slot as Request
            ?? throw V.ThrowError("TypeError", "Invalid XMLHttpRequest receiver");
        static RequestFunction Method(int arity, Action<Request,object[]> call) =>
            V.HostFunction(arity, (receiver, args) => { call(Of(receiver), args); return V.Undefined; });
        static void Property(Record prototype, string name, Func<Request,object> read, Action<Request,object> write = null)
        {
            prototype.DefineAccessor(name, V.HostFunction(0, (receiver, args) => read(Of(receiver))));
            if (write != null) prototype.Own(name).Setter = Method(1, (x, a) => write(x, Arg(a, 0)));
        }

        static Uri HttpUri(string text) => Uri.TryCreate(text, UriKind.Absolute, out var uri) && IsHttp(uri) ? uri : null;
        static bool IsHttp(Uri uri) => (uri.Scheme == "http" || uri.Scheme == "https") && uri.UserInfo.Length == 0;
        static bool SameOrigin(Uri uri, Uri origin) => origin != null &&
            Uri.Compare(uri, origin, UriComponents.SchemeAndServer, UriFormat.SafeUnescaped, StringComparison.OrdinalIgnoreCase) == 0;
        static HttpClient Client(bool withCredentials)
        {
            HttpClient Create() => new HttpClient(new HttpClientHandler {
                AllowAutoRedirect = false, UseProxy = false, UseCookies = withCredentials,
                AutomaticDecompression = System.Net.DecompressionMethods.GZip | System.Net.DecompressionMethods.Deflate
            }) { Timeout = System.Threading.Timeout.InfiniteTimeSpan };
            return withCredentials ? (credentialed ??= Create()) : (direct ??= Create());
        }

        sealed class Request
        {
            readonly CreatorNetworkEvents events;
            readonly Dictionary<string,string> requestHeaders = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
            Uri uri;
            string method;
            int generation;
            long loaded, total;
            bool hasLength, responseConverted;
            byte[] completedBody;
            object converted;
            internal Transfer Current;
            internal int State, Status;
            internal string StatusText = "", ResponseUrl = "", ResponseType = "", Mime;
            internal bool WithCredentials;
            internal double Timeout;
            internal Dictionary<string,string> Headers = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);

            internal Request(Record value) { events = new CreatorNetworkEvents(value); }

            internal void Open(object[] args)
            {
                if (args.Length < 2) throw V.ThrowError("TypeError", "open requires a method and URL");
                string requestedMethod = V.ToStringValue(args[0]);
                if (!Token.IsMatch(requestedMethod)) throw V.ThrowError("SyntaxError", "Invalid HTTP method");
                string upper = requestedMethod.ToUpperInvariant();
                if (upper == "CONNECT" || upper == "TRACE" || upper == "TRACK")
                    throw V.ThrowError("SecurityError", "Forbidden HTTP method");
                if (args.Length > 2 && !V.IsUndefined(args[2]) && !V.Truth(args[2]))
                    throw V.ThrowError("NotSupportedError", "The Unity host supports asynchronous XMLHttpRequest");
                string raw = V.ToStringValue(args[1]);
                var target = HttpUri(raw);
                if (target == null && documentUrl != null && Uri.TryCreate(documentUrl, raw, out var relative) && IsHttp(relative))
                    target = relative;
                if (target == null) throw V.ThrowError("SyntaxError", "Invalid HTTP request URL");
                if (!V.IsNullish(Arg(args, 3)) || !V.IsNullish(Arg(args, 4)))
                    throw V.ThrowError("NotSupportedError", "URL user credentials are unsupported");
                ++generation;
                Detach(true);
                ClearResponse();
                uri = new UriBuilder(target) { Fragment = "" }.Uri;
                method = upper == "DELETE" || upper == "GET" || upper == "HEAD" || upper == "OPTIONS" || upper == "POST" || upper == "PUT"
                    ? upper : requestedMethod;
                requestHeaders.Clear();
                if (State != Opened) ChangeState(Opened);
            }

            internal void SetHeader(string name, string value)
            {
                if (State != Opened || Current != null) throw StateError();
                string trimmed = value.Trim(' ', '\t');
                if (!Token.IsMatch(name) || trimmed.IndexOfAny(new [] {'\r', '\n', '\0'}) >= 0)
                    throw V.ThrowError("SyntaxError", "Invalid HTTP header");
                if (!Forbidden.IsMatch(name))
                    requestHeaders[name] = requestHeaders.TryGetValue(name, out string existing) ? existing + ", " + trimmed : trimmed;
            }

            internal void SetResponseType(string type)
            {
                if (State >= Loading) throw StateError();
                if (type != "" && type != "text" && type != "json" && type != "arraybuffer")
                    throw V.ThrowError("NotSupportedError", "Unsupported XMLHttpRequest response type " + type);
                ResponseType = type;
            }

            internal void Send(object data)
            {
                if (State != Opened || Current != null) throw StateError();
                byte[] bytes = null;
                if (method != "GET" && method != "HEAD" && !V.IsNullish(data))
                    bytes = CopyBufferSource(data) ?? Encoding.UTF8.GetBytes(V.ToStringValue(data));
                var http = new HttpRequestMessage(new HttpMethod(method), uri);
                if (bytes != null) http.Content = new ByteArrayContent(bytes);
                foreach (var pair in requestHeaders)
                    if (!http.Headers.TryAddWithoutValidation(pair.Key, pair.Value))
                    {
                        http.Content ??= new ByteArrayContent(Array.Empty<byte>());
                        http.Content.Headers.TryAddWithoutValidation(pair.Key, pair.Value);
                    }
                if (data is string && http.Content != null && http.Content.Headers.ContentType == null)
                    http.Content.Headers.ContentType = MediaTypeHeaderValue.Parse("text/plain; charset=UTF-8");
                var send = applicationTransport;
                if (send == null && SameOrigin(uri, approvedOrigin))
                {
                    var client = Client(WithCredentials);
                    send = (message, cancellation) => client.SendAsync(message, HttpCompletionOption.ResponseHeadersRead, cancellation);
                }
                var transfer = new Transfer();
                Current = transfer;
                Active.Add(this);
                Fire("loadstart");
                if (Current == transfer) transfer.Start(http, send);
                else http.Dispose();
            }

            internal void Poll()
            {
                var active = Current;
                if (active?.Work == null) return;
                if (!active.Work.IsCompleted && Timeout > 0 && active.Elapsed.TotalMilliseconds >= Timeout)
                {
                    Fail("timeout");
                    return;
                }
                if (active.Work.IsFaulted || active.Work.IsCanceled)
                {
                    var error = active.Work.Exception?.GetBaseException();
                    if (error != null) V.LogSink("warn", "GREA XMLHttpRequest: " + error.GetType().Name);
                    Fail("error");
                    return;
                }
                bool complete = active.Work.Status == TaskStatus.RanToCompletion;
                long received;
                lock (active)
                {
                    if (active.Headers == null) return;
                    received = active.Body.Length;
                    if (State == Opened)
                    {
                        Status = active.Status;
                        StatusText = active.StatusText;
                        ResponseUrl = active.Url;
                        hasLength = active.Length.HasValue;
                        total = active.Length ?? 0;
                        Headers = active.Headers;
                    }
                }
                if (State == Opened) ChangeState(HeadersReceived);
                if (Current != active) return;
                if (received != loaded)
                {
                    loaded = received;
                    ChangeState(Loading);
                    if (Current != active) return;
                    Fire("progress");
                }
                if (Current != active || !complete) return;
                lock (active) completedBody = active.Body.ToArray();
                loaded = completedBody.Length;
                int version = generation;
                Detach(false);
                ChangeState(Done);
                if (version == generation) Fire("load");
                if (version == generation) Fire("loadend");
            }

            internal void Abort()
            {
                if (Current != null) Fail("abort");
                if (State == Done) { State = Unsent; ClearResponse(); }
            }

            void Fail(string kind)
            {
                int version = generation;
                Detach(true);
                ClearResponse();
                ChangeState(Done);
                if (version == generation) Fire(kind);
                if (version == generation) Fire("loadend");
            }

            internal void Detach(bool cancel)
            {
                var old = Current;
                Current = null;
                Active.Remove(this);
                old?.Release(cancel);
            }

            void ClearResponse()
            {
                Headers = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
                Status = 0; StatusText = ""; ResponseUrl = "";
                hasLength = false; loaded = total = 0;
                completedBody = null; converted = null; responseConverted = false;
            }

            void ChangeState(int state) { State = state; Fire("readystatechange"); }

            internal string ReadText()
            {
                if (ResponseType != "" && ResponseType != "text") throw StateError();
                if (State < Loading) return "";
                if (completedBody != null) return Decode(completedBody);
                if (Current == null) return "";
                lock (Current) return Decode(Current.Body.ToArray());
            }

            string Decode(byte[] bytes)
            {
                Headers.TryGetValue("content-type", out string contentType);
                Encoding encoding = Encoding.UTF8;
                if (MediaTypeHeaderValue.TryParse(Mime ?? contentType, out var type) && !string.IsNullOrEmpty(type.CharSet))
                {
                    try { encoding = Encoding.GetEncoding(type.CharSet.Trim('"')); }
                    catch (ArgumentException) { }
                }
                using (var reader = new StreamReader(new MemoryStream(bytes, false), encoding, true))
                    return reader.ReadToEnd();
            }

            internal object Response()
            {
                if (ResponseType == "" || ResponseType == "text") return ReadText();
                if (State != Done || completedBody == null) return null;
                if (responseConverted) return converted;
                responseConverted = true;
                if (ResponseType == "arraybuffer") converted = V.NewArrayBuffer(completedBody);
                else {
                    try { converted = V.InvokeMember((object)V.GlobalValue("JSON"), "parse", new object[] {Decode(completedBody)}); }
                    catch (Exception) { converted = null; }
                }
                return converted;
            }

            internal object Handler(string name) => events.Handler(name);
            internal void SetHandler(string name, object callback) => events.SetHandler(name, callback);
            internal void Add(object[] args) => events.Add(args);
            internal void Remove(object[] args) => events.Remove(args);
            void Fire(string name) => events.Fire(name, new Record {
                {"loaded", (double)loaded}, {"total", (double)total}, {"lengthComputable", hasLength}
            });
        }

        sealed class Transfer
        {
            readonly Stopwatch timer = Stopwatch.StartNew();
            readonly CancellationTokenSource stop = new CancellationTokenSource();
            internal readonly MemoryStream Body = new MemoryStream();
            internal Dictionary<string,string> Headers;
            internal string StatusText, Url;
            internal int Status;
            internal long? Length;
            internal Task Work { get; private set; }
            internal TimeSpan Elapsed => timer.Elapsed;

            internal void Start(HttpRequestMessage request, Func<HttpRequestMessage,CancellationToken,Task<HttpResponseMessage>> send)
            {
                Work = Receive(request, send);
            }

            async Task Receive(HttpRequestMessage message, Func<HttpRequestMessage,CancellationToken,Task<HttpResponseMessage>> send)
            {
                using (message)
                {
                    if (send == null) throw new HttpRequestException("No HTTP transport for this source origin");
                    using (var reply = await send(message, stop.Token).ConfigureAwait(false))
                    {
                        var headers = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
                        var responseHeaders = reply.Content == null ? reply.Headers.AsEnumerable() : reply.Headers.Concat(reply.Content.Headers);
                        foreach (var pair in responseHeaders)
                            if (!pair.Key.Equals("Set-Cookie", StringComparison.OrdinalIgnoreCase) &&
                                !pair.Key.Equals("Set-Cookie2", StringComparison.OrdinalIgnoreCase))
                                headers[pair.Key.ToLowerInvariant()] = string.Join(", ", pair.Value);
                        lock (this)
                        {
                            Status = (int)reply.StatusCode;
                            StatusText = reply.ReasonPhrase ?? "";
                            Url = (reply.RequestMessage?.RequestUri ?? message.RequestUri).AbsoluteUri;
                            Length = reply.Content?.Headers.ContentLength;
                            Headers = headers;
                        }
                        if (reply.Content == null) return;
                        using (var stream = await reply.Content.ReadAsStreamAsync().ConfigureAwait(false))
                        {
                            var buffer = new byte[32768];
                            int count;
                            while ((count = await stream.ReadAsync(buffer, 0, buffer.Length, stop.Token).ConfigureAwait(false)) != 0)
                                lock (this) Body.Write(buffer, 0, count);
                        }
                    }
                }
            }

            internal void Release(bool cancel)
            {
                if (cancel) stop.Cancel();
                if (Work == null || Work.IsCompleted)
                {
                    if (Work != null) _ = Work.Exception;
                    Body.Dispose(); stop.Dispose();
                }
                else _ = Work.ContinueWith(task => {
                    _ = task.Exception;
                    Body.Dispose(); stop.Dispose();
                }, CancellationToken.None, TaskContinuationOptions.ExecuteSynchronously, TaskScheduler.Default);
            }
        }
    }
}
