# Grea Framework 0.21.0

MIT 自有源码；GREA 的标准 Unity 游戏框架，由原 `com.grea.foundation` 0.3.0、`com.grea.game` 0.15.0、`com.grea.ui.ugui` 0.3.2 与 `com.grea.editor` 0.3.2 合并而成。最低声明 Unity 6000.7。安装时把整个目录作为 embedded package 复制到工程的 `Packages/com.grea.framework`，保留全部 meta。

包内保留原有程序集的边界与名称，使用方按需显式引用：

| 目录 | 程序集 | 依赖与说明 |
| --- | --- | --- |
| `Runtime/Foundation` | `Grea.Foundation.Contracts`（不引用 Unity）、`Grea.Foundation.Runtime` | 生命周期作用域、服务作用域、存档、诊断缓冲、音频与资源目录 |
| `Runtime/Game` | `Grea.Game.Contracts`（不引用 Unity）、`Grea.Game.Runtime`、`Grea.Game.UGUI` | 事件、计时、任务、存档、本地化、配置表、音频、资源租约、窗口导航、网络与平台端口；uGUI 窗口实现 |
| `Runtime/UI` | `Grea.UI.UGUI` | 界面宿主、模态面板、命令按钮等 uGUI 控件 |
| `Editor` | `Grea.Editor`（仅 Editor） | 绑定校验与工程生成器；依赖 URP，只在工程安装了 `com.unity.render-pipelines.universal` 时编译（`defineConstraints: GREA_URP`，由 `versionDefines` 定义），其余工程不需要 URP |
| `Tests/*` | 各部分的测试程序集 | 仅在 Editor 且启用测试时编译；Editor 部分的测试同样要求 URP |

`Grea.UI.UGUI`（界面宿主与模态面板）与 `Grea.Game.UGUI`（窗口导航的 uGUI 实现）职责相邻，合并时各自保留，尚未统一为一套界面层。

## 更新记录

### 0.21.0

- 新增 `SafeScreen.Area`：界面能放在哪里，单位和原点同 `Screen.safeArea`。Unity 在小游戏里把整个屏幕都当作安全区，这时改向微信要：避开刘海和圆角；竖屏还避开右上角的胶囊按钮，下面再空 6 个逻辑像素。电脑版微信的按钮在标题栏里，不避开。横屏不避开胶囊按钮，右上角不要放按钮。其他平台等于 `Screen.safeArea`。
- `UIHost` 改用它，自己写的界面也应改用它。

### 0.20.2

- 修正网页版写存档后崩溃：Unity 6000.7 的网页版执行 `FileStream.Flush(true)` 时会挂起当前代码，期间照常运行下一帧，把挂起代码的栈覆盖掉。`FileSaveStore` 在网页版不再这样做，改为写完后让浏览器在本帧结束时把文件存进它的数据库。其他平台不变。
- 网页版的 `Write` 返回时，内容已在内存里，存进浏览器数据库要再等片刻；在这之间关掉页面，会丢掉最后一次写入。

### 0.20.1

- 修正 uGUI 窗口的层级：已有两个以上窗口时，新打开的窗口会排到上一个窗口下面，弹窗因此被挡住、点不到。现在加入容器的窗口总在最上面。
- 用例在 Unity 6000.7.1f1 的 PlayMode 中运行；去掉修改后该用例失败。

### 0.20.0

- 新增 `Grea.Game.Battle`（在 `Grea.Game.Contracts` 中，不引用 Unity）：分通道的确定性随机数、固定步长的战斗会话、战斗记录与重放。游戏实时战斗和 GREA 的批量模拟（`grea qa battle-simulate`）用同一套规则代码。
- 用例在 .NET 8 和 Unity 6000.7.1f1 的 EditMode 中运行；示例战斗在 macOS 的 Mono 与 IL2CPP Player 里和 .NET 重放逐场一致。

### 0.19.0

- 新增 `ContentRollout`：按内容渠道文件决定这台设备用哪个版本的可下载资源，支持按比例放量、撤回，以及新版本启动失败后自动退回。下载和缓存仍由资源系统（如 YooAsset）负责。
- 用例在 .NET 8 上编译运行；在 Android 模拟器上用 YooAsset 3.0.6 演练过放量、回滚和自动退回，见 GREA 仓库的 `tools/unity/fixtures/content-rollout`。

### 0.18.0

- 步骤场景的 `platform` 段经 `PlatformSimulation` 交给模拟平台，按步骤切换支付、广告、登录和网络的结果；`ThenNetwork` 在应答之后切换网络。
- `SimulatedOrderBackend` 可以存入存档，重启后订单还在；`ScriptedOrderBackend` 放在真实服务端前面，只模拟网络和应答。
- 不兼容：`IOrderBackend` 增加 `ListOrdersAsync`，自有实现要补上，做不到时返回 `Unavailable`。
- `PurchaseFlow.ResumeAsync` 以服务端列出的未完成订单为准，本地记录只是缓存；没有订单号的记录说明从未付款，直接作废，不再重新下单。付款前必须先记下订单号。
- `IAccount`、`IPayment`、`IAds`、`IShare`、`INotifications` 和 `PlatformStandIns` 标为过时，由 `PlatformPortAdapter` 转到 `IPlatform`。
- 平台适配层的全部用例已在 Unity 6000.7.1f1 的 EditMode 中运行。

