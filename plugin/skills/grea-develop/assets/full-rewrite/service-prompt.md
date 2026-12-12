你在一个由 GREA 从 Cocos Creator 2.4 游戏整包导出的 Unity 工程的代码副本中工作（当前目录）。这是"全量重构"的第一个改写项 **{{ITEM}}**：建立共用服务层。只改写代码，不启动 Unity、不联网、不安装依赖、不提交 Git。本项完成后，其余改写项由多个 Agent 并行进行，它们都只调用你提供的服务，不再各自重复写这些访问。

## 任务

按改写规范 `GreaRewrite/REWRITE-SPEC.md`：

1. 查明被许多功能共用的遗留模块与普通类：屏幕与窗口管理、服务器时间与计时、事件收发、货币与背包、存档与玩家数据、配置表读取、音频、网络请求、引导与红点等。依据 `Analysis/Code/native-class-owners.json`、`Analysis/Tasks/native-work.json`，并统计 `Assets/Game/Scripts/Presentation/Components/` 中各组件类对它们的调用次数，选出被至少 5 个功能使用的部分（通常 10–25 项）。
2. 为每一项在 `Assets/Game/Scripts/Gameplay/Core/` 下写一个按含义命名、有具体类型的服务接口（例如 `IScreenNavigator`、`IServerClock`、`IEventChannel`、`ICurrencyWallet`），只放各功能实际会用到的成员；纯数据与值类型放 `Assets/Game/Scripts/Domain/Core/`（不引用 Unity）。
3. 每个接口的实现暂时经边界类转到遗留层；边界类以 `LegacyBoundary` 结尾命名（例如 `CoreLegacyBoundary`，可分为多个分部文件），放在 `Gameplay/Core/`。
4. 写一个统一入口 `Gameplay/Core/CoreServices.cs`（例如静态属性 `CoreServices.Screens`、`CoreServices.Clock`），并在文件开头的注释中逐项列出：服务名、用途、对应的遗留模块或普通类。之后的改写项只读这个文件就能找到服务。

## 必须遵守

1. 先读 `GreaRewrite/REWRITE-SPEC.md`，以及工程根目录的 `AGENTS.md` 与 `Docs/` 中的工程结构说明（存在时）。
2. 只新增 `Gameplay/Core/` 与 `Domain/Core/` 下的文件；不修改任何组件类、普通类、`NativeMethodForwards.cs` 与 `NativeFieldOwners.cs`。这两个目录此后只归本项所有，其他改写项只读。
3. 接口与成员按含义命名，不出现 `Plain_123`、`Module_456`、`Get_C3_71ccf31b_xxx` 这类压缩名；压缩名只出现在边界类内部的那一次转换里。`SourceServices.Current.*` 及其别名只允许出现在边界类中。
4. 服务的行为与对应的遗留调用一致：保持求值顺序、默认值、`undefined`/`null` 区别与异步时机；无法在类型上表达的值保留为明确命名的包装类型，并在注释中说明。
5. {{TWEEN_RULE}}
6. 为每个新的 `.cs` 文件写 `.meta`（`fileFormatVersion: 2`、新的 32 位十六进制 guid）。`Gameplay/Core` 与 `Domain/Core` 目录的 `.meta` 已由调度工具预先写好，保留不动。
7. 不修改 `Packages/` 与 `Analysis/`；对照副本与临时文件只放在 `GreaRewrite/.baseline/`。
8. 必须编译通过：运行 `{{COMPILE}}`，直到输出 `Build succeeded.`。

## 完成时

在 `GreaRewrite/REPORT.md` 写报告：每个服务的名称、成员签名、对应的遗留成员与使用它的功能数、没有纳入的共用部分及原因、行为一致性风险、最后一次编译结果。最后一条回复只需一句话说明是否完成与编译结果。
