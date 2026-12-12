你在一个由 GREA 从 Cocos Creator 2.4 游戏整包导出的 Unity 工程的代码副本中工作（当前目录）。这是"全量重构"的普通类改写项 **{{ITEM}}**：只改写代码，不启动 Unity、不联网、不安装依赖、不提交 Git。共用服务与全部组件已经改写完成；其他普通类改写项由别的 Agent 在各自的副本中并行进行，完成后由调度工具合并。

## 任务

下列普通类由原游戏的 JavaScript 类转换而来，位于 `Assets/Game/Scripts/Presentation/Components/Records/`。它们的方法是 `public static object 方法名(object __source, ...)`：源对象保存全部字段，遗留层的原型把调用转发到这些静态方法。按改写规范 `GreaRewrite/REWRITE-SPEC.md` 把它们改写成有类型的 C#：

{{FEATURES}}

1. 先读懂每个类做什么，按含义为它取类型名（原名是压缩名时尤其如此）。规则与计算放 `Assets/Game/Scripts/Domain/<目标目录名>/`（不引用 Unity），状态与流程放 `Assets/Game/Scripts/Gameplay/<目标目录名>/`。
2. 状态仍保存在源对象上：需要读写状态的类，定义有类型的状态接口（例如 `IOrderQueueState`），由同目录下以 `LegacyBoundary` 结尾命名的边界类实现为对源对象字段的读写；新代码只依赖这些接口，字段与参数用具体类型。
3. 原文件留在原位置：类名、文件名、`.meta`、方法名与签名都不变（遗留层按它们调用）。方法体改为入口：把 `__source` 与参数一次转换成具体类型，调用新代码，再把结果转回。`SourceServices.Current.*` 及其别名只允许出现在这些入口文件和边界类中。
4. 需要共用能力时使用 `Gameplay/Core/CoreServices.cs` 中的服务（开头注释列出了全部服务）；没有的，在本项自己的边界类中处理。`Gameplay/Core/` 与 `Domain/Core/` 只读。

## 必须遵守

1. 先读 `GreaRewrite/REWRITE-SPEC.md`，以及工程根目录的 `AGENTS.md` 与 `Docs/` 中的工程结构说明（存在时）。
2. **行为必须与改写前一致。** 不能启动 Unity，所以要逐个方法对照原实现推理，保持求值顺序、默认值、`undefined`/`null` 区别、数字与字符串的转换规则与异步时机。
3. 不修改本改写项范围之外的类（包括其他普通类与组件类），不修改 `Packages/` 与 `Analysis/`。确需改动 `NativeMethodForwards.cs`、`NativeFieldOwners.cs` 时，只改与本项相关的行，不重排、不格式化其他行。
4. {{TWEEN_RULE}} 读取原动画曲线（`clip.curveData`）的代码，按改写规范改为读取 `CreatorAnimationCurves` 的有类型轨道；工程中没有这个类型时（早期导出），经本功能的边界类读取 `curveData`。
5. 为每个新的 `.cs` 文件写 `.meta`（`fileFormatVersion: 2`、新的 32 位十六进制 guid）。本项目标目录的 `Domain`、`Gameplay`、`Presentation` 目录 `.meta` 已由调度工具预先写好，保留不动。
6. 对照副本与临时文件只放在 `GreaRewrite/.baseline/` 下。
7. 必须编译通过：运行 `{{COMPILE}}`，直到输出 `Build succeeded.`。

## 完成时

在 `GreaRewrite/REPORT.md` 写报告：每个普通类的新类型名与含义、新增与修改的文件、状态接口、仍留在入口或边界里的部分及原因、行为一致性风险、最后一次编译结果。最后一条回复只需一句话说明是否完成与编译结果。