### 0.17.0

- 新增平台适配层 `Grea.Game.Platform`（在 `Grea.Game.Contracts` 中，不引用 Unity）：
  - 统一接口 `IPlatform`：隐私授权、登录、支付、激励与插屏广告、分享、订阅消息；结果为 `PlatformReply<T>`，带错误码、取消和时限；
  - `PrivacyGate`：按渠道声明，在调用前检查隐私授权；
  - 购买流程 `PurchaseFlow`：意图号先存本地，断网用同一意图号重试，只认服务端发货，结果未知的购买由 `ResumeAsync` 补查；
  - 模拟实现 `SimulatedPlatform`、`SimulatedOrderBackend`：脚本化结果，可从 QA 场景的 `platform` 段读入。
- 配套的服务端改动在 GREA Go 服务器框架的计费服务：订单增加 `cancelled`、`expired` 状态，迟到的支付仍然发货；支付回调去重；对未结算的订单向提供方查单补单，超时过期。
- 旧的平台端口（`IAccount`、`IPayment`、`PlatformStandIns` 等）不变。
- 新用例在 .NET 8 上编译运行通过，未在 Unity 中运行。

## Foundation（原 com.grea.foundation 0.3.0）

MIT 自有源码；M2 候选基础包。最低声明 Unity 6000.7，当前测试组合为 6000.7.1f1/macOS arm64。其他 Editor、Player、IL2CPP 和移动平台未验证。没有 DI 容器、全局单例或隐式服务查找。

`Grea.Foundation.Contracts` 无 Unity 引用；`Grea.Foundation.Runtime` 引用 Contracts 和 Unity Runtime（音频模块 1.0.0）。测试程序集仅在 Editor 且启用测试时编译。安装时将整个目录作为 embedded package 复制到新工程 Packages；保留所有 meta，不复制到 Assets。

## 组件契约与最小用例

| 组件 | 用法、所有权与失败 |
| --- | --- |
| LifetimeScope / OperationStamp | `using (var scope = new LifetimeScope()) { var stamp = scope.Capture("load.1"); }`；每次打开创建新作用域作为代次；关闭先失效/取消，再逆序释放。异步结果在修改状态前调用 `stamp.ThrowIfStale()`。父退出使全部子代次失效。 |
| Lease | `scope.Own(resource, x => x.Dispose())`；一次释放，多次 Dispose 无副作用；释放后 Value 抛异常；不支持多线程并发归还。 |
| ServiceScope | `var app = new ServiceScope(serviceA, serviceB); await app.StartAsync(); ... await app.StopAsync();`；构造顺序启动，逆序清理，含初始化失败项。重复 Start/Stop 复用结果；失败作用域不重启，创建新实例。 |
| SafeScreen | `SafeScreen.Area`；每帧读取并和上次比较，变了就重新摆。像素、左下角为原点。小游戏里向微信要，其他平台等于 `Screen.safeArea`；问不到时当作整个屏幕，只在控制台记一行。 |
| AssetCatalog | 显式字典 key→Unity 对象；`catalog.Acquire<GameObject>("screen", scope)`；记录每 key 引用计数；找不到、类型错、对象已销毁均抛具体异常。对象本身是借用，不会 Unload/Destroy；句柄只释放引用声明。 |
| AudioPlayer | `new AudioPlayer(ownerTransform, mixerGroup).Play(clip, scope, loop: true)`；显式宿主，可选 Mixer；句柄退出立即 Stop/清 clip，延迟 Destroy 子对象。无自动池化；非循环播放结束仍需释放句柄；暂停/静音由持有方控制句柄的 AudioSource。 |
| FileSaveStore | `new FileSaveStore(absoluteTrustedRoot, "player", "qa", true)`；不自动选择 persistentDataPath。QA/玩家命名空间必不同；Read 缺档返回 null。Write 默认最大 1 MiB UTF-8，可由第五个参数 `maxBytes` 另定，带 envelope 版本与 SHA256，Flush→同目录 Move/Replace。**应用每次启动、读存档之前要调用一次 `Recover()`**：上次保存中途被结束会留下 `.pending`，不处理的话存档能读，但之后每次 `Write` 都抛 `IOException`。它提交完整的 `.pending`，隔离损坏的，必要时换回备份；没有完整副本时抛 `InvalidDataException`。网页版写完后由浏览器异步存进 IndexedDB，不需要在网页模板里打开自动同步。<br>实现 `ISharedSaveStore`：`using (store.Lock()) { 读; 写; }` 以存档旁的锁文件跨进程独占，其他持有者最多等待 2 秒，之后抛出 `IOException`，不在未加锁时写入。 |
| DiagnosticBuffer | `new DiagnosticBuffer(128).Record(new DiagnosticEvent("ui", "open.1", "CLOSED"))`；丢弃最旧事件，1–4096 条，每字段最多 80 ASCII 字符；仅记录技术标识，禁止账户/存档/私有路径。Snapshot 返回副本。 |
| UnityPlatformInfo / UnityGameClock | 显式注入 `IPlatformInfo` / `IGameClock`；读取真实平台/焦点或受 timeScale 影响的游戏时间。不把这些接口作为联网、支付或平台权限的成功替身。 |

