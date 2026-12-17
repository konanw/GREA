<!-- workspace-relocation-20261018 -->
> 当前工作目录为工作区内的 `tools/grea`。旧外层入口 `grea`（工作区根）仅为历史路径兼容链接；新命令使用当前目录，产品内部名称/任务编号/证据保持原值。

# GREA 独立维护仓库

本仓库只维护 GREA 工具、配套规范、文档、测试和第三方接入说明。README.md 为导航，docs/使用指南.md 为统一教程，docs/维护与发布.md 为维护约定。

- 开始确认 Git 根目录为当前 GREA 仓库；安装、测试和文档命令默认从本仓库根执行。
- CLI／MCP 共用 src/grea 应用层；公共契约在 src/grea/contracts/，工具与平台要求在 registry.json，schemas 由脚本生成。
- 现有兼容入口共用实现，不建立另一套业务逻辑。第三方源码、许可和历史验证不得为统一格式而批量改写。
- 技能规范在 plugin/（skills/<技能>/SKILL.md 与 references/、共用参考位于 skills/grea/references/、两种客户端清单，共用仓库根 launch.py 启动薄层）；Python 产品实现放 src/grea/（通用功能在 src/grea/features/，命令目录在 src/grea/commands/），其他技术栈源码放 tools/，测试放 tests/，仓库维护脚本放 scripts/；第三方操作说明放技能 references，许可放 licenses/。通用插件以 uv.lock 锁定 Python 环境，以 providers.lock.json 管理按需工具，不提交二进制。平台模拟、原生测试、游戏验收分别报告。
- 游戏项目、工作区 memory、用户 .agents／.codex 配置位于仓库外，不是本仓库维护或发布内容。可选接入见 docs/安装与平台.md。
- 本机依赖、第三方二进制、包备份与凭据不得提交；公开树不使用 Git LFS。提交推送依当前用户授权执行。

