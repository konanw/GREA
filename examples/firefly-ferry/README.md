# 萤火渡口（Firefly Ferry）

一个完整的自制小游戏，竖屏，单机可玩，也可以联网，用来说明怎样用 GREA 的框架和工具做一款游戏，也是 GREA 每个版本的整体验收对象。

夜里护送渡船过河：雾灵从三条航道漂来，点航道移动渡船，船灯只照亮所在的航道；攒够萤火就放船员的技能；击散雾灵会升级，从三项强化里选一项。共 10 关、两个首领和一个无尽模式，另有船员、渡船、船具三条养成线，以及渡资、任务、成就、签到、图鉴和集市。集市里有模拟的付费商品，三个地方可以看广告领奖励，没有接真实渠道。不付费也能打通全部关卡。

## 打开

需要 Unity 6000.7.1f1 和 uv。在 GREA 源码目录运行：

```sh
uv run python examples/firefly-ferry/create.py --output outputs/firefly-ferry
```

用 Unity 打开 `outputs/firefly-ferry`，打开场景 `Assets/Game/Scenes/Main.unity`，把 Game 视图设为 750×1334，点播放。

这个目录里的 `Project/` 缺少框架包，所以不能直接打开；框架包只保存在 `tools/unity/framework`。`create.py` 把它补齐，不联网，也不改动本目录。

这样得到的是单机版。加上 `--online` 得到联网版，多两项能力：不重新发包就更新内容，以及连接服务端。它要下载 YooAsset 和 protobuf 运行库，Unity 第一次打开时也要联网。两种版本的玩法、界面和存档相同。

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

   它用游戏自己的代码从空账号玩到第 10 关 400 次，列出每关首次通关率、用时和当时的养成等级。加 `--ads` 是看满广告的玩家，加 `--pack` 是买了启航礼包的玩家，用来看付费和广告对难度的影响。

4. 在 Unity 里看：直接改已生成工程里的同一个文件，重新播放即可。

改了格式定义之后，`config.py` 会重新生成读取代码 `GameConfig.g.cs`。新文字用到字体里没有的字时，按 [`font.py`](font.py) 开头的说明重新生成字体，编辑器测试会提醒。

## 代码在哪里

`Project/Assets/Game/Scripts/` 分五层，每层一个程序集，只能引用上面的层。`Updates` 和 `Cloud` 只在联网版里编译：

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
| 战斗特效怎样画、怎样和命中对上时间 | `Presentation/Battle/FxLayer.cs`（所有粒子合成一个网格）、`RiverView.*.cs`；界面上的特效在 `Presentation/Widgets/Shine.cs` |
| 音乐换曲、音效轮流播放 | `Services/Sounds.cs` |
| 中英文切换 | `Presentation/Widgets/UiLabel.cs`、`Content/Labels/` |
| 换成真实平台的登录、支付、广告和分享 | `Bootstrap/FerryBootstrap.cs` 里的 `SimulatedPlatform` |
| 购买被打断后怎样补发，怎样保证只发一次 | `Services/Store.cs`、`Gameplay/GameSession.Store.cs` 的 `Deliver` |
| 每种付款和广告结果怎样告诉玩家 | `Presentation/Offers.cs` |
| 图片、声音、文字、配置和窗口从哪里来 | `Services/ContentIndex.cs` 的 `IContent`；可下载的版本见 `Updates/ContentUpdates.cs` |
| 本机和云端的存档怎样保持一致 | `Cloud/CloudAccount.cs` |
| 服务端的规则 | [`Server/internal/game`](Server/internal/game)，消息定义在 [`ferry.proto`](Server/api/ferry/v1/ferry.proto) |
| 内容怎样分成资源包 | `Editor/Updates/FerryContentBuild.cs` 的 `Collect` |

新增图片、声音或窗口后，`ContentIndex` 会自动更新；也可以点菜单 Ferry > Refresh content index。

## 支付和广告

