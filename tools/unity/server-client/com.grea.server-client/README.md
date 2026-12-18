# GREA Server Client

Unity 端连接 GREA 服务器框架的客户端包：

- `LocalServer`：启动随包的本地服务（`companion -bundle -data -watch-stdin`），读取 `GREA_SERVER_READY` 就绪行与凭据，TCP 启用时从 `TcpAddress` 取得实际监听地址。`Dispose` 关闭 stdin，服务按序退出。
- `GreaClient`：HTTP 调用（ProtoJSON）`SignIn`、`Execute`、`Read`、`CreateOrder`、`QueryOrder`、`ListOrders`；`ConnectAsync` 默认打开 WebSocket，`ConnectWithOptionsAsync` 可选择 TCP。两种连接都使用二进制 protobuf，`GreaSocket` 按序号对应应答，`OnPush` 接收推送。游戏消息放在 `Any` 中，构造客户端时传入游戏 proto 的文件描述符。
- `GreaOrderBackend`（程序集 `Grea.ServerClient.Platform`）：把服务端订单接到 `com.grea.framework` 的 `PurchaseFlow`，工程里有该包时才编译。
- `Runtime/Generated`：框架协议的 C# 类型，由 `api/grea/server/v1`、`api/grea/client/v1` 用 protoc 生成，勿手改。

依赖 `Google.Protobuf` 3.34.1（与 protoc 34.1 对应）和 `System.Runtime.CompilerServices.Unsafe` 4.5.3，二者不随包分发，用 `grea server unity-client --project <Unity 工程>` 从锁定的 NuGet 来源（哈希校验）装入 `Assets/Plugins/GreaServerClient/`，同时把本包复制到 `Packages/com.grea.server-client`。

回调在线程池上完成，Unity 中切回主线程再改动场景对象。不要在主线程上用 `.Result` / `GetAwaiter().GetResult()` 同步等待自己写的 async 流程（流程中未加 `ConfigureAwait(false)` 的 `await` 会排回主线程而死锁）；在协程或 async 方法中 `await`，或把整个流程放到 `Task.Run` 里。

## 长连接

先通过 HTTP 登录，再用玩家 ID 建立长连接并订阅可选主题。`GreaSocket` 在两种传输下都发送 `Hello` 并等待 `Welcome`。关闭后重新连接，再读回需要的业务状态。

```csharp
using var socket = await client.ConnectAsync(playerId, new[] { "granted" });
```

本地服务启用 TCP 时，连接方式如下。

```csharp
var options = new GreaConnectionOptions
{
    Transport = GreaTransport.Tcp,
    TcpEndpoint = new Uri("tcp://" + localServer.TcpAddress),
};
using var socket = await client.ConnectWithOptionsAsync(options, playerId, new[] { "granted" });
```

- WebSocket 在一条二进制消息内放一个 protobuf 消息。TCP 用 4 字节大端无符号长度指定随后 protobuf 消息的字节数。两者使用相同的 `ClientFrame` 和 `ServerFrame`。
- TCP 支持本机的 `tcp://host:port`，以及负载均衡器接入用的 `tls://host:port`。TLS 使用系统证书校验。TCP 连接每 30 秒自动发 protobuf `Ping`。客户端 TCP 帧上限可用 `TcpMaxFrameBytes` 配置，默认 4 MiB，服务端入站上限单独由 `gateway.maxBodyBytes` 控制。
- WebGL Player 及定义 `UNITY_MINIGAME`、`UNITY_MINI_GAME`、`UNITY_WECHAT_MINIGAME` 或 `WECHAT_MINIGAME` 的小游戏目标仅允许选择 WebSocket。选择 TCP 会抛出 `PlatformNotSupportedException`。其他小游戏构建管线可添加 `UNITY_MINIGAME` 脚本定义。

## 验证范围

TCP 帧编解码可用 .NET 8 独立验证，运行 `dotnet run --project tools/unity/server-client/tests/FrameTests.csproj`。

已有 HTTP 和 WebSocket 验证记录包括以下内容。

- .NET 8 控制台对真实本地服务的端到端（启动、登录、HTTP 命令、重放、拒绝、WebSocket 命令与推送、订单、冷启动）。
- Unity 6000.6 编辑器运行时（Mono）中编译通过，并完成 HTTP 命令、WebSocket 命令与推送。
- 尚未验证：IL2CPP Player 构建（`Runtime/link.xml` 保留 protobuf 运行时与协议类型以防裁剪）。

## 许可

本包源码采用 GREA 的 MIT 许可。`grea server unity-client` 装入项目的 Google.Protobuf（BSD-3-Clause）和 System.Runtime.CompilerServices.Unsafe（MIT）各自保留原许可，随游戏发布时须附带它们的许可通知。
