---
name: grea-develop
description: 开发现有或已采用的游戏工程，处理 Unity 工程维护、资产与配置、获批功能和调优、换皮及自有 Go 服务；保留项目不变量并按影响验收。不负责来源恢复，也不把工程编辑或计划当作交付构建。Keywords: develop, Unity project, feature, bug fix, refactor, full rewrite, reskin, Go server, Editor, prefab, UI parity, YooAsset, HybridCLR, QA, virtual pointer.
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
| 从来源材料恢复、跨引擎转换或形成新工程候选 | [grea-recover](../grea-recover/SKILL.md) |
| 构建制品、验收目标 Player、封装或发布 | [grea-release](../grea-release/SKILL.md) |

已有可维护工程不重做恢复；普通修复不顺带重构。运行代码统一位于 `Assets/Game/Scripts/`，目录与归类见[Unity 工程目录与资产归类](references/Unity工程目录与资产归类.md)，保留 GUID 和程序集身份。复刻原版页面或战斗表现时，先核实原版窗口/子项 Prefab、同状态实图及原控制函数，按[原版画面对照与回查](../grea/references/测试验收与结果交付.md#开发与ui对照)记录基线和允许的二开范围。玩家功能按[完整功能走查、集中修复](../grea/references/测试验收与结果交付.md#按完整功能走查集中修复)推进。

**何时停下**：规划、静态检查、Editor 保存或工具返回成功，都不能单独证明运行和产品验收通过；缺授权或目标模式不明时先问。

## 按需参考

| 情况 | 参考 |
| --- | --- |
| 获准拆分独立模块或接续子 Agent | [功能模块并行协作](../grea/references/功能模块并行协作.md)（主开发负责关键路径与集成；小修不增员） |
| 工程治理、标准采用或跨模块迭代 | [Unity 工程规范与验收](references/Unity工程规范与验收.md) |
| 采用恢复候选或首次脚本导入差异 | [生成态、保存态与项目采用身份](../grea-recover/references/恢复流程与初版交接.md#生成态保存态与项目采用身份) |
| 已有项目成组出现 Prefab 布局/组件/图片失真 | [Prefab 与视觉资产恢复](../grea-recover/references/Prefab与视觉资产恢复.md)（恢复仍由 `prefab` 模块执行） |
| 应用内虚拟指针测试；后台或锁屏后继续验收 | [虚拟指针与用户桌面并行](references/Unity界面还原与输入交互.md#应用内虚拟指针与用户桌面并行)、[输入证据分层](../grea/references/测试验收与结果交付.md#虚拟输入与原生输入分层)、[Mac App 无窗口后台验收](references/Unity界面还原与输入交互.md#mac-app-无窗口后台验收) |
| 整包导出留在宿主的源代码转 C#（`native-work.json`） | [原生转换工作包的 Agent 接手](references/原生转换工作包的Agent接手.md)（每包用改前改后两次导入的 Play 探针验证） |
| 修改整包导出工程中仍在遗留层的功能 | [遗留层功能的按需改写](references/遗留层功能的按需改写.md)（先请用户选“按需改写”或“全量重构”）、[整包导出工程的分层架构](references/整包导出工程的分层架构.md) |
| 选定全量重构 | [全量重构的直接接替路线](references/全量重构的直接接替路线.md)、[全量重构的调度与执行](references/全量重构的调度与执行.md)（`code` 模块的 `rewrite-plan`、`rewrite-run` 等） |
| 资源后端、YooAsset 或 HybridCLR | [Unity 资源加载与代码热更新](references/Unity资源加载与代码热更新.md)（资源更新与代码更新分别验证） |
| 资产、配置、性能、换皮、Cocos、Go 与 Editor 操作 | [开发模式与实施流程](references/开发模式与实施流程.md#任务到专题参考)的任务表，不要求整组加载 |
