"""GreaOrderBackend (com.grea.server-client) over a scripted HTTP handler, compiled and run on .NET: what each server
answer means to PurchaseFlow."""
from pathlib import Path

import pytest
from dotnet_sdk import require_sdk

from grea.common import GreaError
from grea.host.provider_tools import resolve

ROOT = Path(__file__).resolve().parents[2]
CLIENT = ROOT / 'tools/unity/server-client/com.grea.server-client/Runtime'
CONTRACTS = ROOT / 'tools/unity/framework/packages/com.grea.framework/Runtime'

PROGRAM = r"""
using System;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using Grea.Game.Platform;
using Grea.ServerClient;

sealed class Server : HttpMessageHandler
{
    public Func<HttpRequestMessage, string, CancellationToken, Task<HttpResponseMessage>> Answer;
    public string Path, Body;
    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancel)
    {
        Path = request.RequestUri.AbsolutePath;
        Body = await request.Content.ReadAsStringAsync();
        return await Answer(request, Body, cancel);
    }
    public void Reply(int status, string body) => Answer = (_, __, ___) => Task.FromResult(new HttpResponseMessage((HttpStatusCode)status) { Content = new StringContent(body) });
}

static class Program
{
    const string Order = "{\"orderId\":\"o1\",\"sku\":\"gem_60\",\"status\":\"pending\",\"amountMinor\":\"600\",\"currency\":\"XTS\"";

    static void Same(object expected, object actual) { if (!Equals(expected, actual)) throw new Exception($"expected <{expected}> but was <{actual}>"); }

    static async Task Main()
    {
        var server = new Server();
        var client = new GreaClient("http://127.0.0.1:1", null, server);
        var orders = new GreaOrderBackend(client, () => "p1");
        Same(PlatformError.NotLoggedIn, (await orders.ListOrdersAsync()).Error);
        client.AccessToken = "token";

        server.Reply(200, Order + ",\"clientPayload\":{\"@type\":\"type.googleapis.com/google.protobuf.Struct\",\"value\":{\"orderId\":\"o1\"}}}");
        var created = (await orders.CreateOrderAsync("intent1", "gem_60")).Value;
        Same("/grea.client.v1.Client/CreateOrder", server.Path);
        Same(true, server.Body.Contains("intent1") && server.Body.Contains("p1"));
        Same("o1 gem_60 pending 600 XTS", $"{created.OrderId} {created.Sku} {created.Status} {created.AmountMinor} {created.Currency}");
        Same("{\"orderId\":\"o1\"}", created.ClientPayload.Replace(" ", ""));
        server.Reply(200, Order + ",\"clientPayload\":{\"@type\":\"type.googleapis.com/google.protobuf.StringValue\",\"value\":\"x\"}}");
        Same(true, (await orders.QueryOrderAsync("o1")).Value.ClientPayload.Contains("@type"));

        server.Reply(200, "{\"orders\":[" + Order + "}]}");
        var listed = await orders.ListOrdersAsync();
        Same("/grea.client.v1.Client/ListOrders", server.Path);
        Same("o1", listed.Value.Single().OrderId);
        Same(null, listed.Value[0].ClientPayload);
        server.Reply(200, "{}");
        Same(0, (await orders.ListOrdersAsync()).Value.Count);

        foreach (var (status, code, error) in new[]
        {
            (503, "UNAVAILABLE", PlatformError.Network), (504, "DEADLINE_EXCEEDED", PlatformError.Network), (500, "UNKNOWN", PlatformError.Network),
            (429, "RESOURCE_EXHAUSTED", PlatformError.RateLimited), (401, "UNAUTHENTICATED", PlatformError.NotLoggedIn),
            (400, "INVALID_ARGUMENT", PlatformError.InvalidArgument), (404, "NOT_FOUND", PlatformError.InvalidArgument),
            (500, "INTERNAL", PlatformError.ChannelError), (403, "PERMISSION_DENIED", PlatformError.ChannelError),
        })
        {
            server.Reply(status, "{\"code\":\"" + code + "\",\"message\":\"m\"}");
            var reply = await orders.QueryOrderAsync("o1");
            Same(PlatformStatus.Failed, reply.Status);
            Same(error, reply.Error);
            Same(code, reply.ChannelCode);
        }
        // A server without ListOrders.
        server.Reply(404, "{\"code\":\"NOT_FOUND\",\"message\":\"unknown method\"}");
        Same(PlatformStatus.Unavailable, (await orders.ListOrdersAsync()).Status);
        // Not the server: a proxy's error page, a captive portal, no connection, the HTTP time limit.
        server.Reply(502, "<html>bad gateway</html>");
        Same(PlatformError.Network, (await orders.QueryOrderAsync("o1")).Error);
        server.Reply(200, "<html>log in to the wifi</html>");
        Same(PlatformError.Network, (await orders.QueryOrderAsync("o1")).Error);
        server.Answer = (_, __, ___) => throw new HttpRequestException("refused");
        Same(PlatformError.Network, (await orders.QueryOrderAsync("o1")).Error);
        server.Answer = (_, __, ___) => throw new TaskCanceledException();
        Same(PlatformError.Network, (await orders.QueryOrderAsync("o1")).Error);
        using (var cancel = new CancellationTokenSource())
        {
            server.Answer = async (_, __, token) => { await Task.Delay(-1, token); return null; };
            var waiting = orders.QueryOrderAsync("o1", cancel.Token);
            cancel.Cancel();
            Same(PlatformError.CallerCanceled, (await waiting).Error);
        }
        Console.WriteLine("all passed");
    }
}
"""


def test_server_answers_become_platform_replies(tmp_path):
    sdk = require_sdk()
    try:
        protobuf = resolve('google-protobuf-csharp', install=False)
        unsafe = resolve('system-runtime-compilerservices-unsafe', install=False)
    except GreaError:
        pytest.skip('locked C# protobuf libraries must be cached')
    program = tmp_path / 'Program.cs'
    program.write_text(PROGRAM, encoding='utf-8')
    sources = [p for p in CLIENT.rglob('*.cs') if p.name != 'LocalServer.cs']
    sources += (CONTRACTS / 'Game/Contracts/Platform').glob('*.cs')
    sources += [CONTRACTS / 'Game/Contracts' / name for name in ('Json.cs', 'KeyValueStore.cs', 'PlatformPorts.cs')]
    sources += [CONTRACTS / 'Foundation/Contracts/DiagnosticBuffer.cs', program]
    (tmp_path / protobuf.name).write_bytes(protobuf.read_bytes())
    assembly = sdk.compile(tmp_path / 'Orders.exe', *sources, references=[protobuf, unsafe])
    assert 'all passed' in sdk.run(assembly, timeout=60).stdout
