# GREA

[English](README.md) | 简体中文

GREA 把你有权使用的游戏包还原成可以继续开发的 Unity 工程，并提供后续的开发、测试和发布工具。它面向需要迁移引擎、找回丢失工程或接手旧项目的开发者，可以在命令行使用，也可以作为插件交给 Codex 或 Claude 操作。

![示例转换结果](docs/images/cocos-shop-unity.png)

*仓库自带的 Cocos 示例 [`examples/cocos-shop`](examples/README.md)，转换后在 Unity 中渲染的画面。素材全部自制。*

## 快速开始

需要 Git 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。Python 与依赖由 uv 自动准备，这一步不需要 Unity。

```sh
git clone https://github.com/konanw/GREA.git
cd GREA
uv run grea system version
uv run grea source convert --source examples/cocos-shop --target unity6 --out outputs/shop
```

第二条 `grea` 命令把示例转换成 Unity 工程，放在 `outputs/shop/UnityProject`。此时里面已有图片、字体和导入数据，界面还要由 Unity 生成：用 Unity 6000.6.2f1 打开工程，执行菜单 **Tools > GreaRecovery > Import Candidate**，完成后打开 `Assets/Game/Content/Prefabs/Shop/Shop.prefab`，就是上图的界面。

命令会返回 `"status": "partial"` 和退出码 1，这是正常结果：`"completed": true` 表示转换已完成，`partial` 表示还有内容需要导入或核对。

也可以加上 `--native`，由命令自动启动 Unity 完成导入。以 macOS 为例：

```sh
uv run grea source convert --source examples/cocos-shop --target unity6 --out outputs/shop-source --native --native-out outputs/shop-project --unity-editor /Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/MacOS/Unity
```

导入好的工程在 `outputs/shop-project/UnityProject/UnityProject`。

## 能做什么

下面的例子都使用仓库自带的文件，完成快速开始后可以直接运行。

**分析**：清点一个包或工程里有什么，为每个文件记录大小和校验值。只读取，不执行其中的代码。

```sh
uv run grea research inspect-target --path examples/cocos-shop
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
uv run grea build verify-payload-tree examples/cocos-shop outputs/shop/InputTree/source
```

运行 `uv run grea commands` 查看全部模块，`uv run grea commands source convert` 查看某个命令的参数。

## 支持的来源

| 来源 | 目前支持 |
| --- | --- |
| Cocos Creator 2.4 | 发布包和工程，验证版本为 2.4.11、2.4.15 |
| Cocos Creator 3.x | 发布包，验证版本为 3.4.1、3.8.7 |
| Unity | AssetBundle 等资源文件，验证样本来自 Unity 2021.3，资源导出使用 AssetRipper |
| Unity IL2CPP 代码 | ARM64 和 WebAssembly，只支持 v29 版元数据，验证样本来自 Unity 2021.3 |
| 微信小游戏包、APK、XAPK | 解包后按其中的引擎处理 |
| Egret | 仅部分资源格式 |

输出只支持 Unity，当前使用 6000.6.2f1 验证。

## 不能做什么

- **不能还原出原始工程。** 发布包里没有注释、完整命名和编辑器设置，结果需要人工检查和修改。
- **不能恢复服务端。** 服务端逻辑和数据不在客户端包里。
- **不能直接出小游戏、Android 或 iOS 包。** 目前需要自己在 Unity 中构建，进度见 [#7](https://github.com/konanw/GREA/issues/7) 和 [#13](https://github.com/konanw/GREA/issues/13)。
- **不包含登录、支付、广告等平台 SDK**，进度见 [#9](https://github.com/konanw/GREA/issues/9)。
- **不附带 Unity 和 Spine 运行时**，需要自行安装并遵守各自的许可。

## 已知限制

- 换一个游戏，恢复效果可能差别很大。ARM64 代码恢复在一个测试包上覆盖了 94.73% 的方法，这个数字只代表该样本。
- 完整项目的回归只在 macOS 上做过。Linux 和 Windows 运行自动测试，没有做过完整项目回归。
- Unity 6000.6 打出的 AssetBundle 目前读不了。
- 使用系统字体的文字默认不会转换，需要自己指定字体。
- Spine 动画的播放画面，以及转换后控件的点击和滚动，还没有逐项验证。
- 转换和导入即使完成，也常返回 `partial`，见 [#4](https://github.com/konanw/GREA/issues/4)。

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
- [安装与平台](docs/安装与平台.md)：插件、离线使用、外部工具
- [故障排查](docs/故障排查.md)：常见错误与处理
- [接口与结果说明](docs/接口与证据说明.md)：接入脚本或其他程序
- [路线图](docs/路线图.md)与[待办总表](https://github.com/konanw/GREA/issues/1)
- [参与贡献](CONTRIBUTING.zh-CN.md)
- [问题反馈](https://github.com/konanw/GREA/issues)：提交前请去掉账号、凭据和游戏内容

代码以 [MIT](LICENSE) 许可发布，第三方组件见 [THIRD_PARTY.md](THIRD_PARTY.md)。