全部对象在创建它的 Unity 主线程使用，异步续体须回到该线程；没有线程安全承诺。OperationStamp 是协作取消协议，不能阻止忽略它的第三方回调。LifetimeScope.Dispose 取消和释放，但不等待任意外部任务；拥有者仍须观察任务结束。ServiceScope.StopAsync 等待初始化真实结束后才释放；不合作的初始化可能阻塞，调用方需上层超时并保留未完成状态，不能假称资源已清理。

服务在 InitializeAsync 前不得持有需该 scope 释放的资源；Dispose 必须能处理部分初始化。失败与清理异常以 AggregateException 保留；Stop 会再次报告启动失败，确保失败不被吞掉。同步回调内重入 Start/Stop 是明确错误。无可变静态状态，Domain Reload 关闭组合仍需要项目运行验收。

存档根必须是应用独占、无链接的可信目录；同一时间一个写者。可能与其他进程共用存档时，由调用方在读写外持有 `Lock()`。SHA256 用于损坏检测，不是认证/加密。原档损坏/未知版本时拒绝覆盖；`ReadBackup()` 只读备份，恢复与业务 DTO 迁移由项目显式决定。遗留 `.pending` 阻止新写入，保留中断证据。此处实测文件替换和中断夹具，不宣称真实断电、跨平台原子性或旧游戏存档兼容。UI 不直接调用此适配器。

`Tests/Editor/FoundationTests.cs` 包含正常与失败用例；Test Framework 1.8.0 为测试工程依赖，不强制业务项目启用测试包。没有内置配置资产、Prefab、玩家数据或第三方二进制。

M3 增加 BootstrapConfig（entryScene/playerSaveNamespace/qaSaveNamespace），保存启动配置，不含运行状态；Errors() 报告缺失字段和 QA 命名冲突。

## Game（原 com.grea.game 0.15.0）

MIT 自有源码；标准游戏框架的候选包，包括事件、计时、任务、存档、本地化、配置表、音频、资源租约、窗口导航、网络与平台端口。最低声明 Unity 6000.7。用例已在 .NET 8 和 Unity 6000.7.1f1（macOS，批处理、无图形）下运行：EditMode 84 个、PlayMode 24 个全部通过（含示例工程的用例），PlayMode 含 uGUI 窗口用例。uGUI 窗口的画面（截图）与 Player 构建尚未验收。没有全局单例或隐式服务查找；每个服务由项目创建并交给需要它的代码。

`Grea.Game.Contracts` 不引用 Unity，只依赖 `Grea.Foundation.Contracts`。`Grea.Game.Runtime` 是 Unity 适配（`UnityAudioOutput`、`UnityContentHandle`、`UnityDevice`，以及仅在 Editor 编译的 `EditorContentSource`），引用前者。`Grea.Game.UGUI` 是窗口导航的 uGUI 实现，依赖 uGUI 2.7.0。这些程序集的 `autoReferenced` 都为 false，使用方显式引用。测试程序集仅在 Editor 且启用测试时编译。

## 组件契约

