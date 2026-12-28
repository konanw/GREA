---
name: grea-analyze
description: 游戏分析与立项。从有权分析的原包生成技术栈和量级报告，体验原版，分析核心循环、系统与变现，比较同类产品，评估客户端/服务端边界、包体值不值得恢复和开发成本，给出有来源的建议；手头没有游戏文件时也用。只做分析和决策，不转换包体，不修改工程，不代替用户批准开发。Use whenever the user wants a game studied before deciding what to build, even with no game files at hand, such as reporting the tech stack and scale of an authorized original package, playing the original, analyzing its core loop, systems and monetization, comparing competitors, judging whether a package is worth recovering, or estimating feasibility and cost with cited evidence; not for unpacking or converting packages into projects (grea-recover), changing a project (grea-develop) or building it (grea-release).
---

# GREA · 游戏分析

**先明确用户要作出的决策**，再读[分析流程与成本判断](references/分析流程与成本判断.md)和共用的[执行规则与术语](../grea/references/执行规则与术语.md)。已有证据按身份与适用范围复用；事实、推断、假设和未知分开。

1. 观察同版本原版，记录核心循环、教学、系统入口和受限分支，方法见[原版运行与内容取证](references/原版运行与内容取证.md)，画面对照规则见测试模块的[测试验收与结果交付](../grea-test/references/测试验收与结果交付.md)。不用静态数量替代体验。
2. 有权分析的原包先跑 `grea workflow analyze` 得到技术栈、平台信息和量级报告，读法见[原包技术栈与量级分析](references/原包技术栈与量级分析.md)；数字是静态规模，不替代体验。只在会改变判断时再补资源、技术或协议证据；需要解包时调用[恢复阶段的只读取证模式](../grea-recover/SKILL.md)，以明确的输入和问题结束，不生成或运行游戏候选。
3. 写游戏分析报告的正文：总体评价、玩法循环、内容与系统、养成与资源循环、商业化、玩家动机、美术（含出图提示词）、竞品、亮点与不足。先用 `grea analyze gameplay-evidence` 抽取界面文字、配置、商品、系统词和美术统计，再按[玩法美术与商业化分析](references/玩法美术与商业化分析.md)的方法写 `judgments.json`，竞品必须联网检索并写明来源和查阅日期，最后用 `grea analyze report` 汇成同一份报告。只有技术统计、没有 `judgments.json` 的报告不能当作分析报告交付。
4. 给出系统与内容规模、客户端/服务器边界、目标路线、成本区间与主要风险。品类常见机制不当原版事实，不把传统人日直接除以 Agent 数。用户要决定做不做，或在几款里选先做哪款时，再读[立项判断方法](references/立项判断方法.md)：参照游戏、差异价值、复杂度等级、AI 能省多少、买量与发行、排序、最小验证和致命风险。
5. 需要结构化报告时按[分析证据归一工具](references/分析证据归一工具.md)编写输入；`evidence_report` 只校验和整理声明，不替分析者判断。

**交付**研究结论、来源/覆盖表、成本前提、未知项，以及哪些证据会改变结论。**何时停下**：报告推荐不是开发授权；用户决定恢复后转 `grea-recover`，已有可维护工程或已批准的原创设计转 `grea-develop`，要一路做到上线的转 [grea-remake](../grea-remake/SKILL.md)。

有转换工程或实玩录屏时，给 `grea workflow analyze` 加 `--project`、`--convert` 或 `--recording`，报告会多出界面截图与录屏对照；配对由人在 `compare.html` 确认后用 `grea analyze confirm-pairs` 记录，见[界面截图与录屏对照](references/界面截图与录屏对照.md)。

命令：`grea workflow analyze` 从原包生成分析报告，`grea analyze gameplay-evidence` 抽取玩法、商业化和美术证据，`grea analyze inspect-target` 检查输入，`grea analyze evidence-report` 处理分析证据，`grea analyze report` 把它们和分析判断汇成一份 HTML；参数见[GREA 命令参考](../grea/references/GREA命令参考.md)。
