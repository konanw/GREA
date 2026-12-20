# 萤火渡口（Firefly Ferry）

一个完整的自制小游戏，竖屏、单机，用来说明怎样用 GREA 的框架和工具做一款游戏，也是 GREA 每个版本的整体验收对象。

夜里护送渡船过河：雾灵从三条航道漂来，点航道移动渡船，船灯只照亮所在的航道；攒够萤火就放船员的技能；击散雾灵会升级，从三项强化里选一项。共 10 关、两个首领和一个无尽模式，另有船员、渡船、船具三条养成线，以及渡资、任务、成就、签到、图鉴和集市。支付、广告、联网和资源热更还没有做。

## 打开

需要 Unity 6000.7.1f1 和 uv。在 GREA 源码目录运行：

```sh
uv run python examples/firefly-ferry/create.py --output outputs/firefly-ferry
```

用 Unity 打开 `outputs/firefly-ferry`，打开场景 `Assets/Game/Scenes/Main.unity`，把 Game 视图设为 750×1334，点播放。

这个目录里的 `Project/` 缺少两样东西，所以不能直接打开：框架包只保存在 `tools/unity/framework`，声音由 [`sound.py`](sound.py) 计算得出。`create.py` 把它们补齐，不联网，也不改动本目录。

## 改一张表，看到变化

数值都在 `Project/Assets/Game/Content/Config/`，每个文件一张表，格式定义是 [`game.schema.json`](Project/Tools/Config/game.schema.json)。

1. 打开 `crew.json`，把 `lampkeeper`（阿烛）的 `attack` 从 26 改成 60。
2. 检查表格。写错字段名、超出范围，或者引用了不存在的雾灵，都会指出位置：

   ```sh
   uv run python examples/firefly-ferry/config.py
   ```

3. 不打开 Unity，先看难度怎样变化：

   ```sh
   uv run python examples/firefly-ferry/campaign.py
   ```

   它用游戏自己的代码从空账号玩到第 10 关 400 次，列出每关首次通关率、用时和当时的养成等级。

4. 在 Unity 里看：直接改已生成工程里的同一个文件，重新播放即可。

改了格式定义之后，`config.py` 会重新生成读取代码 `GameConfig.g.cs`。新文字用到字体里没有的字时，按 [`font.py`](font.py) 开头的说明重新生成字体，编辑器测试会提醒。

## 代码在哪里

`Project/Assets/Game/Scripts/` 分五层，每层一个程序集，只能引用上面的层：

| 目录 | 内容 | 能否引用 Unity |
| --- | --- | --- |
| `Domain` | 战斗规则（`Battle/Voyage.cs`）、存档内容、配置表 | 否 |
| `Gameplay` | 养成、结算、任务、商店等用例（`GameSession.*.cs`），以及存档和时钟的接口 | 否 |
| `Services` | 存档文件、声音、内容索引 | 是 |
| `Presentation` | 界面。一个窗口一个脚本和一个 Prefab；`Battle/RiverView.cs` 只读取战斗状态来画面 | 是 |
| `Bootstrap` | 把各层装配起来，只有一个脚本 | 是 |

想知道某件事怎么做，从这里看起：

| 事情 | 看这里 |
| --- | --- |
| 打开、关闭和排列窗口 | `Presentation/FerryWindow.cs`，用框架的 `WindowNavigator` |
| 一次操作怎样保存，保存失败怎样撤回 | `Gameplay/GameSession.cs` 的 `Do` |
| 战斗规则怎样和画面分开 | `Domain/Battle/Voyage.cs` 与 `Presentation/Battle/BattleWindow.cs` |
| 中英文切换 | `Presentation/Widgets/UiLabel.cs`、`Content/Labels/` |
| 换成真实平台的登录和分享 | `Bootstrap/FerryBootstrap.cs` 里的 `SimulatedPlatform` |
| 以后接可下载资源 | `Services/ContentIndex.cs` 的 `IContent`，全部图片、声音和窗口都从这里取 |

新增图片、声音或窗口后，`ContentIndex` 会自动更新；也可以点菜单 Ferry > Refresh content index。

## 测试

| 测什么 | 命令 | 需要 |
| --- | --- | --- |
| 表格、难度曲线、测试步骤、素材是否成套 | `uv run python -m pytest -q tests/features/qa/test_firefly_ferry.py` | .NET 8 |
| 某个养成状态在各关的通关率 | `uv run grea qa battle-simulate --project examples/firefly-ferry/Project --spec Tools/Battle/battle.json --output outputs/ferry-battles` | .NET 8 |
| 规则、养成、存档、窗口绑定 | Unity 的 Test Runner，EditMode，程序集 `Ferry.Tests` | Unity |
| 从空账号打到第 10 关，重新启动核对存档，再打一次无尽模式 | `uv run python examples/firefly-ferry/acceptance.py --output outputs/ferry-acceptance` | macOS、Unity |

最后一项先构建后台测试包，再用虚拟指针点界面，不占用鼠标和窗口焦点。战斗以 10 倍速进行，走位和放技能由 `FerryPilot` 决定，其余都是真实点击。每个界面的截图在输出目录里。

通关率代表 `FerryPilot` 这种打法的水平，不代表真实玩家。

## 素材

- **图片**由 Codex 按 [`art/prompts.json`](art/prompts.json) 里的文字生成，没有输入任何参考图；[`art/cut.py`](art/cut.py) 负责抠图、切分和缩放，并绘制光效和进度条。
- **声音**由 [`sound.py`](sound.py) 计算，不含采样。现在的音效和配乐只是临时版，效果较粗糙，计划整体替换。
- **字体**是思源黑体（Noto Sans SC）的子集，两种字重，按要求改名为 Ferry Sans，许可为 [SIL Open Font License 1.1](Project/Assets/Game/Content/Fonts/OFL.txt)。

其余代码和内容采用仓库的 MIT 许可。
