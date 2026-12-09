# GREA

GREA 用于游戏调研、原包恢复、Unity 工程开发、验证与发布。五个技能共用 Python CLI 和 MCP 接口。DOM/JavaScript 静态分析按需调用 Node.js。

## 安装 v1.0.0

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

打开新会话，运行 `session` 核对版本和安装路径。源码开发可用 `uv sync --frozen --extra unity-visuals` 与 `uv run grea commands`。[安装、缓存与离线使用](docs/安装与平台.md)

## 使用

| 任务 | 入口 |
| --- | --- |
| 原版体验、成本与可行性评估 | [调研](plugin/skills/grea-research/SKILL.md) |
| 证据提取、资源与代码恢复 | [恢复](plugin/skills/grea-recover/SKILL.md) |
| 项目采用、开发与调优 | [开发](plugin/skills/grea-develop/SKILL.md) |
| 目标构建、候选验收与交付 | [发布](plugin/skills/grea-release/SKILL.md) |

[使用指南](docs/使用指南.md) · [命令与参数](plugin/skills/grea/references/GREA命令参考.md) · [接口与证据](docs/接口与证据说明.md) · [故障排查](docs/故障排查.md) · [维护与发布](docs/维护与发布.md) · [第三方许可](THIRD_PARTY.md)