- 开发规范以 plugin/skills/*/SKILL.md 与 references 为权威，文件名直接突出内容，无数字/类别拼接前缀，按需加载，文件名在插件内唯一；docs 仅维护项目介绍、安装、使用和维护手册；执行必需的调用合同、边界与最小示例只维护在 Skill references/assets，禁止技能依赖仓库 docs 的链接或文字路径；同步与隔离闭包检查须通过。已完成过程由冻结 Git 历史追溯，未实现项归 proposals，不可变报告归 validation/releases。插件版本见 plugin/version.json 与两份 plugin.json；完整平台插件由 scripts/build_plugin.py 构建；v1.2.1 发布使用同一份跨平台插件；工作区技能副本由 scripts/sync_skill.py 同步到 .agents/skills。

## 当前维护边界

GREA 为唯一维护仓库。恢复实现位于 `src/grea/recovery/`，工程事务位于 `src/grea/development/`，功能模块声明与调用编排归入 `src/grea/features/<模块>/`。每个模块的 `commands.py` 拥有动作声明，`recovery.py` / `development.py` 共享公开与旧入口的参数及实现。`src/grea/commands/` 只做中立目录、输入校验和结构化回执，不新增阶段/后端分派；纯数据合同在 `src/grea/contracts/`，领域中立基础在 `src/grea/kernel/`，旧阶段 CLI 在 `src/grea/compat/`。修改操作时同步验证参数文档、技能闭包、实际执行与旧调用；架构约束见 `tests/architecture/test_command_architecture.py` 与分层规则 `tests/architecture/test_layering.py`。恢复检查点签名所覆盖的文件见 `tests/architecture/recovery-signature-files.json`，改动会使已保存阶段失效。
公开仓库 `konanw/GREA` 是 GREA 唯一的维护仓库，`main` 是当前版本（2.1.0），新功能从 `main` 开出分支并合回。推送到该仓库的内容都会公开：提交前运行 `scripts/audit_public_tree.py`，不得包含本机路径、账号与公司信息、游戏项目名称、游戏资源、导出产物或凭据；含内部历史的旧分支只留在本机，不推送，也不合并进 `main`。提交推送按维护者授权执行。公开插件投影与编译分发保持原范围。

## 通用性与命名

GREA 是通用工具，不包含任何具体游戏项目的实现、数据、路径、类型名或任务；项目专用的代码配置、探针、行为目录与验收测试放在该项目自己的 `Tools/`（代码配置扩展经 `GREA_CODE_EXTENSIONS` 显式加载），项目任务由项目自行维护。已并入 GREA 的旧仓库不再以名称出现：实现按 `recovery`、`development` 等模块归类，新产物使用 `grea-recovery-*`、`grea-development-*` 等模块名；读取早期版本产物所需的旧拼写只允许出现在 `src/grea/kernel/legacy_names.py`（含保持资产 GUID 稳定的身份盐）。`tests/architecture/test_neutral_names.py` 对当前文件强制检查，冻结历史（validation/、docs/history/）与许可证原文除外。

## 六模块架构

安装六个技能，对应六大模块：grea（GREA 总入口）、grea-analyze（分析，原“调研”/grea-research）、grea-recover（恢复）、grea-develop（开发）、grea-test（测试）、grea-release（发布）。换皮、Go服务端、Unity开发与原版差异修复是开发模块专题（目标引擎只有 Unity）；技术取证归恢复，原版体验归分析，普通Editor操作归开发；验收范围与证据分层、步骤执行器、存档功能套件、后台 Player 冒烟与虚拟指针归测试，构建制品与发布归发布。保留旧工具ID、工作流mode（含 `research`/`assess`）、CLI 模块名（如 `research`、`qa`）与CLI/MCP输入；旧技能名称（含 grea-research）只维护迁移表，不生成重复技能目录。同步升级需移除安装记录中的旧托管技能、保留无关用户技能；构建和隔离验证核对六入口及参考闭包。

## 上下文压缩后接续

本仓库默认由 GREA 主开发单独实现、核验并交付。仅在用户对当前任务明确要求时启用子 Agent。模块交接使用现任主开发和固定制品；退役会话的记录只作历史证据。

恢复执行时先读唯一任务源 `proposals/lifecycle-roadmap.md` 的当前任务，核对最新事件、授权、运行目录、在途进程和退出回执。依据任务锚点接续下一步，复用已经完成的产物。旧消息只能提供背景，单凭旧消息不得删除分支、改写文件、派工或重复启动作业。锚点与当前指令冲突时，先核对最新人类指令或同事件裁定。

## 当前消费者分支的验证与提交节奏

2026-11-10 用户要求：每完成一项独立内容的验证，立即提交一次本地 Git，再继续下一项；提交说明明确实际验证范围。工具与游戏分别提交，未通过内容不混入已验证项，不自动推送。

## 2026-11-10 最新功能闭环与屏幕约定

用户经关联开发会话明确同步：后续开发、验收及提交以完整功能闭环为依据，覆盖真实入口、必要前置、业务结果及适用的持久化/重入/冷启动。此约定覆盖上文逐项独立验证即提交的节奏；内部定向检查保留，未完成出口只能标为 WIP，不改写已有历史提交。默认设计参考和桌面测试窗口为宽 750 × 高 1334 竖屏；明确批准的项目版式优先，记录请求与实际尺寸、DPI、viewport。来源通用规范提交 b5d4d9aeef78d792728ebdac38f521e7755c468c、47286283036946d98feaf9c98b92b764108a9b9a；本分支按现有 headless 能力合并，不覆盖已有工具改动。

按用户 2026-11-20 的要求，游戏自动验收使用进程内虚拟指针，将系统鼠标和桌面焦点留给用户。macOS 图形测试直接以无窗口模式启动后台专用 Player，使用离屏渲染核对画面，并记录前台进程采样。