| 组件 | 用法与失败 |
| --- | --- |
| EventBus | `bus.On("ready", payload => ..., owner)`、`bus.Emit("ready", data)`、`bus.OffByContext(owner)`。<br>回调与上下文这一对只订阅一次。一次发射按快照执行，期间新增或退订的从下一次发射起生效。<br>顺序：先按上下文名称（`IEventContext.EventContextName`），再按节点 id；没有节点的在前。<br>设置了 `Failed` 时，单个订阅者失败后其余照常执行；未设置时第一个失败直接抛出。<br>`Append` 把订阅者追加到末尾，不排序也不查重，用于从别的存储迁入订阅并保持原顺序；`SubscribersOf` 返回事件的订阅者副本。 |
| Timers&lt;TOwner&gt; | `timers.Schedule(owner, key, elapsed => ..., interval, repeat, delay)`，每帧调用 `Advance(deltaSeconds, enabled, onError)`。<br>与引擎组件计时器一致：新计时器等一次 Advance 才开始计时；先过 delay，之后每过一个 interval 触发一次；repeat 为首次之后的额外次数，NaN 或无穷表示一直重复。对同一 owner 与 key 再次 Schedule，只改间隔。<br>未启用的 owner 不推进；同一次 Advance 中被取消的计时器不触发。 |
| TaskQueue | `new TaskQueue(host).Add(task)`。<br>同一时间只运行一个任务：在 `Check()` 通过的任务中选优先级最高的，同优先级先加入者优先。当前任务结束、调用 `Execute()`，或向空闲队列加入任务时选下一个；已中止的任务在下次挑选时移出。<br>当前任务运行超过 `BlockedAfterMs` 且有任务在等时，经 `host.Blocked` 报告，每 `BlockedEveryMs` 至多一次。任务的异常交给 `host.Unhandled`。 |
| KeyValueStore | `new KeyValueStore(saveStore)`，提供 `GetItem`、`SetItem`、`RemoveItem`、`Key(i)`、`Length`、`Clear`，语义与浏览器和小游戏的 localStorage 相同：缺少的键返回 null，保持插入顺序。<br>整个存储作为一个 JSON 字符串对象文档写入 `ISaveStore`；值未变时不写。<br>读到的文档格式不对时抛出 `FormatException`，不猜测内容。<br>JavaScript 字符串里没有配对的代理字符写成 `\uXXXX`，文档始终是合法 UTF-8，读回同样的 UTF-16 代码单元。<br>存储是 `ISharedSaveStore` 时，每次操作都持锁并重读文档，另一个进程的写入不会丢失。<br>`Keys` 返回按插入顺序的副本；`ImportIfEmpty(rows)` 只在存储为空时把旧存储的全部条目一次写入，用于迁移。 |
| ContentRollout | `new ContentRollout(store, build, builtin)`：`build` 是安装包编号，`builtin` 是随包资源的版本。<br>启动时先 `Begin()` 得到要用的版本；取到渠道文件后 `Choose(json)` 返回要换的版本，没有变化、读不懂、安装包不符合或已被本机放弃时返回 null；文件全部下载好才 `Activate(版本)`；能玩之后 `Confirm()`。<br>激活后一直没有 `Confirm` 的版本，默认启动 3 次后放弃，退回上一个确认过的版本，没有则用随包资源；`Rejected` 是被放弃的版本，不会再选。确认过的版本不会因为玩家中途退出而退回。<br>安装包编号变化时清掉旧选择，从新包自带的资源开始。`InstallId` 是本机随机编号，只用来决定属于哪一部分玩家。只做判断，不联网、不下载。 |
| 战斗（`Grea.Game.Battle`） | 规则实现 `IBattleGame` 和 `IBattle`，只用传入的配置、`BattleRandom` 和操作，不用系统时间、系统随机数和静态可变状态。<br>游戏：`new BattleSession(game, new BattleSetup(关卡, 账号, 种子))`，按 `TicksPerSecond` 调用 `Step()`，操作用 `Input(命令, 参数)`，画面读 `Battle`；`Step` 抛出异常时调用 `Fail(error)`。<br>随机：`random.Stream("用途")` 的 `Range`、`Chance`、`Weighted`、`Value`，各通道互不影响，同一种子在各平台相同。<br>记录：`session.Record(BattleConfig.Version(配置文本))`，`BattleRecords.Save` 只在测试运行时写文件；`BattleRunner.Replay` 重放并给出第一个不同的事件。接入方法见 GREA 测试技能的“战斗批量模拟与重放”。 |
| Localization | `new Localization(languages, language => 读取该语言的标签 JSON 或 null)`；`SetLanguage`、`Reload`、`Get(key, args)`、`TextOf`、`KeyOf`、`Reloaded` 事件。<br>标签文件是键到文本的扁平 JSON 对象，按需加载，加载后保留；没有标签文件的语言保留上一份标签。空标签和缺失的标签都返回 null。<br>标签由项目自己读取时（例如源程序赋值的标签表），`labels.Use(LabelTable.From(条目))` 把它设为当前标签，并触发 `Reloaded`。<br>`ResolveStartLanguage(saved, preferredIndex, systemDefault)`：已保存的选择优先，其次是有效的偏好序号，最后是项目根据系统语言得出的默认值。 |
| Json | `Json.Parse(text)`：对象为 `JsonObject`，数组为 `List<object>`，数值为 double，其余为 string、bool 与 null。<br>`JsonObject.Keys` 按 JavaScript 的枚举顺序：数组下标形式的键升序在前，其余按文件顺序；重复的键保留首次出现的位置和最后一个值。<br>不是 JSON 的输入抛出 `FormatException`，注明偏移；超出范围的数值为无穷，与 `JSON.parse` 相同。.NET 8 与 Unity 的 Mono 运行时都是如此：Mono 的 `double.Parse` 会抛出溢出，这里改为返回无穷。 |
| KeyedTable / ConfigTables | `tables.Keyed<TKey, TRecord>(名称, 取键, 解码)` 返回 `KeyedTable`：`Get(key)`、`TryGet`、`Records`（文件顺序，重复键的记录也保留）。<br>重复键按 `DuplicateKeys` 处理：默认 `Throw`；`KeepFirst` 对应找到第一个即停的查找，`KeepLast` 对应逐条赋值的映射。<br>`tables.Single(名称, 读取)` 用于单记录表。`tables.Load(名称 => JSON 文本或 null)` 清空后重载全部表，返回没有文档的表名；全部加载时才触发 `Loaded`。文档可以是记录数组，或记录对象（按 JavaScript 顺序读取）；格式错误抛出 `FormatException` 并注明表名。<br>已有的表可按"同键原地更新"登记：`tables.Keyed(名称, 表, 键字段, fill)`，`fill(条目, null)` 新建记录，`fill(条目, 已有记录)` 更新键已存在的记录且不改位置；没有键字段的条目总是新建。传入 `SheetGroups` 时文档是 sheet 对象，记录同时按 sheet 分组，归属最先带来该键的 sheet。`tables.Single(名称, 取当前, 设置, fill)` 用于单记录表。<br>`tables.LoadDocuments(名称 => 已解码文档或 null, merge)` 读取 Json.Parse 形式的文档（`JsonObject.From` 构造对象），用于 JSON 文本以外的项目格式：没有文档的表保留原记录；`merge` 为真时追加与原地更新，不清空。每次调用后触发 `DocumentsLoaded`。 |
| AudioVoices | `new AudioVoices(output)`；`Play`/`PlayMusic`/`PlayEffect` 返回新 id，没有片段时为 -1。<br>同一片段最多 `MaxInstances`（默认 24，至少 1）个声音，超出时停掉最早的。音乐与音效各有音量（钳到 0–1，NaN 为 1）。<br>`PauseAll` 记住它暂停的声音，`ResumeAll` 只恢复这些；`PauseAllEffects` 另记一组，且每次替换上一组。`StopAllEffects` 不停已暂停的音效。<br>`State`：不存在为 Error，暂停为 Paused，在播为 Playing；刚开始一帧内未播为 Initializing，此后为 Stopped。<br>`Advance(finished)` 释放自行停止的声音，按 id 顺序报告其结束回调；主动停止的不报告。<br>声音经 `IAudioOutput`/`IAudioVoice` 端口播放，Unity 实现是 `Grea.Game.Runtime.UnityAudioOutput`：所有声音挂在一个跨场景对象上；场景没有启用的 `AudioListener` 时，由它自带一个。 |
| AssetLeases / ContentCatalog | `new AssetLeases(source, retention)`：`Load(key, type)` 按键缓存，引擎已丢弃的对象会重新加载；`Acquire`/`Return` 计数持有者；`SetDependencies` 让资源在被持有期间也持有其依赖。<br>计数归零后等下一次 `Advance`，同一帧内重新获取会取消。之后按策略处理：`KeepForSession`（默认）只把它列入 `Idle()`；`ReleaseAtZero` 释放句柄、移出缓存，`Pin` 过的键除外。<br>`NoteUse` 在资源无人持有时计入 `IdleUses`；多余的归还计入 `ExtraReturns`。循环依赖会互相持有，不会递归。<br>`ContentCatalog`：资源按组排列，`Find` 跟随重定向到持有资源的组（重定向成环时停止），可按唯一 id 跨组查找；`FindAddress(组, 地址, 类型)` 按代码加载用的地址查找。<br>资源经 `IContentSource`/`IContentHandle` 端口加载；Editor 中为 `EditorContentSource`（AssetDatabase，释放为空操作）。 |
| WindowNavigator | `new WindowNavigator(host, rules)`；`RegistView(id, content, modal, level, modalTouchHide, viewType, autoDispose, customParam, options)` 注册，`AddView`/`HideView`/`HideAllView` 打开与关闭。<br>Single 窗口成栈：打开新的 Single 时，当前队列暂停入栈；关闭顶层时恢复栈中直到最近一个 Single 的窗口。Upon 窗口叠在上面，最多 `MaxUponInstances` 个，超出时关最早的。Screen 窗口关闭全部 Single 与 Upon。<br>非自动释放的实例关闭后会被复用；视图加载失败时，实例进入 Error 状态，并抛出带 `[窗口名]` 前缀的错误。<br>共享遮罩放在最上层想要遮罩的窗口之下；选项 `UseInstanceModal` 的窗口用自己的遮罩。遮罩值 0–1，乘以 `OpacityRange`。<br>状态变化经 `IWindowHost` 发出事件（`WindowEvents`）与信号（`Window_<id>_Open/Close`、`AllWindowsHide`）；全部窗口关闭后，延迟 `ReleaseDelayMs` 调用 `ReleaseUnusedAssets`。<br>`IWindowHost.Enqueue` 在桥接源运行时时排成 Promise 反应，保持源程序的次序；直接使用时可立即执行。<br>数值规则在 `WindowRules` 中，默认值取自来源客户端：Upon 上限 3、共享遮罩 0.75、自带遮罩叠加 ×0.6、淡变 1/6 秒、加载提示 800 ms、释放延迟 1,800 ms。 |
| PopupQueue | `new PopupQueue(taskQueue, navigator, blocked)`；`AddWindow(id, data, priority, options)` 把窗口作为弹窗排队，窗口关闭（`WaitClose`）时任务结束；`AddTask(name, priority, condition, show)` 排任意展示（如奖励）。<br>按优先级一次一个，只在没有窗口打开或正在关闭（`AllowOverlap` 除外）、且项目的 `blocked` 不成立时执行；同名任务排队中时不重复添加。<br>`WindowNavigator.WaitClose(id)` 在窗口没有活着的实例后完成。 |
| NetworkGateway | `new NetworkGateway(host)`；`RegisterSingle(command)` 后，同名命令同一时间只发一次，在途时其他调用共用同一个回复，回复后再次放行。<br>`SendSocket`/`SendHttp` 失败或无法发送时，返回 `host.NetError()` 而不抛出；发送时同步抛出的异常照常抛给调用方。缺少 socket 时先报告。<br>`WatchOnline` 每秒检测在线状态，变化时通报变化前后的值；`WaitConnected` 一直等到连接建立。请求与回复都是项目的值，网关不解读。 |
| SocketSession | `new SocketSession(host, settings)`；`Connect(direct, handshake, bytes)` 在下一次 `Update` 开始连接，进入运行后完成为 true，会话先关闭则为 false。宿主每帧调用 `Update`。<br>请求带递增序号，服务端确认前一直保留，重连后从最早未确认的重发。收到的消息按序号投递，有空缺时等待，超过 `ReorderTimeout` 就重连。回复按 `Resp` 结清对应请求，其前没有回复的请求结清为 Skip。心跳携带待发的确认；静默超过 `HeartbeatTimeout` 时重连；网络状态变化时重连。<br>连接受总超时、单次超时与重试间隔约束；直连会话出错时关闭而不重连；连续 `MaxBadMessages` 个无法解码的消息会关闭会话；消息的 `Kind` 为 Error 时重连，为 Fatal 时关闭，`Code` 为负时投递后关闭。<br>会话时钟每次 `Update` 最多前进 `MaxClockStep`，游戏暂停不会导致超时。地址、编码、握手字节与结果值由 `ISocketHost` 提供。<br>`FramedSocketChannel(raw, frameSize, magic)` 把大消息拆成 8 字节头加分块，收到时再拼回。 |
| 平台端口 | 端口：`IAnalytics`（埋点）、`IAccount`、`IPayment`、`IAds`、`IShare`、`INotifications`、`IDevice`、`IAppLifecycle`，以及按名称调用的 `IPlatformExtension`。操作返回 `PlatformResult`：成功（带平台自己的数据）、取消、不可用、失败；广告看完为成功，中途关闭为取消。<br>`PlatformStandIns` 实现全部端口，供没有平台 SDK 时使用：每次调用记入 `Calls`（含参数，只在内存中）；给了 `DiagnosticBuffer` 时只记操作与结果。账号、支付、广告、分享、通知返回不可用，不伪造成功；需要其他结果时用 `Script(操作, 结果...)` 按序给出，用完后恢复为不可用。设备操作只记录。生命周期与返回键由宿主经 `Raise*`/`PressBack` 报告。<br>`UnityDevice`（`Grea.Game.Runtime`）：剪贴板、屏幕常亮、振动与退出；自动化运行（默认为批处理模式）中只记录，不动系统剪贴板、屏幕与进程。 |
| 平台适配层（`Grea.Game.Platform`） | 新游戏代码用这一套接入登录、支付、广告、分享、隐私授权和订阅消息；上一行的端口留给原生转换出的游戏挂接原平台门面。游戏代码只依赖 `IPlatform`，组合根选择实现，换渠道不改业务代码。<br>所有操作返回 `Task<PlatformReply<T>>`，带 `CancellationToken`：`Status`（Ok、Canceled、Failed、Unavailable、Unknown）供业务分支，`Error` 说明原因（玩家取消、调用方取消、超时、断网、不支持、隐私未授权、正忙、无广告填充等），渠道原始码只进 `ChannelCode`。时限和取消只结束等待；支付在拉起后被放弃回 Unknown，由服务端订单决定。没有能力的端口回 Unavailable，不为 null。<br>`PrivacyGate` 按渠道声明的 `PrivacyRequired`，在调用前检查隐私授权：未授权时先请求（`Prompt`）或直接拒绝（`Fail`），玩家拒绝后不再自动询问。<br>`PurchaseFlow`：先把意图号记入 `IPendingOrderStore`，下单断网时用同一意图号重试，拉起支付后只认服务端订单为 granted；结果未知的购买留到 `ResumeAsync`（启动和回到前台时调用）补查。它不改游戏状态。`KeyValuePendingOrderStore` 把待查购买存进键值存档。<br>`SimulatedPlatform` 与 `SimulatedOrderBackend` 用于 Editor、开发构建和测试：支付、广告、订阅默认不可用，登录给出服务端 devtoken 能校验的固定凭证，分享不确认结果。每个操作按脚本依次给出结果（`ok`、`canceled`、`offline`、`timeout`、`hang`、`lostReply`、订单状态等），可以由 `PlatformScript.FromJson` 从 QA 场景的 `platform` 段读入；断网时需要联网的操作回 Network。测试在 .NET 8 上编译运行（`tests/development/test_platform_adapter.py`），未在 Unity 中运行。 |
| UGUI 窗口（`Grea.Game.UGUI`） | `UguiWindowNode`：`IWindowNode` 的 uGUI 实现，激活状态、`CanvasGroup` 透明度、父 `Transform`；容器内的子节点按 `ZIndex` 排序（`UguiWindowLayer`），淡变以非缩放时间进行（`UguiFade`）。<br>`UguiWindowView`：窗口视图基类，打开时挂到父节点下，下一帧报告数据就绪；关闭时下一帧报告关闭，需要释放的视图随后销毁。子类实现 `OnShow`/`OnData`/`OnHide`。<br>`UguiWindowHost`：宿主的场景部分，包括容器、全屏黑色遮罩（阻挡输入并报告点击）、帧与计时（`UguiFrames`）、日志与错误值；项目覆盖 `LoadView`、`NameOf` 与事件。 |
| StageLocks | `new StageLocks(host, 全部解锁时保留的键…)`；`LockStage(target, context)` 按键加锁，再次加锁只替换上下文。上下文可以是 `windowCount0`（仅在没有窗口时成立）或 `topWindow`（仅当指定窗口在顶层时成立），不成立时不加锁。`RefreshLocks` 去掉上下文已失效的锁。有锁时显示舞台遮罩；`LockNode` 在节点上方放一层自己的遮罩。 |
| LabelTable / LabelTemplate | `LabelTable.Parse(json)`：值必须是字符串。按文本反查键时，先按升序查数组下标形式的键，再按文件顺序查其余键，与 JavaScript 属性顺序一致。<br>`LabelTemplate.Format(text, args)`：依次替换 `{0}`、`{1}`… 的每一处，前一个参数里出现的占位符会被后面的参数继续替换；替换文本按 JavaScript `String.replace` 的规则处理 `$$`、`$&`、`` $` ``、`$'`。 |

