---
name: grea-release
description: 构建与发布。把已实现的 Unity 游戏或 Go 服务构建为带 buildId 的候选，校验制品、payload、哈希和封装，在目标 Player 上验收这次构建，并在获得授权后晋升为 current、安装或发布到 macOS、Windows、WebGL 等目标。不做普通工程修改，日常测试与验收套件属于测试技能。Use whenever the user wants a finished Unity game or Go server built into an identified release candidate, its artifact, payload, hashes or package verified, that build accepted on the target Player, or, when authorized, promoted to current, installed or published for macOS, Windows, WebGL or other targets; not for ordinary project edits (grea-develop) or for writing and running test suites (grea-test).
---

# GREA · 构建与发布

**先读**[游戏构建与版本发布](references/游戏构建与版本发布.md)和共用的[执行规则与术语](../grea/references/执行规则与术语.md)。构建是交付阶段；普通代码、资源、场景或配置编辑和 Editor 调试转 [grea-develop](../grea-develop/SKILL.md)，为本次构建调用 Editor 不夹带未批准的修改。

按本期交付等级选择步骤，各步骤分别记录，按已获授权执行，不重复询问已有授权：

| 本期要求 | 交付出口 |
| --- | --- |
| 本地预览/候选 | 新 buildId 和独立目录中的真实目标制品、原生构建报告或日志索引、源输入身份及待验项；不自动安装或发布 |
| 目标 Player 验收 | 绑定该 buildId 的实际启动、真实输入、受影响流程、存档续玩和平台证据；构建通过不替代它 |
| 封装与 payload 校验 | 保留平台目录结构，记录压缩包与文件清单哈希、权限/签名状态；哈希通过不代表安装或运行通过 |
| current 晋升、安装或正式发布 | 仅在对应动作已获授权时执行；复核制品、存档兼容、授权和回退路径 |

命令：`grea build release-build` 构建网页版，`grea build release-smoke` 在后台浏览器里检查能否启动，`grea build release-size` 按平台硬上限检查体积并找出最大的资源，`grea build release-art` 检查换皮工程里有没有漏换的原图，见[网页版构建与启动检查](references/游戏构建与版本发布.md#网页版构建与启动检查)；Android 与 iOS 用同一个 `release-build`，Android 再用 `grea build release-package` 正式签名并按渠道出包，见[Android 与 iOS 构建](references/游戏构建与版本发布.md#android-与-ios-构建)；不发新安装包、只更新资源时用 `grea build content-publish`、`content-rollout` 和 `content-rollback` 按比例发放和撤回，见[资源热更、放量与回滚](references/游戏构建与版本发布.md#资源热更放量与回滚)；把 Unity 工程做成微信小游戏代码包用 `grea build weixin-export`，在本机的开发者工具里启动检查用 `grea build weixin-run`，见[微信小游戏出包](references/微信小游戏出包.md)；已有代码包时用 `grea build weixin-check`、`weixin-send` 和 `weixin-review` 检查、上传核对和列提审清单，见[微信小游戏包检查与提审](references/微信小游戏包检查与提审.md)；`grea build payload-verify` 核制品，`grea qa player-run` 检查声明的运行目标，前置条件见[GREA 命令参考](../grea/references/GREA命令参考.md)。只要测试包、不要发布包时，用 `grea workflow to-player`，见[工程到后台测试包](../grea-test/references/工程到后台测试包.md)。未指定平台的 Unity 任务默认 macOS；存量 Cocos/Web 与 Go 交付见[非 Unity 目标交付](references/游戏构建与版本发布.md#非unity目标交付)。按需读取[许可证与再分发](references/许可证与再分发.md)；Windows 目标再读[Windows 原生供应方与桌面验收](references/Windows原生供应方与桌面验收.md)。复刻内容的 Player 验收回到[原版画面对照与回查](../grea-test/references/测试验收与结果交付.md#开发与ui对照)。

Go 服务端正式上线：`grea server release-init` 生成设置，`release-pack` 打成一个能在 Linux 服务器上安装、升级、退回、备份、恢复和清档的部署包，`release-rehearse` 在本机用旧包和新包把升级和每一种退回演练一遍，见[服务端正式部署与升级演练](references/服务端正式部署与升级演练.md)。上线以后查玩家、补发、公告、封禁和对账用包里的 `ops.py admin`；真人多久到哪一步、停在哪，用 `grea server calibrate` 和目标、模拟对照，见[真实进度校准](references/真实进度校准.md)。上传、升级、停服、恢复、清档和管理命令每一次都单独问用户。

二次开发的每一次上线，另按[发布和退回清单](../grea-remake/references/发布和退回清单模板.md)记录升级、退回和清档演练。

**何时停下**：缺失的工具链能力保持 needs_action，不从文档推断已安装；本地候选、目标运行、封装、安装、Git 推送与正式发布分别授权。失败时保留证据与旧 current，回滚前核存档兼容。
