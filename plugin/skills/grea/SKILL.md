---
name: grea
description: GREA 游戏工作流总入口。目标或工程状态不明、任务跨多个阶段而又不是做一个要上线的新版本，或询问 GREA 自身的命令、参数、安装、插件与 MCP 连接时使用，没有对应阶段时先加载本技能再调用 GREA 工具；阶段明确时直接用对应技能。Use as the entry point for GREA game workflows, and load it before calling GREA tools when no stage skill fits, whenever the goal or project state is unclear, the task spans several stages, or the question is about GREA itself (its commands, parameters, installation, plugin or MCP connection); a task that clearly belongs to one stage goes to grea-analyze, grea-recover, grea-develop, grea-test or grea-release, and carrying a game through to a new released version goes to grea-remake instead.
---

# GREA · 分析、恢复、开发、测试与发布

**先读** [执行规则与术语](references/执行规则与术语.md)：所有技能共用的约束、目标引擎（新工程统一 Unity，Cocos 只作恢复输入和存量兼容）、证据与授权规则都在那里，各技能不再重复。首次使用按[第一次只读盘点](references/工具调用与证据契约.md#第一次只读盘点)核对安装与工程；自动处理工作流回执时参照[工作流回执与迁移](references/工具调用与证据契约.md#工作流回执与迁移)。

GREA 维护来源恢复、工程采用、验证和发布工具；具体业务与实际可玩结果由游戏开发者负责。先核用户目标、工程状态、工具版本和已有证据，再选阶段。

## 七个模块

| 当前任务 | 技能 | 本阶段出口 |
| --- | --- | --- |
| 体验、分析品类/系统、评估成本与立项 | [grea-analyze](../grea-analyze/SKILL.md) | 有来源的分析结论、范围建议和未知项 |
| 取得技术证据、从包体恢复或跨引擎转换 | [grea-recover](../grea-recover/SKILL.md) | 来源去向清楚的独立候选与实际恢复缺口 |
| 采用工程、补业务、功能开发、换皮、Go服务、治理与修复 | [grea-develop](../grea-develop/SKILL.md) | 可维护工程、已实现功能和受影响验证 |
| 制定与执行验收：步骤场景、存档功能套件、后台 Player、冒烟与画面对照 | [grea-test](../grea-test/SKILL.md) | 绑定构建身份的逐步证据、通过/失败/未验证结论 |
| 构建、候选验收、打包、版本说明及获准发布 | [grea-release](../grea-release/SKILL.md) | 身份一致的制品、校验与交付说明 |
| 把恢复出的或已有的游戏做成要上线的新版本，不知道下一步该交什么 | [grea-remake](../grea-remake/SKILL.md) | 九步里现在这一步的产出，和要用户先定的事 |
| 维护GREA自身的Skill、调用合同或插件 | 本入口（GREA 总）的维护参考（`maintain`） | 规范/接口修订、兼容检查与明确的本地验证 |

一般顺序为分析、恢复、开发、测试、发布，要做成一个上线的新版本时由 `grea-remake` 从头串到尾；每个阶段分别核授权和交接条件；开发中的受影响验证和发布前的目标 Player 验收都按测试模块的规则执行。已有工程直接进入开发，已有可验候选直接进入交付；只读取证不自动触发转换。换皮、Go 服务、Unity/Cocos 规范是 `grea-develop` 的专题；旧模式 `reskin`、`evolve`、`port`、`deliver` 仍是兼容参数，旧技能名的映射见[技能迁移表](assets/skill-layout.json)。

复刻已有游戏时，使用原版 Prefab、对照原版实机截图或录屏并尽量恢复原版逻辑；二开区域按已批准的设计。见[原版画面对照与回查](../grea-test/references/测试验收与结果交付.md#开发与ui对照)。

容易漏掉的几条：

- 恢复完了但没有服务器规则：先看[服务器规则反推](../grea-develop/references/服务器规则反推.md)，多人在线的先用[多人规则提问清单](../grea-develop/references/多人规则提问清单.md)问一遍。
- 合并 Unity 分支以后，先运行 `grea project merge-check`；几个人一起做时用 `grea project merge-gate`，检查全过才推进分支。
- 要从 Unity 或团结资源包取出全部素材，用 `grea source export-unity-assets`；要在大量导出文件里找、看和取用，用 `grea asset index-assets`、`search-assets`、`preview-assets`、`take-assets`，见[资源制品与规则检查工具](references/资源制品与规则检查工具.md)。
- 从合并、打包到整套验收，用 `grea workflow acceptance` 一条命令跑完，断了用 `run-resume` 接着跑，只看没过的。
- 做 3D 场景、角色或特效时先定画面预算，每次合并跑 `grea project scene-check`，超了当场改；跑起来的开销用 `grea qa progression-suite --scene-budget` 一眼一眼量。
- 新做 3D 场景可以先用 three.js 在网页里搭，用户点头后用 `grea asset web-scene-read`、`web-scene-import` 做成 Unity 场景；样品放进 `grea evidence gallery-serve` 的固定网址给用户看。
- 一段测试里要有几个玩家，互相看、互相等、一起打、断线再回来：清单用例写 `players`；要一批机器人试玩测试服或量节奏：`grea server players-live`、`players-fast`。
- 从 Unity 工程出微信小游戏包，用 `grea build weixin-export`；在本机的开发者工具里看它能不能启动，用 `grea build weixin-run`。
- 服务端上线以后查玩家、补发、公告、封禁和对账，用部署包里的 `ops.py admin`；想知道真人多久到哪一步、停在哪，用 `grea server calibrate`。
- 换过声音，或玩家说难听、一直叮叮响：用 `grea qa sound-check` 先挑出要听的。
- 觉得“不像”却说不清差在哪：用 `grea evidence side-by-side` 把参照和现在的截图或录屏并排，方法见[对照方法](../grea-remake/references/对照方法.md)。
- 还没有测试的工程，用 `grea workflow to-player --starter` 跑通第一段；失败查清后用 `grea qa conclude` 标结论。
- 已经有微信小游戏代码包时，用 `grea build weixin-check`、`weixin-send`、`weixin-review` 检查、核对上传和准备提审。

**何时停下**：缺授权、目标或关键证据时先问；“发布看看”未说明本地预览还是远端发布时，只做本地改动与检查，不猜远端、可见性或渠道。GREA 文档/插件维护不进入游戏构建链。

## 按需参考

只读当前任务需要的页面，不全量加载。

| 需要 | 参考 |
| --- | --- |
| 模块、动作与参数 | [GREA 命令参考](references/GREA命令参考.md)（由实际解析器生成），先看其中的[常用命令](references/GREA命令参考.md#常用命令) |
| 选择工具、CLI/MCP 调用、回执与证据 | [工具调用与证据契约](references/工具调用与证据契约.md)；工具存在不等于 Editor 已连接或任务成功 |
| 具体来源恢复命令的输入与边界 | [来源恢复操作手册](../grea-recover/references/来源恢复操作手册.md) |
| 候选采用、工程事务、固定候选交付与运行时保留 | [候选采用与工程事务](references/候选采用与工程事务.md) |
| 共享证据目录、验收分层、画面对照与交付 | [测试验收与结果交付](../grea-test/references/测试验收与结果交付.md)（含 [Research 目录规范](../grea-test/references/测试验收与结果交付.md#research-目录规范)） |
| 计划、任务状态与跨上下文接任 | [开发计划与进度管理](references/开发计划与进度管理.md) |
| 获准的多人或多 Agent 并行 | [功能模块并行协作](references/功能模块并行协作.md) |
| 失败、异常与是否重试 | [故障排查与重试规则](references/故障排查与重试规则.md) |
| 资源、制品与规则一致性检查 | [资源、制品与规则检查工具](references/资源制品与规则检查工具.md) |
| 外部程序、引擎与第三方库 | [外部工具与第三方依赖](references/外部工具与第三方依赖.md) |
| 复盘、规范修订与工具晋升（`maintain`） | [复盘、规范更新与工具晋升](references/复盘规范与工具晋升.md) |

CLI/MCP、固定模块和引擎是另行就绪的运行依赖；文档自包含不代表工具已安装、支持所有目标或获得发布权限。
