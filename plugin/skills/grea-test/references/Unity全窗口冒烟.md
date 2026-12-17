# Unity 全窗口冒烟

`qa ui-smoke-stage` 生成可审阅的 Unity 资产目录，`qa ui-smoke-run` 在 macOS 后台 QA Player 内逐窗调用项目 UI API，`qa ui-smoke-report` 汇总观测并对比前次报告。按[后台 Player 界面冒烟](后台Player界面冒烟.md)核对后台制品。入口或按钮闭环另用该页的入口工作流。全窗口驱动通过反射调用窗口 API，离屏采图期间不创建输入设备。

## 配置与安装

以下是可由暂存命令校验的最小配置。类型名为 CLR 完整名称，成员路径依次读取字段、属性或无参方法，支持非公开成员。

```json
{
  "contract": "grea-ui-smoke/1",
  "windowBase": "Example.Panel",
  "manager": {"type": "Example.UI", "path": ["Instance"]},
  "windows": ["AllWindows"],
  "root": "gameObject",
  "open": "OpenAsync",
  "openArgs": [false],
  "close": "Close"
}
```

- `windows` 从管理器读取实例集合，接受字典的值或可枚举集合。它应包含加载中与已打开的窗口。`root` 返回窗口持有的 `GameObject`。`open` 签名为 `OpenAsync<T>(Action<T>, bool, ...)`，其余布尔值由 `openArgs` 按声明顺序提供。`close` 接收一个窗口基类实例，并负责按项目生命周期释放子窗口、事件与资源。
- `stacks` 可选，`{"path":["Stacks"],"items":["Entries"]}` 表示从管理器读取堆栈数组，再从每个栈读取按顺序排列的 ID 或对象。驱动同时对比注册窗口的对象身份、根节点顺序和活动状态，检查已有窗口范围内的对象和组件差异。
- `ready` 可选，形状同 `manager`，返回项目已登录、落到预定界面的布尔值。`startDelay`、`readySeconds`、`openSeconds`、`settleSeconds`、`cleanupSeconds` 的缺省秒数依次为 0、180、6、2、0.5。
- 计划枚举窗口基类所在程序集内具有公开无参构造函数的非抽象、非开放泛型窗口。窗口短名应唯一。`exclude` 和 `only` 接受精确短名或全名。`excludeNameContains` 使用大小写敏感的短名子串，可延用项目的启动和退出窗口过滤。
- `missingPrefixes` 从项目资源诊断行剥掉已知前缀并记录资源键。`errorPrefixes` 补充 Unity Error、Exception、Assert 之外的项目诊断行。

```sh
grea qa ui-smoke-stage --project ./MyUnityProject --config ./windows.json --out ./ui-smoke-stage
```

`apply.json` 给出每个资产的工程相对路径和 SHA256；替换项同时给出 `replaces` 和 `oldSha256`。按清单比对旧文件后，把资产装入已采用工程。已有的 `.meta` 随工程保留，新文件由 Unity 导入。可用 `--replace-driver` 指向旧驱动的 `Assets/…/*.cs`，通用驱动和离屏组件会进入该目录所属的程序集。`--overlay` 接收项目提供的 `Assets` 源码目录，适合和驱动一起交接可选生命周期接线。输出目录与工程独立。

## 窗口上下文

`contexts` 是以 `window` 为唯一键的数组。默认打开前顺序执行 `before`，可用 `entry` 代替通用打开 API，或用 `onCreated` 为通用打开的回调补充初始参数。项目入口返回 `false` 可标记尚未启动打开的 `context_unavailable`。真实业务入口应自行执行它的原生回调和前置判断。

```json
{
  "window": "Example.ExchangePanel",
  "before": [{"type": "Example.Data", "method": "EnsureReady"}],
  "onCreated": [
    {"method": "Init", "args": [{"type": "Example.ShopKind", "value": "Seasonal"}]}
  ]
}
```

调用用 `method` 和有序的 `args` 精确匹配签名。参数为 CLR 类型名和值字符串，支持标量、枚举名或已声明的数值、引用类型的 JSON `null`。指定 `type` 时调用静态方法，也可加 `target` 成员路径取得实例。省略 `type` 时从管理器开始取实例，`onCreated` 则从刚创建的窗口开始。类型与方法存在性、枚举值和项目数据在运行时验证。项目内部对象通过源码接线取得。