全部对象在创建它的线程使用，不承诺线程安全。TaskQueue 的续体经 `host.Enqueue` 回到宿主线程。

## 来源与边界

这些设计取自一个已采用工程中运行过的子系统，去掉了事件名、日志文字和游戏日历等游戏相关内容。分层固定为三层：Contracts 是纯 C#，Runtime 是 Unity 适配，协议编码、表结构、窗口编号等由项目注册。模块之间用显式作用域，不使用全局单例。

转换工具把存档、音频、资源和计时调用直接改写为本框架的服务；事件、窗口、本地化、配置表和网络按代码结构识别，识别不了的写进工作包，由开发者或 Agent 接入。

以下几点还没有在其他游戏上验证：

- 窗口管理器能对应到 Single、Upon、Screen 三种窗口，网络能对应到“网关加长连接”两层。
- 平台调用集中在一个按模块分组的入口。直接调用各平台 SDK 的游戏只会列出调用位置。
- 资源依赖表覆盖全部依赖。导出工程默认 `KeepForSession`，确认后再由项目改为 `ReleaseAtZero`。

## UI（原 com.grea.ui.ugui 0.3.2）

MIT 自有源码。依赖 Foundation 0.3.0 和 uGUI 2.7.0；实测 Editor 6000.7.1f1 的组件 PlayMode，不代表视觉/输入设备/目标 Player 验收。包包含组件源码；M3 通过 Editor API 生成 UIHost、ModalShell 和 ButtonShell，不分发手写 YAML。