商品和每天的广告次数在 `Content/Config/store.json`。在编辑器里打开集市的“珍品”页，点价格，会出现“测试渠道”窗口，由你决定这笔付款怎样结束：成功、同一笔付两次、付款后断网、取消，或者一直没有回应。广告也一样。

- 付款成功后断网，或者付款时退出游戏：重新打开后自动补发，也可以在“珍品”页点“查询”。
- 每笔订单的编号和发放的内容存在同一次存档里，所以不会少发，也不会重复发。
- 只有编辑器和测试包有测试渠道。正式包接入真实渠道之前，不显示“珍品”页和广告按钮。真实渠道还需要服务端核对付款。

存档版本从 1 升到了 2，第 1 版的存档会自动升级；旧版游戏打不开升级后的存档，以免丢掉购买记录。

## 更新内容，不重新发包

联网版的图片、声音、文字、配置和窗口都在资源包里，安装包自带一份。游戏启动时用最多 3 秒询问内容服务器，有新版本就下载，显示大小和进度，玩家可以选“先进游戏”。断网、下载中断时用手里的内容；新内容连续 3 次进不去，第 4 次启动自动退回上一个能用的版本。代码不在更新范围内。

先按下面的“Android”构建安装包，再发布新版本：

1. 内容服务器的地址写在 `Assets/Game/Editor/Updates/updates.json` 的 `server`，构建安装包之前填好。默认是本机的 8124 端口。
2. 安装包自带的内容作为第一个版本发布，给全部玩家：

   ```sh
   uv run grea build content-publish --store outputs/ferry-content --build outputs/ferry-apk --source outputs/ferry-apk/workspace/Bundles/Android/Ferry/1.0.0 --version 1.0.0
   uv run grea build content-rollout --store outputs/ferry-content --platform android --channel stable --version 1.0.0 --percent 100
   ```

3. 用 Unity 打开联网版工程，切换到 Android 平台，改一张表或一张图片，把 `updates.json` 里的 `version` 改成 `1.0.1`，点菜单 Ferry > Build content for download。
4. 发布新版本，先给 5% 的玩家，没有问题再写 `--percent 100`，有问题用 `content-rollback` 撤回：

   ```sh
   uv run grea build content-publish --store outputs/ferry-content --build outputs/ferry-apk --source outputs/ferry-online/Bundles/Android/Ferry/1.0.1 --project outputs/ferry-online --version 1.0.1
   uv run grea build content-rollout --store outputs/ferry-content --platform android --channel stable --version 1.0.1 --percent 5
   ```

5. 把 `outputs/ferry-content` 放到静态服务器。在本机试时运行 `python3 -m http.server 8124 --directory outputs/ferry-content`。

`--project` 用来核对代码：内容引用的脚本必须和安装包里的一致，不一致会拒绝发布。完整演练见验收脚本的 `content` 和 `android` 两段。

## 联网

服务端在 [`Server`](Server)，用 GREA 的 Go 服务端框架写成，提供登录、云存档、订单核对和发货，以及长夜排行榜。需要 Go 1.26。先生成联网版，再启动服务端：

```sh
uv run python examples/firefly-ferry/create.py --output outputs/ferry-online --online
uv run python examples/firefly-ferry/serve.py --project outputs/ferry-online
```

看到服务端地址后，在 Unity 里播放，点主界面的“云端”，再点“开启联网”。按 Ctrl+C 结束服务端。账号、存档和密钥在 `Server/data`，不进仓库。

- **联网是可选的**：默认关闭，不开启也能玩全部内容。断网时照常玩，恢复后自动同步。
- **两台设备**：只有一边有新进度时，另一边自动跟上。两边都有时弹窗让玩家选，没选中的一份留作本机备份。
- **买过的东西不会少**：服务端按订单记录发货，无论选哪份存档，缺的都会补发。渠道对同一笔订单扣两次款时只发一次货，多付的一笔在服务端记为待退款。
- **不防作弊**：战斗在设备上进行，存档和成绩由客户端上报，服务端只检查格式和范围。
- 登录和付款由模拟的平台应答。上线前要换成真实渠道，并在服务端接入渠道的登录和支付核对；存储也要换成 MySQL 和 Redis，见 `docs/使用指南.md` 的“搭建 Go 服务端”。

