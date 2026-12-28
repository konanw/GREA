# GREA

[English](README.md) | 简体中文 | [文档网站](https://konanw.github.io/GREA/)

GREA 把你有权使用的游戏包还原成可以继续开发的 Unity 工程，并提供后续的开发、测试和发布工具。它面向需要迁移引擎、找回丢失工程或接手旧项目的开发者，可以在命令行使用，也可以作为插件交给 Codex 或 Claude 操作。

![左边是原游戏，右边是还原出的工程](docs/images/recovered-home.jpg)

*左边是原游戏，右边是只用它的安装包还原出的 Unity 工程。右边按钮上是编号，因为这些字由代码在运行时填写，而代码还原不出来。过程和对账结果见[还原一个安装包](docs/专题/还原一个安装包.md)，用的是仓库自带的示例游戏，素材全部自制。*

## 快速开始

需要 Git、[uv](https://docs.astral.sh/uv/getting-started/installation/) 和 Unity 6000.7.1f1。Python 与依赖由 uv 自动准备，安装在默认位置的 Unity 会自动找到。

```sh
git clone https://github.com/konanw/GREA.git
cd GREA
uv run grea system version
uv run grea workflow to-project --source examples/cocos-shop --output outputs/shop
```

第二条 `grea` 命令把示例转成能打开的 Unity 工程：识别来源、转换、启动 Unity 导入、检查，大约半分钟。完成时 `status` 为 `ok`、退出码为 0，工程位置在 `product.path`。用 Unity 打开它，再打开 `Assets/Game/Content/Prefabs/Shop/Shop.prefab`，就能看到转换出的商店界面。`outputs/shop/report.md` 列出每一步的结果和剩余工作。

中断或失败后继续，已完成的步骤不会重做：

```sh
uv run grea workflow run-resume --run outputs/shop
```

没有安装 Unity 时，可以先只做转换，得到图片、字体和导入数据，以后再继续导入：

```sh
uv run grea workflow to-project --source examples/cocos-shop --output outputs/shop-files --stop-after convert
```

## 用 GREA 做一款游戏

![《萤火渡口》的主界面、船坞和战斗](docs/images/tutorial/game.jpg)

*仓库自带的示例游戏《萤火渡口》在 Unity 中的画面。*

GREA 也提供做游戏的框架和工具：窗口、存档、配置表、战斗模拟、自动测试、支付和广告的统一接口、Go 服务端、出包和不重新发包的内容更新。[《萤火渡口》](examples/firefly-ferry/README.md)用它们做成了一个完整的竖屏小游戏，单机可玩，也可以联网。生成工程，用 Unity 打开，运行场景 `Assets/Game/Scenes/Main.unity`：

```sh
uv run python examples/firefly-ferry/create.py --output outputs/firefly-ferry
```

**改现成的游戏**时，技能 `grea-remake` 从定目标一路带到上线，并附界面和美术的设计规范。下面是照规范重新设计的一页，左一是游戏里现在的样子，素材没有新画，[两页的完整例子](examples/remake-design/README.md)里有填好的设计表：

![集市改前和改后](examples/remake-design/集市.jpg)

[教程](docs/教程.md)用九章带你改它，从改一张表到更新线上内容。示例游戏只在源码仓库里，不随安装包分发；它的声音不在 MIT 许可的范围内，见[示例说明](examples/firefly-ferry/README.md#素材)。

## 能做什么

下面的例子都使用仓库自带的文件，完成快速开始后可以直接运行。

**分析**：清点一个包或工程里有什么，为每个文件记录大小和校验值。只读取，不执行其中的代码。

```sh
uv run grea analyze inspect-target --path examples/cocos-shop
```

**恢复**：从 Cocos 或 Unity 的发布包中取出图片、字体、界面、动画、配置和代码，生成新的 Unity 工程。快速开始里的转换和导入就是这一步，原包不会被改动。

**开发**：检查配置表，生成 C# 和 Go 读取代码；还包括界面调整、资源修复、换皮和 Go 游戏服务端框架。示例配置里故意留了一个错误价格，这条命令会指出它在 `/items/1/price`。

```sh
uv run grea config schema-validate --schema examples/config/shop.schema.json --input examples/config/shop.json
```

**测试**：用 JSON 描述点击和检查步骤，在后台运行的游戏里自动执行，不占用鼠标。这条命令先检查步骤写得对不对，实际执行需要你的游戏构建。

```sh
uv run grea qa steps-check --scenarios examples/qa/buy-item.json
```

**发布**：核对交付文件与验收过的文件是否一致，还可以生成 Windows 便携包。这里用它确认转换没有改动输入。

```sh
uv run grea build verify-payload-tree examples/cocos-shop outputs/shop/steps/02-convert/attempt-1/output/InputTree/source
```

运行 `uv run grea commands` 按任务查看常用命令，加 `--all` 查看全部，`uv run grea commands source convert` 查看某个命令的参数。

## 支持的来源

| 来源 | 目前支持 |
| --- | --- |
| Cocos Creator 2.4 | 发布包和工程，真实游戏转换过 2.4.7 到 2.4.18 |
| Cocos Creator 3.x | 发布包，真实游戏转换过 3.4.1、3.7.3 和 3.8.2 到 3.8.8 |
| FairyGUI | 界面包版本 1 到 7，转成 uGUI 界面；真实来源验证过版本 6 和 7 |
| Unity | AssetBundle 等资源文件，验证样本来自 Unity 2021.3、6000.6 和 6000.7，资源导出使用 AssetRipper |
| Unity、团结引擎的微信小游戏 | 主包、分包和下载缓存，恢复资产、界面和脚本字段，不含代码逻辑；真实来源验证过 Unity 2021.2、2021.3、2022.3 和团结引擎 2022.3 |
| Unity IL2CPP 代码 | ARM64 和 WebAssembly，只支持 v29 版元数据，验证样本来自 Unity 2021.3 |
| 微信小游戏包、APK、XAPK | 解包后按其中的引擎处理 |
| Egret | 仅部分资源格式 |

输出只支持 Unity，当前使用 6000.7.1f1 验证。

## 不能做什么

- **不能还原出原始工程。** 发布包里没有注释、完整命名和编辑器设置，结果需要人工检查和修改。
- **不能恢复服务端。** 服务端逻辑和数据不在客户端包里。
- **不能直接出微信、抖音小游戏包**，进度见 [#7](https://github.com/konanw/GREA/issues/7)。Android 可以出 APK 和 AAB；iOS 只生成 Xcode 工程，签名和打包需要自己完成，进度见 [#13](https://github.com/konanw/GREA/issues/13)。
- **不包含登录、支付、广告等平台 SDK**，进度见 [#9](https://github.com/konanw/GREA/issues/9)。
- **不附带 Unity 和 Spine 运行时**，需要自行安装并遵守各自的许可。

## 已知限制

- 换一个游戏，恢复效果可能差别很大。ARM64 代码恢复在一个测试包上覆盖了 94.73% 的方法，这个数字只代表该样本。
- 完整项目的回归只在 macOS 上做过。Linux 和 Windows 运行自动测试，没有做过完整项目回归。
- 只支持 Unity 6000.7.1f1。用 6000.6 保存的工程，GREA 会停下并提示：继续用 GREA 2.2.x，或者先复制工程、在副本里升级到 6000.7.1f1。升级后的工程不能再用 6000.6 打开。
- Unity 6000.6 和 6000.7 打出的资源只用自制的小工程验证过。AssetRipper 2.0.0 读不了这两个版本的文件格式，转换时先生成一份旧格式的副本交给它导出。
- Cocos 工程导入 Unity 后会逐项核对，没通过的按原因归类并给出处理办法。真实游戏大多仍有没转出的内容，常见的是粒子、拖尾和原包里没有的图片，见[看懂核对结果](docs/使用指南.md#看懂核对结果)。
- 使用系统字体的文字默认不会转换，需要自己指定字体。
- Creator 3.x 工程转换后，贴着屏幕边缘的界面可能偏移半屏。删掉场景画布上的 `NativeRectConstraints` 组件可以避开。
- Creator 3.x 工程里，如果内层 Prefab 的根节点只拦截触摸、没有图片（弹窗常见），导入 Unity 时可能中断。给根节点加一张图片，或把拦截放到子节点上可以避开。
- 一个 Cocos 2.4.11 小游戏转换后能在 macOS 上从启动玩到结算，见[直接运行原版脚本](docs/使用指南.md#直接运行原版脚本)。3.x 的玩法、Spine 动画的播放画面还没有逐项验证。

## 在 Codex 或 Claude 中使用

1. 从 [Releases](https://github.com/konanw/GREA/releases) 下载 `grea-plugin.zip`，解压后进入 `grea` 目录。
2. 准备运行环境。这一步会从各工具的官方地址下载 AssetRipper 等依赖。

   ```sh
   uv run --no-project --python 3.12 python launch.py install
   ```

3. 注册插件，二选一。

   ```sh
   codex plugin marketplace add .
   codex plugin add grea@grea-local
   ```

   ```sh
   claude plugin marketplace add ./
   claude plugin install grea@grea-local
   ```

4. 打开新会话，直接说目标，例如“把这个 Cocos 包转换成 Unity 工程，告诉我还有哪些缺口”。

## 授权要求

只能用于你自己拥有，或已经获得权利人许可的游戏和素材。GREA 的开源许可不包含任何游戏内容的使用权，也不能代替 Unity、Spine 等第三方软件的许可。

## 文档与反馈

- [使用指南](docs/使用指南.md)：按任务查步骤
- [专题](docs/专题/README.md)：16 篇，讲道理和取舍，例如怎样确认转换对了、怎样测试、调难度和更新内容
- [教程](docs/教程.md)：用《萤火渡口》从改一张表走到更新线上内容
- [安装与平台](docs/安装与平台.md)：插件、离线使用、外部工具
- [故障排查](docs/故障排查.md)：常见错误与处理
- [接口与结果说明](docs/接口与证据说明.md)：接入脚本或其他程序
- [路线图](docs/路线图.md)与[待办总表](https://github.com/konanw/GREA/issues/1)
- [参与贡献](CONTRIBUTING.zh-CN.md)
- [问题反馈](https://github.com/konanw/GREA/issues)：提交前请去掉账号、凭据和游戏内容

代码以 [MIT](LICENSE) 许可发布，第三方组件见 [THIRD_PARTY.md](THIRD_PARTY.md)。
