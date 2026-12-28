---
name: grea-recover
description: 来源恢复。在授权范围内从游戏原包识别引擎、取证、解包、反编译，或把 Unity Mono/IL2CPP、Cocos、Laya、Egret、H5 来源和 FairyGUI 界面包恢复或转换为独立的 Unity 工程候选，核对代码、资源与原生交接；调用 GREA 的识别或转换工具前先加载。已有可维护工程上的功能修改、换皮和去残留属于开发技能。Use whenever the user wants evidence from an authorized original game package or a standalone Unity project candidate made from it, such as identifying the engine, unpacking APK, XAPK or mini-game packages, recovering Unity Mono or IL2CPP code and assets, or converting Cocos, Laya, Egret or H5 sources or FairyGUI interface packages to Unity, and load it before calling GREA's inspection or conversion tools; not for changing a project that is already maintained (grea-develop) or for testing and building it.
---

# GREA · 来源恢复与候选交接

**先读**[恢复流程与初版交接](references/恢复流程与初版交接.md)和共用的[执行规则与术语](../grea/references/执行规则与术语.md)。先选只读取证或获准完整恢复；缺少源引擎或目标时先辨识，不猜参数、不替换目标。

**Cocos 整包、LayaAir 2.x 游戏、Unity 和团结引擎的小游戏转 Unity 工程**：获准完整转换后直接用 `grea workflow to-project --source PACKAGE --output NEW_DIR`，它依次识别、转换、导入、体检并写一份报告，小游戏下载的资源用 `--remote` 给出，中断或失败后用 `grea workflow run-resume --run NEW_DIR` 继续。经 MCP 调用或工程较大时加 `--detach` 放到后台，用 `grea workflow run-status --run NEW_DIR` 查询、`grea workflow run-stop --run NEW_DIR` 停止，见[一条命令转成工程](references/来源恢复操作手册.md#一条命令转成工程)。Unity 小游戏只恢复资产、界面和脚本字段，先读[Unity 和团结引擎的小游戏](references/来源恢复操作手册.md#unity-和团结引擎的小游戏)。LayaAir 只转界面和资源，不转玩法代码，见[LayaAir 游戏转换](references/LayaAir游戏转换.md)。只读取证、其他 Unity 来源和需要特殊参数的转换按下面的步骤执行。

**第一步**：材料类型未知时，用 `grea analyze inspect-target --path PATH` 读取清单与摘要。已知 Creator 工程或 Bundle 用 `grea source inspect`（指定 `--source-profile`、`--asset-index` 和新输出目录）；明确的 Unity 序列化文件或容器用 `grea source inspect-unity --source FILE --output NEW_DIR`。静态资产和原宿主方法分别进入 prefab、asset 与 code 模块，见[来源恢复操作手册](references/来源恢复操作手册.md)。

## 按来源和目标加载

| 任务 | 参考 |
| --- | --- |
| Unity 来源的包体、资源与引用提取；Unity 原包 → Unity 候选 | [Unity 来源工程重建](references/Unity来源工程重建.md)（IL2CPP/DummyDLL/真实源码的可信度分别记录）；补原版体验读[原版运行与内容取证](../grea-analyze/references/原版运行与内容取证.md) |
| 从原包完整恢复 Prefab、追查源组件/字段/事件遗漏 | [独立对照与源分母](references/恢复流程与初版交接.md#prefab完整恢复的独立对照)；已维护 Prefab 的迭代转开发阶段 |
| 成组页面/Prefab 批量恢复；模型、纹理、图集、Shader、字体、动画可编辑恢复 | [Prefab 与视觉资产恢复](references/Prefab与视觉资产恢复.md)（GREA 的 `prefab` 模块，先静态完整再接业务） |
| 非 Unity 来源 → 原生 Unity | [跨引擎原生转换规范](references/跨引擎原生转换规范.md)（先用一个代表节点验证目标原生能力，见[目标能力选型与批量映射](references/跨引擎原生转换规范.md#目标能力选型与批量映射)）；Cocos 来源另读[Cocos Creator 到 Unity 映射](references/Cocos到Unity映射.md) |
| 来源里有 FairyGUI 界面包（常见于 Laya、Cocos 小游戏）→ uGUI 界面 | [FairyGUI 界面包转换](references/FairyGUI界面包转换.md)（画面用 `grea source compare-fairygui` 对照）：`grea source inspect-fairygui` 识别，`grea source convert-fairygui` 转换，再处理缺口清单 |
| LayaAir 2.x 游戏：整包、三维内容、游戏自己的材质 → 原生 Unity 资产 | [LayaAir 游戏转换](references/LayaAir游戏转换.md)：整包用 `grea workflow to-project`，要指定字体或着色器用 `grea source convert-laya-game`，只转三维内容用 `grea source convert-laya` |
| JS 全量代码恢复 | [JavaScript 代码恢复与审计](references/JavaScript代码恢复与审计.md)：全量导出、按唯一源方法汇总问题、集中修复后全量复验 |
| 按批转换完整 Unity 资源与合并工程副本 | [Unity 分批转换与资产合并](references/Unity分批转换与资产合并.md) |
| Cocos 结构、序列化（含 CCON）与源码证据 | [Cocos 离线解析工具](references/Cocos离线解析工具.md) |
| Android IL2CPP 独立代码恢复与行为差分 | [ARM64 方法体转 C#](references/IL2CPP方法体转CSharp.md) |
| IL2CPP 辅助解析、Frida、ARM32 旧模拟器、Shader 检查 | [逆向分析辅助工具](references/逆向分析辅助工具.md)（按需使用） |
| 跨引擎候选的原生出口 | [Unity 原生退出检查工具](references/Unity原生退出检查工具.md)；静态、Editor、Player 证据分别记录 |

Unity Prefab/Scene 通过原生接口操作，不外部手改 YAML。真正的原生 Unity 来源可把跨引擎原生门记为不适用并说明；WebView/WASM 宿主不能据来源名豁免。

**本阶段出口**：独立候选、源 ID 到目标资源/代码的映射、适用的原生检查和缺口清单。清单、lookup、空壳、IR、exit 0 或导入成功都不等于完整可玩游戏。**何时停下**：缺失的业务、界面、服务器或存档接续交[开发阶段](../grea-develop/SKILL.md)，其中服务器上的规则（伤害、掉落、归属、结算）恢复不出来，按[服务器规则反推](../grea-develop/references/服务器规则反推.md)推；采用与三方合并由 GREA 的工程采用命令执行，保护既有工程。
