# 从合并跑到验收的例子

一个小摊位游戏，用来演示 `grea workflow acceptance`。游戏由 `Game/player.py` 代替，没有画面，买东西、记账、存档；验收按存档核对。全部自制，不需要 Unity，需要 macOS 或 Linux、Git 和 Python 3。

在 GREA 源码目录运行：

```sh
uv run python examples/acceptance-chain/create.py --output outputs/stall
```

输出目录里有三份：`game` 是游戏仓库，`merge` 是只用来合并和验收的工作目录，`colleague` 是同事的副本，多一次提交。最后一行是这次提交的编号，接下来的命令见[使用指南](../../docs/使用指南.md#从合并到验收跑成一条)。

| 文件 | 内容 |
| --- | --- |
| `Game/acceptance.json` | 步骤清单：合并、打内容、打包、单元测试、验收 |
| `Game/gate.json` | 合并关卡的检查 |
| `Game/QA/suite.json` | 四段验收和每段应剩的钱 |
| `Game/Tools/` | 清单里调用的脚本，相当于真实项目自己的工具 |

对已经建好的例子加 `--break`，同事再提交一次，把鼓涨到买不起的价钱，验收里只有 `drum` 一段不过；还没有建过时，一次建好坏的。环境变量 `STALL_SECONDS=20` 让每一段多花 20 秒，可以在中途杀掉，再用 `run-stop` 和 `run-resume` 接着跑。
