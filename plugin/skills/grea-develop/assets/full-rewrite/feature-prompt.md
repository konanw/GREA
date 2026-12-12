你在一个由 GREA 从 Cocos Creator 2.4 游戏整包导出的 Unity 工程的代码副本中工作（当前目录）。这是"全量重构"中的一个改写项 **{{ITEM}}**：只改写代码，不启动 Unity、不联网、不安装依赖、不提交 Git。其他改写项由别的 Agent 在各自的副本中并行进行，完成后由调度工具合并。

## 任务

按改写规范 `GreaRewrite/REWRITE-SPEC.md`，把下列功能从遗留层改写成目标形态。每个功能的组件类目前在 `Assets/Game/Scripts/Presentation/Components/`：

{{FEATURES}}

共用服务已经由第一个改写项建立在 `Assets/Game/Scripts/Gameplay/Core/`：先读 `Gameplay/Core/CoreServices.cs` 开头的服务清单，需要屏幕、时间、事件、货币、存档、配置等共用能力时调用这些服务。`Gameplay/Core/` 与 `Domain/Core/` 只读；服务里没有的访问，放在本功能自己的边界类中。

`Presentation/Components/Records/` 下的普通类（`Plain_*`、`Module_*` 等）由之后的普通类改写项统一改写，本项不修改它们，经本功能的边界类调用。

## 必须遵守

1. 先读 `GreaRewrite/REWRITE-SPEC.md`，以及工程根目录的 `AGENTS.md` 与 `Docs/` 中的工程结构说明（存在时）。
2. 目标形态（`<功能>` 为上面列出的功能名）：规则与计算进 `Assets/Game/Scripts/Domain/<功能>/`（不引用 Unity），状态与流程进 `Assets/Game/Scripts/Gameplay/<功能>/`，界面进 `Assets/Game/Scripts/Presentation/<功能>/`。本功能的组件类文件连同各自的 `.meta` 一起移到 `Presentation/<功能>/`（GUID 不变，预制体引用因此不受影响），只做界面绑定与转发；与遗留层交界的边界类也放在这里。使用 `Packages/` 中 GREA 框架包的服务；字段与签名用具体类型。
3. 新代码中不再出现 `SourceServices.Current.*` 及其别名；只有与遗留层交界处允许，并集中在每个功能的一个边界类里，边界类以 `LegacyBoundary` 结尾命名（例如 `<功能>LegacyBoundary`，可分为多个分部文件）。边界类的成员按含义命名（例如 `CurrentScreen`、`ServerNow`），不沿用 `Get_C3_71ccf31b_currentScreen` 这类压缩名；压缩名只出现在边界类内部的那一次转换里。
4. **行为必须与改写前一致。** 不能启动 Unity，所以要逐个方法对照原实现推理，保持求值顺序、默认值、`undefined`/`null` 区别与异步时机。
5. **不能破坏序列化与外部调用：** 组件类的类名、命名空间、文件名、`.meta` 中的 guid 与序列化字段保持不变，只改变所在目录；目录移动后要让组件所在的程序集定义仍能编译，并让引用它们的代码仍能找到它们。遗留层其他代码仍会调用的入口（`NativeMethodForwards.cs` 中的转发、`NativeFieldOwners.cs` 中的接线、被其他类直接调用的方法）保留同名入口，由入口转到新代码。确需改动这些共用接线文件时，只改与本功能相关的行，不重排、不格式化其他行，便于合并。
6. {{TWEEN_RULE}} 读取原动画曲线（`clip.curveData`）的代码，按改写规范改为读取 `CreatorAnimationCurves` 的有类型轨道；工程中没有这个类型时（早期导出），经本功能的边界类读取 `curveData`。
7. 新文件需要 Unity 的 `.meta` 时，为每个新的 `.cs` 文件与新目录写 `.meta`（`fileFormatVersion: 2` 与一个新的 32 位十六进制 guid；目录另写 `folderAsset: yes`）。各功能的 `Domain`、`Gameplay`、`Presentation` 目录的 `.meta` 已由调度工具预先写好，保留不动。
8. 不修改本改写项范围之外的类，不修改 `Packages/` 与 `Analysis/`。
9. 需要保存改写前的对照副本或临时文件时，只放在 `GreaRewrite/.baseline/` 下，不要写 `/tmp` 或其他目录。
10. 必须编译通过：运行 `{{COMPILE}}`，直到输出 `Build succeeded.`。

## 完成时

在 `GreaRewrite/REPORT.md` 写报告：改写了哪些类、用到了哪些共用服务、新增与修改的文件、仍保留在遗留层或边界里的部分及原因、对行为一致性的风险点、补间等未处理项、最后一次编译结果。最后一条回复只需一句话说明是否完成与编译结果。
