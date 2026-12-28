# 浪花玩具铺（Tide Toys）

一个用 Cocos Creator 3.8.8 做的完整自制小游戏，竖屏，单机可玩，中英双语。它有两个用途：示范怎样用 Creator 做一款小游戏，以及作为 GREA “Cocos 转 Unity”的公开来源样本。

潮水把旧玩具冲上了岸。把两个相同的零件拖到一起，合成更好的玩具，交给顾客换金币，再用金币修好海边的建筑。

- **三个区域**：旧码头、椰林集市和风车海湾，共 12 座建筑、36 步修复。修完一个区域，地图上打开下一个。
- **六条合成链**共 48 种玩具，另有万能胶（直接升一级）、剪刀（拆回两件）和幸运袋（打开得到三件）。
- **订单**：85 张固定订单，加上从 3 级起不断出现的随机订单，偶尔有带礼物的节日订单，所以固定订单交完后也能一直玩。
- **其他**：每日任务、20 个成长任务、图鉴和收集奖励、体力、离线收益、仓库和新手引导。

## 打开和试玩

需要 [Cocos Creator 3.8.8](https://www.cocos.com/creator-download)。用 Cocos Dashboard 导入 `Project/`，打开场景 `assets/boot/Boot.scene`，点预览。Creator 会在 `Project/` 里生成 `library`、`temp` 等目录，它们不进仓库。

不打开编辑器也可以出网页版。这条命令不改动本目录：

```sh
uv run python examples/tide-toys/build.py --output outputs/tide-toys
python3 -m http.server 8123 --directory outputs/tide-toys/project/build/web-mobile
```

然后用浏览器打开 `http://127.0.0.1:8123`。加 `--release` 出正式版，去掉测试用的入口。Creator 不在默认位置时，用环境变量 `COCOS_CREATOR` 写明它的程序文件。

## 改一张表，看到变化

数值都在 `Project/assets/common/config/`：

| 文件 | 内容 |
| --- | --- |
| `items.json` | 物品、合成链、工具箱给出什么 |
| `orders.json` | 固定订单要什么、给多少金币和经验 |
| `passers.json` | 随机订单：各等级段要几级的玩具、付多少钱 |
| `areas.json`、`buildings.json` | 区域的先后和音乐，每步修复的价格、收入和奖励 |
| `levels.json`、`quests.json`、`daily.json`、`collection.json` | 升级、成长任务、每日任务、图鉴奖励 |
| `rules.json` | 棋盘大小、沙子下面埋着什么、体力、仓库，节日订单多久一次 |
| `guide.json` | 新手引导的步骤 |

1. 打开 `orders.json`，把 `o04` 要的 `gear4` 改成 `gear6`。
2. 检查。写错名称、缺图片、缺翻译或字体里没有的字都会指出来：

   ```sh
   node examples/tide-toys/check.mjs
   ```

3. 不打开 Creator，先看节奏怎样变化：

   ```sh
   node examples/tide-toys/campaign.mjs
   ```

   它用游戏自己的代码从空账号玩 1,000 次，按区域列出第几天修完、操作时长、用掉的体力和两张订单之间最长的等待。加 `--save examples/tide-toys/saves/phase-1-middle.txt` 可以从一份存档开始。

   目前 1,000 个模拟玩家全部玩完，中间没有订单中断：

   | 区域 | 第几天修完 | 操作时长 | 两单之间最长等待的中位数 |
   | --- | --- | --- | --- |
   | 旧码头 | 2.6 | 76 分钟 | 1.3 分钟 |
   | 椰林集市 | 7.4 | 93 分钟 | 1.5 分钟 |
   | 风车海湾 | 11.0 | 73 分钟 | 1.5 分钟 |

   没有人等待超过 3 分钟。模拟的玩家一天打开 5 次，不会出错，也没有计入看动画和看说明的时间，真人会更久。

这些脚本需要 Node.js 22.18 以上，不需要安装任何包。新文字用到字体里没有的字时，按 [`font.py`](font.py) 开头的说明重新生成字体。

## 代码在哪里

`Project/assets/scripts/` 分四层，只能引用上面的层：

| 目录 | 内容 | 能否引用 `cc` |
| --- | --- | --- |
| `core` | 规则（`game.ts`）、配置表的格式和检查、存档格式 | 否 |
| `app` | 一次操作怎样保存（`session.ts`）、两种语言的文字 | 否 |
| `view` | 界面。一个窗口一个脚本和一个 Prefab | 是 |
| `boot` | 加载资源并把各部分装配起来 | 是 |

| 事情 | 看这里 |
| --- | --- |
| 规则和画面怎样分开 | `core/game.ts` 的命令立刻改状态并返回发生了什么，`view/board/BoardScreen.ts` 的 `play` 只负责把它演出来 |
| 拖动、点击和落点 | `view/board/BoardScreen.ts` 的 `press`、`drag`、`release` |
| 随机订单怎样产生 | `core/game.ts` 的 `passer`；随机数的状态存在存档里，所以同一份存档总是得到同样的订单 |
| 区域怎样放进单独的资源包、进入时才加载 | `boot/Boot.ts` 的 `fetchArea` 和 `view/pier/Area.ts` |
| 旋转木马、摩天轮、来回飞的鸟和云 | `view/pier/Carousel.ts`、`Wheel.ts`、`Drift.ts` |
| 打开、关闭和排列窗口 | `view/Windows.ts`、`view/GameWindow.ts` |
| 特效 | `view/Fx.ts`：闪光、碎片、彩纸、烟花和飞行的金币。节点重复使用，碎片由一个循环统一移动，同时最多 240 个 |
| 一个大场面怎样编排 | 合成 `view/board/mergeShow.ts`，建筑落成 `view/pier/buildShow.ts`：先蓄力，再爆发，动作对准声音的重音 |
| 几首音乐轮换，大场面时音乐变轻，一个音效的几个版本轮流播放 | `view/sounds.ts`；声音文件在 `common/sounds/`，按文件名对应 |
| 建筑落下时怎样和震动对上 | 动画 `common/clips/drop.anim` 里的事件 `onLanded`，由 `view/pier/LandingEvents.ts` 接收 |
| 新手引导怎样只让玩家点一处 | `view/Guide.ts` |
| 存档写坏了怎么办 | `app/session.ts`：总有一份能读的备份 |
| 旧版存档怎样升级 | `core/save.ts` 的 `UPGRADES`；[`saves/`](saves) 里有 4 份第 1 版的存档，测试会逐项核对 |

资源分成五个资源包：`common`、`board`，以及每个区域一个的 `pier`、`market`、`bay`。启动场景在主包里。

写脚本时要注意：Creator 编译 TypeScript 时，`[...x]` 只对数组有效，字符串和 `Set` 要用 `Array.from(x)`；组件里不要把自己的方法命名为 `start`、`update` 这类引擎会自动调用的名字。

## 测试

| 测什么 | 命令 | 需要 |
| --- | --- | --- |
| 表格、文字、图片、声音和字体是否齐全 | `node examples/tide-toys/check.mjs` | Node.js |
| 规则和存档 | `node --test examples/tide-toys/rules.test.mjs` | Node.js |
| 以上两项、节奏，以及工程文件之间的引用 | `uv run python -m pytest -q tests/features/qa/test_tide_toys.py` | Node.js |
| 从新账号或旧存档玩到全部修完，重启核对存档，再故意弄坏存档 | 见下 | Creator、Chrome |

```sh
uv run python examples/tide-toys/build.py --output outputs/tide-toys
node examples/tide-toys/acceptance.mjs --build outputs/tide-toys/project/build/web-mobile --output outputs/tide-toys-acceptance
```

验收在后台的 Chrome 里进行，每一步都是屏幕上的真实触摸，不占用鼠标。每步之后，游戏的状态必须和规则算出的一致。最近两次从新账号玩到全部修完，各用了约 33 分钟、1.1 万步、1.2 万次触摸，没有一次点空；从第 1 期玩完的存档接着修完集市，用了 14 分钟。机器太忙、页面停住时，等待时间按画面实际前进的时间算，停顿记在 `report.json` 的 `stalls` 里。各界面的截图在输出目录的 `screens/` 里。加 `--only introduction` 只玩引导并检查存档，约 1 分钟；`--save` 从一份存档开始，`--until market` 修完这个区域就停。

## 转成 Unity

```sh
uv run python examples/tide-toys/build.py --output outputs/tide-toys --release
uv run grea workflow to-project --source outputs/tide-toys/project/build/web-mobile --output outputs/tide-toys-unity
```

微信小游戏格式的包也可以作为来源：构建时加 `--platform wechatgame`，`--source` 换成 `build/wechatgame`。这里只把它当转换样本，没有登记小游戏，也没有平台功能。

用 GREA 2.5.0 和 Unity 6000.7.1f1 转换两种包，结果相同：约 2 分钟，1,052 个节点、1,423 个组件、292 张图片，结论是“部分完成”，有 24 处没通过核对。工程能打开，没有编译错误。各项能力的情况：

| 能力 | 在游戏里的位置 | 转换结果 |
| --- | --- | --- |
| 多场景、资源包 | 启动、工作台、海岸；每个区域一个包 | 三个场景和三个区域都转出。画布保留了原来的对齐约束，会把自己压成 0，贴边的内容因此偏移；去掉画布上的 `NativeRectConstraints` 后，位置和原版一致 |
| Prefab 嵌套 | 区域里套建筑，建筑里套标牌；窗口外框、顶栏 | 已转出 |
| 图片、九宫格、图集 | 物品、窗口底板、按钮 | 650 个中 643 个通过核对，7 个进度条填充的归属对不上 |
| 文字、描边、富文本 | 全部界面 | 已转出，字体是游戏自带的。顶栏数字这类自动缩小的文字，居中变成了左上对齐 |
| Widget、Layout | 顶栏、底栏、奖励列表 | 已转出，14 个节点的位置或大小和原版不同 |
| 遮罩 | 引导的圆形镂空、任务列表、地图明信片 | 已转出，圆形反向遮罩由随工程附带的代码画出 |
| 滚动列表、按钮 | 任务、各处按钮 | 已转出 |
| 开关、单选、页签 | 设置、装修方案、任务的两页 | 已转出，默认关闭，等接上代码 |
| 动画剪辑 | 建筑落下、风车、风筝、气球 | 已转出，没有对照播放效果 |
| 声音 | 4 段音乐、41 个音效 | 45 个文件全部转出 |
| 粒子、拖尾 | 刮沙的沙粒、飞行的金币 | 已转出，参数没有核对 |
| 用代码放出的特效 | 合成、建筑落成、升级等大场面 | 图片都已转出，动作在代码里，要重写 |
| 脚本字段引用 | 每个窗口、场景和区域 | 大多保留。装修窗口里存放 3 个单选的数组为空，单个字段的引用正常 |
| 代码、`tween`、动画事件 | 全部玩法 | 只有草稿和原文，转出的工程不能玩 |

没有用到 Spine。正式版的文件名带 MD5；用调试版转换时，字体不会转出。

## 素材

- **图片**由 Codex 按 [`art/prompts.json`](art/prompts.json) 里的文字生成，没有输入任何参考图；[`art/cut.py`](art/cut.py) 负责抠图、切分和缩放，并绘制窗口底板、按钮、大部分光效和飞溅的碎片。
- **声音**是 AI 按文字提示生成的：4 段可以循环的音乐和 41 个音效文件，经过剪辑、混音和响度统一，共约 3.3 MB。合成音按等级逐级升高。常响的音效有两三个版本。声音已取得随本仓库公开分发的许可，不在 MIT 许可的范围内；要单独用到别的项目，请自行确认许可。
- **字体**是思源黑体（Noto Sans SC）的子集，两种字重，按要求改名为 Tide Sans，许可为 [SIL Open Font License 1.1](Project/assets/common/fonts/OFL.txt)。

其余代码和内容采用仓库的 MIT 许可。