改了 `ferry.proto` 之后运行 `Server/api/generate.sh`。

想看一批玩家同时联网会怎样，让服务端开着，另开一个终端（地址用服务端打印的）：

```sh
uv run grea server players-live --project examples/firefly-ferry/Server --url http://127.0.0.1:8080 --credential-file examples/firefly-ferry/Server/data/companion.credential --players 20 --group 5 --group-every 15s --for 3m --speed 60 --drop 3 --drop-every 20s --out outputs/ferry-players
```

20 个玩家分四批进来，按 60 倍速过河、强化、看排行，每 20 秒断开 3 个，断开的重新连上接着玩。`report.md` 写着每一关打了几次、停在哪里。行为在 [`Server/internal/players`](Server/internal/players/ferryman.go)。**输赢由这份行为决定，不是战斗算出来的**，难度要看 `campaign.py`。

同一份行为也能不起服务端，按服务端的规则在虚拟时间里玩。下面让 200 个玩家每天玩 40 分钟，玩 30 天，并把第 7 关调难，和原来的并排比，几十秒跑完：

```sh
uv run grea server players-fast --project examples/firefly-ferry/Server --players 200 --for 30d --set sitting=40m --set harder=7 --against-set sitting=40m --against-set harder=0 --out outputs/ferry-thirty-days
```

`comparison.md` 会指出第 7 关要打的次数变多了。

正式部署的做法用这个服务端走过一遍：打三个版本的部署包，用 [`Server/cmd/player`](Server/cmd/player/main.go) 代替玩家，演练升级、断电、退回、恢复和清档。停服通知在 [`Server/internal/ops`](Server/internal/ops/ops.go)。需要 Go 和 Docker，约 5 分钟：

```sh
uv run python examples/firefly-ferry/acceptance_release.py --output outputs/ferry-release
```

服务端记流水，也能补发和封禁。商品的增减由服务端记账；珍珠在设备上赚和花，流水只写两份存档之间差了多少。补发的商品和买来的走同一条路，客户端下次连上时入库。写法在 [`admin.go`](Server/internal/game/admin.go)。`serve.py` 运行着的时候可以试：

```sh
examples/firefly-ferry/Server/bin/server admin audit -config examples/firefly-ferry/Server/data/bundle/server.json -data examples/firefly-ferry/Server/data
```

真人多久过哪一关，用 `admin progress --step progress/levels` 导出，再和 [`progress-plan.json`](Server/progress-plan.json) 对照，做法见[真实进度校准](../../plugin/skills/grea-release/references/真实进度校准.md)。测试里造了一批卡在第 6 关的玩家，报告要指出来。

## 网页版

```sh
uv run grea build release-build --project outputs/firefly-ferry --platform web --output outputs/ferry-web
uv run grea build release-size --build outputs/ferry-web
uv run grea build release-smoke --build outputs/ferry-web
```

网页版用单机版工程构建。联网版的内容更新只在桌面和手机上做过，没有适配网页。存档在浏览器的数据库里，清除网站数据就会丢失。

## Android

先用 Unity 打开一次联网版工程再构建。Unity 会写出 `Packages/packages-lock.json`，缺了它，以后发布内容时会被当成代码有变化而拒绝。

```sh
uv run grea build release-build --project outputs/ferry-online --platform android --app-version 1.0.0 --build-number 1 --output outputs/ferry-apk
uv run grea build release-size --build outputs/ferry-apk
uv run grea build release-smoke --build outputs/ferry-apk --device emulator-5554
```

加 `--package aab` 得到上架用的 AAB。单机版工程也可以这样构建。包名和体积目标在工程的 `Release/release.json`，签名见 `docs/使用指南.md` 的“签名和渠道包”。