| 组件 | 必需字段与契约 | 最小用例及失败 |
| --- | --- | --- |
| CommandButton | `button: Button`；只管理命令监听，不持有存档和玩法状态。Button 自有 Transition 负责反馈。 | Configure(button)→Bind(owner, async stamp => ...)；一次处理中丢弃额外点击，临时禁用交互。关闭/禁用 Unbind，晚完成先检查 stamp。缺 Button 抛错。 |
| ModalPanel | `content`、`blocker`、`closeButton`、`firstSelected`、`events`；宿主必须位于 content 外，blocker 应有 raycast Target，Canvas 排序由项目设置。 | Configure→Open(parent)→Close→Open；重复 Open 不叠监听；关闭使 VisibleScope 失效并恢复原焦点。缺字段在打开前报错。 |
| ScreenHost | 无序列化字段；调用者显式传入 panel/owner。 | Show(panel, owner) 替换当前页面，Close 幂等。不是弹窗堆栈；多个独立 host 的输入优先级由项目管理；null 目标抛错。 |

按钮 Pending 是已观察的处理任务，**任务完成不等于业务成功**，还需检查 Outcome（Idle/Running/Completed/Cancelled/Failed），失败细节为 LastError。业务命令必须在提交状态/更新视图前检查 stamp，并定义提交后取消语义；本包不实现分布式事务。绑定销毁不强制杀死用户 Task；调用方需要观察返回任务和取消。业务错误不打印完整数据。组件仅支持 Unity 主线程。

