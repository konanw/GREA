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

### 旧的平台端口

`IAccount`、`IPayment`、`IAds`、`IShare`、`INotifications` 和 `PlatformStandIns` 已标为过时，编译时给出警告，以后会删除。已经按它们写的代码（例如[原生转换出的游戏](原生转换工作包的Agent接手.md)）用 `PlatformPortAdapter` 接到新接口上，不必改调用处：

```csharp
var ports = new PlatformStandIns { Forward = new PlatformPortAdapter(platform, flow) };   // flow 是 PurchaseFlow，可省略
```

- 登录、广告、分享和订阅直接转发。`Pay` 走 `PurchaseFlow`，只有服务端已发货才算成功；还没有结论时返回失败，`Error` 为 `pending`，之后用 `Supplement` 补查。
- 新接口没有的能力（登出、绑定、用户中心、原生广告、本地通知）返回不可用。
- `PlatformStandIns.Script` 写的结果优先于转发。没有给 `Forward` 时和以前一样返回不可用。
- 埋点、设备、生命周期和按名称调用的扩展（`IAnalytics`、`IDevice`、`IAppLifecycle`、`IPlatformExtension`）没有过时。

## 隐私授权

用 `new PrivacyGate(platform)` 包一层再交给游戏代码。渠道在 `PrivacyRequired` 里声明哪些端口要授权，网关在调用前检查：

- 未授权时，`Prompt`（默认）先请求授权，同意后继续；`Fail` 直接回 `PrivacyNotAuthorized`，不调用渠道。
- 玩家拒绝一次后，网关不再自动询问。游戏给出入口，经 `Privacy.RequestAsync` 再问。

## 购买流程

```csharp
var flow = new PurchaseFlow(platform, orders, new KeyValuePendingOrderStore(save));
var outcome = await flow.BuyAsync("gem_60", cancel);   // Granted、Canceled、Failed、Pending
await flow.ResumeAsync(cancel);                         // 登录后和回到前台时调用
```

- 先把意图号写进本地存档，再向服务端下单。下单断网时用同一个意图号重试，服务端返回同一笔订单。
- 支付结果只是提示。`Granted` 只来自服务端订单状态 granted；道具由服务端发放，游戏从自己的状态推送或读档看到。
- 玩家取消支付：本地记录删除，服务端订单留在 pending，由服务端补单任务过期。之后如果支付仍然到账，服务端照样发货。
- 结果未知或支付后断网：`Pending`，记录留在本地，`ResumeAsync` 再查。
- `ResumeAsync` 先向服务端要未完成的订单（`ListOrders`），本地记录只是缓存：
  - 本地记着的逐个查单，有结论就报告并删除；连订单号都没有的说明从未付款，报 `Failed/Network` 并删除；
  - 服务端列出、本地没有的（换了设备或记录丢失），只报告已经付款的；没付款的可能是玩家取消过的，只帮它触发一次查单；
  - 服务端连不上时全部保持 `Pending`。
- 返回 `Pending` 的订单可能已付款、正在发货，隔几秒再调一次即可。正在进行的购买不受 `ResumeAsync` 影响，可以在任何时候调用。
- 同一个 `PurchaseFlow` 一次只做一笔购买，第二笔回 `Busy`。

`IOrderBackend` 是客户端到服务端订单的接口。使用 GREA 服务端时直接用 `com.grea.server-client` 里的实现，工程里有 `com.grea.framework` 时才编译（程序集 `Grea.ServerClient.Platform`）：

```csharp
IOrderBackend orders = new GreaOrderBackend(client);   // 已登录的 GreaClient；新玩家传 () => playerId
```

连不上、超时和“结果未知”回 `Failed/Network`，用同样的编号可以重试；服务端限流回 `RateLimited`；登录失效回 `NotLoggedIn`。服务端没有 `ListOrders` 时列单回 `Unavailable`，`ResumeAsync` 改为逐个查本地记录。自有服务端实现同一个接口。

## 模拟实现与自动化测试

`SimulatedPlatform` 不凭空给奖励：支付、广告、订阅默认不可用；登录给出 `devtoken` 提供者的固定凭证（`LoginCode`，可改）；隐私默认不需要授权；分享不确认结果。没有服务端时用 `SimulatedOrderBackend` 模拟订单：同一意图号同一订单；渠道收款后订单直接 granted（`GrantOnPayment=false` 时停在 paid，用 `Settle` 推进），`Granted` 事件里给道具；构造时传入存档（`KeyValueStore`）后，订单在重启后还在。有真实服务端时用 `new ScriptedOrderBackend(platform, orders)` 包一层，脚本只决定网络和应答，订单状态仍由服务端给出。