正式包里没有测试渠道，所以不显示付费商品和广告。想在手机上试联网，把 `serve.py` 给出的内容存成 `LocalServer.json`，放进游戏的数据目录，并用 `adb reverse` 转发端口，做法见 [`acceptance_android.py`](acceptance_android.py)。

## 测试

| 测什么 | 命令 | 需要 |
| --- | --- | --- |
| 表格、难度曲线、测试步骤、素材是否成套 | `uv run python -m pytest -q tests/features/qa/test_firefly_ferry.py` | .NET 8 |
| 某个养成状态在各关的通关率 | `uv run grea qa battle-simulate --project examples/firefly-ferry/Project --spec Tools/Battle/battle.json --output outputs/ferry-battles` | .NET 8 |
| 规则、养成、存档、窗口绑定 | Unity 的 Test Runner，EditMode，程序集 `Ferry.Tests` | Unity |
| 从空账号打到第 10 关，重新启动核对存档，再打一次无尽模式；保存中途被结束后能否继续；以及各种付款和广告结果 | `uv run python examples/firefly-ferry/acceptance.py --output outputs/ferry-acceptance --only single purchase` | macOS、Unity |
| 内容更新、按比例放量、下载中断、断网、坏内容自动退回 | 同上，`--only content` | macOS、Unity，第一次要联网 |
| 登录、两台设备的存档冲突、服务端订单、重复付款、排行榜、断网、重启 | 同上，`--only online` | macOS、Unity、Go，第一次要联网 |
| 网页版能启动、打赢第 1 关、刷新页面后存档还在，浏览器没有报错 | 同上，`--only web` | Unity 的 WebGL 模块，Chrome、Edge 或 Chromium |
| 出 APK 和 AAB，在设备上打一局、重启、更新和撤回内容、登录并上传存档 | 同上，`--only android --device emulator-5554` | Unity 的 Android 模块，屏幕为 750×1334、没有刘海的设备或模拟器 |
| 部署包：安装、连续升级两次、每一种退回、断电、恢复、清档 | `uv run python examples/firefly-ferry/acceptance_release.py --output outputs/ferry-release` | Go、Docker，第一次要联网，加 `--pull` |
| 装好的服务端：补发只算一次、流水对得上、少了一笔查得出、封禁、恢复、清档 | `uv run python examples/firefly-ferry/acceptance_operations.py --output outputs/ferry-operations` | Go、Docker，第一次要联网，加 `--pull` |
| 服务端的规则 | `uv run python -m pytest -q tests/features/server/test_firefly_ferry_server.py` | Go，第一次要联网 |

验收脚本先构建后台测试包，再用虚拟指针点界面，不占用鼠标和窗口焦点。战斗以 10 倍速进行，走位和放技能由 `FerryPilot` 决定，其余都是真实点击。每个界面的截图在输出目录里。用 `--only` 可以只跑一部分，例如 `--only single`，各部分的内容见 `acceptance.py` 开头。

通关率代表 `FerryPilot` 这种打法的水平，不代表真实玩家。

## 素材

- **图片**由 Codex 按 [`art/prompts.json`](art/prompts.json) 里的文字生成，没有输入任何参考图；[`art/cut.py`](art/cut.py) 负责抠图、切分和缩放，并绘制光效和进度条。
- **声音**是 AI 按文字提示生成的：3 段可以循环的配乐和 41 个音效文件，经过剪辑、混音和响度统一，共约 3.4 MB。常响的音效有两三个版本，轮流播放。技能音效的最强点与画面的命中时刻对齐。声音已取得随本仓库公开分发的许可，不在 MIT 许可的范围内；要单独用到别的项目，请自行确认许可。
- **字体**是思源黑体（Noto Sans SC）的子集，两种字重，按要求改名为 Ferry Sans，许可为 [SIL Open Font License 1.1](Project/Assets/Game/Content/Fonts/OFL.txt)。

其余代码和内容采用仓库的 MIT 许可。
