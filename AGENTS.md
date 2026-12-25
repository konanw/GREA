# GREA 仓库规则

给在本仓库工作的代理和维护者。介绍见 [README](README.zh-CN.md)，开发步骤见[贡献指南](CONTRIBUTING.zh-CN.md)，发布见[维护与发布](docs/维护与发布.md)。

## 最高准则：测试用的游戏不进公开仓库

用来测试的真实游戏（原包、缓存、恢复出的工程和各种产物）只留在本机。以下各条没有例外，优先于其他规则和任务要求：

- 禁止把它们的文件、代码、文本、配置、图片、音频、截图或由它们生成的任何素材提交到本仓库，包括测试样本和示例。
- 禁止在代码、测试、文档、提交信息、分支名、issue、PR 和发布说明里写出游戏名、包名、AppID 或能认出它的描述。需要说明时只写引擎、版本和数量，例如“一个 Unity 2022.3 的小游戏”。
- 测试样本和示例一律自制。
- 真实名称的名单放在本机的 `.private/private-terms.txt`，每行一个。提交和推送前运行 `scripts/audit_public_tree.py`，它会按名单检查文件内容、文件名和还没有推送的提交信息；`privateTerms` 不是 `checked` 时不得推送。issue、PR 和发布说明在发出前同样按名单核对。

## 仓库

- `konanw/GREA` 是唯一的维护仓库，`main` 是当前版本。新工作从 `main` 开分支，完成后合回。
- 任务和优先级以 [issue #1](https://github.com/konanw/GREA/issues/1) 为准。过程记录、调查笔记和验收产物保存在仓库外。
- 提交、推送、打标签和发布分别按维护者的授权执行。不改写已公开的历史，不强推。

## 隐私

推送到仓库的内容全部公开。提交前运行 `scripts/audit_public_tree.py` 并自己检查差异，不得包含：

- 本机路径、账号、公司信息、设备标识或凭据；
- 游戏项目名称、游戏素材、导出产物或玩家数据；
- 第三方二进制文件和包备份。

图片默认不允许提交，只有登记在 `scripts/self-made-images.json` 的自制图片例外。示例游戏由 AI 生成的声音和字体子集也登记在那里；字体子集是第三方二进制文件的唯一例外，许可写在 `THIRD_PARTY.md`。不使用 Git LFS。

## 通用性与命名

- GREA 不包含任何具体游戏的实现、数据、路径、类型名或任务。项目专用的配置、探针和测试放在该项目自己的 `Tools/`，代码配置扩展通过 `GREA_CODE_EXTENSIONS` 加载。
- 已并入的旧仓库不再以名称出现。新产物使用 `grea-recovery-*`、`grea-development-*` 等模块名。读取旧版本产物所需的旧拼写只放在 `src/grea/kernel/legacy_names.py`。
- `tests/architecture/test_neutral_names.py` 检查以上规则，许可证原文除外。

## 架构

- 命令行和 MCP 共用一套实现。每个命令在 `src/grea/features/<模块>/` 声明一次，目录、帮助和命令参考都由它生成。
- `src/grea/recovery/` 负责从来源恢复，`src/grea/development/` 负责工程修改、测试和服务端，两者不互相引用。
- `src/grea/commands/` 只负责查找、校验和输出，不加业务分支。数据格式放 `src/grea/contracts/`，通用基础放 `src/grea/kernel/` 和 `src/grea/host/`，旧命令入口放 `src/grea/compat/`。
- 分层由 `tests/architecture/test_layering.py` 和 `test_command_architecture.py` 检查。例外清单只能减少。
- `registry.json` 登记工具和平台要求，`providers.lock.json` 锁定外部工具的版本与校验值。
- `schemas/`、命令参考和平台表由 `scripts/generate_*.py` 生成，先改定义再生成。
- 不为统一格式而批量改写第三方源码和许可原文。

## 恢复检查点签名

`tests/architecture/recovery-signature-files.json` 列出的文件决定恢复检查点的签名。改动其中任何一个都会使已保存的阶段失效，因此只在确有需要时修改，集中在一个版本完成，并写进发布说明。

## 技能

- 插件有七个技能：`grea`（总入口）、`grea-analyze`（分析）、`grea-recover`（恢复）、`grea-develop`（开发）、`grea-test`（测试）、`grea-release`（发布）、`grea-remake`（二次开发，从头带到上线）。
- 规范以 `plugin/skills/*/SKILL.md` 和 `references/` 为准，共用参考在 `plugin/skills/grea/references/`。文件名直接说明内容，不加编号，在插件内唯一。
- 技能不得依赖仓库 `docs/` 中的内容，因为技能可以单独分发。
- 修改命令或参数时，同步更新技能中的用法，并运行 `check_skill_closure.py` 和 `check_skill_commands.py`。
- 版本号见 `plugin/version.json` 和两份 `plugin.json`，三者保持一致。`scripts/sync_skill.py` 把技能同步到指定工作区。

## 文档

- `docs/` 只放面向使用者和维护者的说明。README、使用指南、安装与平台、故障排查和贡献指南有中英两版，以中文为准，其余只有中文。
- 文档中的命令必须实际运行过，或用 `grea commands <模块> <动作>` 核对过。没有验证的效果写进已知限制。
- 性能和覆盖率数字注明来自什么样本。

## 验证

- 修改后运行相关测试，以及 `tests/repository`、`tests/architecture`、`tests/interface`。
- 涉及安装或依赖时，用构建出的 ZIP 验证，不用源码目录代替。
- 功能验收覆盖真实入口、必要前置和业务结果，需要时包括存档、重新进入和冷启动。静态检查、Unity 导入、游戏运行和画面对照分别报告，没有运行的写 `not_run`。
- 自动测试游戏时使用程序内的虚拟指针，不占用使用者的鼠标和桌面焦点。macOS 上以后台方式启动游戏并离屏渲染。默认测试画面为宽 750、高 1334 的竖屏。
- 测试失败如实报告，保留首次失败的原因。
- 只有维护者为当前任务明确要求时，才启用子代理并行工作。
