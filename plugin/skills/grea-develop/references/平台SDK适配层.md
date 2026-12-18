# 平台 SDK 适配层

> **用途**：游戏接入登录、支付、广告、分享、隐私授权和订阅消息时，客户端怎样只依赖统一接口，怎样用模拟实现做自动化测试，服务端订单怎样结算和补单。
> **何时阅读**：为游戏接入或更换渠道、写购买流程、为支付和广告写自动化用例时。
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 客户端接口

`com.grea.framework` 的 `Grea.Game.Platform`（程序集 `Grea.Game.Contracts`，不引用 Unity）：

- `IPlatform` 汇总一个渠道的端口：`Privacy`、`Login`、`Payment`、`Ads`、`Share`、`Subscriptions`。渠道没有的能力也有对象，调用回 `Unavailable/NotSupported`，不判空。
- 游戏代码只依赖 `IPlatform` 和 `PurchaseFlow`。组合根（启动场景的安装器）选实现：Editor 和测试用 `SimulatedPlatform`，渠道构建用该渠道的实现。渠道实现的程序集用 `defineConstraints` 只在对应构建里编译，业务代码里不写 `#if`。
- 每个操作返回 `Task<PlatformReply<T>>`，最后一个参数是 `CancellationToken`。按 `Status` 分支（Ok、Canceled、Failed、Unavailable、Unknown），`Error` 说明原因，`ChannelCode` 只用于日志。
- 时限和取消只结束等待。拉起后被放弃的支付回 `Unknown`：玩家可能已经付了，只能问服务端。
- 激励广告看完是 Ok 且 `Completed`；中途关闭是 `Canceled/UserCanceled`。分享的 `Confirmed` 可能永远是 false，不能凭分享发奖。
- 渠道原生回调的线程由渠道实现负责切回主线程。WebGL 构建没有计时线程时，给 `PlatformCalls` 传一个按帧推进的延时。

旧的 `IAccount`、`IPayment`、`IAds`、`IShare`、`INotifications` 和 `PlatformStandIns` 参数是 `object`，留给[原生转换出的游戏](原生转换工作包的Agent接手.md)挂接原平台门面；新写的游戏代码用本篇的接口。

## 隐私授权

用 `new PrivacyGate(platform)` 包一层再交给游戏代码。渠道在 `PrivacyRequired` 里声明哪些端口要授权，网关在调用前检查：

- 未授权时，`Prompt`（默认）先请求授权，同意后继续；`Fail` 直接回 `PrivacyNotAuthorized`，不调用渠道。
- 玩家拒绝一次后，网关不再自动询问。游戏给出入口，经 `Privacy.RequestAsync` 再问。

## 购买流程

```csharp
var flow = new PurchaseFlow(platform, orders, new KeyValuePendingOrderStore(save));
var outcome = await flow.BuyAsync("gem_60", cancel);   // Granted、Canceled、Failed、Pending
await flow.ResumeAsync(cancel);                         // 启动和回到前台时调用
```

- 先把意图号写进本地存档，再向服务端下单。下单断网时用同一个意图号重试，服务端返回同一笔订单。
- 支付结果只是提示。`Granted` 只来自服务端订单状态 granted；道具由服务端发放，游戏从自己的状态推送或读档看到。
- 玩家取消支付：本地记录删除，服务端订单留在 pending，由服务端补单任务过期。之后如果支付仍然到账，服务端照样发货。
- 结果未知或支付后断网：`Pending`，记录留在本地，`ResumeAsync` 再查。
- 同一个 `PurchaseFlow` 一次只做一笔购买，第二笔回 `Busy`。

`IOrderBackend` 是客户端到服务端订单的接口，由项目基于服务端客户端实现：`CreateOrder` 和 `QueryOrder` 的网络错误回 `Failed/Network`。

## 模拟实现与自动化测试

`SimulatedPlatform` 不凭空给奖励：支付、广告、订阅默认不可用；登录给出 `devtoken` 提供者的固定凭证（`LoginCode`，可改）；隐私默认不需要授权；分享不确认结果。`SimulatedOrderBackend` 在内存里模拟服务端订单：同一意图号同一订单；渠道收款后订单直接 granted（`GrantOnPayment=false` 时停在 paid，用 `Settle` 推进）。

脚本按操作排队，用完回到默认：

```csharp
platform.Script("payment.pay", SimulatedOutcome.Canceled(), SimulatedOutcome.Ok());
platform.Script("orders.create", SimulatedOutcome.ReplyLost());   // 订单已建，应答丢失
platform.Online = false;                                          // 需要联网的操作回 Network
```

QA 场景可以带同样内容的 `platform` 段，用 `PlatformScript.FromJson` 读入后 `Apply`：

```json
{"privacy": "notAuthorized", "network": "online",
 "results": {"payment.pay": ["canceled", "ok"], "orders.query": ["offline", "granted"],
             "ads.show": [{"status": "failed", "error": "noFill", "channelCode": "1004"}]}}
```

结果写法：`ok`、`canceled`、`failed`、`offline`、`unavailable`、`unknown`、`timeout`、`hang`（永不应答，测时限和取消）、`lostReply`，订单状态 `pending`、`paid`、`granted`、`rejected`、`cancelled`、`expired`，或带 `status`、`error`、`channelCode`、`message` 的对象。拼错的操作、结果和字段都会报错。

步骤执行器目前不读 `platform` 段：在项目的 `GreaStepExtension.BeforeCase` 里取 `scenario.Raw["platform"]` 交给模拟实现，用 `Calls` 断言调用过什么。

至少覆盖：取消支付、下单应答丢失后重试、支付后断网再 `ResumeAsync`、结果未知由服务端决定、隐私未授权时不调用渠道。

## 服务端订单

billing 的状态、回调去重和补单见[服务器命令事务与回执](服务器命令事务与回执.md#订单与支付回调)。渠道登录是一个 login 提供者，渠道支付是一个 billing 提供者，都按类型名在 `stack.Game.LoginProviders`、`BillingProviders` 注册，见[服务器框架分层与游戏模块接入](服务器框架分层与游戏模块接入.md)。

## 渠道实现放在哪里

- 只凭公开文档写成、不含任何 ID 和密钥的映射，可以作为独立包。
- AppID、AppSecret、支付密钥、商户号、广告位 ID、订阅模板 ID 只放在使用者私有仓库的配置里，客户端按逻辑名（广告位名、订阅主题名）映射，服务端从配置的文件路径读取密钥。
- 公司专用的渠道整个放在私有仓库：客户端是依赖 `com.grea.framework` 的包，服务端是注册到 `stack.Game` 的 Go 模块。

## 已知限制

- 包内的 NUnit 用例在 .NET 8 上编译运行过，没有在 Unity Editor 中运行。
- 目前没有真实渠道的实现。