脚本按操作排队，用完回到默认：

```csharp
platform.Script("payment.pay", SimulatedOutcome.Canceled(), SimulatedOutcome.Ok());
platform.Script("orders.create", SimulatedOutcome.ReplyLost());   // 订单已建，应答丢失
platform.Online = false;                                          // 需要联网的操作回 Network
```

### 在 QA 场景里切换

组合根登记一次模拟平台，步骤场景里的 `platform` 段就会交给它：

```csharp
PlatformSimulation.Use(platform);   // 只在编辑器、开发构建和测试里
```

```json
{"id": "buy", "platform": {"privacy": "notAuthorized"}, "steps": [
  {"root": "ShopWindow", "click": "BuyButton", "label": "取消支付", "text": ["已取消"],
   "platform": {"results": {"payment.pay": ["canceled"]}}},
  {"root": "ShopWindow", "click": "BuyButton", "label": "付款成功后断网", "text": ["待确认"],
   "platform": {"results": {"payment.pay": [{"status": "ok", "network": "offline"}]}}}]}
```

`platform` 段可以写在场景、子场景和单个步骤上：

| 字段 | 含义 |
| --- | --- |
| `privacy` | `notRequired`、`authorized`、`notAuthorized` |
| `network` | `online`、`offline`，断网时需要联网的操作和订单都回 `Network` |
| `results` | 按操作排队的结果。操作有 `privacy.state`、`privacy.request`、`login.login`、`payment.pay`、`ads.preload`、`ads.show`、`share.share`、`subscriptions.request`、`orders.create`、`orders.query`、`orders.list` |

- 场景或子场景开始时清掉剩下的结果并恢复联网，隐私状态保持不变；场景一级的内容对每个子场景都重新生效，再加上子场景自己的。
- 步骤上的内容从这一步的动作之前开始生效，只替换它写到的操作，`[]` 表示清空。
- 结果写法：
  - 一个词：`ok`、`canceled`、`failed`、`offline`、`unavailable`、`unknown`、`timeout`、`hang`（永不应答，测时限和取消）、`lostReply`（服务端已处理，应答丢失）；
  - 订单状态，只用于 `SimulatedOrderBackend`：`pending`、`paid`、`granted`、`rejected`、`cancelled`、`expired`；
  - 对象：`status`、`error`、`channelCode`、`message`，或者 `orderStatus`；加 `network` 表示应答之后的网络，例如付款成功后断网。
- 拼错的操作、结果和字段，`qa steps-check` 会报错，Player 以退出码 2 结束。
- 每次调用写入日志（`platform call payment.pay Canceled/UserCanceled`），没用到的结果记为 `platform unused`。场景有 `platform` 段而游戏没有登记模拟平台时，以退出码 3 结束。项目断言用 `PlatformSimulation.Current.Calls`。

存档套件测“断网 → 重启补单”：主场景在付款后断网，`cold` 场景重启后断言道具到账。仓库 `tools/unity/fixtures/platform-purchase` 是可运行的完整例子，包含模板工程、真实的本地服务端和后台 Player。

至少覆盖：取消支付、下单应答丢失后重试、支付后断网再 `ResumeAsync`、结果未知由服务端决定、隐私未授权时不调用渠道。

## 服务端订单

billing 的状态、回调去重和补单见[服务器命令事务与回执](服务器命令事务与回执.md#订单与支付回调)。渠道登录是一个 login 提供者，渠道支付是一个 billing 提供者，都按类型名在 `stack.Game.LoginProviders`、`BillingProviders` 注册，见[服务器框架分层与游戏模块接入](服务器框架分层与游戏模块接入.md)。

## 渠道实现放在哪里

- 只凭公开文档写成、不含任何 ID 和密钥的映射，可以作为独立包。
- AppID、AppSecret、支付密钥、商户号、广告位 ID、订阅模板 ID 只放在使用者私有仓库的配置里，客户端按逻辑名（广告位名、订阅主题名）映射，服务端从配置的文件路径读取密钥。
- 公司专用的渠道整个放在私有仓库：客户端是依赖 `com.grea.framework` 的包，服务端是注册到 `stack.Game` 的 Go 模块。

## 已知限制

- 目前没有真实渠道的实现。
- `GreaClient` 使用 `HttpClient`，网页版和小游戏构建里不能用，需要另写一个 `IOrderBackend`。
- 重复付款、金额或币种不符的付款只记录为待退款，退款由运维在渠道后台处理。金额不符时，玩家看到的是 `Pending`，过期后是 `Failed/TimedOut`，游戏需要自行提示联系客服。
