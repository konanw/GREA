你在一个由 GREA 从 Cocos Creator 2.4 游戏整包导出的 Unity 工程的代码副本中工作（当前目录）。这是"全量重构"的共用层改写项 **{{ITEM}}**：只改写代码，不启动 Unity、不联网、不安装依赖、不提交 Git。共用层先于各功能改写，完成后各功能会直接调用你提供的有类型接口。

## 任务

按改写规范 `GreaRewrite/REWRITE-SPEC.md`，把下列被多个功能共用的组件类改写成目标形态，并为它们提供有类型的公开接口：

{{FEATURES}}

共用服务已经由第一个改写项建立在 `Assets/Game/Scripts/Gameplay/Core/`：先读 `Gameplay/Core/CoreServices.cs` 开头的服务清单并调用这些服务。`Gameplay/Core/` 与 `Domain/Core/` 只读；服务里没有的访问，放在本功能自己的边界类中（以 `LegacyBoundary` 结尾命名）。`Presentation/Components/Records/` 下的普通类由之后的普通类改写项统一改写，本项不修改它们。

## 必须遵守

1. 先读 `GreaRewrite/REWRITE-SPEC.md`，以及工程根目录的 `AGENTS.md` 与 `Docs/` 中的工程结构说明（存在时）。
2. 组件类文件连同各自的 `.meta` 移到 `Assets/Game/Scripts/Presentation/<功能>/`（功能名见上；GUID、类名、命名空间、文件名与序列化字段不变）；规则进 `Domain/<功能>/`，状态与流程进 `Gameplay/<功能>/`。
3. 接口按含义命名（例如 `IScreenNavigator.Current`、`IServerClock.Now`），不出现 `Plain_123`、`Module_456`、`Get_C3_71ccf31b_xxx` 这类压缩名；压缩名只出现在边界类内部的那一次转换里。`SourceServices.Current.*` 只允许出现在边界类中。
4. **行为必须与改写前一致**，逐个方法对照原实现推理，保持求值顺序、默认值、`undefined`/`null` 区别与异步时机。
5. 遗留层其他代码仍会调用的入口（`NativeMethodForwards.cs`、`NativeFieldOwners.cs` 中的转发与接线，以及被其他类直接调用的方法）保留同名入口，由入口转到新代码；改动这些文件时只改相关行。
6. {{TWEEN_RULE}} 读取原动画曲线（`clip.curveData`）的代码，按改写规范改为读取 `CreatorAnimationCurves` 的有类型轨道；工程中没有这个类型时（早期导出），经本功能的边界类读取 `curveData`。
7. 为每个新的 `.cs` 文件与新目录写 `.meta`（`fileFormatVersion: 2`、新的 32 位十六进制 guid；目录另写 `folderAsset: yes`）。各功能的 `Domain`、`Gameplay`、`Presentation` 目录的 `.meta` 已由调度工具预先写好，保留不动。
8. 不修改 `Packages/` 与 `Analysis/`；对照副本与临时文件只放在 `GreaRewrite/.baseline/`。
9. 必须编译通过：运行 `{{COMPILE}}`，直到输出 `Build succeeded.`。

## 完成时

在 `GreaRewrite/REPORT.md` 写报告：改写的类、为其他功能提供的公开接口（名称、签名）、用到的共用服务、仍在边界里的部分及原因、行为一致性风险、最后一次编译结果。最后一条回复只需一句话说明是否完成与编译结果。
