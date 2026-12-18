# 原生转换工作包的 Agent 接手

> **用途**：说明 Agent 如何接手导出工具未转换完的代码：读工作包、选顺序、逐类转换或解除退出阻碍，并验证行为不变。  
> **何时阅读**：工程已采用 Creator 2.4 整包导出，要在项目中继续把宿主里的源代码转成 C# 时。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

工具只转换能证明正确的部分，其余部分以工作包的形式交给 Agent。工具执行的规则与产物，见 [JavaScript 代码恢复与审计](../../grea-recover/references/JavaScript代码恢复与审计.md#方法转到原生组件)。这里只规定接手的做法。

## 输入

| 文件 | 内容 |
| --- | --- |
| `Analysis/Tasks/native-work.json` | 每个来源类一个工作包：`status`、组件路径、字段与存储、已转换和剩余的成员、`exitBlocked`、`exitReferences`、源码路径 `source`、关联的模块任务 `taskIds`；`summary` 给出各状态的数量和剩余原因的分布 |
| `Analysis/Code/native-class-owners.json` | 组件的完整回执：方法签名、`directCalls`、`methodValues`、`dispatched`，以及 `excluded` 的原因 |
| `Analysis/Code/native-code-metrics.json` | 转换率、宿主转发数、`exitedHost` |
| `SourceRecovery/Code/Source/<摘要>/Source.js` | 工作包里的字节偏移都基于这份源码计算 |

开工前，记下这三个计数作为基线：`nativeStateful`、`forwardsFromHost`、`exitedHost`。每完成一批，重新计算一次。

## 状态与顺序

| 状态 | 含义 | 下一步 |
| --- | --- | --- |
| `partial` | 组件已持有字段，部分成员仍在宿主 | 转换 `remaining` 中的成员；每项附有转换器没能解析的第一个叶子（`reason`）和函数在源码中的字节偏移（`at`） |
| `complete` | 成员全部是 C#，但类仍被宿主保留 | 按 `exitBlocked` 解除阻碍 |
| `host` | 没有组件 | 按 `reasons` 处理字段存储或继承问题，通常留到最后 |
| `exited` | 已退出宿主 | 当作普通 Unity 代码审阅；直达调用和方法值写在包里 |
| `record` 状态的普通类 | 方法已是静态 C# 方法，字段仍在源对象上 | 给 `Plain_…` 临时名改成源名称，转换剩余成员，再把字段迁到 C# 类型 |

顺序：
1. 先做 `partial` 中只剩一两个成员的包，其次做实例多的包；按 `summary.remainingReasons` 的频次，成批处理同一种原因。
2. 再做 `complete`。
3. 一次只接手一个完整业务模块（窗口、玩法或系统），不跨模块挑零散方法。

## 转换剩余成员

1. **读源码。** 读源函数，以及 `reason` 指向的叶子，例如闭包、异步、服务返回值、复合赋值。
2. **写 C#。** 在组件 C# 中按源语义实现。
   - 数值、比较、短路和 `undefined` 的行为与源码一致。
   - 需要源值语义时，经 `SourceServices.Current` 的门面操作。
   - 引擎节点操作经 `SourceNodes.Current`，保证节点事件照常触发。
3. **改宿主草稿。** 宿主草稿中该方法的函数体只保留一次转发：`return global::Grea.NativeMethodForwards.<类>_<方法>(receiver, arguments);`。
4. **补转发与胶水。** 在 `NativeMethodForwards.cs` 增加委托，在 `NativeFieldOwners` 的安装代码中把委托指向组件，形式与工具生成的相同。
5. **收尾。** 删掉该方法的旧实现，不保留两份逻辑。

遇到以下情况，留在宿主，不强行转换：
- 字段已定型，却被赋予来源不明的值。正确做法是先把字段改为源值存储。
- 转换要依赖运行时才知道的类型。

## 解除退出阻碍

| `exitBlocked` | 处理 |
| --- | --- |
| `referenced outside the class: …` | 逐处查看 `exitReferences`。确认接收者是本类实例的，把调用方改为直接调用组件（调用方在宿主时，调用转发）。接收者不是本类的，在包里记下证据。全部处理完后才算解除 |
| `members remain in the host` | 先完成上一节的转换 |
| `static methods live on the host class` | 把静态方法写成组件的 C# 静态方法，宿主类上只留转发；或者整体保留，在包里说明 |
| `a converted body reaches its own methods through the source object` | 改为直接调用本类方法或属性 |
| `it extends another source class` / `another class extends it` | 基类与子类作为一组同时转换，保持组件之间的继承 |

类退出后，宿主只保留类外壳：
- 原型方法要从草稿中删除；
- 生命周期改由组件直接调用；
- 场景数据按名称调用的方法，按 `dispatched` 写回原型。

删除任何原型方法之前，先确认它没有可能到达的类外引用；只在源码里搜一次方法名，不算确认。

## 验证

每个工作包都要完成以下验证：
1. **编译。** Unity 编译无错误。
2. **探针对比。** 在同一来源的修改前后各做一次导入，运行相同的 Play 探针，比较三项：
   - 受影响类的字段值；
   - 被调用方法的返回值与执行后的字段；
   - 错误集合。

   来自源程序自身的随机值和时间差异，要单独列出。
3. **功能走查。** 对受影响的完整功能做一次走查，覆盖入口、业务结果和重入，按[完整功能走查、集中修复](../../grea-test/references/测试验收与结果交付.md#按完整功能走查集中修复)执行。
4. **重新计数。** 重新计算三个计数，在提交说明中写明转换了哪些成员、解除了哪些阻碍，以及实际验证到什么范围。

## 与标准框架的适配

导出的工程已在 `Packages/` 中嵌入标准框架 `com.grea.framework`：生命周期作用域、存档、资源目录、音频、事件总线、计时器、任务队列、键值存储、本地化（`Localization`、`LabelTable`），以及配置表（`Json`、`KeyedTable`、`ConfigTables`）。框架程序集的 `autoReferenced` 为 false，使用它们的程序集要在 asmdef 中显式引用。要调用框架的代码放进数据表、原生组件或引擎服务这些已有的显式程序集，不要放在 Assembly-CSharp 中。数据表的键表已存于 `KeyedTable`：
- 按键读用 `T.getById(id)` 或 `T.Table.Get(id)`；
- 按顺序读用 `T.list`；
- 没有 `T.map`。

组件计时器（`schedule`、`scheduleOnce`、`unschedule`）已由框架的 `Timers` 承载，入口是引擎服务程序集中的 `SourceComponentTimers`。转换后的组件需要计时器时，调用同一入口，不要另写计时循环。

源代码的 `localStorage` 已存于框架的 `KeyValueStore`。实现是引擎服务程序集中的 `CreatorLocalStorage`，存档在存储目录的 `local-storage/save.v1`；旧的 `mini-game-storage.bin` 在首次打开时迁入，并改名为 `.migrated` 保留。转换后的代码读写存档时经源 `localStorage` 或同一个存储，不要另开文件。

识别出的全局事件发射器，其 `on`/`off`/`emit`/`once`/`offByContext`/`clear` 调用已改写为 `SourceEvents.Run(SourceEvents.Look(发射器, 方法名), 参数)`。首次使用时，订阅迁入框架的 `EventBus`，源代码与转换后的代码共用一套订阅。手工转换其余调用时用同一入口，不要直接读写发射器的 `events`。

识别出的标签管理器，其 `getLabel` 调用已改写为 `SourceLabels.Get(SourceLabels.Look(管理器, …), 参数)`，标签表与源代码共用框架的 `Localization`。手工转换其余调用时用同一入口。不能直接读 `labelData`，也不能自己拼接占位符：只有经这个入口，选定语言之前的 `initialize()`、原型链上的键和非字符串参数才保持源语义。

`cc.audioEngine` 由框架的 `AudioVoices` 承载，声音由 `UnityAudioOutput` 播放；`Creator24AudioEngine` 只是两者之上的 JavaScript 绑定。转换后的代码播放、暂停或停止声音时，经源的 `cc.audioEngine` 或同一个 `AudioVoices`，不要另建 `AudioSource`：只有这样，声音 id、实例上限、音乐与音效的音量和结束回调才保持一致。

导出时另写 `Analysis/Tasks/framework-work.json`，列出形似框架服务的源类，分六种：
- **`window-navigation`：** 成员覆盖框架 `WindowNavigator` 的大部分操作；
- **`network-gateway`：** 有单发命令登记，以及 socket/HTTP 的发送与等待，常是只有静态成员的类，按 `binding` 定位。`transports` 列出网关字段里的传输对象（如 `httpDelegate`）、它们的基类链与方法，以及各自对应的端口（`HttpRequest` 或 `SocketRequest`），宿主实现端口时调用这些对象；
- **`socket-session`：** 有连接、发送、心跳、收发队列与状态进入步骤的状态机，对应框架 `SocketSession`。每个包写明：
- 源位置；
- 与框架对应的成员（`matched`，并标出是否已转换）；
- 只有源有的成员（`sourceOnly`）与源缺少的框架操作（`frameworkOnly`）；
- 源码文本中的调用次数（`textCalls`，按方法名统计，近似值）。

第四种是 **`config-tables`**：源分发函数（如 `config.decodeConfig`）把已解码文档的每个成员交给键名对应的表。导出已生成 `script` 所指的注册类：`Register(tables)` 按同一键名把每张表登记到框架 `ConfigTables`，填充函数按源 decode 的 `Object.assign` 语义逐字段读取，同键条目原地更新。包里还有：
- `hostKeys`：留在宿主的表及原因；
- `transforms`/`transformKinds`：源 decode 另行转换的字段（如把数组转成 Map 的辅助函数），每个字段对应一个 `Transform_` 分部方法；
- `initials`：构造函数中不是空数组的初值（如 `new Map()`），新记录经 `Initial_` 分部方法取得，未实现时为 null；
- `after`：每次分发后源运行的步骤，如 `link()`；
- `callSites`：调用点，以及调用前文档是怎么解码的（`argument`）。

接入步骤：
1. 为项目写文档的编解码，把输出转成 `Json.Parse` 的形式（对象用 `JsonObject.From`，数组为 `List<object>`，数字为 double）；
2. 在源调用分发函数的位置调用 `tables.LoadDocuments(键 => 文档成员, merge)`，`merge` 与源传入的一致；
3. 实现 `Transform_`、`Initial_` 方法与 `after` 步骤（订阅 `DocumentsLoaded`）；
4. 与镜像填充的表逐字段比较一致后，再停用源 decode。

在此之前，源 decode 经镜像继续填充 C# 表，转换后的代码照常读表。

第五种是 **`platform-sdk`**：按模块分组的平台 SDK 门面（如 `user`、`ad`、`share`、`track`），方法引用同一个未声明的全局 SDK 对象。包里列出每个模块的方法、按名称推断的端口（`port`，只是起点）、是否带记名、调用的 SDK 成员与游戏的调用次数。桥接时：
- 登录、支付、广告、分享和订阅在 SDK 之上实现[平台 SDK 适配层](平台SDK适配层.md)的 `IPlatform`。工作包里建议的 `IAccount`、`IPayment`、`IAds`、`IShare`、`INotifications` 已过时，需要它们时用 `PlatformPortAdapter` 接到 `IPlatform` 上；
- `IAnalytics`、`IDevice`、`IAppLifecycle` 按需实现，其余方法经 `IPlatformExtension` 按 `模块.方法` 名称调用；
- 没有 SDK 时用 `PlatformStandIns`：它记录每次调用，账号、支付、广告、分享返回不可用。不要写返回成功的替身，否则奖励和订单会在没有平台时发生；测试需要成功结果时用 `Script` 显式给出；
- 在门面上安装转发会改变导出工程看到的结果（被拒绝的 Promise 变为不可用），这是单独的一步。

第六种是 **`task-queue`**：成员对应框架 `TaskQueue` 的源类（添加、查询、执行、当前任务、推进与阻塞上报），弹窗、引导、奖励等一次只运行一个的任务排在其中。桥接时把源任务包成 `IQueuedTask`（每次挑选时读取优先级、检查条件与中止状态），`ITaskQueueHost.Defer` 用源的 Promise 反应以保持源代码的次序，并在源对象上安装转发，让源代码与转换后的代码加入同一个队列。

报告顶层的 `directPlatform` 列出每处对 `wx`/`tt`/`qq`/`qg`/`swan`/`ks`/`jsb` 的直接调用，注明所在的类与成员，以及是否在门面内。这些调用绕过门面，桥接时逐处决定改走端口还是保留。

报告顶层的 `directHttp` 列出源码中每处直接 `new XMLHttpRequest` 与 `fetch`，并注明所在的类与成员。导出运行时实现了这两个接口，请求照常可用；但它们绕过了网关，桥接时要决定是改走网关还是保留直接请求。不属于任何类的项可能是引擎或库的加载代码。

工具不改写这些类。桥接步骤：
1. 在源场景之上实现 `IWindowHost`/`IWindowView`/`IWindowNode`；网络类则实现 `INetworkGatewayHost`/`ISocketHost`，协议细节（地址、编码、握手、系统命令、结果值）留在宿主；
2. 在源对象上安装转发，让源代码与转换后的代码到达同一个 `WindowNavigator`；
3. 把游戏规则放进 `WindowRules` 或宿主。

桥接完成后，转换后代码中的窗口调用才可以改为直接调用框架。

运行时加载的内容经 `CreatorContent.Load` 进入框架的 `AssetLeases`；源资源缓存存入和释放资源时，会计数与归还租约。转换后的代码加载资源时，经源资源管理器或 `CreatorContent.Load`，不要直接调用 AssetDatabase 或 YooAsset。否则资源不在计数之内，开启归零释放后会失去保护。

源代码调用网络、配置表、本地化、存档、音频、事件或窗口时，优先改为调用框架服务，不再经源运行时绕回。框架服务覆盖不到的调用，在工作包中注明原因，保持源语义。