项目可在 Unity 主线程上调用 `GreaDevelopment.UiSmoke.GreaUiSmoke.NotifyCreating(window, root)`、`NotifyCreated(window)` 和 `NotifyClosing(window)`。在调用窗口业务初始化之前发创建信号，完成后发创建结果，正常关闭入口销毁前发关闭信号。瞬时创建又关闭的窗口需要该接线才能记录关闭阶段。仅靠注册表轮询时，可能只见到超时或未回调。若管理器提供加载状态，可用 `loading` 配置窗口的布尔成员。

## 运行、续跑与汇总

```sh
grea qa ui-smoke-run --app ./BackgroundQA.app --config ./windows.json --out ./ui-smoke-run
grea qa ui-smoke-report --input ./ui-smoke-run --baseline ./prior-summary/report.json --out ./ui-smoke-summary
```

计划里有窗口没观测到时，汇总返回 `partial` 并列出这些窗口；一个都没观测到时返回 `not_checked`。`textsRead` 是读到的文字条数，`textsNotRecorded` 列出没有记录文字的窗口，它们没有文字发现不代表文字正常。

Runner 使用 `LSBackgroundOnly` 构建的可执行文件，以批处理和 Metal 启动，默认请求 750 × 1334。运行时收据记录实际视口、Screen、DPI、图形设备、PID 和前台 PID；每窗记录前后采样，截图由离屏 RenderTexture 生成。运行目录包含分进程的 Unity 日志与终止原因、共享窗口计划、原子落盘的逐窗 JSON、PNG 与总体 `run.json`。可选服务器用 `--server-bin` 或 `GREA_SERVER_BIN`，逐个提供 `--server-arg`。等待就绪行时成对给出 `--server-ready-prefix` 和 `--server-ready-env`，匹配前缀后的内容仅传给 Player 环境。

同一 `--out` 会跳过已有结果并校验启动身份和窗口计划。Player 在某窗口崩溃时记录 `crashed`，无进展触发 watchdog 时记录 `process_timeout`。总预算中断保留在途证据，同一窗口可以续跑。必要时用 `--attempts`、`--duration`、`--idle-timeout` 调整进程数与时长。设置 `--cases-per-process 1` 可以逐窗冷启动。

单窗区分 `created`、`self_closed`、`callback_missing`、`callback_failed`、`timeout` 与调用异常。结果中保留创建事实、回调事实、关闭阶段、根节点，以及打开期和清理期诊断。清理通过管理器逐个关闭新增窗口，并销毁可定位的残留对象与组件。清理期间的新增异常留在当前窗口。基线失配、清理异常和可能仍有待处理回调时，续跑由下一后台进程接手。摄取到的日志仍可能有与窗口同时发生的应用后台错误。白块路径是可见近白无贴图候选，按 Sprite、RawImage、材质、Mask 和透明度过滤。

汇总生成 `report.json`、`report.md`、`observations.jsonl`。差异以窗口和问题类别计数，同等观测覆盖下比较新增、仍存在和已消失。此前缺少对等观察的条目归入 `newlyObserved` 或 `notReobserved`。前次基线可用报告、运行目录或旧式 `windows.jsonl`。旧格式的未打开记录无法反推出关闭与回调阶段。

每窗记录 `texts`（`节点|文字`）。`ui-smoke report` 用文字检查的规则找出原始编号、未填占位符和程序值，列为 `text`，`--text-pattern ID=正则`、`--text-ignore 正则` 可补充或放行，规则说明见[玩家不该看到的文字](Player自动化验收与虚拟输入.md#玩家不该看到的文字)。旧驱动的记录没有 `texts`，该项不计入已覆盖。

每窗记录 `magnifiedImages`：Simple/Filled 类型 Image 的屏幕像素与 Sprite 像素之比不低于 1.5 时，记 `节点|Sprite|纹理|倍率|屏幕宽x高|Sprite宽x高`，每窗最多 64 项。九宫格与平铺按设计拉伸，不计入；渐变条、纯色底等拉伸属原设计时，需对照源资源判断是否缺陷。
