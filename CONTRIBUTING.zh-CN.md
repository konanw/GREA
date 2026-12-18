# 贡献指南

[English](CONTRIBUTING.md) | 简体中文

欢迎提交问题和改进。任务和优先级见[待办总表](https://github.com/konanw/GREA/issues/1)，开始前请在对应 issue 留言，避免重复工作。

## 提交内容的要求

仓库是公开的，也不绑定任何具体游戏。请不要提交：

- 游戏包、商业素材、从游戏中提取的代码或数据，以及游戏项目名称；
- 账号、密钥、设备标识、本机路径和未经处理的日志；
- 第三方程序的安装文件或二进制文件。

测试和示例使用自制的小文件。只服务于某个游戏的规则，请放在那个游戏自己的仓库里。

## 开发环境

需要 Git 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。开发使用 Python 3.12，运行时最低支持 3.10。

```sh
git clone https://github.com/konanw/GREA.git
cd GREA
uv sync --frozen --all-extras
uv run grea system version
```

部分测试还需要下面的软件。缺少时，相关测试会跳过或失败并说明原因：

| 软件 | 用于 |
| --- | --- |
| .NET 8 SDK | 编译和检查生成的 C# |
| Node.js 22 以上 | 解析 JavaScript。先运行 `npm ci --prefix tools/cocos --ignore-scripts --no-audit --no-fund` |
| Go | 服务端框架 |
| Unity 6000.7.1f1 | 需要真实 Unity 的检查，默认不运行 |

## 运行测试

全部测试耗时较长，平时只运行相关部分：

```sh
uv run python -m pytest -q tests/development/test_payload.py
uv run python -m pytest -q tests/repository tests/architecture tests/interface
```

第二条检查文档、模块边界和命令接口，任何改动都应通过。提交 PR 后，CI 会在 Linux 和 Windows 上运行全部测试。

## 代码结构

命令行和 MCP 共用同一套实现：

```mermaid
flowchart LR
    CLI[命令行 cli.py] --> C[commands<br/>查找命令、检查参数、输出结果]
    MCP[mcp_server.py] --> C
    C --> F[features/模块<br/>声明命令]
    F --> R[recovery<br/>从原包恢复]
    F --> D[development<br/>修改工程、测试、服务端]
    R --> K[contracts、kernel、host<br/>数据格式、文件与进程]
    D --> K
```

| 位置 | 内容 |
| --- | --- |
| `src/grea/features/<模块>/` | 声明命令的名称、参数和说明，调用具体实现 |
| `src/grea/recovery/` | 读取来源格式，生成新工程 |
| `src/grea/development/` | 修改已有工程、自动测试、配置和服务端 |
| `src/grea/contracts/` | 输入输出的数据格式 |
| `src/grea/kernel/`、`src/grea/host/` | 文件、进程、平台差异和外部工具 |
| `src/grea/compat/` | 旧命令名，不再新增内容 |
| `tools/` | Unity、.NET、Node.js 和 Go 的配套代码 |
| `plugin/skills/` | 给 Codex 和 Claude 使用的规范 |
| `schemas/`、命令参考 | 由脚本生成，不要手工修改 |

依赖只能沿箭头方向。`recovery` 和 `development` 不能互相引用，`commands` 中不写业务逻辑。`tests/architecture/` 会检查这些规则。

修改 `tests/architecture/recovery-signature-files.json` 中列出的文件，会使使用者已保存的恢复进度失效，提交时请说明必要性。

## 新增一个命令

以统计文件夹大小的 `grea build folder-size` 为例。

1. **写实现**，放在 `src/grea/development/folder_size.py`。函数返回一个字典；前提不满足时调用 `fail`，命令会返回 `blocked`。

   ```python
   from pathlib import Path

   from grea.kernel.errors import fail


   def measure(folder):
       root = Path(folder)
       if not root.is_dir():
           fail('FOLDER_MISSING', str(root), 'Choose an existing folder')
       sizes = [path.stat().st_size for path in root.rglob('*') if path.is_file()]
       return {'files': len(sizes), 'bytes': sum(sizes)}
   ```

2. **声明命令**，加到 `src/grea/features/build/development.py`。每个参数都要写说明。

   ```python
   @actions.declare("folder-size", route="folder-size")
   def _folder_size_parameters(sub):
       size = sub.add_parser("folder-size", description="Count the files in a folder and their total size.")
       size.add_argument("--folder", required=True, help="Existing folder to measure")


   @actions.handle("folder-size")
   def _folder_size(a):
       from grea.development.folder_size import measure

       return measure(a.folder)
   ```

3. **写测试**，放在 `tests/development/test_folder_size.py`，正常和失败的情况都要覆盖。

   ```python
   from grea.development.folder_size import measure


   def test_counts_files_and_bytes(tmp_path):
       (tmp_path / 'a.txt').write_bytes(b'12345')
       assert measure(tmp_path) == {'files': 1, 'bytes': 5}
   ```

4. **更新生成文件**，然后运行测试：

   ```sh
   uv run python scripts/generate_command_reference.py
   uv run python -m pytest -q tests/development/test_folder_size.py tests/architecture tests/interface
   ```

命令行和 MCP 会自动出现这个命令，不需要在别处登记。输出目录应要求是新目录，不要覆盖使用者的文件。

## 提交前

```sh
uv run python scripts/generate_contracts.py --check
uv run python scripts/generate_command_reference.py --check
uv run python scripts/check_docs.py
uv run python scripts/check_translations.py
git add <已检查的文件>
uv run python scripts/audit_public_tree.py
```

一次提交只解决一个问题。说明写清改变了什么、实际验证了什么、还有什么没验证。没有对应平台时直接写明没有运行，不要用模拟结果代替。

修改有英文版的文档时，以中文为准，并同步修改英文。不熟悉其中一种语言时，可以在 PR 里说明，由维护者补齐。

## 许可

贡献的代码以 [MIT](LICENSE) 许可发布。引入第三方代码或工具前，请先核对其许可，并写入 [THIRD_PARTY.md](THIRD_PARTY.md)。
