---
name: grea-analyze
description: 游戏分析阶段（原“调研”）：体验原版、分析核心循环与系统、比较产品、评估客户端和服务端边界、恢复可行性及开发成本，输出有来源的立项建议。用于分析和决策，不自动创建开发工程、恢复包体或批准开发。Keywords: game analysis, game research, gameplay analysis, core loop, monetization, competitor comparison, feasibility, cost estimate, inspect target.
---

# GREA · 游戏分析

**先明确用户要作出的决策**，再读[调研流程与成本判断](references/调研流程与成本判断.md)和共用的[执行规则与术语](../grea/references/执行规则与术语.md)。已有证据按身份与适用范围复用；事实、推断、假设和未知分开。

1. 观察同版本原版，记录核心循环、教学、系统入口和受限分支，方法见[原版运行与内容取证](references/原版运行与内容取证.md)，画面对照规则见测试模块的[测试验收与结果交付](../grea-test/references/测试验收与结果交付.md)。不用静态数量替代体验。
2. 有权分析的原包先跑 `grea workflow analyze` 得到技术栈、平台信息和量级报告，读法见[原包技术栈与量级分析](references/原包技术栈与量级分析.md)；数字是静态规模，不替代体验。只在会改变判断时再补资源、技术或协议证据；需要解包时调用[恢复阶段的只读取证模式](../grea-recover/SKILL.md)，以明确的输入和问题结束，不生成或运行游戏候选。
3. 给出品类、核心/成长/变现循环、系统与内容规模、客户端/服务器边界、目标路线、成本区间与主要风险。品类常见机制不当原版事实，不把传统人日直接除以 Agent 数。
4. 需要结构化报告时按[调研输入归一工具](references/调研输入归一工具.md)编写输入；`research_report` 只校验和整理声明，不替分析者判断。

**交付**研究结论、来源/覆盖表、成本前提、未知项，以及哪些证据会改变结论。**何时停下**：报告推荐不是开发授权；用户决定恢复后转 `grea-recover`，已有可维护工程或已批准的原创设计转 `grea-develop`。

命令：`grea workflow analyze` 从原包生成分析报告，`grea research inspect-target` 检查输入，`grea research research-report` 处理调研证据，`grea research analysis-report` 把两者汇成一份 HTML；参数见[GREA 命令参考](../grea/references/GREA命令参考.md)。
