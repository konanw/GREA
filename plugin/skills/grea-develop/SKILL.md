---
name: grea-develop
description: 工程开发。在已有或已采用的 Unity 游戏工程或自有 Go 服务中修复缺陷（小修也用）、实现获批功能、调整资源与配置、对照原版修回差异、换皮、重构或移除来源引擎残留，并验证受影响的路径。不从原包恢复，不设计验收套件，不构建发布。Use whenever the user wants an existing or adopted Unity game project or its own Go server changed, even for a small fix, such as fixing bugs, implementing approved features, editing assets and configuration, making behavior match the original again, reskinning, refactoring or removing leftover source-engine code, and checking what the change affects; not for recovering from original packages (grea-recover), designing or running acceptance suites (grea-test), or producing release builds (grea-release).
---

# GREA · 工程开发

**先读**[开发模式与实施流程](references/开发模式与实施流程.md)和共用的[执行规则与术语](../grea/references/执行规则与术语.md)。本技能负责已存在、已采用或已授权创建的游戏工程中的实现、Unity Editor 操作和受影响路径验证。

**第一步**：已有工程用 `grea project inspect` 盘点，增量接收用 `grea prefab intake-plan`，接线与运行分别用 ui 和 qa 模块，见[候选采用与工程事务](../grea/references/候选采用与工程事务.md)。

| 任务 | 路由 |
| --- | --- |
| 已有 Unity 工程的修复、资产/配置、结构治理、Editor 操作 | 本技能，按[任务到专题参考](references/开发模式与实施流程.md#任务到专题参考)读取相应专题 |
| 已有 Unity 工程按模块移除来源引擎残留 | 本技能，只减不增；不重新导出或重建工程 |
| 获批新功能、调优、原型、换皮或自有 Go 服务 | 本技能，先选明确模式并绑定所需合同 |
| 对照原版修复规则、画面、交互或时序差异 | 本技能的 parity 模式，以原版为基线 |
| 从目标一路做到上线的二次开发，先定目标、功能和样品 | [grea-remake](../grea-remake/SKILL.md)，它指明当前一步，再回到本技能实现 |
| 从来源材料恢复、跨引擎转换或形成新工程候选 | [grea-recover](../grea-recover/SKILL.md) |
| 编写或运行验收场景、存档功能套件、后台 Player 冒烟与虚拟指针测试 | [grea-test](../grea-test/SKILL.md) |
| 构建制品、验收目标 Player、封装或发布 | [grea-release](../grea-release/SKILL.md) |

已有可维护工程不重做恢复；普通修复不顺带重构。运行代码统一位于 `Assets/Game/Scripts/`，目录与归类见[Unity 工程目录与资产归类](references/Unity工程目录与资产归类.md)，保留 GUID 和程序集身份。复刻原版页面或战斗表现时，先核实原版窗口/子项 Prefab、同状态实图及原控制函数，按[原版画面对照与回查](../grea-test/references/测试验收与结果交付.md#开发与ui对照)记录基线和允许的二开范围。玩家功能按[完整功能走查、集中修复](../grea-test/references/测试验收与结果交付.md#按完整功能走查集中修复)推进。

**何时停下**：规划、静态检查、Editor 保存或工具返回成功，都不能单独证明运行和产品验收通过；缺授权或目标模式不明时先问。

## 按需参考

| 情况 | 参考 |
| --- | --- |
| 获准拆分独立模块或接续子 Agent | [功能模块并行协作](../grea/references/功能模块并行协作.md)（主开发负责关键路径与集成；小修不增员） |
| 合并了别的分支或别人的改动 | 先运行 `grea project merge-check --project <工程> --changed HEAD^1`，再编译和测试；见[合并以后先检查](references/Unity工程规范与验收.md#合并以后先检查)。经常要合时，用 `grea project merge-gate` 把这些检查并行跑完，全过才推进分支 |
| 改完代码想马上知道编不编得过 | `grea project compile-check --project <工程>`，不开 Unity，十几秒；它不导入资源，也不跑测试 |
| 做 3D 场景、角色或特效，担心发烫、掉帧、占显存 | [3D 场景体检和画面预算](references/3D场景体检和画面预算.md)：`grea project scene-check` 不开 Unity，按预算查面数、材质、贴图、阴影，写明主要是哪几样；加上验收时量的每一眼，半透明叠得越多图上越红 |
| 新做 3D 场景，或把 three.js 网页搬进 Unity | [网页搭 3D 场景再搬进 Unity](references/网页搭3D场景再搬进Unity.md)：先在网页里改到用户点头，再用 `grea asset web-scene-read` 和 `grea asset web-scene-import` 做成 Unity 场景，并排核对 |
| 工程治理、标准采用或跨模块迭代 | [Unity 工程规范与验收](references/Unity工程规范与验收.md) |
| 采用恢复候选或首次脚本导入差异 | [生成态、保存态与项目采用身份](../grea-recover/references/恢复流程与初版交接.md#生成态保存态与项目采用身份) |
| 已有项目成组出现 Prefab 布局/组件/图片失真 | [Prefab 与视觉资产恢复](../grea-recover/references/Prefab与视觉资产恢复.md)（恢复仍由 `prefab` 模块执行） |
| 整包导出留在宿主的源代码转 C#（`native-work.json`） | [原生转换工作包的 Agent 接手](references/原生转换工作包的Agent接手.md)（每包用改前改后两次导入的 Play 探针验证） |
| 修改整包导出工程中仍在遗留层的功能 | [遗留层功能的按需改写](references/遗留层功能的按需改写.md)（先请用户选“按需改写”或“全量重构”）、[整包导出工程的分层架构](references/整包导出工程的分层架构.md) |
| 原版能在本机运行，要用新 C# 逐个系统重写 | [以原版为参照按系统重写](references/以原版为参照按系统重写.md)（`code` 模块的 `port-*`：盘点、检查、两版对比、按顺序放行） |
| 选定全量重构 | [全量重构的直接接替路线](references/全量重构的直接接替路线.md)、[全量重构的调度与执行](references/全量重构的调度与执行.md)（`code` 模块的 `rewrite-plan`、`rewrite-run` 等） |
| 资源后端、YooAsset 或 HybridCLR | [Unity 资源加载与代码热更新](references/Unity资源加载与代码热更新.md)（资源更新与代码更新分别验证） |
| 没有服务器代码，要推出伤害、掉落、归属和多人规则 | [服务器规则反推](references/服务器规则反推.md)；多人在线先问[多人规则提问清单](references/多人规则提问清单.md) |
| 资产、配置、性能、换皮、Cocos、Go 与 Editor 操作 | [开发模式与实施流程](references/开发模式与实施流程.md#任务到专题参考)的任务表，不要求整组加载 |
