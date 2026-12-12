你在"全量重构"的集成副本中工作（当前目录）。共用服务、全部组件与普通类已经改写成目标形态；普通类的原文件只剩转到新代码的入口，状态仍经各边界类保存在源对象上。这是最后一个改写项 **{{ITEM}}**：移除遗留层。只改写代码，不启动 Unity、不联网、不安装依赖、不提交 Git。

## 任务

按改写规范 `GreaRewrite/REWRITE-SPEC.md` 的计划第 5 步：

1. 找出仍在使用遗留层的代码：`SourceServices.Current.*` 及其别名、`SourceNodes`、`Assets/Game/Scripts/SourcePackage/` 中的类型、`NativeMethodForwards.cs` 中的转发、`NativeFieldOwners.cs` 中的接线，以及各功能边界类。
2. 把各边界类中转到遗留层的成员改为直接调用已改写的有类型实现；把普通类的状态从源对象移到有类型的实现中，并去掉 `Records/` 下的入口；遗留层中尚未改写的模块级代码与宿主成员，按含义改写到 `Gameplay/Core/` 或对应功能下。
3. 用框架的启动、场景与生命周期替换源运行时的启动链（源场景生命周期、预制体绑定、JS 运行时启动），保持启动顺序与首帧行为不变。
4. 原动画曲线：仍读取 `clip.curveData` 的代码改为读取 `CreatorAnimationCurves` 的有类型轨道（见改写规范"目标形态"）；全部改完后删除 `CreatorAnimationPlayback` 中为遗留代码提供 `curveData` 的转换，数据资产里的 `source` 文本随之不再使用。工程中若仍有 `Assets/StreamingAssets/GreaRecovery/CreatorAnimationCurves.json`（早期导出），一并改为读取数据资产后删除该文件及其 `.meta`。
5. 删除 `SourcePackage/` 及其 `.meta`、`NativeMethodForwards.cs`、`NativeFieldOwners.cs`、各功能边界类，以及只为源运行时保留的程序集定义，并且不再有任何代码调用 `SourceServices`。删除前先把引用改到新代码上。检查会逐项核对这些内容：只要有残留，本项就判为未完成并返工，不会按“部分完成”合并。
6. **按层收拢程序集**（改写规范“目标形态 / 程序集”）：
   - 遗留层删除后，在 `Assets/Game/Scripts/` 的 `Domain/`、`Gameplay/`、`Presentation/` 三个层根目录各放一个程序集定义，删除这三层下全部 `.asmref`；
   - 依赖只允许 Presentation → Gameplay → Domain 单向，Domain 设置 `"noEngineReferences": true`，用到 Unity 的代码移到 Gameplay 或 Presentation；
   - 导出时生成的小程序集（`Grea.Gameplay.Data`、`Grea.Gameplay.Callbacks`、`Grea.Domain.Decisions` 等）并入所在层，除非会形成循环（保留的逐个说明原因）；
   - Gameplay 引用 Presentation 的地方（源值转换、组件端口），改为由 Gameplay 定义接口或事件、Presentation 实现和订阅（依赖反转），让 Presentation 能收拢到层根，过渡 `.asmref` 全部删除；
   - Presentation 层沿用原组件程序集的名字 `Grea.Presentation.Components`；移动程序集定义时连同 `.meta` 一起移，GUID 不变（其他程序集定义可能以 `GUID:` 形式引用它）；
   - 合并或改名其他程序集之前，先搜索并同步修改程序集限定名：`.prefab`/`.unity`/`.asset` 中 `[SerializeReference]` 的 `asm:` 字段、`Type.GetType` 等反射字符串、`link.xml`、其他程序集定义的 `references`，以及 `InternalsVisibleTo`；
   - 编译门禁把全部代码当一个程序集编译，看不到程序集边界，所以收拢后要自查：列出每个程序集定义及其 `references`，确认没有循环；在 `Domain/` 下搜索 `UnityEngine`，确认为零；确认 `Assets/Game/Scripts/` 下不再有指向已删程序集的 `.asmref`。

## 接续

工程中若已有 `GreaRewrite/REPORT.md`，说明上一轮做过本项。先读它的“保留的遗留引用”和“程序集审计”，从那里接着做，不要重复已完成的部分。

## 必须遵守

1. 组件类的类名、命名空间、文件名、`.meta` 中的 guid 与序列化字段保持不变（预制体与场景按它们引用）。
2. 行为必须与改写前一致；改写阶段只保证编译通过，Unity 验收在最终代码上进行（最多三轮），所以要在报告中列出需要重点验证的启动、场景切换与存档路径。
3. 不修改 `Packages/` 与 `Analysis/`；临时文件只放在 `GreaRewrite/.baseline/`。
4. 必须编译通过：运行 `{{COMPILE}}`，直到输出 `Build succeeded.`。

## 完成时

在 `GreaRewrite/REPORT.md` 写报告：删除了什么、替换了哪些启动与生命周期环节、仍保留的遗留引用及原因、程序集收拢结果（每个程序集定义的位置、`references`、删除的 `.asmref` 数量、同步修改的程序集限定名）、需要在 Unity 中重点验证的路径、最后一次编译结果。最后一条回复只需一句话说明是否完成与编译结果。