基础用法：创建 `LifetimeScope`；用 `CommandButton.Configure(button)` 绑定 Button；用 `Bind(scope, stamp => { stamp.ThrowIfStale(); session.Execute(); return Task.CompletedTask; })` 发出请求；页面退出调用 scope.Dispose 和 Unbind，重开使用新 scope。不得通过 onClick 直接修改持久化 DTO。持有 `ModalPanel.VisibleScope` 的异步内容请求在关闭后失效。

最小运行/失败例见 `Tests/Runtime/UiTests.cs`：重复绑定、快速点击、错误、缺引用、弹窗反复打开/焦点恢复、禁用解绑、音频退出清理。程序化事件测试不等于鼠标/触摸/键盘输入或遮罩视觉验证。返回键、手柄导航、动画、叠栈、对象池、列表和自动加载未实现。

M3 增加 UIHost：显式绑定 canvas/pageLayer/modalLayer/toastLayer/events/openButton/modal；Start 或重新启用后绑定开窗按钮，禁用/销毁取消作用域并关闭弹窗。每个宿主只拥有一个 EventSystem；项目不得重复实例化宿主。组件缺字段会明确报错。生成器按这些字段回读校验。


## 0.3.0 显式制作接口

`ButtonPressFeedback.Configure(Button, Transform visual, float scale, float seconds)` 只缩放显式视觉目标的 x/y，保留 z 和稳定点击区域。使用非缩放根 Button，另设视觉子节点；比例为 (0,1]、时间非负且有限。按下后松开恢复，退出/拖动/失焦/禁用/销毁取消；退出后重新进入不重新武装。其他指针不能夺取当前按压；组件不派发点击、不修改业务、不引入 tween 引擎。外部重新制作的基础缩放不会在取消时丢失。键盘提交仍由 Unity Button/CommandButton 处理，不假称产生鼠标缩放。

