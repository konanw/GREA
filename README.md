# GREA

GREA 用于游戏分析、原包恢复、Unity 工程开发、测试验收与发布。总入口加五个阶段模块共六个技能，共用 Python CLI 和 MCP 接口。DOM/JavaScript 静态分析按需调用 Node.js。

## 安装 v2.1.0

安装 uv，解压完整安装包，在 `grea` 目录运行以下两条命令。包内已含 GREA 运行代码，首次安装由 uv 下载 Python 依赖，安装器从公开上游下载默认工具。

```sh
uv run --no-project --python 3.12 python launch.py install
uv run --no-project --python 3.12 python launch.py system version
```

macOS、Linux 和 Windows 共用 `grea-plugin.zip`。在同一目录将插件注册到 Codex。

```sh
codex plugin marketplace add .
codex plugin add grea@grea-local
```

打开新会话后，从下面的只读检查开始。源码开发可用 `uv sync --frozen --extra unity-visuals` 与 `uv run grea commands`。[安装、缓存与离线使用](docs/安装与平台.md)

## 使用

第一次使用时，运行 `grea system session` 核对版本与 `package_root`，再运行 `grea commands project inspect --json` 查询所需参数。手头有可读取的 Unity 工程时，先用 `grea research inspect-target --path` 盘点目录，再用 `grea project inspect --project` 识别工程。如果包路径不符或盘点报阻塞，先核对安装或输入。手头没有工程时，做到第二步即可。[完整只读示例与回执判读](plugin/skills/grea/references/工具调用与证据契约.md#第一次只读盘点)

| 手头材料与目标 | 入口 |
| --- | --- |
| 录屏、截图或玩法观察，需要评估成本与可行性 | [分析](plugin/skills/grea-analyze/SKILL.md) |
| 原包或序列化文件，需要提取证据、恢复资源与代码 | [恢复](plugin/skills/grea-recover/SKILL.md) |
| 恢复候选待采用，或已有可编辑工程需要开发与调优 | [开发](plugin/skills/grea-develop/SKILL.md) |
| 功能需要验收：步骤场景、存档功能套件、后台 Player 冒烟与画面对照 | [测试](plugin/skills/grea-test/SKILL.md) |
| 已有构建或待验收制品，需要核验与交付 | [发布](plugin/skills/grea-release/SKILL.md) |

[使用指南](docs/使用指南.md) · [命令与参数](plugin/skills/grea/references/GREA命令参考.md) · [接口与证据](docs/接口与证据说明.md) · [故障排查](docs/故障排查.md) · [维护与发布](docs/维护与发布.md) · [第三方许可](THIRD_PARTY.md)