`UIHost.safeAreaRoot` 是可选的原生布局入口；`ApplySafeArea(Rect safePixels, Rect viewportPixels)` 接受同一原点、同一**物理像素**单位的矩形，先求交再归一到 anchors，支持非零窗口原点。`Vector2` 重载表示原点为零的屏幕尺寸。非法、非有限或不相交输入抛错且不写布局。平台 SDK 的逻辑像素/左上角坐标由平台适配器转换。配置后运行时在 Screen.safeArea/窗口尺寸变化时更新；不是每帧查来源节点图。

`UIHost.bindOpenButton=false` 让项目自行拥有命令绑定，避免默认 demo Start 重绑；旧资源默认 true 保留行为。`ModalPanel.ConfigureContentSlots(RectTransform body, Text heading)` 提供 ContentSlot/Title/CloseButton 显式制作接口；body 必填、标题可选，旧 Configure 的五参数与焦点恢复行为不变。生成配方会要求标题槽，但旧手工面板可不提供。没有模态栈、异步窗口加载或自动音效策略。

键盘命令暂时禁用按钮时，CommandButton 保留原有导航选择，供模态面板捕获并在关闭后恢复；若 Deselect/Select 回调使作用域失效则不再派发旧请求。异步任务期间用户切换到其他控件后，完成不会抢回焦点。该规则由真实键盘首击失焦反例驱动，接口测试与实际 Player 输入仍分别验收。

## Editor（原 com.grea.editor 0.3.2）

MIT 自有源码。依赖 Foundation 0.3.0 / uGUI 0.3.2，仅 Editor 程序集，没有 Runtime→Editor 引用。BindingValidator 保持只读；M3 新增 ProjectGenerator，只允许 grea 拥有的暂存工程创建资产。

最小用法：`var findings = Grea.Editor.BindingValidator.Inspect(explicitRoot);`。检查指定 GameObject 及其 inactive 子节点；返回对象相对路径、组件完整名、字段名与 `MISSING_SCRIPT` / `MISSING_BINDING`。实现 IBindingCheck 的组件提供必需字段列表。null 根抛 ArgumentNullException；正常空根返回空列表。见 `Tests/Editor/BindingTests.cs`。

不全场搜索、不修改资产、不补默认引用。没有声明校验协议的组件不被判定为“全部绑定正确”；空 findings 也不代表 Prefab/Scene 结构、Canvas 排序、资源加载、UI 显示或玩法通过。ProjectGenerator 经 PrefabUtility/AssetDatabase/EditorSceneManager 创建 Prefab、配置和场景；记录 GUID/fileID 和逐资产哈希日志。已记录资产只校验不重写，pending 或人工修改使恢复停止。Run 入口仅从暂存工程 Tools/Generated/request.json 读取已预检配置；普通项目应通过 grea 的 plan/generate/recover 契约调用，不能直接对已有工程执行。

将包目录保留 meta 复制到新测试工程 Packages；同时安装所需自有包。业务工程正式接入需经过对应项目授权和验收。

生成器额外依赖 uGUI 与 URP 17.7.0 的 Editor 可用 API。生成/恢复测试位于 grea tests/unity/m3，必须带隔离测试工程标记才执行。当前不升级基础 Prefab，也不 Apply Variant overrides。


0.3.0 的 ProjectGenerator 版本为 0.1.2。ButtonShell 使用稳定根 Image/Button/CommandButton 与单独 Visual/Image/Label/Icon 和 ButtonPressFeedback；Icon 默认关闭。ModalShell 使用遮罩、原生 Frame、正文槽、标题与关闭按钮。UIHost 提供 1080×2340 参考分辨率、SafeArea 和三层容器，以及单一 EventSystem。字体引用 Editor 自带 LegacyRuntime.ttf，不复制原游戏字体；具体包体许可仍按 Unity 条款。

生成配方是资源唯一来源；Journal 记录真实 GUID/fileID/文件和 meta 哈希。人工改文字、尺寸、颜色后可以保存重开，但再次生成必须拒绝覆盖。缺少生成资源的 safeAreaRoot/contentSlot/title 会定位 Prefab 路径、组件和字段；BindingValidator 对旧手工资源保持原契约。仅新隔离工程制作，不能用此 API 批量重写用户工程。

ModalShell 仅关闭按钮的默认导航为 None，避免方向键落入背景；项目为实际内容按钮显式连接导航，不能依赖所有活动 Selectable 的自动几何搜索来构成模态边界。两个示例分别连接内容动作与关闭按钮，错误弹窗隐藏内容动作时仍可关闭。它不是任意层数的模态栈或输入框架。
